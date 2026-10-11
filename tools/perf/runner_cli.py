"""Shared command vocabulary for native and framework performance runners.

Platform is the operating system; framework is the host integration. Adapters
must reject unsupported combinations instead of substituting another test.
"""
import argparse
from pathlib import Path
from profile_contract import WORKLOAD_OPTIONS, WORKLOAD_RANGES, WORKLOAD_DEFAULTS, SAMPLING_RANGES

MODES = ('single', 'compare', 'matrix', 'compatibility', 'network', 'recover-uploads')


def application_path(value):
    if not value.strip():
        raise argparse.ArgumentTypeError(
            '--app requires a non-empty application path; check the shell variable passed to --app')
    return Path(value)


def add_ios_arguments(parser):
    parser.add_argument('--resume', type=Path, help='Physical launch.json (single) or matrix.json (matrix) checkpoint')
    parser.add_argument('--preflight', action='store_true', help='Read-only physical device/signing check')
    parser.add_argument('--wait-seconds', type=int, help='Physical collection deadline override, 1–7200 seconds')
    parser.add_argument('--stop-after', type=float, help='Simulator single/compatibility/network interruption check after this many seconds')


def add_android_arguments(parser):
    parser.add_argument('--keep-app-open', action='store_true',
                        help='Keep a completed single run visible for inspection; SDK queues must still settle')
    parser.add_argument('--sample-timings', action='store_true',
                        help='Android diagnostic: retain bounded per-sample timing in memory and export after each phase')
    parser.add_argument('--preflight', action='store_true',
                        help='Read-only Android connection, boot and installed test APK check; no test launch')
    parser.add_argument('--recover-uploads', action='store_true',
                        help='Drain retained SDK storage on the selected device without generating measured workload')


def add_cocos_arguments(parser):
    parser.add_argument('--ios-gate', type=Path, help='Optional verified iOS acceptance evidence; absent means exploratory Cocos execution')
    parser.add_argument('--replay', choices=('on', 'off'), help='Replay switch for a single Cocos run')
    parser.add_argument('--wait-seconds', type=int, help='Collection deadline override; execution only')


def add_common_arguments(parser, default_platform=None, default_framework='native', require_target=True):
    parser.add_argument('--platform', choices=('ios', 'android'), default=default_platform,
                        required=default_platform is None, help='Operating system')
    parser.add_argument('--framework', choices=('native', 'cocos', 'unity', 'flutter'), default=default_framework,
                        help=f'Host integration (default: {default_framework}); requires an implemented adapter')
    parser.add_argument('--target', choices=('device', 'simulator'), required=require_target,
                        default=None if require_target else 'device',
                        help='Physical device or virtual device (including Android emulator)')
    parser.add_argument('--device', help='Device identifier; interpreted by the selected platform adapter')
    parser.add_argument('--app', type=application_path, help='Built application artifact for this platform/framework/target')
    parser.add_argument('--mode', choices=MODES,
                        help='single: one workload; compare: SDK off/on; matrix: suite variants; compatibility/network: functional checks')
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--suite', help='Configuration suite for matrix mode; supported values depend on the adapter')
    parser.add_argument('--tiers', nargs='+', choices=('light', 'medium'),
                        help='Workload tiers for compare; also supported by Cocos matrix (default: both)')
    parser.add_argument('--compare-replay', action='store_true',
                        help='Native/Cocos compare: baseline, SDK Replay off and SDK Replay on per tier/repetition')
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
    parser.add_argument('--pending-upload-policy', choices=('wait', 'fail', 'force'),
                        help='Previous uploads: wait and recover (default), fail immediately, or force marked exploratory continuation')
    parser.add_argument('--fresh-install', action='store_true',
                        help='Back up history and reinstall before launch; matrix mode does this per case')
    parser.add_argument('--plan-only', action='store_true', help='Generate a matrix plan without device access')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--run-id', help='Original run ID for upload-only recovery')
    for option in ('soft', 'step', 'hard', 'sample', 'empty'):
        suffix = 'samples' if option == 'empty' else 'seconds'
        parser.add_argument(f'--upload-{option}-{suffix}', type=int,
                            help=f'Upload drain {option} {suffix.replace("_", " ")} override')
    legacy = parser.add_mutually_exclusive_group()
    legacy.add_argument('--full-comparison', action='store_true', help=argparse.SUPPRESS)
    legacy.add_argument('--compatibility', action='store_true', help=argparse.SUPPRESS)
    legacy.add_argument('--network-probe', action='store_true', help=argparse.SUPPRESS)


