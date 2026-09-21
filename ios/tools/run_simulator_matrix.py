#!/usr/bin/env python3
"""Run paired iOS configuration suites on a simulator as functional evidence.

Each invocation reinstalls only com.ft.perftest.ios, backing up its run history.
This scheduler never produces a physical-device acceptance certificate.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]


def verify_result(case, result, output, baseline_id, seen):
    from upload_boundary import require_disposable_storage
    sys.path.insert(0, str(ROOT / 'tools/perf'))
    from generate_report import load_run
    directory = Path(result['run_dir']).resolve()
    if directory.parent != (output / 'runs').resolve():
        raise RuntimeError('Collected case is outside this matrix')
    data = load_run(directory)
    run = data['run']
    require_disposable_storage(run, data['summary'])
    launch = json.loads((directory / 'launch.json').read_text())
    isolation = run.get('isolation_evidence', {})
    if (run.get('run_id') != directory.name or directory.name in seen
            or run.get('cache_isolation') != 'fresh_install'
            or run.get('platform') != 'ios' or run.get('device', {}).get('simulator') is not True
            or run.get('matrix_case_id') != case['matrix_case_id']
            or run.get('scenario') != case['scenario']
            or run.get('config', {}).get('rate_per_second') != case['rate']
            or run.get('baseline_run_id') != baseline_id
            or data['summary'].get('status') != 'completed'):
        raise RuntimeError('Collected evidence does not match this isolated matrix case')
    if (isolation.get('version') != 1 or isolation.get('sdk_initialized_before_run') is not False
            or isolation.get('sdk_database_bytes_before_init') != 0
            or isolation.get('replay_cache_present_before_init') is not False
            or isolation.get('performance_runs_in_process') != 1
            or launch.get('run_id') != directory.name or not launch.get('launch_id')
            or launch.get('launch_id') != isolation.get('launch_id')
            or launch['launch_id'] in seen):
        raise RuntimeError('Missing or reused launch isolation evidence; rebuild the iOS app')
    seen.add(directory.name)
    seen.add(launch['launch_id'])


def suite_profiles(profile, suite):
    variants = {}

    def variant(name, edits):
        value = copy.deepcopy(profile)
        for group, fields in edits.items():
            if group == 'modules':
                value['modules'] = fields
            else:
                value['sdk_config'][group].update(fields)
        variants[name] = value

    if suite == 'core':
        variant('core', {})
    elif suite == 'modules':
        for name, log, rum, trace, replay in [('log', True, False, False, False),
                                             ('rum-trace', False, True, True, False),
                                             ('log-rum-trace', True, True, True, False),
                                             ('full', True, True, True, True)]:
            variant(name, {'modules': dict(log=log, rum=rum, trace=trace, replay=replay)})
    elif suite == 'sampling':
        for percent in (0, 10, 50, 100):
            edits = {group: {'sampleRate': percent} for group in ('FTLoggerConfig', 'FTRumConfig', 'FTTraceConfig', 'FTSessionReplayConfig')}
            edits['FTRumConfig']['sessionOnErrorSampleRate'] = 0
            edits['FTSessionReplayConfig']['sessionReplayOnErrorSampleRate'] = 0
            variant(f'sample-{percent}', edits)
    elif suite == 'storage':
        variant('manual-flush', {'FTSDKConfig': {'autoSync': False}})
        for enabled in (False, True):
            variant(f'compression-{int(enabled)}', {'FTSDKConfig': {'compressIntakeRequests': enabled}})
        for page in (5, 10, 50):
            variant(f'page-{page}', {'FTSDKConfig': {'syncPageSize': page}})
        for sleep in (0, 100, 500):
            variant(f'sleep-{sleep}', {'FTSDKConfig': {'syncSleepTime': sleep}})
        for mib in (30, 50, 100):
            variant(f'db-{mib}m', {'FTSDKConfig': {'enableLimitWithDbSize': True, 'dbCacheLimit': mib*1024*1024}})
        for oldest in (False, True):
            variant(f'discard-{"oldest" if oldest else "new"}', {
                'FTSDKConfig': {'enableLimitWithDbSize': True, 'dbCacheLimit': 30*1024*1024,
                                'dbDiscardType': 'FTDBDiscardOldest' if oldest else 'FTDBDiscard'},
                'FTLoggerConfig': {'logCacheLimitCount': 1000, 'discardType': 'FTDiscardOldest' if oldest else 'FTDiscard'},
                'FTRumConfig': {'rumCacheLimitCount': 10000, 'rumDiscardType': 'FTRUMDiscardOldest' if oldest else 'FTRUMDiscard'},
            })
    elif suite == 'privacy':
        for name, touch, text, image in [('strict', 'Hide', 'MaskAll', 'MaskAll'),
                                        ('inputs', 'Hide', 'MaskAllInputs', 'MaskNonBundledOnly'),
                                        ('synthetic-visible', 'Show', 'MaskSensitiveInputs', 'MaskNone')]:
            variant(name, {'FTSessionReplayConfig': {'touchPrivacy': 'FTTouchPrivacyLevel'+touch,
                                                     'textAndInputPrivacy': 'FTTextAndInputPrivacyLevel'+text,
                                                     'imagePrivacy': 'FTImagePrivacyLevel'+image}})
    else:
        raise ValueError('Unknown configuration suite')
    return variants


def build_cases(profile, repetitions, suite='core'):
    work = profile['workload']
    cases = []
    for name in suite_profiles(profile, suite):
        for repeat in range(1, repetitions + 1):
            # Matching baseline immediately precedes each SDK case, including
            # module variants whose HTTP/log workloads differ from the core.
            for tier in ('light', 'medium'):
                rate = work[f'{tier}_rate_per_second']
                for scenario in ('baseline', f'sdk_{tier}'):
                    prefix = '' if suite == 'core' else name+'-'
                    cases.append({'matrix_case_id': f'{prefix}{tier}-{scenario}-r{repeat}', 'scenario': scenario,
                                  'profile': f'profiles/{name}.json', 'rate': rate, 'repetition': repeat, 'status': 'pending'})
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, default=ROOT / 'ios/configs/native-default.json')
    parser.add_argument('--device', default='booted')
    parser.add_argument('--app', type=Path)
    parser.add_argument('--seconds', type=int, help='Functional smoke duration; does not qualify as performance evidence')
    parser.add_argument('--repetitions', type=int)
    parser.add_argument('--cooldown', type=int)
    parser.add_argument('--plan-only', action='store_true')
    parser.add_argument('--suite', choices=['core', 'modules', 'sampling', 'storage', 'privacy'], default='core')
    parser.add_argument('--output', type=Path, default=ROOT / 'perf-results/ios-matrix')
    args = parser.parse_args()
    profile = json.loads(args.profile.read_text())
    repetitions = args.repetitions if args.repetitions is not None else profile['workload']['repetitions']
    cooldown = args.cooldown if args.cooldown is not None else profile['workload']['cooldown_seconds']
    if not 1 <= repetitions <= 20 or not 0 <= cooldown <= 120 or args.seconds is not None and not 1 <= args.seconds <= 1800:
        parser.error('repetitions: 1–20; cooldown: 0–120; seconds: 1–1800')
    profile['workload']['repetitions'] = repetitions
    profile['workload']['cooldown_seconds'] = cooldown
    if args.seconds is not None:
        profile['workload']['duration_seconds'] = args.seconds
        profile['workload']['warmup_seconds'] = 1
    profiles = suite_profiles(profile, args.suite)
    matrix = {'schema_version': 1, 'platform': 'ios', 'suite': args.suite, 'simulator': True, 'performance_eligible': False,
              'isolation': 'fresh_install',
              'cooldown_seconds': cooldown, 'cases': build_cases(profile, repetitions, args.suite)}
    output = args.output.resolve() / (time.strftime('%Y%m%d-%H%M%S') + '-' + args.suite + '-' + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    (output / 'profiles').mkdir()
    for name, value in profiles.items():
        (output / 'profiles' / (name+'.json')).write_text(json.dumps(value, indent=2) + '\n')
    manifest = output / 'matrix.json'
    manifest.write_text(json.dumps(matrix, indent=2) + '\n')
    if args.plan_only:
        print(manifest); return 0
    from run_simulator import resolve_device
    args.device = resolve_device(args.device)
    matrix['device_id'] = args.device
    baseline = None
    seen = set()
    for index, case in enumerate(matrix['cases']):
        case['status'] = 'running'; manifest.write_text(json.dumps(matrix, indent=2) + '\n')
        command = [sys.executable, str(ROOT / 'ios/tools/run_simulator.py'), '--device', args.device,
                   '--profile', str(output / case['profile']), '--scenario', case['scenario'], '--baseline-rate', str(case['rate']),
                   '--fresh-install', '--output', str(output / 'runs')]
        if args.app:
            command += ['--app', str(args.app.resolve())]
        if args.seconds is not None:
            command += ['--seconds', str(args.seconds)]
        environment = os.environ.copy(); environment['FT_PERF_MATRIX_CASE_ID'] = case['matrix_case_id']
        environment.pop('FT_PERF_BASELINE_RUN_ID', None)
        if case['scenario'] != 'baseline' and baseline:
            environment['FT_PERF_BASELINE_RUN_ID'] = Path(baseline).name
        try:
            result = subprocess.run(command, text=True, capture_output=True, env=environment,
                                    timeout=(args.seconds or profile['workload']['duration_seconds']) + profile['workload']['warmup_seconds'] + 180)
            if result.returncode:
                if result.stdout.strip():
                    pending = json.loads(result.stdout)
                    if pending.get('sdk_storage_retained'):
                        case.update(pending)
                        raise RuntimeError('Workload evidence exported, but SDK delivery is unverified. Original process/storage retained; next case blocked.')
                raise RuntimeError(result.stderr[-1500:] or 'Case failed; next case blocked')
            run = json.loads(result.stdout)
            if run['status'] != 'completed':
                raise RuntimeError(f"Unexpected run status: {run['status']}")
            verify_result(case, run, output, Path(baseline).name if case['scenario'] != 'baseline' else None, seen)
            case.update(run)
            if case['scenario'] == 'baseline':
                baseline = run['run_dir']
            else:
                subprocess.run([sys.executable, str(ROOT / 'tools/perf/generate_report.py'), run['run_dir'], '--baseline', baseline],
                               check=True, stdout=subprocess.DEVNULL, timeout=60)
                case['baseline_run_id'] = Path(baseline).name
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            case['status'] = 'upload_pending' if case.get('sdk_storage_retained') else 'failed'; case['reason'] = str(error)
            manifest.write_text(json.dumps(matrix, indent=2) + '\n')
            print(f'Matrix stopped at {case["matrix_case_id"]}: {error}', file=sys.stderr)
            return 1
        manifest.write_text(json.dumps(matrix, indent=2) + '\n')
        print(f'{index+1}/{len(matrix["cases"])} completed: {case["matrix_case_id"]}', flush=True)
        if index + 1 < len(matrix['cases']):
            time.sleep(cooldown)
    report = subprocess.run([sys.executable, str(ROOT / 'tools/perf/generate_matrix_report.py'),
                             '--matrix', str(manifest), '--output', str(output / 'aggregate')], timeout=60)
    print(manifest)
    return report.returncode


if __name__ == '__main__':
    sys.exit(main())
