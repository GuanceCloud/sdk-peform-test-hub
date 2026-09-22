#!/usr/bin/env python3
"""Run one Cocos case or an in-app full comparison on Android or iOS."""
import argparse
import copy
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
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from validate_configs import validate
from runner_cli import add_common_arguments, add_cocos_arguments, normalize
from profile_contract import resolve_profile, validate_capability, write_resolution

DEFAULT_PROFILE = ROOT / 'cocos/configs/standalone-default.json'
DEFAULT_OUTPUT = ROOT / 'perf-results/cocos-runs'
BUNDLE = 'com.ft.perftest.cocos'
ANDROID_COMPONENT = BUNDLE + '/com.cocos.game.AppActivity'
ANDROID_ROOT = f'/sdcard/Android/data/{BUNDLE}/files/ft-perf'
IOS_ROOT = 'Documents/ft-perf'
RUN_ID = re.compile(r'\d{13}-[a-f0-9]+')
TERMINAL = ('completed', 'failed', 'stopped', 'interrupted')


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
    def __init__(self, serial, invoke=invoke, target='device'):
        self.serial = serial
        self.invoke = invoke
        self.target = target

    def command(self, *arguments, **kwargs):
        return self.invoke(['adb', '-s', self.serial, *arguments], **kwargs)

    def remote_exists(self, path):
        result = self.command('shell', 'sh', '-c', f'if [ -e {path} ]; then echo present; else echo absent; fi')
        if result not in ('present', 'absent'):
            raise RunError('Could not determine whether Android runtime fields were consumed')
        return result == 'present'

    def prepare(self, profile, gate, app, output, fresh_install=False):
        app = Path(app)
        if not app.is_file() or app.suffix.lower() != '.apk':
            raise RunError('Android execution requires a built APK')
        if android_package_id(app) != BUNDLE:
            raise RunError(f'Android APK must declare package {BUNDLE}')
        self.invoke([android_sdk_tool('apksigner'), 'verify', str(app)], timeout=60)
        devices = self.invoke(['adb', 'devices'])
        if f'{self.serial}\tdevice' not in devices.splitlines():
            raise RunError('The selected adb device is not connected and authorized')
        virtual = self.command('shell', 'getprop', 'ro.kernel.qemu') == '1'
        if virtual != (self.target == 'simulator'):
            raise RunError('--target does not match the selected Android device')
        if fresh_install:
            installed = self.command('shell', 'pm', 'path', BUNDLE, check=False).startswith('package:')
            if installed:
                self.command('shell', 'am', 'start', '-S', '-n', ANDROID_COMPONENT)
                time.sleep(1)
                self.command('shell', 'am', 'force-stop', BUNDLE)
                self.command('shell', 'mkdir', '-p', ANDROID_ROOT)
                names = self.command('shell', 'ls', '-1', ANDROID_ROOT).splitlines()
                run_ids = [name.strip().rstrip('\r') for name in names if RUN_ID.fullmatch(name.strip().rstrip('\r'))]
                backup = Path(output) / 'history-before-reinstall'
                self.command('pull', ANDROID_ROOT, str(backup), timeout=180)
                verify_history_backup(backup, run_ids)
                self.command('uninstall', BUNDLE, timeout=120)
            self.command('install', str(app), timeout=300)
        else:
            self.command('install', '-r', str(app), timeout=300)
        self.command('shell', 'am', 'start', '-S', '-n', ANDROID_COMPONENT)
        time.sleep(1)
        self.command('shell', 'mkdir', '-p', ANDROID_ROOT)
        self.command('shell', 'am', 'force-stop', BUNDLE)
        staged = write_staged_profile(profile, Path(output))
        self.command('push', str(staged), f'{ANDROID_ROOT}/next-case.json', timeout=120)
        self.command('push', str(gate), f'{ANDROID_ROOT}/ios-gate.json', timeout=120)

    def summaries(self):
        names = self.command('shell', 'ls', '-1', ANDROID_ROOT, check=False).splitlines()
        result = {}
        for name in names:
            name = name.strip().rstrip('\r')
            if not RUN_ID.fullmatch(name):
                continue
            raw = self.command('shell', 'cat', f'{ANDROID_ROOT}/{name}/summary.json', check=False)
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and value.get('run_id') == name:
                result[name] = value
        return result

    def launch(self, run_spec, runtime):
        fields = {
            'datakit_url': runtime.get('FT_PERF_DATAKIT_URL'),
            'rum_app_id': runtime.get('FT_PERF_RUM_APP_ID'),
            'http_url': runtime.get('FT_PERF_HTTP_URL'),
            'http_workload_id': runtime.get('FT_PERF_HTTP_WORKLOAD_ID'),
        }
        remote = f'{ANDROID_ROOT}/launch-runtime-{run_spec["launch_id"]}.json'
        consumed = False
        try:
            with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-runtime-') as temporary:
                local = Path(temporary) / 'launch-runtime.json'
                local.write_text(json.dumps({key: value for key, value in fields.items() if value}))
                self.command('push', str(local), remote + '.tmp')
                self.command('shell', 'mv', remote + '.tmp', remote)
            command = ['adb', '-s', self.serial, 'shell', 'am', 'start', '-S', '-n', ANDROID_COMPONENT,
                       '--ez', 'ft_perf_auto_run', 'true', '--es', 'ft_perf_mode', run_spec['mode'],
                       '--es', 'ft_perf_launch_id', run_spec['launch_id']]
            if run_spec['mode'] == 'single':
                command += ['--es', 'ft_perf_scenario', run_spec['scenario'],
                            '--ez', 'ft_perf_replay_enabled', str(run_spec['replay_enabled']).lower(),
                            '--ei', 'ft_perf_baseline_rate', str(run_spec['baseline_rate'])]
            self.invoke(command)
            for _ in range(60):
                if not self.remote_exists(remote):
                    consumed = True
                    break
                time.sleep(.5)
        finally:
            self.command('shell', 'rm', '-f', remote + '.tmp', remote, check=False)
        if not consumed:
            raise RunError('Android app did not consume the private runtime fields')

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
    def __init__(self, identifier, invoke=invoke):
        self.identifier = identifier
        self.invoke = invoke
        self._summary_cache = {}

    def transfer(self, direction, source, destination):
        self.invoke(['xcrun', 'devicectl', 'device', 'copy', direction, '--device', self.identifier,
                     '--domain-type', 'appDataContainer', '--domain-identifier', BUNDLE,
                     '--source', str(source), '--destination', str(destination)], timeout=180)

    def json_call(self, *arguments, timeout=40):
        with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-apps-') as temporary:
            result_path = Path(temporary) / 'result.json'
            self.invoke(['xcrun', 'devicectl', '--timeout', '30', '--json-output', str(result_path),
                         *arguments], timeout=timeout)
            document = read_json(result_path)
            if document.get('info', {}).get('outcome') != 'success':
                raise RunError('CoreDevice returned an unsuccessful JSON result')
            result = document.get('result')
            if not isinstance(result, dict):
                raise RunError('CoreDevice returned an unsupported JSON result')
            return result

    def app_installed(self):
        apps = self.json_call('device', 'info', 'apps', '--device', self.identifier,
                              '--bundle-id', BUNDLE).get('apps')
        if (not isinstance(apps, list)
                or any(not isinstance(app, dict) or app.get('bundleIdentifier') != BUNDLE for app in apps)):
            raise RunError('Unexpected iOS app inventory; refusing a fresh-install operation')
        return bool(apps)

    def prepare(self, profile, gate, app, output, fresh_install=False):
        app = Path(app)
        try:
            info = plistlib.loads((app / 'Info.plist').read_bytes())
        except (OSError, ValueError) as error:
            raise RunError('iOS execution requires a built physical-device .app') from error
        if info.get('CFBundleIdentifier') != BUNDLE or info.get('DTPlatformName') != 'iphoneos':
            raise RunError('Expected the signed physical-device Cocos app')
        if not (app / 'embedded.mobileprovision').is_file():
            raise RunError('The iOS .app has no embedded provisioning profile')
        self.invoke(['codesign', '--verify', '--deep', '--strict', str(app)], timeout=30)
        if fresh_install and self.app_installed():
            self.invoke(['xcrun', 'devicectl', 'device', 'process', 'launch', '--device', self.identifier,
                         '--terminate-existing', BUNDLE])
            time.sleep(1)
            inventory = self.json_call('device', 'info', 'files', '--device', self.identifier,
                                       '--domain-type', 'appDataContainer', '--domain-identifier', BUNDLE,
                                       '--subdirectory', 'Documents', '--recurse')
            device_run_ids = extract_run_ids(inventory)
            backup = Path(output) / 'history-before-reinstall'
            try:
                self.transfer('from', 'Documents', backup)
            except RunError as error:
                raise RunError('Could not back up iOS run history; refusing to uninstall') from error
            verify_history_backup(backup, device_run_ids)
            self.invoke(['xcrun', 'devicectl', 'device', 'uninstall', 'app', '--device', self.identifier, BUNDLE],
                        timeout=120)
        self.invoke(['xcrun', 'devicectl', 'device', 'install', 'app', '--device', self.identifier, str(app)], timeout=300)
        self.invoke(['xcrun', 'devicectl', 'device', 'process', 'launch', '--device', self.identifier,
                     '--terminate-existing', BUNDLE])
        time.sleep(1)
        staged = write_staged_profile(profile, Path(output))
        self.transfer('to', staged, IOS_ROOT + '/next-case.json')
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
                                   '--subdirectory', IOS_ROOT, '--recurse')
        run_ids = extract_run_ids(inventory)
        with tempfile.TemporaryDirectory(prefix='ft-perf-cocos-summaries-') as temporary:
            for identifier in run_ids:
                cached = self._summary_cache.get(identifier)
                if cached and cached.get('status') in TERMINAL:
                    continue
                path = Path(temporary) / f'{identifier}.json'
                try:
                    self.transfer('from', f'{IOS_ROOT}/{identifier}/summary.json', path)
                    value = read_json(path, 65536)
                except (OSError, ValueError, RunError):
                    continue
                if value.get('run_id') == identifier and value.get('status') in ('running', *TERMINAL):
                    self._summary_cache[identifier] = value
        return dict(self._summary_cache)

    def launch(self, run_spec, runtime):
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith(('DEVICECTL_CHILD_', 'SIMCTL_CHILD_', 'FT_PERF_'))}
        for key, value in runtime.items():
            if key.startswith('FT_PERF_') and value:
                environment['DEVICECTL_CHILD_' + key] = value
        environment['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID'] = run_spec['launch_id']
        command = ['xcrun', 'devicectl', 'device', 'process', 'launch', '--device', self.identifier,
                   '--terminate-existing', BUNDLE, '--', '--autostart']
        if run_spec['mode'] == 'full':
            command.append('--full-comparison')
        else:
            command += ['--scenario', run_spec['scenario'], '--replay', 'on' if run_spec['replay_enabled'] else 'off',
                        '--baseline-rate', str(run_spec['baseline_rate'])]
        self.invoke(command, env=environment)

    def pull(self, run_ids, output):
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
                shutil.copytree(candidates[0], target); paths.append(target)
            return paths
        finally:
            temporary.cleanup()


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


