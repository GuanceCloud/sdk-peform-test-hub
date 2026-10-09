"""Native Android adapter for the shared runner, using the same APK on both targets."""
import argparse
import copy
from contextlib import contextmanager
import fcntl
import hashlib
import tempfile
from urllib.parse import urlsplit
import json
import math
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid

from runner_cli import add_common_arguments, add_android_arguments, normalize
from profile_contract import (resolve_profile, validate_capability, validate_android_legacy,
                              validate_native_connection as validate_connection,
                              write_resolution)

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / 'android/ft-perf-test-app'
PACKAGE = 'com.ft.perftest'
REMOTE = f'/sdcard/Android/data/{PACKAGE}/files/ft-perf'
DEFAULT = ROOT / 'android/configs/native-default.json'


def suite_profiles(args, profile):
    """Android suite mappings use only inputs implemented by the current host."""
    variants = {}
    fields = {}

    def variant(name, modules=None, **sdk):
        value = copy.deepcopy(profile)
        if modules is not None:
            value['modules'] = modules
        value['sdk_config'].update(sdk)
        validate_android_legacy(value)
        variants[name] = value
        sampling = {'log_sample_rate': 'sampling.log_percent',
                    'trace_sample_rate': 'sampling.trace_percent'}
        fields[name] = ([f'extensions.android.modules.{key}' for key in modules]
                        if modules is not None else []) + [
                            sampling.get(key, 'extensions.android.sdk_config.' + key) for key in sdk]

    if args.suite == 'core':
        variant('core')
    elif args.suite == 'modules':
        for name, log, rum, trace, replay in [('log', True, False, False, False),
                                             ('rum-trace', False, True, True, False),
                                             ('log-rum-trace', True, True, True, False),
                                             ('full', True, True, True, True)]:
            variant(name, modules=dict(log=log, rum=rum, trace=trace, replay=replay))
    elif args.suite == 'sampling':
        if args.log_sample_rate is not None or args.trace_sample_rate is not None:
            raise ValueError('The sampling suite defines Log/Trace rates; omit --log-sample-rate and --trace-sample-rate')
        for percent in (0, 10, 50, 100):
            variant(f'sample-{percent}', log_sample_rate=percent, trace_sample_rate=percent)
    elif args.suite == 'storage':
        for enabled in (False, True):
            variant(f'compression-{int(enabled)}', compress=enabled)
        for page in (5, 10, 50):
            variant(f'page-{page}', page_size=page)
        for sleep in (0, 100, 500):
            variant(f'sleep-{sleep}', sync_sleep_time_ms=sleep)
        for name, enabled in (('sqlite', False), ('file', True)):
            variant(f'datastore-{name}', enable_file_datastore=enabled)
    else:
        raise ValueError('Unsupported Android suite; choose core, modules, sampling or storage')
    args.suite_fields = fields
    return variants


def validate_matrix_case(run, profile):
    """Check host-observed request fields, without claiming SDK internal readback."""
    expected = {('enable_session_replay' if key == 'replay' else 'enable_' + key): value
                for key, value in profile['modules'].items()}
    for key, value in profile['sdk_config'].items():
        if key.endswith('_sample_rate'):
            expected[key.replace('_sample_rate', '_sampling_rate')] = value / 100
        else:
            expected['use_file_datastore' if key == 'enable_file_datastore' else key] = value
    observed = run.get('config', {})
    for key, value in expected.items():
        actual = observed.get(key)
        matches = (type(actual) in (float, int) and math.isclose(actual, value, abs_tol=1e-7)
                   if type(value) is float else type(actual) is type(value) and actual == value)
        if not matches:
            raise RuntimeError(f'Android host configuration differs from the matrix profile: {key}')


def profile_for(args):
    return resolve_profile(args)[0]