def normalize(parser, args):
    if getattr(args, '_normalized', False):
        return args
    args.baseline_rate_explicit = args.baseline_rate is not None
    legacy_mode = ('compare' if args.full_comparison else 'compatibility' if args.compatibility
                   else 'network' if args.network_probe else None)
    if legacy_mode and args.mode and legacy_mode != args.mode:
        parser.error('Legacy mode flag conflicts with --mode')
    args.mode = args.mode or legacy_mode or ('matrix' if args.suite else 'single')
    if getattr(args, 'recover_uploads', False):
        if args.mode != 'single':
            parser.error('--recover-uploads conflicts with --mode')
        args.mode = 'recover-uploads'
    if args.mode == 'recover-uploads':
        if args.pending_upload_policy is not None:
            parser.error('--pending-upload-policy applies to new tests, not upload-only recovery')
        if not args.run_id:
            parser.error('--mode recover-uploads requires --run-id')
        if args.scenario or args.suite or args.fresh_install or args.plan_only:
            parser.error('Upload recovery cannot select a new workload, suite or installation')
        args.recover_uploads = True
    elif args.run_id:
        parser.error('--run-id requires --mode recover-uploads')
    if args.suite and args.mode != 'matrix':
        parser.error('--suite requires --mode matrix')
    if args.compare_replay and (args.mode != 'compare' or args.framework not in ('native', 'cocos')
                               or args.fresh_install or getattr(args, 'preflight', False)):
        parser.error('--compare-replay requires native or Cocos compare with preserved storage, without preflight')
    if args.tiers:
        if args.mode not in ('compare', 'matrix'):
            parser.error('--tiers requires --mode compare or Cocos matrix')
        if args.mode == 'matrix' and args.framework != 'cocos':
            parser.error('--tiers in matrix mode requires --framework cocos')
        if len(args.tiers) != len(set(args.tiers)):
            parser.error('--tiers must not repeat a tier')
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
    if args.mode in ('compatibility', 'network') and args.pending_upload_policy is not None:
        parser.error('--pending-upload-policy applies only to performance modes')
    if args.mode in ('compatibility', 'network') and any(getattr(args, key) is not None for key in
            ('seconds', 'warmup_seconds', 'light_rate', 'medium_rate', 'threads')):
        parser.error('Workload duration/rate/thread overrides apply only to performance modes')
    if args.mode == 'recover-uploads' and any(getattr(args, key) is not None for key in
            ('seconds', 'warmup_seconds', 'cooldown', 'repetitions', 'light_rate',
             'medium_rate', 'threads', 'log_sample_rate', 'trace_sample_rate')):
        parser.error('Upload recovery uses the original run configuration')
    if args.baseline_rate is None:
        args.baseline_rate = WORKLOAD_DEFAULTS['baseline_rate_per_second']
    args.full_comparison = args.mode == 'compare'
    args.compatibility = args.mode == 'compatibility'
    args.network_probe = args.mode == 'network'
    ranges = [(option, *WORKLOAD_RANGES[key]) for option, key in WORKLOAD_OPTIONS.items()]
    for name, field in (('log_sample_rate', 'log_percent'), ('trace_sample_rate', 'trace_percent')):
        ranges.append((name, *SAMPLING_RANGES[field]))
    for name, low, high in ranges:
        value = getattr(args, name)
        if value is not None and not low <= value <= high:
            parser.error(f'{name}: expected {low}–{high}')
    args._normalized = True
    return args


def apply_workload_overrides(args, workload):
    for option, key in WORKLOAD_OPTIONS.items():
        if option == 'baseline_rate':
            continue
        value = getattr(args, option)
        if value is not None:
            workload[key] = value


def validate_workload(workload):
    # Check profiles too, before installing/launching. Native apps must not receive
    # values that they would silently clamp or reject after a host-side install.
    for key, (low, high) in WORKLOAD_RANGES.items():
        if key == 'baseline_rate_per_second':
            continue
        value = workload[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{key}: expected integer {low}–{high}')
