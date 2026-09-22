"""Native Android adapter for the shared runner, using the same APK on both targets."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid
from urllib.parse import urlsplit

from runner_cli import add_common_arguments, normalize, apply_workload_overrides, validate_workload

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / 'android/ft-perf-test-app'
PACKAGE = 'com.ft.perftest'
REMOTE = f'/sdcard/Android/data/{PACKAGE}/files/ft-perf'
DEFAULT = ROOT / 'android/configs/native-default.json'


def validate_connection(profile, environment):
    datakit, dataway = environment.get('FT_PERF_DATAKIT_URL', ''), environment.get('FT_PERF_DATAWAY_URL', '')
    if datakit and dataway:
        raise ValueError('Choose Datakit or Dataway, not both')
    if dataway and not environment.get('FT_PERF_CLIENT_TOKEN'):
        raise ValueError('Dataway requires FT_PERF_CLIENT_TOKEN')
    http = environment.get('FT_PERF_HTTP_URL', 'https://example.com/')
    if not http:
        raise ValueError('A workload HTTP URL is required')
    for value in (datakit, dataway, http):
        if value:
            url = urlsplit(value)
            if url.scheme.lower() not in ('http', 'https') or not url.hostname:
                raise ValueError('Runtime URLs must use HTTP(S) with a host')
    if profile['modules']['rum'] and not environment.get('FT_PERF_RUM_APP_ID', 'perf_offline_rum_app'):
        raise ValueError('RUM app ID is required')


def profile_for(args):
    profile = json.loads((args.profile or DEFAULT).read_text())
    template = json.loads(DEFAULT.read_text())
    if set(profile) != set(template) or profile['platform'] != 'android':
        raise ValueError('Expected an Android profile without connection credentials')
    for group in ('workload', 'modules', 'sdk_config'):
        if not isinstance(profile[group], dict) or set(profile[group]) != set(template[group]):
            raise ValueError(f'Unknown or missing Android {group} fields')
    apply_workload_overrides(args, profile['workload'])
    validate_workload(profile['workload'])
    sdk = profile['sdk_config']
    for key in ('log_sample_rate', 'trace_sample_rate'):
        if getattr(args, key) is not None:
            sdk[key] = getattr(args, key)
        if type(sdk[key]) is not int or not 0 <= sdk[key] <= 100:
            raise ValueError(f'{key}: expected integer percentage 0–100')
    for value in [*profile['modules'].values(), *[sdk[key] for key in ('auto_sync', 'compress', 'enable_file_datastore')]]:
        if type(value) is not bool:
            raise ValueError('Module and SDK switches must be booleans')
    if profile['modules']['replay'] and not profile['modules']['rum']:
        raise ValueError('Replay requires RUM')
    for key, low, high in [('page_size', 5, 10000), ('sync_sleep_time_ms', 0, 5000)]:
        if type(sdk[key]) is not int or not low <= sdk[key] <= high:
            raise ValueError(f'{key}: expected integer {low}–{high}')
    return profile


def intent_arguments(args, profile, launch_id, environment):
    result = ['am', 'start', '-W', '-S', '-n', PACKAGE + '/.MainActivity', '--ez', 'auto_run', 'true',
              '--es', 'mode', args.mode, '--es', 'scenario', args.scenario or 'sdk_light',
              '--es', 'launch_id', launch_id, '--ez', 'allow_destructive', 'false']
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
        ('FT_PERF_HTTP_URL', 'http_request_url', 'https://example.com/')]:
        result += ['--es', extra, environment.get(key, default)]
    return result


def adb(serial, *arguments, input_text=None, timeout=60, allow_failure=False):
    result = subprocess.run(['adb', '-s', serial, *arguments], input=input_text, capture_output=True,
                            text=True, timeout=timeout)
    if result.returncode and not allow_failure:
        # Never echo command, stdout or stderr: launch output may contain extras.
        raise RuntimeError('ADB operation failed; check the selected device and APK')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser, default_platform='android')
    args = normalize(parser, parser.parse_args(argv))
    if args.platform != 'android' or args.framework != 'native':
        parser.error('Expected android/native')
    if args.mode not in ('single', 'compare', 'compatibility'):
        parser.error('Android currently supports single, compare and compatibility; matrix/network are not implemented')
    if args.fresh_install:
        parser.error('Android history-backed fresh installation is not implemented; caches are preserved')
    if not args.device:
        parser.error('Android requires an explicit --device serial from adb devices')
    try:
        profile = profile_for(args)
        validate_connection(profile, os.environ)
        if args.app and (not args.app.is_file() or args.app.suffix != '.apk'):
            parser.error('--app must be an existing APK')
        virtual = adb(args.device, 'shell', 'getprop', 'ro.kernel.qemu').stdout.strip() == '1'
        if virtual != (args.target == 'simulator'):
            parser.error('--target does not match the selected Android device')
        # Do not terminate an unknown active test. An idle open app can be closed
        # by the operator before starting another host-controlled launch.
        if adb(args.device, 'shell', 'pidof', PACKAGE, allow_failure=True).stdout.strip():
            parser.error('Test app is already running; finish the current run and close its process first')
        if args.app:
            adb(args.device, 'install', '-r', str(args.app.resolve()), timeout=120)
        identifier = str(uuid.uuid4())
        directory = (args.output or ROOT / 'perf-results/android').resolve() / identifier
        directory.mkdir(parents=True, exist_ok=False)
        manifest = {'launch_id': identifier, 'device_id': args.device, 'target': args.target,
                    'mode': args.mode, 'profile': profile, 'status': 'launch_requested'}
        path = directory / 'launch.json'
        path.write_text(json.dumps(manifest, indent=2))
        # Send shell-quoted extras over stdin, not the host's process argument list.
        command = intent_arguments(args, profile, identifier, os.environ)
        result = adb(args.device, 'shell', input_text='exec ' + shlex.join(command) + '\n')
        if 'Error:' in result.stdout or 'Error:' in result.stderr:
            raise RuntimeError('App launch failed; rebuild/install the current performance host')
        work = profile['workload']
        cases = 4 * work['repetitions'] if args.mode == 'compare' else 1
        deadline = time.monotonic() + cases * (work['duration_seconds'] + work['warmup_seconds'] + 35) + (cases - 1) * work['cooldown_seconds'] + 60
        remote = REMOTE + '/' + identifier
        while time.monotonic() < deadline:
            result = adb(args.device, 'shell', 'cat', remote + '/summary.json', allow_failure=True)
            if result.returncode == 0:
                summary = json.loads(result.stdout)
                if summary.get('run_id') != identifier:
                    raise RuntimeError('Result does not match the requested launch')
                if summary.get('status') in ('completed', 'failed', 'stopped'):
                    break
            time.sleep(1)
        else:
            manifest['status'] = 'awaiting_collection'
            path.write_text(json.dumps(manifest, indent=2))
            raise RuntimeError(f'Timed out without stopping the app. Retained launch: {path}; pull exactly {remote} when complete')
        destination = directory / 'run'
        adb(args.device, 'pull', remote, str(destination), timeout=120)
        result = subprocess.run([sys.executable, str(PROJECT / 'tools/perf/generate_perf_report.py'), str(destination)],
                                capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise RuntimeError(f'Raw data retained at {destination}; report generation failed')
        manifest.update(status=summary['status'], run_dir=str(destination), report=str(destination / 'report.html'))
        path.write_text(json.dumps(manifest, indent=2))
        print(json.dumps(manifest, indent=2))
        return 0 if summary['status'] == 'completed' else 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.error(str(error) if not isinstance(error, subprocess.SubprocessError) else 'Device command timed out; inspect the retained launch before retrying')


if __name__ == '__main__':
    sys.exit(main())