def write_staged_profile(profile, output):
    value = copy.deepcopy(profile)
    value.pop('execution', None)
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
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def runtime_environment(run_spec, source):
    keys = ('FT_PERF_DATAKIT_URL', 'FT_PERF_RUM_APP_ID', 'FT_PERF_HTTP_URL', 'FT_PERF_HTTP_WORKLOAD_ID')
    result = {key: source[key] for key in keys if source.get(key)}
    for key in ('FT_PERF_HTTP_URL', 'FT_PERF_DATAKIT_URL'):
        if result.get(key) and (urlparse(result[key]).scheme not in ('http', 'https') or not urlparse(result[key]).hostname):
            raise RunError(f'{key} must be an HTTP(S) URL')
    if not result.get('FT_PERF_HTTP_URL') or not result.get('FT_PERF_HTTP_WORKLOAD_ID'):
        raise RunError('FT_PERF_HTTP_URL and FT_PERF_HTTP_WORKLOAD_ID are required')
    sdk_required = run_spec['mode'] == 'full' or run_spec['scenario'] != 'baseline'
    if sdk_required and (not result.get('FT_PERF_DATAKIT_URL') or not result.get('FT_PERF_RUM_APP_ID')):
        raise RunError('FT_PERF_DATAKIT_URL and FT_PERF_RUM_APP_ID are required for SDK-enabled runs')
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
                or summary.get('status') != 'completed'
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
    if not shared:
        result.set_defaults(output=DEFAULT_OUTPUT)
    return result


