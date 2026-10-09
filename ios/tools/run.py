#!/usr/bin/env python3
"""Unified iOS entry point. Target selects transport, not test semantics."""
import argparse
import math
from pathlib import Path
import os
import subprocess
import sys
import uuid
import json
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from runner_cli import add_common_arguments, add_ios_arguments, normalize
from profile_contract import resolve_profile, validate_capability, write_resolution

SUITES = ('core', 'modules', 'sampling', 'storage', 'privacy')
DEFAULT_SIMULATOR_APP = ROOT / 'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app'


def recover_uploads(args):
    from drain_policy import resolve
    from upload_settlement import require_settled_upload, read_recovery_attempts
    if args.app or args.profile or args.fresh_install or args.resume or args.preflight:
        raise ValueError('Upload recovery cannot install an app or replace its original profile')
    if not args.device or not args.run_id or '/' in args.run_id or '..' in args.run_id:
        raise ValueError('Upload recovery requires an original run ID and device')
    policy = resolve(overrides={key: getattr(args, 'upload_' + option + '_' + suffix)
        for option, suffix, key in (('soft', 'seconds', 'soft_seconds'), ('step', 'seconds', 'step_seconds'),
            ('hard', 'seconds', 'hard_seconds'), ('sample', 'seconds', 'sample_seconds'),
            ('empty', 'samples', 'empty_samples'))})
    if args.target == 'simulator':
        from simulator_runner import command, device_lock, BUNDLE
        container = Path(command('xcrun', 'simctl', 'get_app_container', args.device, BUNDLE, 'data'))
        run_directory = container / 'Library/Application Support/ft-perf' / args.run_id
        processes = command('xcrun', 'simctl', 'spawn', args.device, 'launchctl', 'list')
        matches = [line.split()[0] for line in processes.splitlines()
                   if 'UIKitApplication:' + BUNDLE + '[' in line and line.split()[0].isdigit()]
        if len(matches) != 1:
            raise RuntimeError('Original uploader is not running; cold recovery is unsupported')
        process_id = matches[0]
        run = json.loads((run_directory / 'run.json').read_text())
        summary = json.loads((run_directory / 'summary.json').read_text())
    else:
        from device_runner import CoreDevice, BUNDLE
        core = CoreDevice()
        processes = core.call('device', 'info', 'processes', '--device', args.device, '--search', 'FTPerfTestApp')
        rows = processes.get('runningProcesses')
        if not isinstance(rows, list) or len(rows) != 1 or type(rows[0].get('processIdentifier')) is not int:
            raise RuntimeError('Original uploader is not running; cold recovery is unsupported')
        process_id = str(rows[0]['processIdentifier'])
        with __import__('tempfile').TemporaryDirectory(prefix='ft-perf-ios-recovery-read-') as temporary:
            base = Path(temporary)
            core.transfer('from', args.device, f'Library/Application Support/ft-perf/{args.run_id}/run.json', base / 'run.json')
            core.transfer('from', args.device, f'Library/Application Support/ft-perf/{args.run_id}/summary.json', base / 'summary.json')
            run = json.loads((base / 'run.json').read_text())
            summary = json.loads((base / 'summary.json').read_text())
    if run.get('run_id') != args.run_id or summary.get('run_id') != args.run_id or summary.get('workload_status') != 'completed':
        raise RuntimeError('Original run identity or workload completion is unverified')
    recorded_pid = (run.get('isolation_evidence') or {}).get('process_id')
    if recorded_pid is not None and str(recorded_pid) != process_id:
        raise RuntimeError('Original uploader process exited; cold recovery is unsupported')
    attempt = str(uuid.uuid4())
    request = {'run_id': args.run_id, 'attempt_id': attempt, 'upload_drain': policy}
    if args.target == 'simulator':
        (run_directory / 'upload-recovery-request.json').write_text(json.dumps(request))
    else:
        with __import__('tempfile').TemporaryDirectory(prefix='ft-perf-ios-recovery-request-') as temporary:
            local = Path(temporary) / 'request.json'
            local.write_text(json.dumps(request))
            core.transfer('to', args.device, local, f'Library/Application Support/ft-perf/{args.run_id}/upload-recovery-request.json')
    deadline = time.monotonic() + policy['hard_seconds'] + 60
    from pending_uploads import RecoveryProgress
    progress = RecoveryProgress(args.run_id, policy['hard_seconds'])
    def sample_text():
        if args.target == 'simulator':
            path = run_directory / 'upload-recovery-drain.jsonl'
            return path.read_text() if path.is_file() else ''
        with __import__('tempfile').TemporaryDirectory(prefix='ft-perf-ios-progress-') as temporary:
            path = Path(temporary) / 'samples.jsonl'
            core.transfer('from', args.device, f'Library/Application Support/ft-perf/{args.run_id}/upload-recovery-drain.jsonl', path)
            return path.read_text()
    row = None
    while time.monotonic() < deadline:
        progress.update(sample_text)
        if args.target == 'simulator':
            path = run_directory / 'upload-recovery.jsonl'
            raw = path.read_text() if path.is_file() else ''
        else:
            with __import__('tempfile').TemporaryDirectory(prefix='ft-perf-ios-recovery-poll-') as temporary:
                path = Path(temporary) / 'attempts.jsonl'
                try:
                    core.transfer('from', args.device, f'Library/Application Support/ft-perf/{args.run_id}/upload-recovery.jsonl', path)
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
        raise RuntimeError('Recovery observation timed out; original uploader and storage remain in place')
    output = (args.output or ROOT / 'perf-results/ios' / ('upload-recovery-' + attempt)).resolve()
    output.mkdir(parents=True, exist_ok=False)
    destination = output / args.run_id
    if args.target == 'simulator':
        import shutil
        shutil.copytree(run_directory, destination)
    else:
        core.transfer('from', args.device, f'Library/Application Support/ft-perf/{args.run_id}', destination)
    try:
        attempts = [item for item in read_recovery_attempts(destination)
                    if item.get('attempt_id') == attempt]
        if row.get('status') != 'completed':
            raise RuntimeError('Current upload recovery attempt did not settle')
        require_settled_upload(run, summary, attempts)
        settled = True
    except RuntimeError:
        settled = False
    if settled:
        if args.target == 'simulator':
            current = command('xcrun', 'simctl', 'spawn', args.device, 'launchctl', 'list')
            live = [line.split()[0] for line in current.splitlines()
                    if 'UIKitApplication:' + BUNDLE + '[' in line and line.split()[0].isdigit()]
            if live and live != [process_id]:
                raise RuntimeError('Uploader process changed during recovery; refusing to stop it')
            if live:
                command('xcrun', 'simctl', 'terminate', args.device, BUNDLE)
        else:
            current = core.call('device', 'info', 'processes', '--device', args.device, '--search', 'FTPerfTestApp')
            live = [str(row.get('processIdentifier')) for row in current.get('runningProcesses', [])]
            if live and live != [process_id]:
                raise RuntimeError('Uploader process changed during recovery; refusing to stop it')
            if live:
                core.call('device', 'process', 'terminate', '--device', args.device, '--pid', process_id)
    print(json.dumps({'run_id': args.run_id, 'attempt_id': attempt, 'status': row.get('status'),
                      'settled': settled, 'evidence': str(destination)}, indent=2))
    return 0 if settled else 1


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(p, default_platform='ios')
    add_ios_arguments(p)
    return p


