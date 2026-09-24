"""Native Android adapter for the shared runner, using the same APK on both targets."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import tempfile
from urllib.parse import urlsplit
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid

from runner_cli import add_common_arguments, add_android_arguments, normalize
from profile_contract import (resolve_profile, validate_capability,
                              validate_native_connection as validate_connection,
                              write_resolution)

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / 'android/ft-perf-test-app'
PACKAGE = 'com.ft.perftest'
REMOTE = f'/sdcard/Android/data/{PACKAGE}/files/ft-perf'
DEFAULT = ROOT / 'android/configs/native-default.json'


def profile_for(args):
    return resolve_profile(args)[0]


def intent_arguments(args, profile, launch_id, environment):
    result = ['am', 'start', '-W', '-S', '-n', PACKAGE + '/.MainActivity', '--ez', 'auto_run', 'true',
              '--es', 'mode', 'recovery' if getattr(args, 'recover_uploads', False) else args.mode, '--es', 'scenario', args.scenario or 'sdk_light',
              '--es', 'launch_id', launch_id, '--ez', 'allow_destructive', 'false',
              '--ez', 'target_simulator', str(args.target == 'simulator').lower()]
    for key, value in profile['workload'].items():
        result += ['--ei', key, str(value)]
    result += ['--ei', 'baseline_rate_per_second', str(args.baseline_rate)]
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
    for key, extra in [('FT_PERF_MATRIX_CASE_ID', 'matrix_case_id'), ('FT_PERF_BASELINE_RUN_ID', 'baseline_run_id')]:
        if environment.get(key):
            result += ['--es', extra, environment[key]]
    return result


def adb(serial, *arguments, input_text=None, timeout=60, allow_failure=False):
    result = subprocess.run(['adb', '-s', serial, *arguments], input=input_text, capture_output=True,
                            text=True, timeout=timeout)
    if result.returncode and not allow_failure:
        # Never echo command, stdout or stderr: launch output may contain extras.
        raise RuntimeError('ADB operation failed; check the selected device and APK')
    return result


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
def device_fixture(serial, path):
    from http_fixture import workload_fixture
    with workload_fixture(path) as environment:
        host_port = urlsplit(environment['FT_PERF_HTTP_URL']).port
        port = adb(serial, 'reverse', 'tcp:0', f'tcp:{host_port}').stdout.strip()
        if not port.isdigit() or not 0 < int(port) < 65536:
            raise RuntimeError('ADB reverse did not return an allocated device port')
        try:
            yield {**environment, 'FT_PERF_HTTP_URL': f'http://127.0.0.1:{port}/workload'}
        finally:
            adb(serial, 'reverse', '--remove', f'tcp:{port}', allow_failure=True)


def run_case(args, profile, source_environment):
    # Recheck under the device lock before every launch, including paired rounds.
    if adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip():
        raise RuntimeError('Test app is already running; preserve its uploader and finish the current run first')
    identifier = str(uuid.uuid4())
    directory = (args.output or ROOT / 'perf-results/android').resolve() / identifier
    directory.mkdir(parents=True, exist_ok=False)
    write_resolution(directory, args.resolution)
    manifest = {'launch_id': identifier, 'device_id': args.device, 'target': args.target,
                'mode': args.mode, 'profile': profile, 'status': 'launch_requested'}
    path = directory / 'launch.json'
    path.write_text(json.dumps(manifest, indent=2))
    # Send shell-quoted extras over stdin, not the host's process argument list.
    command = intent_arguments(args, profile, identifier, source_environment)
    result = adb(args.device, 'shell', input_text='exec ' + shlex.join(command) + '\n')
    if 'Error:' in result.stdout or 'Error:' in result.stderr:
        raise RuntimeError('App launch failed; rebuild/install the current performance host')
    work = profile['workload']
    deadline = time.monotonic() + work['duration_seconds'] + work['warmup_seconds'] + 240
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
    adb(args.device, 'shell', 'am', 'force-stop', PACKAGE)
    return 0

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser, default_platform='android')
    add_android_arguments(parser)
    args = normalize(parser, parser.parse_args(argv))
    if args.recover_uploads and (args.mode != 'single' or args.scenario):
        parser.error('--recover-uploads requires default single mode without --scenario')
    if args.platform != 'android' or args.framework != 'native':
        parser.error('Expected android/native')
    if args.mode not in ('single', 'compare', 'compatibility'):
        parser.error('Android currently supports single, compare and compatibility; matrix/network are not implemented')
    if args.fresh_install:
        parser.error('Android history-backed fresh installation is not implemented; caches are preserved')
    if not args.device:
        parser.error('Android requires an explicit --device serial from adb devices')
    try:
        validate_capability(args)
        profile, resolution = resolve_profile(args)
        validate_connection(profile, os.environ)
        if args.recover_uploads and not (os.environ.get('FT_PERF_DATAKIT_URL') or os.environ.get('FT_PERF_DATAWAY_URL')):
            raise ValueError('Upload recovery requires the intended SDK connection environment')
        if args.app and (not args.app.is_file() or args.app.suffix != '.apk'):
            parser.error('--app must be an existing APK')
        virtual = adb(args.device, 'shell', 'getprop', 'ro.kernel.qemu').stdout.strip() == '1'
        if virtual != (args.target == 'simulator'):
            parser.error('--target does not match the selected Android device')
        args.resolution = resolution
        with device_lock(args.device):
            if adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip():
                raise RuntimeError('Test app is already running; preserve its uploader and finish the current run first')
            if args.app:
                adb(args.device, 'install', '-r', str(args.app.resolve()), timeout=120)
            if args.mode == 'compare':
                from preserved_compare import execute_compare
                args.output = args.output or ROOT / 'perf-results/android' / ('compare-' + str(uuid.uuid4()))
                return execute_compare(args, profile, run_case,
                                       fixture_context=lambda path: device_fixture(args.device, path))
            return run_case(args, profile, source_environment=os.environ)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.error(str(error) if not isinstance(error, subprocess.SubprocessError) else 'Device command timed out; inspect the retained launch before retrying')


if __name__ == '__main__':
    sys.exit(main())
