#!/usr/bin/env python3
"""Unified iOS entry point. Target selects transport, not test semantics."""
import argparse
import math
from pathlib import Path
import os
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from runner_cli import add_common_arguments, add_ios_arguments, normalize
from profile_contract import resolve_profile, validate_capability, write_resolution

SUITES = ('core', 'modules', 'sampling', 'storage', 'privacy')
DEFAULT_SIMULATOR_APP = ROOT / 'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app'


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
                     'scenario', 'output')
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
        validate_capability(args)
        if args.resume or args.preflight:
            # Recovery reads original checkpoints; never resolve a replacement profile.
            return executor(args)(args, None)
        profile, evidence = resolve_profile(args)
        if not args.plan_only:
            from profile_contract import validate_native_connection
            validate_native_connection(profile, os.environ)
        if args.target == 'device' and args.mode in ('compare', 'matrix') and profile['workload']['duration_seconds'] < 60:
            p.error('Physical matrix measurements require at least 60 seconds')
        args.output = (args.output or ROOT / 'perf-results/ios' / str(uuid.uuid4())).resolve()
        write_resolution(args.output / 'invocations' / str(uuid.uuid4()), evidence)
        args.scenario = args.scenario or 'sdk_light'
        if args.mode == 'compare':
            args.suite = 'core'
        if args.target == 'simulator':
            args.device = args.device or 'booted'
            args.app = args.app or DEFAULT_SIMULATOR_APP
        return executor(args)(args, profile)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        p.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