def executor(args):
    """Select internal implementation; no second parser or profile conversion."""
    if args.mode in ('compare', 'matrix'):
        if args.target == 'simulator' and args.mode == 'compare':
            from simulator_matrix import execute_compare
            return execute_compare
        if args.target == 'device' and args.mode == 'compare':
            from device_matrix import execute_compare
            return execute_compare
        if args.target == 'device':
            from device_matrix import execute_request
            return execute_request
        from simulator_matrix import execute
        return execute
    if args.target == 'device':
        from device_runner import execute
        return execute
    from simulator_runner import execute
    return execute


def validate_operation(p, args):
    if args.mode == 'recover-uploads':
        if args.wait_seconds is not None and args.wait_seconds < 1:
            p.error('--wait-seconds must be positive')
        return
    if args.wait_seconds is not None and (args.target != 'device' or args.plan_only
                                         or args.preflight or not 1 <= args.wait_seconds <= 7200):
        p.error('--wait-seconds requires physical execution/recovery and a value of 1–7200')
    if args.stop_after is not None and (args.target != 'simulator' or args.mode in ('compare', 'matrix')
                                       or not math.isfinite(args.stop_after) or args.stop_after <= 0):
        p.error('--stop-after requires a simulator single/compatibility/network run and a positive finite value')
    if args.resume or args.preflight:
        if args.target != 'device':
            p.error('--resume and --preflight require --target device')
        overrides = ('profile', 'seconds', 'warmup_seconds', 'cooldown', 'repetitions',
                     'light_rate', 'medium_rate', 'threads', 'log_sample_rate', 'trace_sample_rate',
                     'scenario', 'output', 'pending_upload_policy')
        if (any(getattr(args, key) is not None for key in overrides)
                or args.baseline_rate_explicit or args.fresh_install or args.plan_only):
            p.error('Recovery/preflight cannot override workload, profiles, output or installation policy')
        if args.resume and args.preflight:
            p.error('--resume and --preflight cannot be combined')
        if args.preflight and (args.mode != 'single' or not args.device):
            p.error('--preflight requires --device and no test mode')
        if args.resume:
            if args.mode not in ('single', 'matrix'):
                p.error('--resume uses single for launch.json or matrix for matrix.json')
            if args.mode == 'single' and args.app:
                p.error('Single-launch recovery cannot override --app')
        return
    if args.target == 'device' and not args.plan_only and (not args.device or not args.app):
        p.error('Physical execution requires --device and --app')


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.resume and args.suite:
        p.error("Recovery uses the saved suite; --suite cannot override it")
    args = normalize(p, args)
    if (args.platform, args.framework) != ('ios', 'native'):
        p.error('This adapter supports only --platform ios --framework native')
    if args.suite and args.suite not in SUITES:
        p.error('Native iOS suites: ' + ', '.join(SUITES))
    validate_operation(p, args)
    try:
        if args.mode == 'recover-uploads':
            return recover_uploads(args)
        validate_capability(args)
        if args.resume or args.preflight:
            # Recovery reads original checkpoints; never resolve a replacement profile.
            return executor(args)(args, None)
        profile, evidence = resolve_profile(args)
        if args.target == 'device' and args.mode == 'compare':
            from device_matrix import validate_comparison_fixture
            validate_comparison_fixture(profile, os.environ)
        for key, value in args.upload_drain.items():
            if key != 'version':
                os.environ['FT_PERF_UPLOAD_' + key.upper()] = str(value)
        if args.wait_seconds is not None and args.mode in ('single', 'compare', 'matrix'):
            from upload_boundary import collection_budget
            cases = 1 if args.mode in ('single', 'compare') else profile['workload']['repetitions'] * 2
            if args.wait_seconds < collection_budget(profile['workload'], cases, args.upload_drain):
                p.error('--wait-seconds is shorter than the configured upload drain and export budget')
        if not args.plan_only:
            from profile_contract import validate_native_connection
            validate_native_connection(profile, os.environ)
        if args.target == 'device' and args.mode == 'matrix' and profile['workload']['duration_seconds'] < 60:
            p.error('Physical matrix measurements require at least 60 seconds')
        args.output = (args.output or ROOT / 'perf-results/ios' / str(uuid.uuid4())).resolve()
        write_resolution(args.output / 'invocations' / str(uuid.uuid4()), evidence)
        args.scenario = args.scenario or 'sdk_light'
        if args.mode == 'compare':
            args.suite = 'core'
        if args.target == 'simulator':
            args.device = args.device or 'booted'
            args.app = args.app or DEFAULT_SIMULATOR_APP
        if (profile.get('scenario_workload', {}).get('kind') in ('browsing_v4', 'browsing_v5')
                and args.mode == 'single' and not args.plan_only):
            if args.target == 'simulator':
                from http_fixture import workload_fixture
                from simulator_runner import validate_app, resolve_device, device_lock, run_case
                validate_app(args.app); args.device = resolve_device(args.device)
                args.output.mkdir(parents=True, exist_ok=True)
                with device_lock(args.device):
                    with workload_fixture(args.output / 'http-workload.jsonl', 'browsing_v4') as fixture:
                        return run_case(args, profile, source_environment={**os.environ, **fixture})
            if (not os.environ.get('FT_PERF_HTTP_URL') or
                    os.environ.get('FT_PERF_HTTP_WORKLOAD_ID') != 'local-browsing-4k-16k-images-v4'):
                raise ValueError('Physical browsing requires an explicit reachable v4 fixture endpoint and workload identity')
        return executor(args)(args, profile)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        p.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