def build_run_spec(profile, args):
    normalize(parser(), args)
    validate(profile)
    if profile.get('platform') != 'cocos':
        raise RunError('Expected a Cocos profile')
    work = profile['workload']
    if args.full_comparison:
        expected = work['repetitions'] * (6 if profile['sdk_config'].get('replay') else 4)
        mode = 'full'
    else:
        expected = 1
        mode = 'single'
    # Each phase can retain requests until the 5 s XHR timeout; the SDK drain
    # then adds 3 s. Keep separate host/polling slack after the per-case budget.
    per_case = work['warmup_seconds'] + work['duration_seconds'] + 5 + 5 + 3
    estimated = expected * per_case + max(0, expected - 1) * work['cooldown_seconds'] + max(60, expected * 2)
    wait = args.wait_seconds if args.wait_seconds is not None else estimated
    if not 1 <= wait <= 604800:
        raise RunError('wait-seconds must be 1–604800')
    baseline_rate = args.baseline_rate
    if baseline_rate is None:
        tier = 'medium' if args.scenario == 'sdk_medium' else 'light'
        baseline_rate = work[f'{tier}_rate_per_second']
    if not 1 <= baseline_rate <= 500:
        raise RunError('baseline-rate must be 1–500')
    return {'mode': mode, 'native_platform': args.platform, 'scenario': args.scenario or 'sdk_light',
            'replay_enabled': args.replay != 'off', 'baseline_rate': baseline_rate,
            'expected_cases': expected, 'wait_seconds': wait, 'fresh_install': args.fresh_install,
            'launch_id': str(uuid.uuid4()), 'repetitions': work['repetitions'],
            'profile_replay': bool(profile['sdk_config'].get('replay')),
            'light_rate': work['light_rate_per_second'], 'medium_rate': work['medium_rate_per_second'],
            'profile_sha256': profile_identity(profile)}


