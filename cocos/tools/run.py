#!/usr/bin/env python3
"""Run Cocos through native transports and the shared preserved-process scheduler."""
import argparse
import copy
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile
import time
import sys
import uuid
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
sys.path.insert(0, str(ROOT / 'ios/tools'))
from validate_configs import validate
from runner_cli import add_common_arguments, add_cocos_arguments, normalize
from profile_contract import resolve_profile, validate_capability, write_resolution

DEFAULT_OUTPUT = ROOT / 'perf-results/cocos-runs'
BUNDLE = 'com.ft.perftest.cocos'
ANDROID_COMPONENT = BUNDLE + '/com.cocos.game.AppActivity'
ANDROID_ROOT = f'/sdcard/Android/data/{BUNDLE}/files/ft-perf'
IOS_ROOT = 'Documents/ft-perf'
RUN_ID = re.compile(r'\d{13}-[a-f0-9]+')
TERMINAL = ('completed', 'failed', 'stopped', 'interrupted', 'upload_pending')


class RunError(RuntimeError):
    pass


def invoke(arguments, env=None, timeout=60, check=True):
    try:
        result = subprocess.run(arguments, text=True, capture_output=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise RunError(f'{arguments[0]} timed out') from error
    if check and result.returncode:
        raise RunError(f'{arguments[0]} failed: {result.stderr[-2000:]}')
    return result.stdout.strip()


def verify_history_backup(backup, expected_ids):
    directories = {path for path in Path(backup).rglob('*') if path.is_dir() and RUN_ID.fullmatch(path.name)}
    found = set()
    for directory in directories:
        summary_path = directory / 'summary.json'
        if not summary_path.is_file():
            raise RunError('Existing run is active or incomplete; recover it before reinstalling')
        summary = read_json(summary_path, 65536)
        if summary.get('run_id') != directory.name or summary.get('status') not in TERMINAL:
            raise RunError('Existing run is active or incomplete; recover it before reinstalling')
        found.add(directory.name)
    if set(expected_ids) != found:
        raise RunError('Run history backup is incomplete; refusing to uninstall')


def extract_run_ids(value):
    result = set()
    if isinstance(value, str):
        for part in value.replace('\\', '/').split('/'):
            if RUN_ID.fullmatch(part):
                result.add(part)
    elif isinstance(value, dict):
        for item in value.values():
            result.update(extract_run_ids(item))
    elif isinstance(value, list):
        for item in value:
            result.update(extract_run_ids(item))
    return result


def android_sdk_tool(name):
    candidates = []
    if shutil.which(name):
        candidates.append(Path(shutil.which(name)))
    for variable in ('ANDROID_HOME', 'ANDROID_SDK_ROOT'):
        root = os.environ.get(variable)
        if root:
            candidates.extend(Path(root).glob(f'build-tools/*/{name}'))
    candidates = sorted({path.resolve() for path in candidates if path.is_file()}, reverse=True)
    if not candidates:
        raise RunError(f'Android SDK {name} is required to validate the APK')
    return str(candidates[0])


def android_package_id(app):
    output = invoke([android_sdk_tool('aapt'), 'dump', 'badging', str(app)], timeout=60)
    match = re.search(r"^package: name='([^']+)'", output, re.MULTILINE)
    if not match:
        raise RunError('Could not read the Android APK package identity')
    return match.group(1)


class AndroidAdapter:
    """Cocos file/launch mapping over the native Android transport."""
    def __init__(self, serial, invoke=None, target='device'):
        self.serial = serial
        self.invoke = invoke or globals()['invoke']
        self.custom_invoke = invoke
        self.target = target
        self.prepared = False
        self.owned_process = None

    def command(self, *arguments, **kwargs):
        check = kwargs.pop('check', True)
        if self.custom_invoke:
            return self.custom_invoke(['adb', '-s', self.serial, *arguments], check=check, **kwargs)
        from android_runner import adb
        return adb(self.serial, *arguments, allow_failure=not check, **kwargs).stdout.strip()

    def current_process(self):
        return self.command('shell', 'pidof', BUNDLE, check=False).strip()

    def require_idle(self):
        if self.current_process():
            raise RunError('Cocos app is already running; retain its uploader and finish the owned run first')

    def remote_exists(self, path):
        # adb shell reconstructs its arguments as a remote shell command. A
        # separate sh -c argument loses this script's quoting on the device.
        import shlex
        result = self.command('shell', f'if [ -e {shlex.quote(path)} ]; then echo present; else echo absent; fi')
        if result not in ('present', 'absent'):
            raise RunError('Could not determine whether Android runtime fields were consumed')
        return result == 'present'

    def prepare(self, profile, gate, app, output, fresh_install=False):
        if fresh_install:
            raise RunError('Fresh installation cannot preserve pending SDK storage')
        if self.prepared:
            return
        app = Path(app)
        if not app.is_file() or app.suffix.lower() != '.apk':
            raise RunError('Android execution requires a built APK')
        if android_package_id(app) != BUNDLE:
            raise RunError(f'Android APK must declare package {BUNDLE}')
        self.invoke([android_sdk_tool('apksigner'), 'verify', str(app)], timeout=60)
        if self.command('get-state') != 'device':
            raise RunError('The selected adb device is not connected and authorized')
        virtual = self.command('shell', 'getprop', 'ro.kernel.qemu') == '1'
        if virtual != (self.target == 'simulator'):
            raise RunError('--target does not match the selected Android device')
        require_settled_history(self)
        self.require_idle()
        self.command('install', '-r', str(app), timeout=300)
        if not self.remote_exists(ANDROID_ROOT):
            self.bootstrap_root(output)
        self.prepared = True

    def bootstrap_root(self, output):
        """Let the app create its scoped-storage root before staging any files."""
        self.require_idle()
        result = self.command('shell', 'am', 'start', '-W', '-n', ANDROID_COMPONENT,
                              '--ez', 'ft_perf_auto_run', 'false')
        if 'Error:' in result or 'Warning: Activity not started' in result:
            raise RunError('Cocos storage bootstrap did not start a new owned process')
        self.owned_process = self.current_process()
        if not self.owned_process:
            raise RunError('Cocos storage bootstrap process identity is unavailable')
        for _ in range(60):
            if self.remote_exists(ANDROID_ROOT):
                break
            time.sleep(.5)
        else:
            raise RunError('Cocos app did not create its storage root; inspect the owned startup process')
        # No profile/runtime has been staged, auto_run is explicitly false, and
        # the native app creates the root before any workload or SDK startup.
        if self.summaries():
            raise RunError('Unexpected run evidence during idle bootstrap; preserve the process')
        package = self.command('shell', 'pm', 'list', 'packages', '-U', BUNDLE)
        uid = re.search(r'\buid:([0-9]+)\b', package)
        owner = self.command('shell', 'stat', '-c', '%u', ANDROID_ROOT)
        if not uid or owner != uid.group(1):
            raise RunError('Cocos storage root is not app-owned; preserve startup evidence')
        identifier = self.owned_process
        self.finish_owned()
        (Path(output) / 'bootstrap.json').write_text(json.dumps({
            'status': 'completed', 'process_id': identifier, 'auto_run': False,
            'run_count': 0, 'root_owner_uid': owner, 'storage_retained': True}, indent=2) + '\n')

    def stage(self, profile, gate, run_spec, output):
        self.require_idle()
        staged = write_staged_profile(profile, Path(output), run_spec)
        self.command('push', str(staged), f'{ANDROID_ROOT}/next-case.json', timeout=120)
        if gate:
            self.command('push', str(gate), f'{ANDROID_ROOT}/ios-gate.json', timeout=120)
        else:
            self.command('shell', 'rm', '-f', f'{ANDROID_ROOT}/ios-gate.json')

    def summaries(self):
        names = self.command('shell', 'ls', '-1', ANDROID_ROOT, check=False).splitlines()
        result = {}
        for name in names:
            name = name.strip().rstrip('\r')
            if not RUN_ID.fullmatch(name):
                continue
            raw = self.command('shell', 'cat', f'{ANDROID_ROOT}/{name}/summary.json', check=False)
            if not raw:
                result[name] = {'run_id': name, 'status': 'running'}
                continue
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                raise RunError('Existing Cocos run has no readable terminal summary; collect/recover it first')
            if not isinstance(value, dict) or value.get('run_id') != name:
                raise RunError('Existing Cocos run has invalid ownership evidence')
            result[name] = value
        return result

    def read_run(self, identifier):
        return json.loads(self.command('shell', 'cat', f'{ANDROID_ROOT}/{identifier}/run.json'))

    def read_recovery_attempts(self, identifier):
        raw = self.command('shell', 'cat', f'{ANDROID_ROOT}/{identifier}/upload-recovery.jsonl', check=False)
        return [json.loads(line) for line in raw.splitlines() if line.strip().startswith('{')]

    def launch(self, run_spec, runtime):
        self.require_idle()
        fields = {
            'datakit_url': runtime.get('FT_PERF_DATAKIT_URL'),
            'dataway_url': runtime.get('FT_PERF_DATAWAY_URL'),
            'client_token': runtime.get('FT_PERF_CLIENT_TOKEN'),
            'rum_app_id': runtime.get('FT_PERF_RUM_APP_ID'),
            'http_url': runtime.get('FT_PERF_HTTP_URL'),
            'http_workload_id': runtime.get('FT_PERF_HTTP_WORKLOAD_ID'),
            'process_boundary': runtime.get('FT_PERF_PROCESS_BOUNDARY'),
        }
        remote = f'{ANDROID_ROOT}/launch-runtime-{run_spec["launch_id"]}.json'
        consumed = False
        try:
            with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-runtime-') as temporary:
                local = Path(temporary) / 'launch-runtime.json'
                local.write_text(json.dumps({key: value for key, value in fields.items() if value}))
                self.command('push', str(local), remote + '.tmp')
                self.command('shell', 'mv', remote + '.tmp', remote)
            command = ['shell', 'am', 'start', '-W', '-n', ANDROID_COMPONENT,
                       '--ez', 'ft_perf_auto_run', 'true', '--es', 'ft_perf_mode', run_spec['mode'],
                       '--es', 'ft_perf_launch_id', run_spec['launch_id']]
            if run_spec['mode'] == 'single':
                command += ['--es', 'ft_perf_scenario', run_spec['scenario'],
                            '--ez', 'ft_perf_replay_enabled', str(run_spec['replay_enabled']).lower(),
                            '--ei', 'ft_perf_baseline_rate', str(run_spec['baseline_rate'])]
            result = self.command(*command)
            if 'Error:' in result or 'Warning: Activity not started' in result:
                raise RunError('Cocos Android launch failed; inspect the integrated APK')
            self.owned_process = self.current_process()
            for _ in range(60):
                if not self.remote_exists(remote):
                    consumed = True
                    break
                time.sleep(.5)
        finally:
            self.command('shell', 'rm', '-f', remote + '.tmp', remote, check=False)
        if not consumed:
            raise RunError('Android app did not consume the private runtime fields')

    def finish_owned(self):
        current = self.current_process()
        if current and (not self.owned_process or current != self.owned_process):
            raise RunError('Cocos process ownership changed; refusing to stop it')
        if current:
            self.command('shell', 'am', 'force-stop', BUNDLE)
        self.owned_process = None

    def pull(self, run_ids, output):
        root = Path(output) / 'runs'
        root.mkdir(parents=True, exist_ok=True)
        paths = []
        for run_id in run_ids:
            self.command('pull', f'{ANDROID_ROOT}/{run_id}', str(root), timeout=300)
            path = root / run_id
            if not (path / 'run.json').is_file() or not (path / 'summary.json').is_file():
                raise RunError(f'Android pull did not produce complete artifacts for {run_id}')
            paths.append(path)
        return paths


class IOSAdapter:
    """Cocos container mapping with the existing native CoreDevice command layer."""
    def __init__(self, identifier, invoke=None):
        self.identifier = identifier
        self.invoke = invoke or globals()['invoke']
        self.custom_invoke = invoke
        self._summary_cache = {}
        self.prepared = False
        self.owned_process = None
        self.executable = None
        self.installed_app_path = None
        self.network_collector = None

    def json_call(self, *arguments, timeout=40, env=None):
        if self.custom_invoke is None:
            from device_runner import CoreDevice
            return CoreDevice().call(*arguments, env=env)
        with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-apps-') as temporary:
            result_path = Path(temporary) / 'result.json'
            self.invoke(['xcrun', 'devicectl', '--timeout', '30', '--json-output', str(result_path),
                         *arguments], timeout=timeout, env=env)
            document = read_json(result_path)
            if document.get('info', {}).get('outcome') != 'success' or not isinstance(document.get('result'), dict):
                raise RunError('CoreDevice returned an unsupported or unsuccessful JSON result')
            return document['result']

    def transfer(self, direction, source, destination):
        self.json_call('device', 'copy', direction, '--device', self.identifier,
                       '--domain-type', 'appDataContainer', '--domain-identifier', BUNDLE,
                       '--source', str(source), '--destination', str(destination), timeout=180)

    def current_process(self):
        if not self.executable:
            # Recovery has no local .app and must not install one. CoreDevice
            # exposes the installed bundle URL and each process executable URL;
            # match their paths rather than guessing a Creator executable name.
            if self.installed_app_path is None:
                apps = self.json_call('device', 'info', 'apps', '--device', self.identifier,
                                      '--bundle-id', BUNDLE).get('apps')
                if (not isinstance(apps, list) or len(apps) != 1
                        or not isinstance(apps[0], dict) or apps[0].get('bundleIdentifier') != BUNDLE):
                    raise RunError('Cocos installed app identity is unavailable or ambiguous')
                url = urlparse(apps[0].get('url') or '')
                path = Path(unquote(url.path))
                if url.scheme != 'file' or url.netloc or not path.is_absolute() or path.suffix != '.app':
                    raise RunError('Cocos installed app URL is unsupported')
                self.installed_app_path = path
            result = self.json_call('device', 'info', 'processes', '--device', self.identifier)
        else:
            result = self.json_call('device', 'info', 'processes', '--device', self.identifier,
                                   '--search', self.executable)
        rows = result.get('runningProcesses')
        if not isinstance(rows, list):
            raise RunError('Unsupported iOS process inventory; refusing to replace a process')
        # The server filters by executable text; any match prevents an unowned launch.
        ids = []
        for row in rows:
            if not self.executable:
                url = urlparse(row.get('executable') or '') if isinstance(row, dict) else urlparse('')
                if (url.scheme != 'file' or url.netloc
                        or Path(unquote(url.path)).parent != self.installed_app_path):
                    continue
            pid = row.get('processIdentifier') if isinstance(row, dict) else None
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
                raise RunError('Unsupported iOS process identity; refusing to replace a process')
            ids.append(str(pid))
        return ' '.join(sorted(ids))

    def require_idle(self):
        if self.current_process():
            raise RunError('Cocos app is already running; retain its uploader and finish the owned run first')

    def prepare(self, profile, gate, app, output, fresh_install=False):
        if fresh_install:
            raise RunError('Fresh installation cannot preserve pending SDK storage')
        if self.prepared:
            return
        app = Path(app)
        info = plistlib.loads((app / 'Info.plist').read_bytes())
        if info.get('CFBundleIdentifier') != BUNDLE or info.get('DTPlatformName') != 'iphoneos':
            raise RunError('Expected the signed physical-device Cocos app')
        self.executable = info.get('CFBundleExecutable')
        if not self.executable or not (app / self.executable).is_file() or not (app / 'embedded.mobileprovision').is_file():
            raise RunError('The iOS app is missing its executable or provisioning profile')
        self.invoke(['codesign', '--verify', '--deep', '--strict', str(app)], timeout=30)
        apps = self.json_call('device', 'info', 'apps', '--device', self.identifier, '--bundle-id', BUNDLE).get('apps')
        if not isinstance(apps, list):
            raise RunError('Unsupported iOS app inventory')
        if apps:
            require_settled_history(self)
        self.require_idle()
        self.json_call('device', 'install', 'app', '--device', self.identifier, str(app), timeout=300)
        self.prepared = True

    def stage(self, profile, gate, run_spec, output):
        self.require_idle()
        self.collection_output = Path(output) / 'network-capture'
        staged = write_staged_profile(profile, Path(output), run_spec)
        self.transfer('to', staged, IOS_ROOT + '/next-case.json')
        # A pending marker deliberately replaces an older gate only in the active
        # configuration slot. Historical run evidence is never touched.
        if gate is None:
            gate = Path(output) / 'ios-gate.json'
            gate.write_text(json.dumps({'schema_version': 1, 'status': 'pending', 'platform': 'ios'}) + '\n')
        self.transfer('to', gate, IOS_ROOT + '/ios-gate.json')

    def snapshot(self):
        temporary = tempfile.TemporaryDirectory(prefix='ft-perf-cocos-ios-')
        destination = Path(temporary.name) / 'download'
        try:
            self.transfer('from', IOS_ROOT, destination)
        except BaseException:
            temporary.cleanup()
            raise
        return temporary, destination

    def summaries(self):
        inventory = self.json_call('device', 'info', 'files', '--device', self.identifier,
                                   '--domain-type', 'appDataContainer', '--domain-identifier', BUNDLE,
                                   '--subdirectory', 'Documents', '--recurse')
        run_ids = extract_run_ids(inventory)
        with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-summaries-') as temporary:
            for identifier in run_ids:
                cached = self._summary_cache.get(identifier)
                if cached and cached.get('status') in TERMINAL:
                    continue
                path = Path(temporary) / f'{identifier}.json'
                try:
                    self.transfer('from', f'{IOS_ROOT}/{identifier}/summary.json', path)
                except RuntimeError:
                    self._summary_cache[identifier] = {'run_id': identifier, 'status': 'running'}
                    continue
                value = read_json(path, 65536)
                if value.get('run_id') != identifier or value.get('status') not in ('running', *TERMINAL):
                    raise RunError('Existing Cocos run has invalid ownership evidence')
                self._summary_cache[identifier] = value
        return dict(self._summary_cache)

    def read_run(self, identifier):
        with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-run-') as temporary:
            path = Path(temporary) / 'run.json'
            self.transfer('from', f'{IOS_ROOT}/{identifier}/run.json', path)
            return read_json(path)

    def read_recovery_attempts(self, identifier):
        with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-recovery-read-') as temporary:
            path = Path(temporary) / 'upload-recovery.jsonl'
            try:
                self.transfer('from', f'{IOS_ROOT}/{identifier}/upload-recovery.jsonl', path)
            except RuntimeError:
                return []
            return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def launch(self, run_spec, runtime):
        self.require_idle()
        from device_runner import launch_environment
        from rvi_network import RviNetworkCollector, device_identity
        if os.environ.get('FT_PERF_IOS_NETWORK_CAPTURE', 'rvi') == 'rvi':
            from device_runner import require_device
            from types import SimpleNamespace
            device = require_device(SimpleNamespace(call=self.json_call), self.identifier)
            self.network_collector = RviNetworkCollector(
                self.collection_output, device_identity(device), run_spec['launch_id'], BUNDLE,
                executable=self.executable)
            self.network_collector.start()
        environment = launch_environment({**os.environ, **runtime}, run_spec['launch_id'], False)
        if runtime.get('FT_PERF_PROCESS_BOUNDARY'):
            environment['DEVICECTL_CHILD_FT_PERF_PROCESS_BOUNDARY'] = runtime['FT_PERF_PROCESS_BOUNDARY']
        command = ['device', 'process', 'launch', '--device', self.identifier, BUNDLE, '--', '--autostart']
        if run_spec['mode'] == 'full':
            command.append('--full-comparison')
        else:
            command += ['--scenario', run_spec['scenario'], '--replay', 'on' if run_spec['replay_enabled'] else 'off',
                        '--baseline-rate', str(run_spec['baseline_rate'])]
        result = self.json_call(*command, env=environment)
        process = result.get('process') or {}
        pid = process.get('processIdentifier')
        if type(pid) is not int or pid <= 0:
            raise RunError('iOS launch did not return an owned process identifier; collect the retained run')
        self.owned_process = str(pid)
        if self.network_collector:
            self.network_collector.bind(pid)

    def stop_observers(self, run_ids=()):
        if self.network_collector:
            self.network_collector.stop()

    def close_observers(self):
        self.stop_observers()
        self.network_collector = None

    def finish_owned(self):
        current = self.current_process()
        if current and (not self.owned_process or current != self.owned_process):
            raise RunError('Cocos process ownership changed; refusing to stop it')
        if current:
            self.json_call('device', 'process', 'terminate', '--device', self.identifier, '--pid', current)
        self.owned_process = None

    def pull(self, run_ids, output):
        self.stop_observers(run_ids)
        temporary, destination = self.snapshot()
        try:
            root = Path(output) / 'runs'; root.mkdir(parents=True, exist_ok=True)
            paths = []
            for run_id in run_ids:
                candidates = [path.parent for path in destination.rglob('run.json') if path.parent.name == run_id]
                if len(candidates) != 1 or not (candidates[0] / 'summary.json').is_file():
                    raise RunError(f'iOS copy did not produce complete artifacts for {run_id}')
                target = root / run_id
                if target.exists():
                    raise RunError(f'Local run already exists: {run_id}')
                shutil.copytree(candidates[0], target)
                if self.network_collector:
                    self.network_collector.export(target, read_json(target / 'run.json'))
                paths.append(target)
            return paths
        finally:
            temporary.cleanup()


class IOSSimulatorAdapter(IOSAdapter):
    """Only Cocos container/launch details extend the native simulator tools."""
    def __init__(self, identifier):
        super().__init__(identifier)
        self.run_root = None
        self.network_collector = None

    def command(self, *arguments, env=None):
        from simulator_runner import command
        return command('xcrun', 'simctl', *arguments, env=env)

    def current_process(self):
        rows = self.command('spawn', self.identifier, 'launchctl', 'list').splitlines()
        ids = []
        for line in rows:
            cells = line.split()
            if len(cells) >= 3 and ('UIKitApplication:' + BUNDLE + '[') in cells[-1]:
                if cells[0] != '-' and not cells[0].isdigit():
                    raise RunError('Unsupported simulator process inventory')
                if cells[0].isdigit():
                    ids.append(cells[0])
        return ' '.join(sorted(ids))

    def prepare(self, profile, gate, app, output, fresh_install=False):
        if fresh_install:
            raise RunError('Fresh installation cannot preserve pending SDK storage')
        if self.prepared:
            return
        from simulator_runner import installed_apps
        app = Path(app)
        info = plistlib.loads((app / 'Info.plist').read_bytes())
        if info.get('CFBundleIdentifier') != BUNDLE or info.get('DTPlatformName') != 'iphonesimulator':
            raise RunError('Expected a Cocos iOS simulator app')
        executable = info.get('CFBundleExecutable')
        if not executable or not (app / executable).is_file():
            raise RunError('Cocos iOS simulator app is missing its executable')
        if BUNDLE in installed_apps(self.identifier):
            container = Path(self.command('get_app_container', self.identifier, BUNDLE, 'data'))
            self.run_root = container / IOS_ROOT
            require_settled_history(self)
        self.require_idle()
        self.command('install', self.identifier, str(app))
        container = Path(self.command('get_app_container', self.identifier, BUNDLE, 'data'))
        self.run_root = container / IOS_ROOT
        self.run_root.mkdir(parents=True, exist_ok=True)
        self.prepared = True

    def stage(self, profile, gate, run_spec, output):
        self.require_idle()
        self.collection_output = Path(output) / '.process-network'
        staged = write_staged_profile(profile, Path(output), run_spec)
        shutil.copyfile(staged, self.run_root / 'next-case.json')
        if gate:
            shutil.copyfile(gate, self.run_root / 'ios-gate.json')
        else:
            (self.run_root / 'ios-gate.json').unlink(missing_ok=True)

    def summaries(self):
        if self.run_root is None or not self.run_root.exists():
            return {}
        result = {}
        for path in self.run_root.iterdir():
            if not path.is_dir() or not RUN_ID.fullmatch(path.name):
                continue
            summary = (read_json(path / 'summary.json', 65536) if (path / 'summary.json').is_file()
                       else {'run_id': path.name, 'status': 'running'})
            if summary.get('run_id') != path.name:
                raise RunError('Existing Cocos run has invalid ownership evidence')
            result[path.name] = summary
        return result

    def read_run(self, identifier):
        return read_json(self.run_root / identifier / 'run.json')

    def read_recovery_attempts(self, identifier):
        from upload_settlement import read_recovery_attempts
        return read_recovery_attempts(self.run_root / identifier)

    def launch(self, run_spec, runtime):
        self.require_idle()
        from simulator_runner import launch_environment
        environment = launch_environment({**os.environ, **runtime}, run_spec['launch_id'], False)
        if runtime.get('FT_PERF_PROCESS_BOUNDARY'):
            environment['SIMCTL_CHILD_FT_PERF_PROCESS_BOUNDARY'] = runtime['FT_PERF_PROCESS_BOUNDARY']
        output = self.command('launch', self.identifier, BUNDLE, '--autostart',
                              '--scenario', run_spec['scenario'],
                              '--replay', 'on' if run_spec['replay_enabled'] else 'off',
                              '--baseline-rate', str(run_spec['baseline_rate']), env=environment)
        match = re.fullmatch(re.escape(BUNDLE) + r': ([1-9][0-9]*)', output)
        if not match:
            raise RunError('Simulator launch did not return an owned PID; collect the retained run')
        self.owned_process = match.group(1)
        from process_network import ProcessNetworkCollector
        self.network_collector = ProcessNetworkCollector(
            self.collection_output / run_spec['launch_id'], int(self.owned_process),
            run_spec['launch_id'], BUNDLE).start()

    def stop_observers(self, run_ids=()):
        """Stop only the owned native observer, retaining a pending uploader."""
        if not self.network_collector:
            return
        from process_network import collection_end_ms
        through_ms = None
        for identifier in run_ids:
            path = self.run_root / identifier / 'stress.jsonl'
            if path.is_file():
                events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
                through_ms = collection_end_ms(events, identifier)
        self.network_collector.stop(through_ms=through_ms)

    def finish_owned(self):
        current = self.current_process()
        if current and (not self.owned_process or current != self.owned_process):
            raise RunError('Cocos process ownership changed; refusing to stop it')
        if current:
            self.command('terminate', self.identifier, BUNDLE)
        self.owned_process = None

    def pull(self, run_ids, output):
        self.stop_observers(run_ids)
        root = Path(output) / 'runs'
        root.mkdir(parents=True, exist_ok=True)
        paths = []
        for identifier in run_ids:
            source = self.run_root / identifier
            destination = root / identifier
            if not (source / 'run.json').is_file() or not (source / 'summary.json').is_file():
                raise RunError('Simulator run export is incomplete')
            shutil.copytree(source, destination)
            if self.network_collector:
                self.network_collector.export(destination)
            paths.append(destination)
        return paths

    def close_observers(self):
        if self.network_collector:
            if not hasattr(self.network_collector, 'metadata'):
                self.stop_observers()
            self.network_collector = None


def require_settled_history(adapter):
    from upload_settlement import require_settled_upload
    summaries = adapter.summaries()
    rows = []
    process = adapter.current_process() if hasattr(adapter, 'pending_args') and hasattr(adapter, 'current_process') else None
    for identifier, summary in sorted(summaries.items()):
        attempts = adapter.read_recovery_attempts(identifier) if hasattr(adapter, 'read_recovery_attempts') else []
        rows.append((adapter.read_run(identifier), summary, attempts))
    if hasattr(adapter, 'pending_args') and hasattr(adapter, 'current_process'):
        from pending_uploads import apply_policy
        if process and not rows:
            raise RunError('Cocos process has no completed workload evidence; refusing to replace it')
        adapter.process_boundary = apply_policy(adapter.pending_args, rows, recover_cocos_uploads)
        current = adapter.current_process() if hasattr(adapter, 'current_process') else None
        if current:
            if not process or current != process:
                raise RunError('Cocos process changed during preflight; refusing to stop it')
            adapter.owned_process = process
            adapter.finish_owned()
    else:
        for run, summary, attempts in rows:
            require_settled_upload(run, summary, attempts)
    return max(summaries) if summaries else None


def require_single_virtual_device(platform, selected, *, invoke=invoke):
    """Read-only inventory: never boot, create, stop or switch a virtual target."""
    android = invoke(['adb', 'devices']) if shutil.which('adb') else ''
    android_ids = [row.split()[0] for row in android.splitlines()
                   if len(row.split()) >= 2 and row.split()[0].startswith('emulator-')
                   and row.split()[1] in ('device', 'offline')]
    ios = json.loads(invoke(['xcrun', 'simctl', 'list', 'devices', 'booted', '--json'])) if sys.platform == 'darwin' else {'devices': {}}
    ios_ids = [device['udid'] for devices in ios['devices'].values() for device in devices
               if device.get('state') == 'Booted']
    if len(android_ids) + len(ios_ids) > 1:
        raise RunError('More than one virtual device is active; keep one existing virtual device active before running')
    active = android_ids if platform == 'android' else ios_ids
    if selected not in active:
        raise RunError('The selected existing virtual device must already be active')

def read_json(path, limit=8 * 1024 * 1024):
    path = Path(path)
    if path.stat().st_size > limit:
        raise RunError(f'{path.name} exceeds the size limit')
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise RunError(f'{path.name} must contain a JSON object')
    return value


def validate_gate(path):
    gate = read_json(path, 65536)
    if (gate.get('status') != 'verified' or gate.get('schema_version') != 1 or gate.get('platform') != 'ios'
            or gate.get('verifier') != 'ft-perf-ios-gate-v1'
            or not re.fullmatch(r'[a-f0-9]{64}', str(gate.get('evidence_digest', '')))
            or not isinstance(gate.get('run_ids'), list) or len(gate['run_ids']) < 12):
        raise RunError('ios-gate.json is not verified iOS acceptance evidence')
    return gate


def write_staged_profile(profile, output, run_spec=None):
    value = copy.deepcopy(profile)
    value.pop('execution', None)
    if run_spec is not None:
        value['execution'] = {
            'scenario': run_spec['scenario'], 'native_platform': run_spec['native_platform'],
            'replay_enabled': run_spec['scenario'] != 'baseline' and run_spec['replay_enabled'],
            'baseline_rate_per_second': run_spec['baseline_rate'],
            'upload_drain': run_spec.get('upload_drain'),
            **{key: run_spec[key] for key in ('matrix_case_id', 'baseline_run_id', 'replay_control_run_id', 'process_boundary')
               if run_spec.get(key)}}
    validate(value)
    path = Path(output) / 'next-case.json'
    contents = json.dumps(value, indent=2, ensure_ascii=False) + '\n'
    if len(contents.encode()) > 65536:
        raise RunError('Staged profile exceeds the native 64 KiB limit')
    path.write_text(contents)
    return path


def profile_identity(profile):
    value = copy.deepcopy(profile)
    value.pop('execution', None)
    value.pop('configuration_only', None)
    value.pop('replay_enabled', None)
    def canonical(item):
        if isinstance(item, dict):
            return {key: canonical(child) for key, child in item.items()}
        if isinstance(item, list):
            return [canonical(child) for child in item]
        # The JavaScript host serializes 100% sampling as 1, whereas Python's
        # percentage adapter produces 1.0. These are the same JSON number.
        if type(item) is float and item.is_integer():
            return int(item)
        return item
    return hashlib.sha256(json.dumps(canonical(value), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def runtime_environment(run_spec, source, *, allow_fixture=False):
    keys = ('FT_PERF_DATAKIT_URL', 'FT_PERF_DATAWAY_URL', 'FT_PERF_CLIENT_TOKEN',
            'FT_PERF_RUM_APP_ID', 'FT_PERF_HTTP_URL', 'FT_PERF_HTTP_WORKLOAD_ID')
    result = {key: source[key] for key in keys if source.get(key)}
    for key in ('FT_PERF_HTTP_URL', 'FT_PERF_DATAKIT_URL', 'FT_PERF_DATAWAY_URL'):
        if result.get(key):
            try:
                parsed = urlparse(result[key])
            except ValueError:
                raise RunError(f'{key} must be an HTTP(S) URL') from None
            if result[key] != result[key].strip() or parsed.scheme not in ('http', 'https') or not parsed.hostname:
                raise RunError(f'{key} must be an HTTP(S) URL')
    datakit = bool(result.get('FT_PERF_DATAKIT_URL'))
    dataway = bool(result.get('FT_PERF_DATAWAY_URL'))
    token = bool(result.get('FT_PERF_CLIENT_TOKEN', '').strip())
    if 'FT_PERF_CLIENT_TOKEN' in result and not token:
        raise RunError('FT_PERF_CLIENT_TOKEN must not be blank')
    if datakit and (dataway or token):
        raise RunError('Datakit and Dataway connection inputs conflict')
    if dataway != token:
        raise RunError('FT_PERF_DATAWAY_URL and FT_PERF_CLIENT_TOKEN must be supplied together')
    if not allow_fixture and (not result.get('FT_PERF_HTTP_URL') or not result.get('FT_PERF_HTTP_WORKLOAD_ID')):
        raise RunError('FT_PERF_HTTP_URL and FT_PERF_HTTP_WORKLOAD_ID are required')
    sdk_required = run_spec['mode'] == 'full' or run_spec['scenario'] != 'baseline'
    if sdk_required and (not (datakit or dataway) or not result.get('FT_PERF_RUM_APP_ID', '').strip()):
        raise RunError('A complete SDK connection and FT_PERF_RUM_APP_ID are required for SDK-enabled runs')
    return result


def verify_collected(paths, run_spec):
    if len(paths) != run_spec['expected_cases']:
        raise RunError('Collected artifact count does not match the requested mode')
    identifiers = set()
    runs = {}
    for path in paths:
        run = read_json(Path(path) / 'run.json')
        summary = read_json(Path(path) / 'summary.json')
        identifier = run.get('run_id')
        if (not isinstance(identifier, str) or identifier in identifiers or summary.get('run_id') != identifier
                or summary.get('status') not in TERMINAL
                or run.get('host_launch_id') != run_spec['launch_id']
                or summary.get('host_launch_id') != run_spec['launch_id']):
            raise RunError('Collected run identity or completion status is invalid')
        if run.get('platform') != 'cocos' or run.get('native_platform') != run_spec['native_platform']:
            raise RunError('Collected run does not belong to the requested Cocos platform')
        if (not isinstance(run.get('requested_config'), dict)
                or profile_identity(run['requested_config']) != run_spec['profile_sha256']
                or (run_spec.get('gate_digest') and run.get('ios_gate_evidence_digest') != run_spec['gate_digest'])):
            raise RunError('Collected run profile or acceptance evidence does not match this invocation')
        identifiers.add(identifier)
        runs[identifier] = run
    if run_spec['mode'] == 'single':
        run = next(iter(runs.values()))
        expected_replay = False if run_spec['scenario'] == 'baseline' else run_spec['replay_enabled']
        expected_rate = (run_spec['baseline_rate'] if run_spec['scenario'] == 'baseline'
                         else run_spec['medium_rate'] if run_spec['scenario'] == 'sdk_medium'
                         else run_spec['light_rate'])
        if (run.get('scenario') != run_spec['scenario']
                or run.get('requested_config', {}).get('replay_enabled') is not expected_replay
                or run.get('config', {}).get('rate_per_second') != expected_rate):
            raise RunError('Collected single run does not match the requested scenario')
        for key in ('matrix_case_id', 'baseline_run_id', 'replay_control_run_id'):
            if run.get(key) != run_spec.get(key):
                raise RunError('Collected single run has a different comparison identity: ' + key)
        return
    cases = {}
    pattern = re.compile(r'^(full-\d+-[a-f0-9]+)-r(\d+)-(light|medium)-(baseline|sdk|replay)$')
    for identifier, run in runs.items():
        match = pattern.fullmatch(str(run.get('matrix_case_id', '')))
        if not match:
            raise RunError('Full-comparison run has an invalid case identity')
        group, repetition, tier, kind = match.groups()
        key = (int(repetition), tier, kind)
        if key in cases:
            raise RunError('Full-comparison case identity is duplicated')
        cases[key] = (identifier, run, group)
    expected = {(repetition, tier, kind)
                for repetition in range(1, run_spec['repetitions'] + 1)
                for tier in ('light', 'medium')
                for kind in (('baseline', 'sdk', 'replay') if run_spec['profile_replay'] else ('baseline', 'sdk'))}
    if set(cases) != expected or len({entry[2] for entry in cases.values()}) != 1:
        raise RunError('Full-comparison case composition does not match the profile')
    for (repetition, tier, kind), (identifier, run, _group) in cases.items():
        expected_scenario = 'baseline' if kind == 'baseline' else f'sdk_{tier}'
        expected_rate = run_spec[f'{tier}_rate']
        expected_replay = kind == 'replay'
        if (run.get('scenario') != expected_scenario or run.get('config', {}).get('rate_per_second') != expected_rate
                or run.get('requested_config', {}).get('replay_enabled') is not expected_replay):
            raise RunError('Full-comparison run controls do not match the planned case')
        if kind != 'baseline':
            baseline_id = cases[(repetition, tier, 'baseline')][0]
            if run.get('baseline_run_id') != baseline_id:
                raise RunError('Full-comparison baseline link is invalid')
        if kind == 'replay' and run.get('replay_control_run_id') != cases[(repetition, tier, 'sdk')][0]:
            raise RunError('Full-comparison Replay control link is invalid')


def generate_reports(paths, output, full):
    if not paths:
        raise RunError('No run artifacts were collected')
    if full:
        report_dir = Path(output) / 'aggregate'
        command = [sys.executable, str(ROOT / 'tools/perf/generate_matrix_report.py'),
                   *map(str, paths), '--output', str(report_dir)]
        report = report_dir / 'matrix_report.html'
    else:
        command = [sys.executable, str(ROOT / 'tools/perf/generate_report.py'), str(paths[0])]
        report = Path(paths[0]) / 'report.html'
    invoke(command, timeout=120)
    if not report.is_file():
        raise RunError('Report command completed without producing the expected HTML')
    return report


def parser(shared=False):
    result = argparse.ArgumentParser(description=__doc__)
    # Legacy direct invocations default to physical devices. The shared entry
    # requires --target explicitly; both use exactly the same vocabulary.
    add_common_arguments(result, default_framework='cocos', require_target=shared)
    add_cocos_arguments(result)
    return result


def create_execution_directory(args, shared=False):
    """Explicit comparison outputs are exact destinations on either native OS."""
    base = (args.output or (ROOT / 'perf-results/cocos' if shared else DEFAULT_OUTPUT)).resolve()
    if args.mode == 'compare' and args.output is not None:
        directory = base
        if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
            raise RunError('Comparison output is not empty; choose a new --output')
        directory.mkdir(parents=True, exist_ok=True)
    else:
        directory = base / (time.strftime('%Y%m%d-%H%M%S') + '-' + args.platform + '-' + uuid.uuid4().hex[:6])
        directory.mkdir(parents=True, exist_ok=False)
    return directory


def build_run_spec(profile, args):
    normalize(parser(), args)
    from drain_policy import DEFAULT as DRAIN_DEFAULT
    if getattr(args, 'upload_drain', None) is None:
        args.upload_drain = dict(DRAIN_DEFAULT)
    validate(profile)
    if profile.get('platform') != 'cocos':
        raise RunError('Expected a Cocos profile')
    work = profile['workload']
    if args.mode == 'compare':
        expected = work['repetitions'] * (6 if profile['sdk_config'].get('replay') else 4)
        mode = 'full'
    else:
        expected = 1
        mode = 'single'
    # Use the native settlement collection budget, including producer shutdown
    # and queue observation. A fixed short tail cannot establish settlement.
    from upload_boundary import collection_budget
    per_case = collection_budget(work, policy=getattr(args, 'upload_drain', None))
    estimated = expected * per_case + max(0, expected - 1) * work['cooldown_seconds'] + max(60, expected * 2)
    wait = args.wait_seconds if args.wait_seconds is not None else estimated
    if not 1 <= wait <= 604800:
        raise RunError('wait-seconds must be 1–604800')
    if wait < estimated:
        raise RunError(f'wait-seconds must be at least {estimated} for the selected upload drain policy')
    baseline_rate = args.baseline_rate
    if baseline_rate is None:
        tier = 'medium' if args.scenario == 'sdk_medium' else 'light'
        baseline_rate = work[f'{tier}_rate_per_second']
    if not 1 <= baseline_rate <= 500:
        raise RunError('baseline-rate must be 1–500')
    return {'mode': mode, 'native_platform': args.platform, 'scenario': args.scenario or 'sdk_light',
            'replay_enabled': args.replay if type(args.replay) is bool else args.replay != 'off', 'baseline_rate': baseline_rate,
            'expected_cases': expected, 'wait_seconds': wait, 'fresh_install': args.fresh_install,
            'upload_drain': args.upload_drain,
            'launch_id': str(uuid.uuid4()), 'repetitions': work['repetitions'],
            'profile_replay': bool(profile['sdk_config'].get('replay')),
            'light_rate': work['light_rate_per_second'], 'medium_rate': work['medium_rate_per_second'],
            'profile_sha256': profile_identity(profile)}


def run_workflow(adapter, run_spec, profile, gate, app, output, runtime,
                 reporter, clock=time.monotonic, sleeper=time.sleep, prepared=False):
    try:
        return _run_workflow(adapter, run_spec, profile, gate, app, output, runtime,
                             reporter, clock, sleeper, prepared)
    finally:
        if hasattr(adapter, 'close_observers'):
            adapter.close_observers()


def _run_workflow(adapter, run_spec, profile, gate, app, output, runtime,
                  reporter, clock, sleeper, prepared):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if not prepared:
        adapter.prepare(profile=profile, gate=gate, app=app, output=output,
                        fresh_install=run_spec['fresh_install'])
    if hasattr(adapter, 'stage'):
        adapter.stage(profile, gate, run_spec, output)
    previous = set(adapter.summaries())
    adapter.launch(run_spec, runtime)
    deadline = clock() + run_spec['wait_seconds']
    selected = []
    while clock() < deadline:
        summaries = adapter.summaries()
        fresh = {identifier: summary for identifier, summary in summaries.items()
                 if identifier not in previous and summary.get('host_launch_id') == run_spec['launch_id']}
        selected = sorted(identifier for identifier, summary in fresh.items() if summary.get('status') in TERMINAL)
        if len(selected) == run_spec['expected_cases']:
            break
        if len(selected) > run_spec['expected_cases']:
            raise RunError('More runs completed than the requested mode expected')
        owned = getattr(adapter, 'owned_process', None)
        if owned and hasattr(adapter, 'current_process'):
            current = adapter.current_process()
            if current != owned:
                reason = 'exited' if not current else 'was replaced'
                raise RunError(f'Owned Cocos process {reason} before terminal export; preserve storage and startup logs')
        sleeper(1)
    else:
        raise RunError(f'Run did not finish before timeout; completed {len(selected)}/{run_spec["expected_cases"]} cases')
    paths = adapter.pull(selected, output)
    verify_collected(paths, run_spec)
    report = reporter(paths, output, run_spec['mode'] == 'full')
    from upload_settlement import require_settled_upload
    settled = True
    reasons = []
    for path in paths:
        try:
            require_settled_upload(read_json(path / 'run.json'), read_json(path / 'summary.json'))
        except RuntimeError as error:
            settled = False
            reasons.append(str(error))
    if settled and hasattr(adapter, 'finish_owned'):
        adapter.finish_owned()
    summary = read_json(paths[-1] / 'summary.json')
    return {'status': summary['status'], 'mode': run_spec['mode'], 'launch_id': run_spec['launch_id'],
            'workload_status': summary.get('workload_status', summary['status']),
            'upload_completion': summary.get('upload_completion'),
            'sdk_storage_retained': True, 'upload_settled': settled,
            'continuation_blocked_reasons': reasons,
            'run_dir': str(paths[0]) if len(paths) == 1 else None,
            'run_dirs': [str(path) for path in paths],
            'report': str(report) if report is not None else None}


def collect_case(adapter, args, profile, gate, source_environment, *, prepared=True):
    """Shared scheduler callback: collection succeeds even when delivery blocks."""
    run_spec = build_run_spec(profile, args)
    if run_spec['mode'] != 'single':
        raise RunError('Host collection executes one owned process per case')
    for field, variable in (('matrix_case_id', 'FT_PERF_MATRIX_CASE_ID'),
                            ('baseline_run_id', 'FT_PERF_BASELINE_RUN_ID'),
                            ('replay_control_run_id', 'FT_PERF_REPLAY_CONTROL_RUN_ID')):
        if source_environment.get(variable):
            run_spec[field] = source_environment[variable]
    if gate:
        run_spec['gate_digest'] = validate_gate(gate)['evidence_digest']
    runtime = runtime_environment(run_spec, source_environment)
    adapter.pending_args = args
    previous_run_id = require_settled_history(adapter)
    boundary = {'version': 1, 'policy': 'settled_preserved_process_v1',
                'history_settled': True, 'previous_run_id': previous_run_id,
                'launch_id': run_spec['launch_id'], 'sdk_storage_retained': True,
                **getattr(adapter, 'process_boundary', {})}
    boundary['launch_id'] = run_spec['launch_id']
    run_spec['process_boundary'] = boundary
    runtime['FT_PERF_PROCESS_BOUNDARY'] = json.dumps(boundary)
    directory = args.output / run_spec['launch_id']
    directory.mkdir(parents=True, exist_ok=False)
    write_resolution(directory, args.resolution)
    checkpoint = {'launch_id': run_spec['launch_id'], 'device_id': args.device,
                  'platform': args.platform, 'framework': 'cocos', 'target': args.target,
                  'mode': 'single', 'scenario': run_spec['scenario'],
                  'process_boundary': boundary, 'status': 'launch_requested'}
    (directory / 'launch.json').write_text(json.dumps(checkpoint, indent=2) + '\n')
    try:
        result = run_workflow(adapter, run_spec, profile, gate, args.app, directory, runtime,
                              generate_reports, prepared=prepared)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        checkpoint.update(status='awaiting_collection', reason=str(error), sdk_storage_retained=True)
        (directory / 'launch.json').write_text(json.dumps(checkpoint, indent=2) + '\n')
        raise
    result.update(device_id=args.device, native_platform=args.platform, framework='cocos',
                  performance_eligible=False, process_boundary=boundary)
    (directory / 'launch.json').write_text(json.dumps({**checkpoint, **result}, indent=2) + '\n')
    (directory / 'execution.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    # The scheduler checks settlement independently after retaining this run_dir.
    return 0


def recover_cocos_uploads(args):
    from drain_policy import resolve
    from upload_settlement import require_settled_upload, read_recovery_attempts
    if args.app or args.profile or args.fresh_install:
        raise RunError('Upload recovery cannot install an app or replace the original profile')
    if not args.device or not RUN_ID.fullmatch(args.run_id or ''):
        raise RunError('Upload recovery requires a device and original Cocos run ID')
    policy = resolve(overrides={key: getattr(args, 'upload_' + option + '_' + suffix)
        for option, suffix, key in (('soft', 'seconds', 'soft_seconds'), ('step', 'seconds', 'step_seconds'),
            ('hard', 'seconds', 'hard_seconds'), ('sample', 'seconds', 'sample_seconds'),
            ('empty', 'samples', 'empty_samples'))})
    if args.platform == 'ios' and args.target == 'simulator':
        from simulator_runner import resolve_device
        args.device = resolve_device(args.device)
    adapter = (AndroidAdapter(args.device, target=args.target) if args.platform == 'android' else
               IOSSimulatorAdapter(args.device) if args.target == 'simulator' else IOSAdapter(args.device))
    process_id = adapter.current_process()
    if not process_id:
        raise RunError('Original uploader is not running; cold recovery is unsupported')
    if isinstance(adapter, IOSSimulatorAdapter):
        adapter.run_root = Path(adapter.command('get_app_container', args.device, BUNDLE, 'data')) / IOS_ROOT
    summaries = adapter.summaries()
    summary = summaries.get(args.run_id)
    if not summary or summary.get('status') != 'upload_pending' or summary.get('workload_status') != 'completed':
        raise RunError('Original run is not a completed workload with pending uploads')
    run = adapter.read_run(args.run_id)
    if run.get('run_id') != args.run_id:
        raise RunError('Original run identity mismatch')
    attempt = str(uuid.uuid4())
    request = {'run_id': args.run_id, 'attempt_id': attempt, 'upload_drain': policy}
    with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-recovery-') as temporary:
        local = Path(temporary) / 'upload-recovery-request.json'
        local.write_text(json.dumps(request))
        if args.platform == 'android':
            adapter.command('push', str(local), f'{ANDROID_ROOT}/{args.run_id}/upload-recovery-request.json')
        elif isinstance(adapter, IOSSimulatorAdapter):
            shutil.copyfile(local, adapter.run_root / args.run_id / 'upload-recovery-request.json')
        else:
            adapter.transfer('to', local, f'{IOS_ROOT}/{args.run_id}/upload-recovery-request.json')
        deadline = time.monotonic() + policy['hard_seconds'] + 60
        from pending_uploads import RecoveryProgress
        progress = RecoveryProgress(args.run_id, policy['hard_seconds'])
        def sample_text():
            if args.platform == 'android':
                return adapter.command('shell', 'tail', '-n', '1', f'{ANDROID_ROOT}/{args.run_id}/upload-recovery-drain.jsonl', check=False)
            if isinstance(adapter, IOSSimulatorAdapter):
                path = adapter.run_root / args.run_id / 'upload-recovery-drain.jsonl'
                return path.read_text() if path.is_file() else ''
            path = Path(temporary) / 'samples.jsonl'
            adapter.transfer('from', f'{IOS_ROOT}/{args.run_id}/upload-recovery-drain.jsonl', path)
            return path.read_text()
        row = None
        while time.monotonic() < deadline:
            progress.update(sample_text)
            if adapter.current_process() != process_id:
                raise RunError('Original uploader exited during recovery; storage remains preserved')
            if args.platform == 'android':
                raw = adapter.command('shell', 'cat', f'{ANDROID_ROOT}/{args.run_id}/upload-recovery.jsonl', check=False)
            elif isinstance(adapter, IOSSimulatorAdapter):
                path = adapter.run_root / args.run_id / 'upload-recovery.jsonl'
                raw = path.read_text() if path.is_file() else ''
            else:
                path = Path(temporary) / 'upload-recovery.jsonl'
                try:
                    adapter.transfer('from', f'{IOS_ROOT}/{args.run_id}/upload-recovery.jsonl', path)
                    raw = path.read_text()
                except RuntimeError:
                    raw = ''
            for line in raw.splitlines():
                try:
                    candidate = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if candidate.get('attempt_id') == attempt:
                    row = candidate
            if row:
                break
            time.sleep(2)
    if row is None:
        raise RunError('Recovery observation timed out; original uploader and storage remain in place')
    output = (args.output or ROOT / 'perf-results/cocos' / ('upload-recovery-' + attempt)).resolve()
    paths = adapter.pull([args.run_id], output)
    attempts = [item for item in read_recovery_attempts(paths[0])
                if item.get('attempt_id') == attempt]
    try:
        if row.get('status') != 'completed':
            raise RuntimeError('Current upload recovery attempt did not settle')
        require_settled_upload(run, summary, attempts)
        settled = True
    except RuntimeError:
        settled = False
    if settled:
        adapter.owned_process = process_id
        adapter.finish_owned()
    print(json.dumps({'run_id': args.run_id, 'attempt_id': attempt, 'status': row.get('status'),
                      'settled': settled, 'evidence': str(paths[0])}, indent=2))
    return 0 if settled else 1


def main(argv=None, shared=False):
    p = parser(shared=shared)
    args = normalize(p, p.parse_args(argv))
    if not shared and args.output is None and args.mode != 'compare':
        args.output = DEFAULT_OUTPUT
    directory = None
    try:
        if args.framework != 'cocos':
            raise RunError('This adapter requires --framework cocos')
        if args.mode == 'recover-uploads':
            return recover_cocos_uploads(args)
        validate_capability(args)
        if args.replay is not None and args.mode != 'single':
            raise RunError('--replay applies only to single mode; comparisons include Replay off/on')
        if args.wait_seconds is not None and args.plan_only:
            raise RunError('--wait-seconds applies only to execution')
        profile, evidence = resolve_profile(args)
        if args.mode == 'matrix':
            from plan_matrix import build_plan, write_plan
            matrix, profiles = build_plan(profile, args.suite, platforms=(args.platform,),
                                          tiers=args.tiers, upload_drain=args.upload_drain)
            directory = (args.output or ROOT / 'perf-results/cocos').resolve() / (
                time.strftime('%Y%m%d-%H%M%S') + '-' + args.suite + '-' + uuid.uuid4().hex[:6])
            manifest = write_plan(directory, matrix, profiles)
            write_resolution(directory, evidence)
            print(manifest)
            return 0
        run_spec = build_run_spec(profile, args)
        if not args.device or not args.app:
            raise RunError('device and app are required to run tests')
        args.app = args.app.resolve()
        if not args.app.exists():
            raise RunError('app must exist')
        if args.platform == 'ios':
            if os.environ.get('FT_PERF_IOS_NETWORK_CAPTURE', 'rvi') not in ('rvi', 'off'):
                raise RunError('FT_PERF_IOS_NETWORK_CAPTURE must be rvi or off')
            if not args.app.is_dir() or args.app.suffix != '.app':
                raise RunError('--app must point to a built iOS .app bundle, not the project directory')
            if not (args.app / 'Info.plist').is_file():
                raise RunError(f'The iOS .app bundle is missing Info.plist: {args.app}')
        gate = args.ios_gate.resolve() if args.ios_gate else None
        if gate:
            validate_gate(gate)
        local_fixture = args.platform == 'android' or args.target == 'simulator'
        runtime_environment(run_spec, os.environ, allow_fixture=local_fixture)
        directory = create_execution_directory(args, shared=shared)
        write_resolution(directory, evidence)
        args.resolution = evidence
        args.output = directory
        from android_runner import device_lock as android_lock, device_fixture
        from simulator_runner import resolve_device, device_lock as simulator_lock
        if args.platform == 'ios' and args.target == 'simulator':
            args.device = resolve_device(args.device)
        adapter = (AndroidAdapter(args.device, target=args.target) if args.platform == 'android' else
                   IOSSimulatorAdapter(args.device) if args.target == 'simulator' else IOSAdapter(args.device))
        if args.platform == 'ios' and args.target == 'device':
            from device_runner import device_lock
            from rvi_network import network_authorization
            lock = device_lock(args.device)
            authorization_context = network_authorization(args)
        else:
            lock = android_lock(args.device) if args.platform == 'android' else simulator_lock(args.device)
            authorization_context = nullcontext()
        # Shared native locks protect the target; the extra lock serializes Cocos
        # virtual sessions across both operating systems on this machine.
        session_lock = android_lock('cocos-single-virtual-session') if args.target == 'simulator' else nullcontext()
        with session_lock, lock, authorization_context as authorization:
            if args.target == 'simulator':
                require_single_virtual_device(args.platform, args.device)
            adapter.pending_args = args
            adapter.prepare(profile, gate, args.app, directory, fresh_install=args.fresh_install)
            if args.mode == 'compare':
                from preserved_compare import execute_compare, cocos_cases
                def callback(child, selected_profile, source_environment):
                    if authorization is not None:
                        authorization.check()
                    return collect_case(adapter, child, selected_profile, gate, source_environment)
                if args.platform == 'android':
                    fixture_context = lambda path: device_fixture(args.device, path, kind=profile.get('scenario_workload', {}).get('kind', 'legacy'))
                elif args.target == 'simulator':
                    from http_fixture import workload_fixture
                    fixture_context = lambda path: workload_fixture(path, kind=profile.get('scenario_workload', {}).get('kind', 'legacy'))
                else:
                    fixture_context = lambda _path: nullcontext(runtime_environment(run_spec, os.environ))
                return execute_compare(args, profile, callback,
                                       fixture_context=fixture_context, case_factory=cocos_cases,
                                       recover_case=recover_cocos_uploads)
            if local_fixture and not (os.environ.get('FT_PERF_HTTP_URL') and os.environ.get('FT_PERF_HTTP_WORKLOAD_ID')):
                if args.platform == 'android':
                    fixture = device_fixture(args.device, directory / 'http-workload.jsonl', kind=profile.get('scenario_workload', {}).get('kind', 'legacy'))
                else:
                    from http_fixture import workload_fixture
                    fixture = workload_fixture(directory / 'http-workload.jsonl', kind=profile.get('scenario_workload', {}).get('kind', 'legacy'))
            else:
                fixture = nullcontext({})
            with fixture as fields:
                collect_case(adapter, args, profile, gate, {**os.environ, **fields})
            latest = next(directory.glob('*/execution.json'))
            result = read_json(latest)
            return 0 if result['upload_settled'] and result['workload_status'] == 'completed' else 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, RuntimeError, KeyboardInterrupt) as error:
        result = {'status': 'needs_attention', 'reason': str(error), 'output': str(directory) if directory else None}
        if directory and directory.exists():
            (directory / 'execution.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
