#!/usr/bin/env python3
"""Launch isolated iOS functional runs, pull artifacts, and generate HTML evidence.

Requires a booted simulator and a built Release .app. Results never satisfy the
physical-device performance gate. Profiles and private credentials are not copied
to exported run artifacts.
"""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from upload_boundary import require_disposable_storage

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = 'com.ft.perftest.ios'


def resolve_device(identifier):
    inventory = json.loads(command('xcrun', 'simctl', 'list', 'devices', 'booted', '--json'))
    matches = [d['udid'] for devices in inventory['devices'].values() for d in devices
               if d.get('state') == 'Booted' and (identifier == 'booted' or d.get('udid') == identifier)]
    if len(matches) != 1:
        raise RuntimeError('Select exactly one booted simulator by UDID')
    return matches[0]


def backup_history(root, destination):
    if not root.exists():
        return
    # Never uninstall an active run or follow a link outside this app's history.
    for path in [root, *root.rglob('*')]:
        if path.is_symlink():
            raise RuntimeError('Run history contains a symbolic link; refusing to uninstall')
        if path.is_dir() and (path == root or (path / 'run.json').exists()):
            if path == root:
                continue
            summary = path / 'summary.json'
            if not summary.exists() or json.loads(summary.read_text()).get('status') not in ('completed', 'failed', 'stopped', 'interrupted'):
                raise RuntimeError('Existing run is active or incomplete; finish/recover it before reinstalling')
            require_disposable_storage(json.loads((path / 'run.json').read_text()), json.loads(summary.read_text()))
    shutil.copytree(root, destination)
    for source in root.rglob('*'):
        if source.is_file() and source.read_bytes() != (destination / source.relative_to(root)).read_bytes():
            raise RuntimeError('History backup verification failed; refusing to uninstall')


def launch_environment(source, launch_id, fresh):
    from run_device import launch_environment as device_environment
    return {key.replace('DEVICECTL_CHILD_', 'SIMCTL_CHILD_', 1): value
            for key, value in device_environment(source, launch_id, fresh).items()}


def installed_apps(device):
    # simctl listapps emits an OpenStep property list, not JSON.
    raw = command('xcrun', 'simctl', 'listapps', device)
    result = subprocess.run(['plutil', '-convert', 'json', '-o', '-', '--', '-'],
                            input=raw, text=True, capture_output=True, timeout=10)
    if result.returncode:
        raise RuntimeError('Unsupported app inventory; refusing to reinstall')
    apps = json.loads(result.stdout)
    if not isinstance(apps, dict):
        raise RuntimeError('Unsupported app inventory; refusing to reinstall')
    return apps


def require_empty_sdk_storage(container):
    # History may have been deleted independently. Never let a missing report
    # turn existing SDK storage into disposable data. Require recorded drain
    # evidence and recheck records/files; empty database files may remain.
    files = [container / 'Documents' / ('ZYFMDB.sqlite' + suffix)
             for suffix in ('', '-wal', '-shm', '-journal')]
    files.append(container / 'Library/Caches/com.ft')
    if any(path.exists() or path.is_symlink() for path in files):
        history = container / 'Library/Application Support/ft-perf'
        summaries = list(history.glob('*/summary.json'))
        if not summaries:
            raise RuntimeError('Existing SDK storage has no queue-drain evidence; refusing to uninstall')
        latest = max(summaries, key=lambda path: path.stat().st_mtime)
        require_disposable_storage(json.loads((latest.parent / 'run.json').read_text()), json.loads(latest.read_text()))
        database = files[0]
        if database.exists():
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as connection:
                if connection.execute('SELECT COUNT(*) FROM trace_event').fetchone()[0]:
                    raise RuntimeError('SDK database still contains records; refusing to uninstall')
        for feature in ('session-replay', 'session-replay-resources'):
            for suffix in ('', '.pending', '.cache'):
                for path in (files[-1] / (feature + suffix)).rglob('*'):
                    if path.is_symlink() or path.is_file() and path.stat().st_size:
                        raise RuntimeError('Replay upload files remain; refusing to uninstall')