def intent_arguments(args, profile, launch_id, environment):
    result = ['am', 'start', '-W', '-S', '-n', PACKAGE + '/.MainActivity', '--ez', 'auto_run', 'true',
              '--es', 'mode', 'recovery' if getattr(args, 'recover_uploads', False) else args.mode, '--es', 'scenario', args.scenario or 'sdk_light',
              '--es', 'launch_id', launch_id, '--ez', 'allow_destructive', 'false',
              '--ez', 'target_simulator', str(args.target == 'simulator').lower()]
    if getattr(args, 'process_boundary', None):
        result += ['--es', 'process_boundary', json.dumps({**args.process_boundary, 'launch_id': launch_id})]
    result += ['--ez', 'diagnostic_sample_timings', str(bool(getattr(args, 'sample_timings', False))).lower()]
    result += ['--es', 'workload_kind', profile.get('scenario_workload', {}).get('kind', 'legacy')]
    for key, value in profile['workload'].items():
        result += ['--ei', key, str(value)]
    result += ['--ei', 'baseline_rate_per_second', str(args.baseline_rate)]
    for key, value in getattr(args, 'upload_drain', {}).items():
        if key != 'version':
            result += ['--ei', 'upload_' + key, str(value)]
    for key, value in profile['modules'].items():
        result += ['--ez', 'enable_' + ('session_replay' if key == 'replay' else key), str(value).lower()]
    for key, value in profile['sdk_config'].items():
        if key.endswith('_sample_rate'):
            result += ['--ef', key.replace('_sample_rate', '_sampling_rate'), str(value / 100)]
        else:
            result += ['--ez' if type(value) is bool else '--ei', key,
                       str(value).lower() if type(value) is bool else str(value)]
    # Explicit defaults prevent prior UI configuration from affecting CLI runs.
    for key, extra, default in [
        ('FT_PERF_DATAKIT_URL', 'datakit_url', ''), ('FT_PERF_DATAWAY_URL', 'dataway_url', ''),
        ('FT_PERF_CLIENT_TOKEN', 'client_token', ''), ('FT_PERF_RUM_APP_ID', 'rum_app_id', 'perf_offline_rum_app'),
        ('FT_PERF_HTTP_URL', 'http_request_url', 'https://example.com/'),
        ('FT_PERF_HTTP_WORKLOAD_ID', 'http_workload_id', '')]:
        result += ['--es', extra, environment.get(key, default)]
    for key, extra in [('FT_PERF_MATRIX_CASE_ID', 'matrix_case_id'), ('FT_PERF_BASELINE_RUN_ID', 'baseline_run_id'),
                       ('FT_PERF_REPLAY_CONTROL_RUN_ID', 'replay_control_run_id')]:
        if environment.get(key):
            result += ['--es', extra, environment[key]]
    return result


def adb_operation(arguments, input_text):
    """Describe only a known operation, never intent extras or user-provided paths."""
    if input_text is not None:
        return 'app control over shell stdin'
    if tuple(arguments[:3]) == ('shell', 'pm', 'path'):
        return 'test APK path query'
    if tuple(arguments[:4]) == ('shell', 'cmd', 'package', 'resolve-activity'):
        return 'test launch activity query'
    prefix = tuple(arguments[:2])
    if prefix == ('shell', 'getprop'):
        return 'device property query'
    if prefix == ('shell', 'pm') or prefix == ('shell', 'cmd'):
        return 'installed APK query'
    if prefix == ('shell', 'cat'):
        return 'run evidence read'
    return {'get-state': 'device connection check', 'reverse': 'workload port forwarding',
            'install': 'APK installation', 'pull': 'run evidence collection',
            'shell': 'device shell command'}.get(arguments[0] if arguments else '', 'operation')


def adb_failure_reason(result):
    """Classify known diagnostics without printing potentially credential-bearing output."""
    output = ((result.stderr or '') + '\n' + (result.stdout or '')).lower()
    if 'unauthorized' in output:
        return 'Device is unauthorized; accept the USB debugging prompt on the selected device.'
    if 'offline' in output:
        return 'Device is offline; wait for it to reconnect and confirm its state with adb devices -l.'
    if ('not found' in output and 'device' in output) or 'no devices/emulators found' in output:
        return 'Selected device is unavailable; use an online serial from adb devices -l.'
    if 'operation not permitted' in output or 'permission denied' in output:
        return 'ADB access was denied; check host permissions and device access.'
    if any(message in output for message in ('cannot connect to daemon', 'failed to start daemon',
                                             'cannot connect to server', "server didn't ack")):
        return 'Cannot connect to the ADB server; run adb devices -l in a terminal to check it.'
    if 'error type 3' in output or ('activity class' in output and 'does not exist' in output):
        return 'Test activity is unavailable; install the current com.ft.perftest APK.'
    return 'Check the selected device and test APK; raw ADB output is withheld because it may contain launch credentials.'


