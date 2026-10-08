"""Host-side PID network sampling for iOS Simulator; no payload capture."""
import csv
import errno
import json
import math
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import threading
import time


def collection_end_ms(events, run_id=None):
    """Keep the subscription alive through the last completed drain boundary."""
    return max((event['time_ms'] for event in events
                if (event.get('phase') in ('complete', 'drain_complete')
                    or (event.get('phase') == 'diagnostics_window'
                        and event.get('measurement_phase') == 'drain'))
                and (run_id is None or event.get('run_id', run_id) == run_id)
                and type(event.get('time_ms')) in (int, float)
                and math.isfinite(event['time_ms']) and event['time_ms'] >= 0), default=None)


def parse_counter(line, pid, columns):
    cells = next(csv.reader([line]))
    if cells and cells[0] == '' and 'bytes_in' in cells and 'bytes_out' in cells:
        return cells, None
    if not columns or not cells or not cells[0].endswith('.' + str(pid)):
        return columns, None
    try:
        rx, tx = (int(cells[columns.index(key)]) for key in ('bytes_in', 'bytes_out'))
        if min(rx, tx) < 0:
            raise ValueError('Negative counter')
        return columns, {'rx_bytes': rx, 'tx_bytes': tx}
    except (ValueError, IndexError) as error:
        raise ValueError('Invalid nettop process counters') from error


class ProcessNetworkCollector:
    """One continuous nettop subscription retains completed-connection counts.

    A PTY prevents stdout buffering from hiding the time each sample arrives.
    Only this collector subprocess is stopped; the application lifecycle remains
    owned by the runner and its upload-preservation gate.
    """
    def __init__(self, directory, pid, launch_id, bundle):
        self.directory = Path(directory)
        self.pid, self.launch_id, self.bundle = pid, launch_id, bundle
        self.process = self.thread = None
        self.error = None
        self.latest_ms = None
        self.stopping = threading.Event()
        self.command = ['nettop', '-P', '-L', '0', '-x', '-n', '-s', '1',
                        '-J', 'bytes_in,bytes_out', '-p', str(pid)]

    def start(self):
        self.directory.mkdir(parents=True, exist_ok=False)
        self.started_ms = time.time_ns() / 1e6
        self.stderr = (self.directory / 'stderr.log').open('w')
        master, slave = pty.openpty()
        self.master = master
        try:
            self.process = subprocess.Popen(self.command, stdin=subprocess.DEVNULL,
                                            stdout=slave, stderr=self.stderr, close_fds=True)
        except OSError as error:
            self.error = str(error)
            os.close(master)
        finally:
            os.close(slave)
        if self.process:
            self.thread = threading.Thread(target=self._read, daemon=True)
            self.thread.start()
        return self

    def _read(self):
        columns, pending = None, b''
        try:
            with (self.directory / 'nettop.csv').open('wb') as raw, \
                    (self.directory / 'samples.jsonl').open('w') as samples:
                while not self.stopping.is_set():
                    if not select.select([self.master], [], [], .2)[0]:
                        continue
                    try:
                        block = os.read(self.master, 65536)
                    except OSError as error:
                        if error.errno == errno.EIO:
                            break
                        raise
                    if not block:
                        break
                    wall_ms, monotonic_ms = time.time_ns() / 1e6, time.monotonic_ns() / 1e6
                    raw.write(block); raw.flush()
                    pending += block
                    if len(pending) > 65536:
                        raise ValueError('Unexpected nettop output size')
                    while b'\n' in pending:
                        line, pending = pending.split(b'\n', 1)
                        columns, counter = parse_counter(line.decode('utf-8').strip('\r'), self.pid, columns)
                        if counter is not None:
                            samples.write(json.dumps({'time_ms': wall_ms, 'monotonic_ms': monotonic_ms,
                                                      'pid': self.pid, **counter}) + '\n')
                            samples.flush()
                            self.latest_ms = wall_ms
        except (OSError, ValueError) as error:
            self.error = str(error)

    def stop(self, through_ms=None):
        # Capture a boundary sample before a settled application is terminated.
        deadline = time.monotonic() + 2.5
        while (through_ms is not None and (self.latest_ms is None or self.latest_ms < through_ms)
               and self.process and self.process.poll() is None and time.monotonic() < deadline):
            time.sleep(.05)
        expected_stop = self.process is not None and self.process.poll() is None
        if expected_stop:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill(); self.process.wait(timeout=3)
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=3)
            os.close(self.master)
        self.stderr.close()
        if not expected_stop and not self.error:
            self.error = 'nettop exited before collection ended; see stderr.log'
        self.metadata = {'schema_version': 1, 'collector': 'macos_nettop_pid_v1',
                         'pid': self.pid, 'launch_id': self.launch_id, 'bundle_id': self.bundle,
                         'scope': 'process', 'protocols': ['tcp', 'udp'], 'interfaces': 'all_including_loopback',
                         'interval_ms': 1000, 'boundary_policy': 'first_sample_at_or_after_phase_boundary',
                         'max_boundary_offset_ms': 1500, 'max_sample_gap_ms': 1500,
                         'started_ms': self.started_ms, 'ended_ms': time.time_ns() / 1e6,
                         'command': self.command, 'error': self.error}
        (self.directory / 'metadata.json').write_text(json.dumps(self.metadata, indent=2) + '\n')

    def export(self, run_directory):
        run = json.loads((run_directory / 'run.json').read_text())
        metadata = {**self.metadata, 'run_id': run['run_id']}
        destination = run_directory / 'process-network'
        shutil.copytree(self.directory, destination)
        (destination / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
