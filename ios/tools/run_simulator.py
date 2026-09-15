#!/usr/bin/env python3
"""Launch isolated iOS functional runs, pull artifacts, and generate HTML evidence.

Requires a booted simulator and a built Release .app. Results never satisfy the
physical-device performance gate. Profiles and private credentials are not copied
to exported run artifacts.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = 'com.ft.perftest.ios'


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
    mode.add_argument('--full-comparison', action='store_true', help='Run SDK off/light/medium in-app and export one comparison report (same-process isolation)')
    mode.add_argument('--compatibility', action='store_true', help='Run UIKit/WKWebView functional evidence instead of a performance workload')
    mode.add_argument('--network-probe', action='store_true', help='Run a Log-only or RUM+Trace transport probe; requires the matching profile and collector')
    parser.add_argument('--baseline-rate', type=int, default=20)
    parser.add_argument('--seconds', type=int, help='Override duration for functional smoke checks')
    parser.add_argument('--fresh-install', action='store_true', help='Back up run history, then reinstall this test app to isolate SDK caches')
    parser.add_argument('--output', type=Path, default=ROOT / 'perf-results/ios-simulator')
    parser.add_argument('--stop-after', type=float, help='Terminate mid-run to verify interrupted recovery')
    args = parser.parse_args()
    profile = json.loads(args.profile.read_text())
    if args.seconds:
        profile['workload']['duration_seconds'] = args.seconds
        profile['workload']['warmup_seconds'] = 1
    if args.fresh_install:
        lookup = subprocess.run(['xcrun', 'simctl', 'get_app_container', args.device, BUNDLE, 'data'], capture_output=True, text=True, timeout=60)
        if lookup.returncode == 0:
            old_runs = Path(lookup.stdout.strip()) / 'Library/Application Support/ft-perf'
            if old_runs.exists():
                args.output.mkdir(parents=True, exist_ok=True)
                for old in old_runs.iterdir():
                    destination = args.output / old.name
                    if not destination.exists():
                        shutil.copytree(old, destination)
            command('xcrun', 'simctl', 'uninstall', args.device, BUNDLE)
    command('xcrun', 'simctl', 'install', args.device, str(args.app))
    container = Path(command('xcrun', 'simctl', 'get_app_container', args.device, BUNDLE, 'data'))
    profile_path = container / 'Documents/perf-profile.json'
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(json.dumps(profile))
    run_root = container / 'Library/Application Support/ft-perf'
    previous = set(run_root.iterdir()) if run_root.exists() else set()
    environment = os.environ.copy()
    for key, value in os.environ.items():
        if key.startswith('FT_PERF_'):
            environment['SIMCTL_CHILD_' + key] = value
    environment['SIMCTL_CHILD_FT_PERF_CACHE_ISOLATION'] = 'fresh_install' if args.fresh_install else 'preserved'
    mode_args = ['--full-comparison'] if args.full_comparison else ['--network-probe'] if args.network_probe else ['--compatibility'] if args.compatibility else []
    command('xcrun', 'simctl', 'launch', '--terminate-running-process', args.device, BUNDLE,
            '--config', str(profile_path), '--scenario', args.scenario, '--baseline-rate', str(args.baseline_rate), '--autostart', *mode_args, env=environment)
    budget = profile['workload']['duration_seconds'] + profile['workload']['warmup_seconds'] + 35
    if args.full_comparison:
        cases = 4 * profile['workload']['repetitions']
        budget = cases * budget + (cases - 1) * profile['workload']['cooldown_seconds']
    deadline = time.monotonic() + (55 if args.compatibility or args.network_probe else budget)
    started = time.monotonic(); directory = None; summary = None
    while time.monotonic() < deadline:
        if run_root.exists():
            fresh = set(run_root.iterdir()) - previous
            if fresh:
                directory = sorted(fresh)[-1]
                summary_path = directory / 'summary.json'
                if summary_path.exists():
                    summary = json.loads(summary_path.read_text())
                    if summary.get('status') != 'running':
                        break
        if args.stop_after and directory and time.monotonic()-started >= args.stop_after:
            command('xcrun', 'simctl', 'terminate', args.device, BUNDLE)
            command('xcrun', 'simctl', 'launch', args.device, BUNDLE)
            args.stop_after = None
        time.sleep(.25)
    else:
        raise RuntimeError('Run did not finalize before timeout; inspect app status (invalid configuration or runtime failure)')
    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / directory.name
    shutil.copytree(directory, destination)
    if args.full_comparison:
        report = str(destination / 'report.html') if (destination / 'report.html').exists() else 'Unavailable after interruption; open this comparison in app History to rebuild.'
    else:
        report = command(sys.executable, str(ROOT / 'tools/perf/generate_report.py'), str(destination))
    print(json.dumps({'run_dir': str(destination), 'status': summary['status'], 'report': report}, indent=2))
    return 0 if summary['status'] in ('completed', 'interrupted') else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