def adb(serial, *arguments, input_text=None, timeout=60, allow_failure=False):
    operation = adb_operation(arguments, input_text)
    try:
        result = subprocess.run(['adb', '-s', serial, *arguments], input=input_text, capture_output=True,
                                text=True, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError('ADB executable not found; add Android platform-tools to PATH.') from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'ADB {operation} timed out after {timeout} seconds; check the selected device connection.') from None
    if result.returncode and not allow_failure:
        raise_adb_failure(result, operation)
    return result


def raise_adb_failure(result, operation):
    raise RuntimeError(f'ADB {operation} failed (exit {result.returncode}). {adb_failure_reason(result)}')


def check_target(args):
    virtual = adb(args.device, 'shell', 'getprop', 'ro.kernel.qemu').stdout.strip() == '1'
    if virtual != (args.target == 'simulator'):
        raise ValueError('--target does not match the selected Android device')


def preflight(args):
    """Read installed-host readiness without creating output or touching an active run."""
    if adb(args.device, 'get-state').stdout.strip() != 'device':
        raise RuntimeError('Selected Android device is not online; check adb devices -l.')
    check_target(args)
    if adb(args.device, 'shell', 'getprop', 'sys.boot_completed').stdout.strip() != '1':
        raise RuntimeError('Android is still booting; wait for the home screen before running tests.')
    package_query = adb(args.device, 'shell', 'pm', 'path', PACKAGE, allow_failure=True)
    # Android's package manager returns exit 1 with no output for a missing
    # package. Transport/service failures must still retain their own reason.
    missing = (package_query.returncode in (0, 1) and
               not package_query.stdout.strip() and not package_query.stderr.strip())
    if missing:
        raise RuntimeError('Test APK is not installed; install com.ft.perftest or supply --app <test.apk> when running the test.')
    if package_query.returncode:
        raise_adb_failure(package_query, 'test APK path query')
    if not any(line.startswith('package:') for line in package_query.stdout.splitlines()):
        raise RuntimeError('Test APK path query returned no package path; package-manager readiness is unverified.')
    activity = adb(args.device, 'shell', 'cmd', 'package', 'resolve-activity', '--brief', PACKAGE).stdout
    if not any(line.strip() in (PACKAGE + '/.MainActivity', PACKAGE + '/' + PACKAGE + '.MainActivity')
               for line in activity.splitlines()):
        raise RuntimeError('Test MainActivity is unavailable; rebuild/install the current performance host.')
    return {'status': 'ready', 'device_id': args.device, 'target': args.target,
            'boot_completed': True, 'installed_package': PACKAGE, 'launch_activity': PACKAGE + '/.MainActivity',
            'configuration': 'validated; values withheld', 'test_started': False,
            'scope': 'Local device and APK readiness only; SDK endpoint reachability and test results are not checked.'}


@contextmanager
def device_lock(serial):
    key = hashlib.sha256(serial.encode()).hexdigest()[:24]
    path = Path(tempfile.gettempdir()) / ('ft-perf-android-' + key + '.lock')
    with path.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('Another performance runner owns this Android device') from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def device_fixture(serial, path, kind='legacy'):
    from http_fixture import workload_fixture
    with workload_fixture(path, kind=kind) as environment:
        host_port = urlsplit(environment['FT_PERF_HTTP_URL']).port
        port = adb(serial, 'reverse', 'tcp:0', f'tcp:{host_port}').stdout.strip()
        if not port.isdigit() or not 0 < int(port) < 65536:
            raise RuntimeError('ADB reverse did not return an allocated device port')
        try:
            yield {**environment, 'FT_PERF_HTTP_URL': f'http://127.0.0.1:{port}/workload'}
        finally:
            adb(serial, 'reverse', '--remove', f'tcp:{port}', allow_failure=True)