def command(*args, env=None):
    result = subprocess.run(args, text=True, capture_output=True, env=env, timeout=60)
    if result.returncode:
        raise RuntimeError(f'{args[0]} failed: {result.stderr[-2000:]}')
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', default='booted')
    parser.add_argument('--app', type=Path, default=ROOT / 'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app')
    parser.add_argument('--profile', type=Path, default=ROOT / 'ios/configs/native-default.json')
    parser.add_argument('--scenario', choices=['baseline', 'sdk_light', 'sdk_medium'], default='sdk_light')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--full-comparison', action='store_true', help='Run the host matrix with a fresh installation and process for every case')
    mode.add_argument('--compatibility', action='store_true', help='Run UIKit/WKWebView functional evidence instead of a performance workload')
    mode.add_argument('--network-probe', action='store_true', help='Run a Log-only or RUM+Trace transport probe; requires the matching profile and collector')
    parser.add_argument('--baseline-rate', type=int, default=20)
    parser.add_argument('--seconds', type=int, help='Override duration for functional smoke checks')
    parser.add_argument('--fresh-install', action='store_true', help='Back up run history, then reinstall this test app to isolate SDK caches')
    parser.add_argument('--output', type=Path, default=ROOT / 'perf-results/ios-simulator')
    parser.add_argument('--stop-after', type=float, help='Terminate mid-run to verify interrupted recovery')
    args = parser.parse_args()
    if args.full_comparison:
        if args.stop_after is not None:
            parser.error('--stop-after applies to a single run, not an isolated comparison')
        matrix_command = [sys.executable, str(ROOT / 'ios/tools/run_simulator_matrix.py'),
                          '--device', args.device, '--app', str(args.app), '--profile', str(args.profile),
                          '--output', str(args.output)]
        if args.seconds is not None:
            matrix_command += ['--seconds', str(args.seconds)]
        return subprocess.call(matrix_command)
    profile = json.loads(args.profile.read_text())
    if args.seconds:
        profile['workload']['duration_seconds'] = args.seconds
        profile['workload']['warmup_seconds'] = 1
    # Performance runs must never inherit the preceding case's SDK storage.
    args.fresh_install = args.fresh_install or not (args.compatibility or args.network_probe)
    info = plistlib.loads((args.app / 'Info.plist').read_bytes())
    if info.get('CFBundleIdentifier') != BUNDLE or info.get('DTPlatformName') != 'iphonesimulator':
        raise RuntimeError('Expected the built iOS simulator performance app')
    args.device = resolve_device(args.device)
    lock_root = ROOT / 'perf-results/ios-simulator-locks'
    lock_root.mkdir(parents=True, exist_ok=True)
    with (lock_root / (hashlib.sha256(args.device.encode()).hexdigest() + '.lock')).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('Another test is using this simulator; refusing to replace its app') from error
        return run_case(args, profile)


def run_case(args, profile):
    launch_id = str(uuid.uuid4())
    if args.fresh_install:
        apps = installed_apps(args.device)
        if BUNDLE in apps:
            container = Path(command('xcrun', 'simctl', 'get_app_container', args.device, BUNDLE, 'data'))
            require_empty_sdk_storage(container)
            backup_history(container / 'Library/Application Support/ft-perf',
                           args.output / 'history-before-reinstall' / launch_id)
            command('xcrun', 'simctl', 'uninstall', args.device, BUNDLE)
    command('xcrun', 'simctl', 'install', args.device, str(args.app))
    container = Path(command('xcrun', 'simctl', 'get_app_container', args.device, BUNDLE, 'data'))
    profile_path = container / 'Documents/perf-profile.json'
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(json.dumps(profile))
    run_root = container / 'Library/Application Support/ft-perf'
    environment = launch_environment(os.environ, launch_id, args.fresh_install)
    status_path = container / 'Documents' / ('ft-perf-launch-' + launch_id + '.json')
    mode_args = ['--network-probe'] if args.network_probe else ['--compatibility'] if args.compatibility else []
    command('xcrun', 'simctl', 'launch', '--terminate-running-process', args.device, BUNDLE,
            '--config', str(profile_path), '--scenario', args.scenario, '--baseline-rate', str(args.baseline_rate), '--autostart', *mode_args, env=environment)
    from upload_boundary import collection_budget
    budget = collection_budget(profile['workload'])
    deadline = time.monotonic() + (55 if args.compatibility or args.network_probe else budget)
    started = time.monotonic(); directory = None; summary = None
    while time.monotonic() < deadline:
        if status_path.exists():
            from run_device import check_status
            status = check_status(json.loads(status_path.read_text()), launch_id)
            directory = run_root / status['run_id']
            summary_path = directory / 'summary.json'
            if summary_path.exists():
                summary = json.loads(summary_path.read_text())
                if summary.get('run_id') != status['run_id']:
                    raise RuntimeError('Summary belongs to another launch')
                if summary.get('status') != 'running':
                    break
        if args.stop_after and directory and time.monotonic()-started >= args.stop_after:
            command('xcrun', 'simctl', 'terminate', args.device, BUNDLE)
            command('xcrun', 'simctl', 'launch', args.device, BUNDLE)
            args.stop_after = None
        time.sleep(.25)
    else:
        raise RuntimeError('Run did not finalize before timeout; inspect app status (invalid configuration or runtime failure)')
    # Pending uploads keep their process and original container. Export only the
    # run evidence; never treat its successful copy as permission to uninstall.
    run = json.loads((directory / 'run.json').read_text())
    try:
        require_disposable_storage(run, summary)
        disposable = summary['status'] != 'upload_pending'
    except RuntimeError:
        disposable = False
    if disposable:
        command('xcrun', 'simctl', 'terminate', args.device, BUNDLE)
    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / directory.name
    shutil.copytree(directory, destination)
    report = command(sys.executable, str(ROOT / 'tools/perf/generate_report.py'), str(destination))
    print(json.dumps({'run_dir': str(destination), 'status': summary['status'], 'report': report,
                      'workload_status': summary.get('workload_status', summary['status']),
                      'upload_completion': summary.get('upload_completion'),
                      'sdk_storage_retained': not disposable}, indent=2))
    return 0 if disposable and summary['status'] in ('completed', 'interrupted') else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
