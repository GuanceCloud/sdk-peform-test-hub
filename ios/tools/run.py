#!/usr/bin/env python3
"""Shared iOS test entry point. Target selects transport, not test scope."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from runner_cli import add_common_arguments, normalize, apply_workload_overrides, validate_workload
SUITES = ('core', 'modules', 'sampling', 'storage', 'privacy')


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(p, default_platform='ios')
    p.set_defaults(profile=ROOT / 'ios/configs/native-default.json')
    return p


def command(args, profile):
    """Build argv without a shell or changing test semantics for the target."""
    matrix = args.suite is not None
    script = 'run_' + args.target + ('_matrix' if matrix else '') + '.py'
    result = [sys.executable, str(ROOT / 'ios/tools' / script), '--profile', str(profile)]
    result += ['--device', args.device or 'booted'] if args.target == 'simulator' or args.device else []
    if args.app:
        result += ['--app', str(args.app.resolve())]
    if args.output:
        result += ['--output', str(args.output.resolve())]
    if matrix:
        result += ['--suite', args.suite]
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
        profile = json.loads(args.profile.read_text())
        apply_workload_overrides(args, profile['workload'])
        validate_workload(profile['workload'])
        for name, group in [('log_sample_rate', 'FTLoggerConfig'), ('trace_sample_rate', 'FTTraceConfig')]:
            if getattr(args, name) is not None:
                profile['sdk_config'][group]['sampleRate'] = getattr(args, name)
        # Apply overrides identically to both targets; preserve configured warmup.
        from run_device import reject_unknown_fields
        from validate_configs import validate
        reject_unknown_fields(profile, json.loads((ROOT / 'ios/configs/native-default.json').read_text()))
        validate(profile)
        if profile.get('platform') != 'ios':
            p.error('Expected an iOS profile')
        if args.target == 'device' and args.suite and profile['workload']['duration_seconds'] < 60:
            p.error('Physical matrix measurements require at least 60 seconds')
        with tempfile.TemporaryDirectory(prefix='ft-perf-profile-') as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps(profile))
            return subprocess.run(command(args, path)).returncode
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        p.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