def prepare_previous_uploads(args):
    from pending_uploads import apply_policy
    process = adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip()
    names = adb(args.device, 'shell', 'ls', '-1t', REMOTE, allow_failure=True).stdout.splitlines()
    rows = []
    import re
    for identifier in reversed(names):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,159}', identifier):
            continue
        raw = adb(args.device, 'shell', 'cat', REMOTE + '/' + identifier + '/run.json', allow_failure=True)
        if raw.returncode:
            if re.fullmatch(r'(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9]{8}-[0-9]{6}-[0-9a-f]{6})', identifier):
                rejected = adb(args.device, 'shell', 'cat', REMOTE + '/' + identifier + '/summary.json', allow_failure=True)
                rejection = json.loads(rejected.stdout) if not rejected.returncode else {}
                if rejection.get('run_id') != identifier or rejection.get('execution_started') is not False:
                    raise RuntimeError('Previous run metadata is incomplete; refusing to replace an active workload')
            continue
        run = json.loads(raw.stdout)
        if not isinstance(run, dict) or run.get('run_id') != identifier:
            raise RuntimeError('Previous Android run identity mismatch')
        run['scenario'] = run.get('scenario') or run.get('config', {}).get('scenario')
        raw = adb(args.device, 'shell', 'cat', REMOTE + '/' + identifier + '/summary.json', allow_failure=True)
        summary = json.loads(raw.stdout) if not raw.returncode else {}
        raw = adb(args.device, 'shell', 'cat', REMOTE + '/' + identifier + '/upload-recovery.jsonl', allow_failure=True)
        attempts = [json.loads(line) for line in raw.stdout.splitlines() if line.strip()] if not raw.returncode else []
        rows.append((run, summary, attempts))
    if process and not rows:
        raise RuntimeError('Test app is running without completed workload evidence; refusing to replace it')
    boundary = apply_policy(args, rows, recover_uploads)
    current = adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip()
    if current:
        if not process or current != process:
            raise RuntimeError('App process changed during preflight; refusing to stop it')
        adb(args.device, 'shell', 'am', 'force-stop', PACKAGE)
    return boundary


def run_case(args, profile, source_environment):
    identifier = str(uuid.uuid4())
    directory = (args.output or ROOT / 'perf-results/android').resolve() / identifier
    directory.mkdir(parents=True, exist_ok=False)
    write_resolution(directory, args.resolution)
    manifest = {'launch_id': identifier, 'device_id': args.device, 'target': args.target,
                'mode': args.mode, 'profile': profile, 'status': 'launch_requested'}
    path = directory / 'launch.json'
    path.write_text(json.dumps(manifest, indent=2))
    manifest['status'] = 'checking_previous_uploads'
    path.write_text(json.dumps(manifest, indent=2))
    try:
        args.process_boundary = prepare_previous_uploads(args)
    except (OSError, ValueError, RuntimeError) as error:
        manifest.update(status='blocked_before_launch', reason=str(error))
        path.write_text(json.dumps(manifest, indent=2))
        raise RuntimeError(f'{error}. Pending request retained at {path}') from error
    manifest['status'] = 'launch_requested'
    manifest['process_boundary'] = args.process_boundary
    path.write_text(json.dumps(manifest, indent=2))
    # Send shell-quoted extras over stdin, not the host's process argument list.
    command = intent_arguments(args, profile, identifier, source_environment)
    result = adb(args.device, 'shell', input_text='exec ' + shlex.join(command) + '\n')
    if 'Error:' in result.stdout or 'Error:' in result.stderr:
        raise RuntimeError('App launch failed. ' + adb_failure_reason(result))
    work = profile['workload']
    deadline = time.monotonic() + work['duration_seconds'] + work['warmup_seconds'] + args.upload_drain['hard_seconds'] + 120
    remote = REMOTE + '/' + identifier
    while time.monotonic() < deadline:
        result = adb(args.device, 'shell', 'cat', remote + '/summary.json', allow_failure=True)
        if result.returncode == 0:
            summary = json.loads(result.stdout)
            if summary.get('run_id') != identifier:
                raise RuntimeError('Result does not match the requested launch')
            if summary.get('status') in ('completed', 'upload_pending', 'failed', 'stopped'):
                break
        time.sleep(1)
    else:
        manifest['status'] = 'awaiting_collection'
        path.write_text(json.dumps(manifest, indent=2))
        raise RuntimeError(f'Timed out without stopping the app. Retained launch: {path}; pull exactly {remote} when complete')
    destination = directory / 'run'
    adb(args.device, 'pull', remote, str(destination), timeout=120)
    delivery_status = summary.get('delivery_status', 'unknown')
    workload_status = summary.get('workload_status', summary['status'])
    manifest.update(status=summary['status'],
                    workload_status=workload_status, delivery_status=delivery_status,
                    run_dir=str(destination), upload_completion=summary.get('upload_completion'),
                    sdk_storage_retained=True, upload_settled=summary.get('upload_settled', False))
    if workload_status != 'completed':
        manifest['reason'] = summary.get('reason', 'Workload did not complete')
        path.write_text(json.dumps(manifest, indent=2))
        print(json.dumps(manifest, indent=2))
        return 1
    if not getattr(args, 'recover_uploads', False):
        result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/generate_report.py'), str(destination)],
                                capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise RuntimeError(f'Raw data retained at {destination}; report generation failed')
        manifest['report'] = str(destination / 'report.html')
    path.write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest, indent=2))
    from upload_settlement import require_settled_upload
    run = json.loads((destination / 'run.json').read_text())
    run['scenario'] = run.get('scenario') or run.get('config', {}).get('scenario')
    try:
        require_settled_upload(run, summary)
    except RuntimeError:
        return 1
    # Only stop this owned process after its exported whole-round queues settled.
    if not getattr(args, 'keep_app_open', False):
        adb(args.device, 'shell', 'am', 'force-stop', PACKAGE)
    return 0