def run_workflow(adapter, run_spec, profile, gate, app, output, runtime,
                 reporter, clock=time.monotonic, sleeper=time.sleep):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    adapter.prepare(profile=profile, gate=gate, app=app, output=output,
                    fresh_install=run_spec['fresh_install'])
    previous = set(adapter.summaries())
    adapter.launch(run_spec, runtime)
    deadline = clock() + run_spec['wait_seconds']
    selected = []
    while clock() < deadline:
        summaries = adapter.summaries()
        fresh = {identifier: summary for identifier, summary in summaries.items()
                 if identifier not in previous and summary.get('host_launch_id') == run_spec['launch_id']}
        unsuccessful = [(identifier, summary.get('status')) for identifier, summary in fresh.items()
                        if summary.get('status') in ('failed', 'stopped', 'interrupted')]
        if unsuccessful:
            identifier, status = unsuccessful[0]
            raise RunError(f'Run {identifier} ended with status {status}')
        selected = sorted(identifier for identifier, summary in fresh.items() if summary.get('status') == 'completed')
        if len(selected) == run_spec['expected_cases']:
            break
        if len(selected) > run_spec['expected_cases']:
            raise RunError('More runs completed than the requested mode expected')
        sleeper(1)
    else:
        raise RunError(f'Run did not finish before timeout; completed {len(selected)}/{run_spec["expected_cases"]} cases')
    paths = adapter.pull(selected, output)
    verify_collected(paths, run_spec)
    report = reporter(paths, output, run_spec['mode'] == 'full')
    return {'status': 'completed', 'mode': run_spec['mode'], 'launch_id': run_spec['launch_id'],
            'run_dirs': [str(path) for path in paths],
            'report': str(report) if report is not None else None}


def main(argv=None, shared=False):
    p = parser(shared=shared)
    args = normalize(p, p.parse_args(argv))
    directory = None
    try:
        if args.framework != 'cocos':
            raise RunError('This adapter requires --framework cocos')
        validate_capability(args)
        if args.replay is not None and args.mode != 'single':
            raise RunError('--replay applies only to single mode; comparisons include Replay off/on')
        if args.wait_seconds is not None and args.plan_only:
            raise RunError('--wait-seconds applies only to execution')
        profile, evidence = resolve_profile(args)
        if args.mode == 'matrix':
            from plan_matrix import build_plan, write_plan
            matrix, profiles = build_plan(profile, args.suite, platforms=(args.platform,))
            directory = (args.output or ROOT / 'perf-results/cocos').resolve() / (
                time.strftime('%Y%m%d-%H%M%S') + '-' + args.suite + '-' + uuid.uuid4().hex[:6])
            manifest = write_plan(directory, matrix, profiles)
            write_resolution(directory, evidence)
            print(manifest)
            return 0
        run_spec = build_run_spec(profile, args)
        if not args.device or not args.app or not args.ios_gate:
            raise RunError('device, app and ios-gate are required to run tests')
        app = args.app.resolve(); gate = args.ios_gate.resolve()
        if not app.exists() or not gate.is_file():
            raise RunError('app and ios-gate must exist')
        gate_document = validate_gate(gate)
        run_spec['gate_digest'] = gate_document['evidence_digest']
        runtime = runtime_environment(run_spec, os.environ)
        directory = (args.output or ROOT / 'perf-results/cocos').resolve() / (time.strftime('%Y%m%d-%H%M%S') + '-' + args.platform + '-' + uuid.uuid4().hex[:6])
        write_resolution(directory, evidence)
        adapter = AndroidAdapter(args.device, target=args.target) if args.platform == 'android' else IOSAdapter(args.device)
        result = run_workflow(adapter, run_spec, profile, gate, app, directory, runtime, generate_reports)
        (directory / 'execution.json').write_text(json.dumps({**result, 'native_platform': args.platform,
            'expected_cases': run_spec['expected_cases'], 'performance_eligible': False}, indent=2) + '\n')
        print(json.dumps(result, indent=2)); return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, RunError, KeyboardInterrupt) as error:
        result = {'status': 'needs_attention', 'reason': str(error), 'output': str(directory) if directory else None}
        if directory and directory.exists():
            (directory / 'execution.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
