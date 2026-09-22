#!/usr/bin/env python3
"""Shared iOS test entry point. Target selects transport, not test scope."""
import argparse
import json
from pathlib import Path
import subprocess
import os
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from runner_cli import add_common_arguments, normalize
from profile_contract import resolve_profile, validate_capability, write_resolution
SUITES = ('core', 'modules', 'sampling', 'storage', 'privacy')


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(p, default_platform='ios')
    return p


def command(args, profile):
    """Build argv without a shell or changing test semantics for the target."""
    matrix = args.suite is not None or args.full_comparison
    script = 'run_' + args.target + ('_matrix' if matrix else '') + '.py'
    result = [sys.executable, str(ROOT / 'ios/tools' / script), '--profile', str(profile)]
    result += ['--device', args.device or 'booted'] if args.target == 'simulator' or args.device else []
    if args.app:
        result += ['--app', str(args.app.resolve())]
    if args.output:
        result += ['--output', str(args.output.resolve())]
    if matrix:
        result += ['--suite', args.suite or 'core']
        if args.plan_only:
            result += ['--plan-only']
    else:
        if args.full_comparison:
            result += ['--full-comparison']
        elif args.compatibility:
            result += ['--compatibility']
        elif args.network_probe:
            result += ['--network-probe']
        else:
            result += ['--scenario', args.scenario or 'sdk_light']
        result += ['--baseline-rate', str(args.baseline_rate)]
        if args.fresh_install:
            result += ['--fresh-install']
    return result


def main(argv=None):
    p = parser()
    args = normalize(p, p.parse_args(argv))
    if (args.platform, args.framework) != ('ios', 'native'):
        p.error('This adapter supports only --platform ios --framework native')
    if args.suite and args.suite not in SUITES:
        p.error('Native iOS suites: ' + ', '.join(SUITES))
    if args.target == 'device' and not args.plan_only and (not args.device or not args.app):
        p.error('Physical execution requires --device and --app')
    if not 1 <= args.baseline_rate <= 500:
        p.error('--baseline-rate must be 1–500')
    for name, low, high in [('seconds', 1, 1800), ('warmup_seconds', 0, 60), ('repetitions', 1, 20), ('cooldown', 0, 120)]:
        value = getattr(args, name)
        if value is not None and not low <= value <= high:
            p.error(f'--{name} must be {low}–{high}')
    try:
        validate_capability(args)
        profile, evidence = resolve_profile(args)
        if not args.plan_only:
            from profile_contract import validate_native_connection
            validate_native_connection(profile, os.environ)
        if args.target == 'device' and args.mode in ('compare', 'matrix') and profile['workload']['duration_seconds'] < 60:
            p.error('Physical matrix measurements require at least 60 seconds')
        args.output = args.output or ROOT / 'perf-results/ios' / str(uuid.uuid4())
        write_resolution(args.output / 'invocations' / str(uuid.uuid4()), evidence)
        with tempfile.TemporaryDirectory(prefix='ft-perf-profile-') as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps(profile))
            return subprocess.run(command(args, path)).returncode
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        p.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