def recover_uploads(args):
    from drain_policy import resolve
    from upload_settlement import require_settled_upload, read_recovery_attempts
    if args.app or args.profile or args.fresh_install or args.output and args.output.suffix == '.apk':
        raise ValueError('Upload recovery cannot install an app or replace the original profile')
    if not args.run_id or not args.run_id.replace('-', '').replace('_', '').isalnum():
        raise ValueError('Invalid original run ID')
    process_id = adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip()
    if not process_id:
        raise RuntimeError('Original uploader is not running; cold recovery is unsupported')
    remote = REMOTE + '/' + args.run_id
    run = json.loads(adb(args.device, 'shell', 'cat', remote + '/run.json').stdout)
    summary = json.loads(adb(args.device, 'shell', 'cat', remote + '/summary.json').stdout)
    if run.get('run_id') != args.run_id or summary.get('run_id') != args.run_id:
        raise RuntimeError('Original run identity mismatch')
    recorded_pid = (run.get('isolation_evidence') or {}).get('process_id')
    if recorded_pid is not None and str(recorded_pid) != process_id:
        raise RuntimeError('Original uploader process exited; cold recovery is unsupported')
    if summary.get('workload_status') != 'completed':
        raise RuntimeError('Upload-only recovery requires a completed measured workload')
    policy = resolve(overrides={key: getattr(args, 'upload_' + option + '_' + suffix)
        for option, suffix, key in (('soft', 'seconds', 'soft_seconds'), ('step', 'seconds', 'step_seconds'),
            ('hard', 'seconds', 'hard_seconds'), ('sample', 'seconds', 'sample_seconds'),
            ('empty', 'samples', 'empty_samples'))})
    attempt = str(uuid.uuid4())
    with tempfile.TemporaryDirectory(prefix='ft-perf-upload-recovery-') as temporary:
        request = Path(temporary) / 'request.json'
        request.write_text(json.dumps({'run_id': args.run_id, 'attempt_id': attempt, 'upload_drain': policy}))
        adb(args.device, 'push', str(request), remote + '/upload-recovery-request.json')
    deadline = time.monotonic() + policy['hard_seconds'] + 60
    from pending_uploads import RecoveryProgress
    progress = RecoveryProgress(args.run_id, policy['hard_seconds'])
    row = None
    while time.monotonic() < deadline:
        if adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip() != process_id:
            raise RuntimeError('Original uploader exited or changed; cold recovery is unsupported')
        progress.update(lambda: adb(args.device, 'shell', 'tail', '-n', '1', remote + '/upload-recovery-drain.jsonl', allow_failure=True).stdout)
        lines = adb(args.device, 'shell', 'cat', remote + '/upload-recovery.jsonl', allow_failure=True).stdout.splitlines()
        for line in lines:
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if candidate.get('attempt_id') == attempt:
                row = candidate
        if row:
            break
        time.sleep(1)
    if row is None:
        raise RuntimeError('Recovery observation timed out; original uploader and storage remain in place')
    directory = (args.output or ROOT / 'perf-results/android' / ('upload-recovery-' + attempt)).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    adb(args.device, 'pull', remote, str(directory / 'run'), timeout=120)
    attempts = [item for item in read_recovery_attempts(directory / 'run')
                if item.get('attempt_id') == attempt]
    try:
        if row.get('status') != 'completed':
            raise RuntimeError('Current upload recovery attempt did not settle')
        require_settled_upload(run, summary, attempts)
        settled = True
    except RuntimeError:
        settled = False
    if settled:
        current = adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip()
        if current and current != process_id:
            raise RuntimeError('Uploader process changed during recovery; refusing to stop an unowned process')
        if current:
            adb(args.device, 'shell', 'am', 'force-stop', PACKAGE)
    print(json.dumps({'run_id': args.run_id, 'attempt_id': attempt, 'settled': settled,
                      'status': row.get('status'), 'evidence': str(directory / 'run')}, indent=2))
    return 0 if settled else 1

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser, default_platform='android')
    add_android_arguments(parser)
    args = normalize(parser, parser.parse_args(argv))
    if args.recover_uploads and args.mode != 'recover-uploads':
        parser.error('--recover-uploads requires upload recovery mode')
    if args.platform != 'android' or args.framework != 'native':
        parser.error('Expected android/native')
    if args.mode not in ('single', 'compare', 'matrix', 'compatibility', 'recover-uploads'):
        parser.error('Android supports single, compare, matrix and compatibility; network is not implemented')
    if args.keep_app_open and (args.mode != 'single' or args.preflight):
        parser.error('--keep-app-open requires an executed single run')
    if args.fresh_install:
        parser.error('Android history-backed fresh installation is not implemented; caches are preserved')
    if not args.device and not args.plan_only:
        parser.error('Android requires an explicit --device serial from adb devices')
    if args.preflight and args.mode == 'matrix':
        parser.error('--preflight checks one installed APK; use --mode matrix --plan-only to inspect a suite')
    if args.preflight and (args.app or args.mode == 'recover-uploads'):
        parser.error('--preflight checks the installed APK; do not combine it with --app or upload recovery')
    try:
        validate_capability(args)
        if args.mode == 'recover-uploads':
            with device_lock(args.device):
                return recover_uploads(args)
        profile, resolution = resolve_profile(args)
        variants = suite_profiles(args, profile) if args.mode == 'matrix' else None
        args.resolution = resolution
        if args.mode in ('compare', 'matrix'):
            args.output = args.output or ROOT / 'perf-results/android' / (args.mode + '-' + str(uuid.uuid4()))
            if (args.output / 'matrix.json').exists():
                raise ValueError('Output already contains a matrix; choose a new --output')
        if args.plan_only:
            from preserved_compare import execute_compare
            return execute_compare(args, profile, run_case, profile_variants=variants)
        for value in variants.values() if variants is not None else (profile,):
            validate_connection(value, os.environ)
        if args.app and (not args.app.is_file() or args.app.suffix != '.apk'):
            parser.error('--app must be an existing APK')
        if args.preflight:
            print(json.dumps(preflight(args), indent=2))
            return 0
        check_target(args)
        with device_lock(args.device):
            if args.app:
                prepare_previous_uploads(args)
                adb(args.device, 'install', '-r', str(args.app.resolve()), timeout=120)
            if args.mode in ('compare', 'matrix'):
                from preserved_compare import execute_compare
                return execute_compare(args, profile, run_case,
                                       profile_variants=variants,
                                       validate_case=validate_matrix_case if variants is not None else None,
                                       fixture_context=lambda path: device_fixture(args.device, path,
                                           'browsing_v4' if profile.get('scenario_workload', {}).get('kind') == 'browsing_v5'
                                           else profile.get('scenario_workload', {}).get('kind', 'legacy')))
            if profile.get('scenario_workload', {}).get('kind') in ('browsing_v4', 'browsing_v5'):
                args.output = args.output or ROOT / 'perf-results/android' / ('browsing-' + str(uuid.uuid4()))
                with device_fixture(args.device, args.output / 'http-workload.jsonl', 'browsing_v4') as fixture:
                    return run_case(args, profile, source_environment={**os.environ, **fixture})
            return run_case(args, profile, source_environment=os.environ)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.error(str(error) if not isinstance(error, subprocess.SubprocessError) else 'Device command timed out; inspect the retained launch before retrying')


if __name__ == '__main__':
    sys.exit(main())
