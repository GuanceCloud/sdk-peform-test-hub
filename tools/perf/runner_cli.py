"""Shared command vocabulary for native and framework performance runners.

Platform is the operating system; framework is the host integration. Adapters
must reject unsupported combinations instead of substituting another test.
"""
import argparse
from pathlib import Path

MODES = ('single', 'compare', 'matrix', 'compatibility', 'network')


def add_common_arguments(parser, default_platform=None):
    parser.add_argument('--platform', choices=('ios', 'android'), default=default_platform,
                        required=default_platform is None, help='Operating system')
    parser.add_argument('--framework', choices=('native', 'cocos', 'unity', 'flutter'), default='native',
                        help='Host integration (default: native); requires an implemented adapter')
    parser.add_argument('--target', choices=('device', 'simulator'), required=True,
                        help='Physical device or virtual device (including Android emulator)')
    parser.add_argument('--device', help='Device identifier; interpreted by the selected platform adapter')
    parser.add_argument('--app', type=Path, help='Built application artifact for this platform/framework/target')
    parser.add_argument('--mode', choices=MODES,
                        help='single: one workload; compare: SDK off/on; matrix: suite variants; compatibility/network: functional checks')
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--suite', help='Configuration suite for matrix mode; supported values depend on the adapter')
    parser.add_argument('--scenario', choices=('baseline', 'sdk_light', 'sdk_medium'),
                        help='Workload for single mode')
    parser.add_argument('--duration-seconds', '--seconds', dest='seconds', type=int,
                        help='Measured seconds per case (legacy alias: --seconds)')
    parser.add_argument('--warmup-seconds', type=int, help='Warmup seconds per case')
    parser.add_argument('--cooldown-seconds', '--cooldown', dest='cooldown', type=int,
                        help='Gap between cases in compare/matrix mode')
    parser.add_argument('--repetitions', type=int, help='Repeat each compare/matrix configuration this many times')
    parser.add_argument('--baseline-rate', type=int, help='Target samples/second for a single baseline (default: 20)')
    parser.add_argument('--light-rate', type=int, help='Light workload: samples per second across all producer threads')
    parser.add_argument('--medium-rate', type=int, help='Medium workload: samples per second across all producer threads')
    parser.add_argument('--threads', type=int, help='Producer thread count, 1–8')
    parser.add_argument('--log-sample-rate', type=int, help='Log sampling percentage, integer 0–100 on every platform')
    parser.add_argument('--trace-sample-rate', type=int, help='Trace sampling percentage, integer 0–100 on every platform')
    parser.add_argument('--fresh-install', action='store_true',
                        help='Back up history and reinstall before launch; matrix mode does this per case')
    parser.add_argument('--plan-only', action='store_true', help='Generate a matrix plan without device access')
    parser.add_argument('--output', type=Path)
    legacy = parser.add_mutually_exclusive_group()
    legacy.add_argument('--full-comparison', action='store_true', help=argparse.SUPPRESS)
    legacy.add_argument('--compatibility', action='store_true', help=argparse.SUPPRESS)
    legacy.add_argument('--network-probe', action='store_true', help=argparse.SUPPRESS)


def normalize(parser, args):
    legacy_mode = ('compare' if args.full_comparison else 'compatibility' if args.compatibility
                   else 'network' if args.network_probe else None)
    if legacy_mode and args.mode and legacy_mode != args.mode:
        parser.error('Legacy mode flag conflicts with --mode')
    args.mode = args.mode or legacy_mode or ('matrix' if args.suite else 'single')
    if args.suite and args.mode != 'matrix':
        parser.error('--suite requires --mode matrix')
    if args.scenario and args.mode != 'single':
        parser.error('--scenario requires --mode single')
    if args.mode == 'matrix' and not args.suite:
        args.suite = 'core'
    if args.plan_only and args.mode != 'matrix':
        parser.error('--plan-only requires --mode matrix')
    if (args.repetitions is not None or args.cooldown is not None) and args.mode not in ('compare', 'matrix'):
        parser.error('--repetitions and --cooldown-seconds require compare or matrix mode')
    if args.baseline_rate is not None and (args.mode != 'single' or args.scenario != 'baseline'):
        parser.error('--baseline-rate requires --mode single --scenario baseline')
    if args.mode in ('compatibility', 'network') and any(getattr(args, key) is not None for key in
            ('seconds', 'warmup_seconds', 'light_rate', 'medium_rate', 'threads')):
        parser.error('Workload duration/rate/thread overrides apply only to performance modes')
    if args.baseline_rate is None:
        args.baseline_rate = 20
    args.full_comparison = args.mode == 'compare'
    args.compatibility = args.mode == 'compatibility'
    args.network_probe = args.mode == 'network'
    for name, low, high in [('seconds', 1, 1800), ('warmup_seconds', 0, 60), ('cooldown', 0, 120),
                          ('repetitions', 1, 20), ('baseline_rate', 1, 500), ('light_rate', 1, 500),
                          ('medium_rate', 1, 500), ('threads', 1, 8), ('log_sample_rate', 0, 100),
                          ('trace_sample_rate', 0, 100)]:
        value = getattr(args, name)
        if value is not None and not low <= value <= high:
            parser.error(f'{name}: expected {low}–{high}')
    return args


def apply_workload_overrides(args, workload):
    for option, key in [('seconds', 'duration_seconds'), ('warmup_seconds', 'warmup_seconds'),
                        ('cooldown', 'cooldown_seconds'), ('repetitions', 'repetitions'),
                        ('light_rate', 'light_rate_per_second'), ('medium_rate', 'medium_rate_per_second'),
                        ('threads', 'thread_count')]:
        value = getattr(args, option)
        if value is not None:
            workload[key] = value


def validate_workload(workload):
    # Check profiles too, before installing/launching. Native apps must not receive
    # values that they would silently clamp or reject after a host-side install.
    for key, low, high in [('duration_seconds', 1, 1800), ('warmup_seconds', 0, 60),
                          ('cooldown_seconds', 0, 120), ('repetitions', 1, 20),
                          ('light_rate_per_second', 1, 500), ('medium_rate_per_second', 1, 500),
                          ('thread_count', 1, 8)]:
        value = workload[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{key}: expected integer {low}–{high}')
