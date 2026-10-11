"""Bounded, payload-free physical-device IP packet collection using RVI/PKTAP."""
import hashlib
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

COLLECTOR = 'ios_rvi_pktap_v1'
PROCESS = 'FTPerfTestApp'
HEADER = re.compile(r'^(\d+\.\d+) \((.*?)\) (IP6?) \(')


def process_names(executable):
    """PKTAP may carry the full executable or its Darwin command-name prefix."""
    if not isinstance(executable, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', executable):
        raise ValueError('Unsupported RVI executable name')
    return tuple(dict.fromkeys((executable, executable[:16], executable[:15])))


def parse_packet(line, executable=PROCESS):
    """Read only the packet's first metadata/IP-header line, never its payload."""
    match = HEADER.match(line)
    if not match:
        if re.match(r'^\d+\.\d+ ', line):
            raise ValueError('Unsupported RVI packet header; cannot establish IP length')
        return None
    metadata, version = match[2], match[3]
    identity = re.search(r'(?:^|, )proc ([^,:]+):(\d+)(?:,|$)', metadata)
    if not identity or identity[1] not in process_names(executable):
        raise ValueError('RVI packet has no expected process identity')
    direction = re.search(r'(?:^|, )(in|out)(?:,|$)', metadata)
    if not direction:
        raise ValueError('RVI packet direction is missing')
    interface = metadata.split(',', 1)[0].strip()
    if not re.fullmatch(r'(?:en|pdp_ip)\d+', interface):
        return None  # Exclude VPN/loopback tap points to avoid duplicate accounting.
    length = re.search(r'\blength (\d+)\)', line) if version == 'IP' else re.search(r'payload length:? (\d+)', line)
    if not length:
        raise ValueError('RVI IP packet length is missing')
    size = int(length[1]) + (40 if version == 'IP6' else 0)
    if size < (40 if version == 'IP6' else 20):
        raise ValueError('Invalid RVI IP packet length')
    protocol = re.search(r'(?:proto|next-header) ([^ ,(]+)', line)
    return {'time_ms': float(match[1]) * 1000, 'pid': int(identity[2]),
            'process_name': identity[1], 'direction': 'rx' if direction[1] == 'in' else 'tx',
            'interface': interface, 'ip_version': 6 if version == 'IP6' else 4,
            'protocol': protocol[1].lower() if protocol else 'unknown', 'ip_bytes': size}


def tools():
    rvi = shutil.which('rvictl') or '/Library/Apple/usr/bin/rvictl'
    tcpdump = shutil.which('tcpdump') or '/usr/sbin/tcpdump'
    if not all(Path(p).is_file() for p in (rvi, tcpdump)):
        raise RuntimeError('RVI capture requires Apple rvictl and tcpdump')
    return rvi, tcpdump


def device_identity(device):
    udid = (device.get('hardwareProperties') or {}).get('udid')
    if not isinstance(udid, str) or not re.fullmatch(r'[A-Fa-f0-9-]{16,64}', udid):
        raise RuntimeError('RVI requires a verified hardware UDID')
    if (device.get('connectionProperties') or {}).get('transportType') != 'wired':
        raise RuntimeError('RVI requires this iPhone connected over USB, unlocked and trusted')
    return udid


class SudoAuthorization:
    """Refresh caller-terminal authorization only while an RVI workflow runs."""
    def __init__(self, interval_seconds=60):
        if interval_seconds <= 0:
            raise ValueError('Authorization refresh interval must be positive')
        self.interval_seconds = interval_seconds
        self.stopped = threading.Event()
        self.thread = None
        self.error = None

    def _refresh(self):
        try:
            result = subprocess.run(['sudo', '-n', '-v'], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            if result.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
        self.error = ('RVI sudo authorization could not be refreshed. Run sudo -v in the same '
                      'terminal before testing; the runner never prompts for a password.')
        return False

    def _maintain(self):
        while not self.stopped.wait(self.interval_seconds):
            if not self._refresh():
                print(self.error, file=sys.stderr, flush=True)
                return

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def __enter__(self):
        if os.geteuid() != 0:
            self._refresh()
            self.check()
            self.thread = threading.Thread(target=self._maintain, name='rvi-sudo-authorization')
            self.thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stopped.set()
        if self.thread:
            self.thread.join()
        return False


def network_authorization(args):
    """Offline plans, recollection and non-capture workflows need no sudo helper."""
    if (any(getattr(args, field, False) for field in
            ('plan_only', 'resume', 'preflight', 'compatibility', 'network_probe'))
            or os.environ.get('FT_PERF_IOS_NETWORK_CAPTURE', 'rvi') != 'rvi'):
        return nullcontext()
    return SudoAuthorization()


class RviNetworkCollector:
    def __init__(self, directory, udid, launch_id, bundle, *, executable=PROCESS):
        self.directory = Path(directory)
        self.udid, self.launch_id, self.bundle = udid, launch_id, bundle
        self.executable = executable
        self.process_names = process_names(executable)
        self.pid = self.process = self.interface = None
        self.owns_interface = False
        self.error = None
        self.invalid_lines = 0
        self.stderr_lines = []
        self.ready = threading.Event()
        self.threads = []

    def start(self):
        rvi, tcpdump = tools()
        # Authenticate in the caller's terminal with sudo -v. Never prompt for,
        # retain, or pass administrator passwords through the automation.
        prefix = [] if os.geteuid() == 0 else ['sudo', '-n']
        if prefix:
            auth = subprocess.run(prefix + ['true'], capture_output=True, timeout=5)
            if auth.returncode:
                raise RuntimeError('RVI sudo authorization is unavailable or expired (sudo -n true failed). Run sudo -v in the same terminal and refresh cached authorization during long comparisons; no phone proxy/certificate is needed.')
        self.directory.mkdir(parents=True, exist_ok=False)
        inventory = subprocess.run([rvi, '-l'], capture_output=True, text=True, timeout=10)
        existing = next((re.search(r'\brvi\d+\b', line).group(0)
                         for line in inventory.stdout.splitlines()
                         if self.udid in line and re.search(r'\brvi\d+\b', line)), None)
        if existing:
            self.interface = existing
        else:
            result = subprocess.run([rvi, '-s', self.udid], capture_output=True, text=True, timeout=15)
            match = re.search(r'\[SUCCEEDED\] with interface (rvi\d+)\b', result.stdout)
            if result.returncode or not match:
                raise RuntimeError('RVI attachment failed; verify the selected USB device and trust')
            self.interface, self.owns_interface = match[1], True
        process_filter = ' or '.join('proc=' + name for name in self.process_names)
        self.command = prefix + [tcpdump, '-i', self.interface, '-n', '-q', '-tt', '-v',
                                 '-k', 'NPDI', '-l', '-Q', process_filter, 'ip or ip6']
        self.started_ms, self.started_mono = time.time_ns()/1e6, time.monotonic_ns()/1e6
        try:
            self.process = subprocess.Popen(self.command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            text=True, bufsize=1)
            self.threads = [threading.Thread(target=method, daemon=True) for method in (self._packets, self._diagnostics)]
            for thread in self.threads:
                thread.start()
            if not self.ready.wait(5) or self.process.poll() is not None:
                raise RuntimeError('tcpdump could not begin PKTAP capture; inspect the retained capture diagnostics')
            return self
        except BaseException:
            self.stop()
            raise

    def _packets(self):
        try:
            with (self.directory/'packets.jsonl').open('w') as writer:
                for line in self.process.stdout:
                    if len(line) > 16384:
                        self.invalid_lines += 1
                        continue
                    try:
                        packet = parse_packet(line, self.executable)
                    except ValueError:
                        self.invalid_lines += 1
                        continue
                    if packet is not None:
                        writer.write(json.dumps(packet)+'\n')
                        writer.flush()
        except (OSError, ValueError) as error:
            self.error = str(error)

    def _diagnostics(self):
        for line in self.process.stderr:
            if sum(map(len, self.stderr_lines)) < 65536:
                self.stderr_lines.append(line)
            if 'listening on' in line and 'PKTAP' in line:
                self.capture_started_ms = time.time_ns()/1e6
                self.ready.set()

    def bind(self, pid):
        if type(pid) is not int or pid <= 0:
            raise RuntimeError('devicectl did not return a valid launched process ID')
        self.pid = pid

    def _signal(self, value):
        try:
            self.process.send_signal(value)
        except PermissionError:
            # sudo may exec tcpdump with a privileged real UID. Signal only the
            # child we started; the same caller-terminal sudo authorization applies.
            result = subprocess.run(['sudo','-n','/bin/kill','-'+str(int(value)),str(self.process.pid)],
                                    capture_output=True,timeout=5)
            if result.returncode:
                raise RuntimeError('Could not stop the owned tcpdump child; retained capture PID: '+str(self.process.pid))

    def stop(self):
        if hasattr(self, 'metadata'):
            return
        if not hasattr(self, 'started_mono'):
            return  # No capture was started (e.g. authentication failed).
        ended_ms, ended_mono = time.time_ns()/1e6, time.monotonic_ns()/1e6
        active = self.process is not None and self.process.poll() is None
        if active:
            self._signal(signal.SIGINT)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._signal(signal.SIGKILL)
                self.process.wait(timeout=3)
                self.error = self.error or 'tcpdump required forced termination'
        for thread in self.threads:
            thread.join(timeout=3)
            if thread.is_alive():
                self.error = self.error or 'tcpdump output did not finish flushing'
        diagnostics = ''.join(self.stderr_lines)
        drops = re.search(r'(\d+) packets dropped by kernel', diagnostics)
        if not active:
            self.error = self.error or 'tcpdump exited before collection ended'
        if self.process is not None and self.process.returncode not in (0,-signal.SIGINT,128+signal.SIGINT):
            self.error = self.error or 'tcpdump exited with an unexpected status'
        if not drops:
            self.error = self.error or 'tcpdump kernel drop count is unavailable'
        self.metadata = {'schema_version': 1, 'collector': COLLECTOR, 'scope': 'process',
            'byte_layer': 'ip_packet', 'interfaces': 'physical_en_pdp_ip',
            'packet_timestamp_source': 'RVI PKTAP packet timestamp', 'payload_saved': False,
            'udid': self.udid, 'launch_id': self.launch_id, 'bundle_id': self.bundle, 'pid': self.pid,
            'executable': self.executable,
            'interface': self.interface, 'owns_interface': self.owns_interface,
            'started_ms': getattr(self, 'capture_started_ms', None), 'ended_ms': ended_ms,
            'monotonic_duration_ms': ended_mono-self.started_mono,
            'finalized_ms': time.time_ns()/1e6,
            'start_request_ms': self.started_ms, 'kernel_dropped_packets': int(drops[1]) if drops else None,
            'invalid_packet_lines': self.invalid_lines, 'rate_window_ms': 1000,
            'command': self.command, 'error': self.error}
        (self.directory/'metadata.json').write_text(json.dumps(self.metadata, indent=2)+'\n')
        (self.directory/'capture.log').write_text(diagnostics)
        if self.owns_interface:
            try:
                result = subprocess.run([tools()[0], '-x', self.udid], capture_output=True, text=True, timeout=10)
                self.metadata['interface_cleanup'] = 'removed' if result.returncode == 0 and '[SUCCEEDED]' in result.stdout else 'failed'
            except (OSError, subprocess.SubprocessError):
                self.metadata['interface_cleanup'] = 'failed'
            (self.directory/'metadata.json').write_text(json.dumps(self.metadata, indent=2)+'\n')

    def export(self, run_directory, run):
        isolation = run.get('isolation_evidence') or {}
        if (isolation.get('launch_id') != self.launch_id or isolation.get('process_id') != self.pid
                or run.get('package') != self.bundle or (run.get('device') or {}).get('simulator') is not False):
            raise RuntimeError('RVI capture does not match the native run/launch/process identity')
        self.stop()
        export_capture(self.directory, run_directory, run)


def export_capture(directory, run_directory, run):
    """Also used on resume; never restart capture to reconstruct missing history."""
    directory, run_directory = Path(directory), Path(run_directory)
    metadata = json.loads((directory/'metadata.json').read_text())
    isolation = run.get('isolation_evidence') or {}
    if (metadata.get('launch_id') != isolation.get('launch_id') or metadata.get('pid') != isolation.get('process_id')
            or metadata.get('bundle_id') != run.get('package')):
        raise RuntimeError('Saved RVI capture identity differs from the resumed run')
    metadata['run_id'] = run['run_id']
    metadata['native_artifact_sha256'] = {name: hashlib.sha256((run_directory/name).read_bytes()).hexdigest()
                                        for name in ('run.json', 'stress.jsonl')}
    destination = run_directory/'rvi-network'
    packets = [json.loads(line) for line in (directory/'packets.jsonl').read_text().splitlines() if line]
    selected = [row for row in packets if row['pid'] == metadata['pid']]
    metadata['excluded_other_pid_packets'] = len(packets)-len(selected)
    metadata['packet_count'] = len(selected)
    body = ''.join(json.dumps(row)+'\n' for row in selected)
    metadata['packets_sha256'] = hashlib.sha256(body.encode()).hexdigest()
    contents = {'metadata.json': json.dumps(metadata, indent=2)+'\n', 'packets.jsonl': body,
                'capture.log': (directory/'capture.log').read_text()}
    if destination.exists():
        if any(not (destination/name).is_file() or (destination/name).read_text() != value for name,value in contents.items()):
            raise RuntimeError('Existing RVI evidence differs; refusing to overwrite it')
        return
    destination.mkdir()
    for name,value in contents.items():
        (destination/name).write_text(value)
