"""Shared exploratory comparison with explicit same-load and Replay links."""
import copy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import http_fixture
from upload_settlement import require_settled_upload
from pending_uploads import CARRYOVER_REASON, require_closed_workload, require_finished_workload


def paired_cases(work, tiers=('light', 'medium')):
    return [{'matrix_case_id': f'{tier}-{scenario}-r{repeat}', 'scenario': scenario,
             'profile': 'profiles/core.json', 'rate': work[tier + '_rate_per_second'],
             'repetition': repeat, 'status': 'pending'}
            for repeat in range(1, work['repetitions'] + 1)
            for tier in tiers for scenario in ('baseline', 'sdk_' + tier)]


def cocos_cases(work, tiers=('light', 'medium')):
    return [{'matrix_case_id': f'{tier}-{variant}-r{repeat}',
             'scenario': 'baseline' if variant == 'baseline' else 'sdk_' + tier,
             'replay_enabled': variant == 'replay', 'profile': 'profiles/core.json',
             'rate': work[tier + '_rate_per_second'], 'repetition': repeat, 'status': 'pending'}
            for repeat in range(1, work['repetitions'] + 1)
            for tier in tiers for variant in ('baseline', 'sdk', 'replay')]


def native_replay_cases(work, tiers=('light', 'medium')):
    return [{'matrix_case_id': f'{tier}-{variant}-r{repeat}',
             'variant_id': variant,
             'scenario': 'baseline' if variant == 'baseline' else 'sdk_' + tier,
             'replay_enabled': variant == 'replay-on',
             'profile': 'profiles/replay-on.json' if variant == 'replay-on' else 'profiles/replay-off.json',
             'rate': work[tier + '_rate_per_second'], 'repetition': repeat, 'status': 'pending'}
            for repeat in range(1, work['repetitions'] + 1)
            for tier in tiers for variant in ('baseline', 'replay-off', 'replay-on')]


def matrix_cases(profiles, tiers=('light', 'medium')):
    """Pair every suite variant with its own baseline in each repeat and tier."""
    cases = []
    for name, profile in profiles.items():
        for case in paired_cases(profile['workload'], tiers):
            prefix = '' if name == 'core' else name + '-'
            case.update(matrix_case_id=prefix + case['matrix_case_id'], variant_id=name,
                        case_id=prefix + case['matrix_case_id'].rsplit('-r', 1)[0],
                        case_version=1, profile=f'profiles/{name}.json')
            case['baseline_case_id'] = (None if case['scenario'] == 'baseline'
                                       else cases[-1]['matrix_case_id'])
            cases.append(case)
    return cases


def matrix_resolution(args, profile, case):
    """Retain original request evidence and record each generated suite override."""
    from profile_contract import canonical_from_legacy, leaves
    evidence = copy.deepcopy(args.resolution)
    resolved = evidence['resolved_config']
    variant = canonical_from_legacy(profile, args.platform, args.framework)
    for group in ('workload', 'sampling', 'extensions'):
        before, after = leaves({group: resolved[group]}), leaves({group: variant[group]})
        for field, value in after.items():
            if value != before.get(field):
                evidence['config_sources'][field] = 'suite_variant'
        resolved[group] = variant[group]
    for field in getattr(args, 'suite_fields', {}).get(case['variant_id'], ()):
        evidence['config_sources'][field] = 'suite_variant'
    resolved['workload']['baseline_rate_per_second'] = case['rate']
    evidence['config_sources']['workload.baseline_rate_per_second'] = 'suite_case_rate'
    evidence['invocation'].update(mode='single', parent_mode='matrix', scenario=case['scenario'],
                                  suite=args.suite, variant_id=case['variant_id'],
                                  matrix_case_id=case['matrix_case_id'], repetition=case['repetition'])
    return evidence


def execute_compare(args, profile, run_case, fixture_context=None, case_factory=None,
                    profile_variants=None, validate_case=None, recover_case=None):
    """Matched exploratory cases: fresh processes, settled queues, retained storage."""
    from generate_report import load_run, comparison
    from generate_matrix_report import summarize, render, run_statistics
    plan_only = getattr(args, 'plan_only', False)
    if args.fresh_install:
        raise RuntimeError('Preserved comparison cannot delete SDK storage')
    if not plan_only and (not args.device or args.device == 'booted'):
        raise RuntimeError('Comparison requires one resolved device identifier')
    if profile_variants is not None and (args.mode != 'matrix' or not profile_variants):
        raise ValueError('Suite variants require a nonempty matrix')
    # Cocos already schedules its baseline/SDK/Replay cases through cocos_cases.
    # Its explicit flag retains that contract and does not use native module profiles.
    compare_replay = getattr(args, 'compare_replay', False) and getattr(args, 'framework', 'native') == 'native'
    if compare_replay and (args.framework != 'native' or not profile['modules']['rum']):
        raise RuntimeError('Native Replay comparison requires RUM enabled')
    selected_device = args.device
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / 'matrix.json'
    if manifest.exists():
        raise RuntimeError('Comparison output already contains a matrix; choose a new --output')
    tiers = tuple(getattr(args, 'tiers', None) or ('light', 'medium'))
    cases = (matrix_cases(profile_variants, tiers) if profile_variants is not None else
             (case_factory or (native_replay_cases if compare_replay else paired_cases))(profile['workload'], tiers))
    (output / 'profiles').mkdir(exist_ok=True)
    profiles = ({f'profiles/{name}.json': value for name, value in profile_variants.items()}
                if profile_variants is not None else {'profiles/core.json': profile})
    if compare_replay:
        for name, enabled in (('replay-off', False), ('replay-on', True)):
            variant = copy.deepcopy(profile)
            variant['modules']['replay'] = enabled
            filename = f'profiles/{name}.json'
            profiles[filename] = variant
    for filename, value in profiles.items():
        (output / filename).write_text(json.dumps(value, indent=2) + '\n')
    matrix = {'schema_version': 1, 'platform': args.platform,
              'suite': args.suite if profile_variants is not None else 'core', 'tiers': list(tiers),
              'simulator': args.target == 'simulator',
              'device_id': selected_device, 'target': args.target,
              'performance_eligible': False, 'isolation': 'settled_preserved_process_v1',
              'status': 'planned' if plan_only else 'running', 'cases': cases}
    if profile_variants is not None:
        matrix.update(framework=args.framework, cooldown_seconds=profile['workload']['cooldown_seconds'],
                      suite_version=1, case_order='variant_repeat_tier_baseline_sdk')
        if getattr(args, 'resolution', None):
            from profile_contract import write_resolution
            write_resolution(output, args.resolution)
    if compare_replay:
        matrix['comparison_variants'] = ['baseline', 'replay-off', 'replay-on']
    if getattr(args, 'framework', 'native') == 'cocos':
        matrix.update(platform='cocos', native_platform=args.platform, framework='cocos')
    def save():
        temporary = manifest.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(matrix, indent=2) + '\n')
        temporary.replace(manifest)
    def report():
        paths = [Path(c['run_dir']) for c in cases if c.get('run_dir')
                 and (profile_variants is None or c['status'] == 'completed')]
        links = {c['run_id']: {key: c[key] for key in ('baseline_run_id', 'replay_control_run_id') if c.get(key)}
                 for c in cases if c.get('baseline_run_id') and c.get('run_id')}
        excluded = ([{'path': str(manifest), 'run_id': c.get('run_id'),
                      'matrix_case_id': c['matrix_case_id'], 'matrix_order': index,
                      'case_status': c['status'], 'reason': c.get('reason', 'Case not executed')}
                     for index, c in enumerate(cases) if c['status'] != 'completed']
                    if profile_variants is not None else [])
        summary = summarize(paths, links, allowed_platforms=(matrix['platform'],),
                            acceptance_policy='default', planned_excluded=excluded)
        if summary['runs']:
            (output / 'matrix_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
            if summary['acceptance_input']:
                (output / 'resolved_acceptance_profile.json').write_text(
                    json.dumps(summary['acceptance_input']['profile'], indent=2) + '\n')
            (output / 'matrix_report.html').write_text(render(summary, paths, lang='zh'))
    save()
    if plan_only:
        print(manifest)
        return 0
    baseline = None
    replay_control = None
    seen = set()
    build_identity = None
    with (fixture_context or http_fixture.workload_fixture)(output / 'http-workload.jsonl') as fixture:
        for index, case in enumerate(cases):
            child = copy.copy(args)
            child.device = selected_device
            child.mode = 'single'
            child.scenario = case['scenario']
            child.baseline_rate = case['rate']
            if 'replay_enabled' in case:
                child.replay = case['replay_enabled']
            case_profile = profiles[case['profile']]
            if profile_variants is not None and getattr(args, 'resolution', None):
                child.resolution = matrix_resolution(args, case_profile, case)
            if compare_replay and getattr(args, 'resolution', None):
                child.resolution = copy.deepcopy(args.resolution)
                child.resolution['resolved_config']['extensions'][args.platform]['modules']['replay'] = case['replay_enabled']
                child.resolution['config_sources'][f'extensions.{args.platform}.modules.replay'] = 'comparison_variant'
                child.resolution['invocation'].update(mode='single', scenario=child.scenario,
                                                     variant_id=case['variant_id'])
            child.output = output / 'runs'
            environment = {**os.environ, **fixture, 'FT_PERF_MATRIX_CASE_ID': case['matrix_case_id']}
            environment.pop('FT_PERF_BASELINE_RUN_ID', None)
            environment.pop('FT_PERF_REPLAY_CONTROL_RUN_ID', None)
            if case['scenario'] != 'baseline':
                case['baseline_run_id'] = baseline['run']['run_id']
                environment['FT_PERF_BASELINE_RUN_ID'] = case['baseline_run_id']
                if case.get('replay_enabled'):
                    case['replay_control_run_id'] = replay_control['run']['run_id']
                    environment['FT_PERF_REPLAY_CONTROL_RUN_ID'] = case['replay_control_run_id']
            case['status'] = 'running'
            case['device_id'] = selected_device
            save()
            print(f'{index + 1}/{len(cases)} running: {case["matrix_case_id"]}', flush=True)
            try:
                captured = io.StringIO()
                with redirect_stdout(captured):
                    code = run_case(child, case_profile, source_environment=environment)
                result = json.loads(captured.getvalue())
                case.update(result)
                pending_completed = (result.get('workload_status') == 'completed'
                    and (result.get('upload_completion') or {}).get('next_round_blocked') is True
                    and getattr(args, 'pending_upload_policy', 'fail') != 'fail')
                if code and not pending_completed:
                    boundary = result.get('upload_completion') or {}
                    raise RuntimeError(result.get('reason') or boundary.get('reason')
                                       or 'Case failed before comparison; inspect its retained run evidence')
                directory = Path(result['run_dir']).resolve()
                if not directory.is_relative_to((output / 'runs').resolve()):
                    raise RuntimeError('Collected case is outside this comparison')
                if (pending_completed and recover_case is not None
                        and (getattr(args, 'pending_upload_policy', None) or 'wait') == 'wait'):
                    case['delivery_status'] = 'pending'
                    from pending_uploads import recovery_arguments
                    from upload_settlement import attach_recovery_evidence
                    recovery_args = recovery_arguments(child, result['run_id'])
                    recovery_args.output = output / 'upload-recovery' / case['matrix_case_id']
                    print(f'Upload settlement: {case["matrix_case_id"]}', flush=True)
                    recovered = io.StringIO()
                    with redirect_stdout(recovered):
                        recovery_code = recover_case(recovery_args)
                    recovery = json.loads(recovered.getvalue())
                    # Keep a failed attempt too, before deciding whether another
                    # case may start. Original summaries and metrics stay intact.
                    attach_recovery_evidence(directory, Path(recovery['evidence']))
                    case['upload_recovery_evidence'] = recovery['evidence']
                    if recovery_code or recovery.get('settled') is not True:
                        raise RuntimeError('Upload recovery did not settle; storage and evidence retained')
                    case['local_upload_settlement'] = 'recovered'
                data = load_run(directory)
                statistics = run_statistics(data)
                if not statistics['valid']:
                    reason = 'Invalid measured case: ' + '; '.join(statistics['reasons'])
                    stop_reason = data.get('summary', {}).get('stop_reason')
                    if isinstance(stop_reason, str) and stop_reason:
                        reason += '; host stop_reason=' + stop_reason
                        if stop_reason == 'background':
                            reason += '; keep the test app foreground and the device unlocked throughout the run'
                    complete = [row for row in data['stress'] if row.get('phase') == 'complete']
                    if len(complete) == 1:
                        counts = {key: complete[0][key] for key in ('http_failure_count', 'error_count')
                                  if isinstance(complete[0].get(key), int)
                                  and not isinstance(complete[0][key], bool) and complete[0][key] >= 0}
                        if any(counts.values()):
                            details = directory / 'workload-failures.jsonl'
                            case['workload_failures'] = {**counts, 'details_file': str(details) if details.is_file() else None}
                            reason += '; measured ' + ', '.join(f'{key}={value}' for key, value in counts.items())
                            reason += ('; details: ' + str(details) if details.is_file()
                                       else '; per-request details unavailable in this host build')
                    raise RuntimeError(reason)
                run = data['run']
                if validate_case is not None:
                    validate_case(run, case_profile)
                case['run_id'] = run['run_id']
                if not run.get('build_identity'):
                    raise RuntimeError('Case has no recorded build identity')
                if build_identity is None:
                    build_identity = run['build_identity']
                    matrix['build_identity'] = build_identity
                if run['build_identity'] != build_identity or child.device != selected_device:
                    raise RuntimeError('Device or app build changed during this comparison')
                if ((code and not pending_completed) or run['run_id'] in seen or run.get('matrix_case_id') != case['matrix_case_id']
                        or run.get('scenario') != case['scenario']
                        or run.get('config', {}).get('rate_per_second') != case['rate']
                        or run.get('baseline_run_id') != case.get('baseline_run_id')
                        or run.get('replay_control_run_id') != case.get('replay_control_run_id')
                        or ('replay_enabled' in case and bool(run.get('config', {}).get('enable_session_replay')) != case['replay_enabled'])):
                    raise RuntimeError('Case failed or collected evidence differs from the planned case')
                try:
                    from upload_settlement import read_recovery_attempts
                    require_settled_upload(run, data['summary'], read_recovery_attempts(directory))
                except RuntimeError:
                    if getattr(args, 'pending_upload_policy', 'fail') == 'fail':
                        raise
                    require_finished_workload(run, data['summary'])
                    if getattr(args, 'pending_upload_policy', None) == 'force':
                        require_closed_workload(run, data['summary'])
                    case['delivery_status'] = 'pending'
                seen.add(run['run_id'])
                if case['scenario'] == 'baseline':
                    baseline = data
                    replay_control = None
                else:
                    pairing = comparison(data, baseline)
                    if not pairing['eligible'] and pairing['reasons'] != [CARRYOVER_REASON]:
                        raise RuntimeError('Baseline pairing rejected: ' + '; '.join(pairing['reasons']))
                    if case.get('replay_enabled'):
                        pairing = comparison(data, replay_control, kind='replay_increment')
                        if not pairing['eligible'] and pairing['reasons'] != [CARRYOVER_REASON]:
                            raise RuntimeError('Replay pairing rejected: ' + '; '.join(pairing['reasons']))
                    else:
                        replay_control = data
                case['status'] = 'completed'
                save()
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
                state = ('upload_pending' if case.get('workload_status') == 'completed'
                         and case.get('delivery_status') == 'pending' else 'failed')
                case.update(status=state, reason=str(error))
                matrix['status'] = 'failed'
                save()
                report()
                print(f'Comparison stopped: {error}. Storage retained; see {manifest}', file=sys.stderr)
                return 1
            except (KeyboardInterrupt, SystemExit):
                case.update(status='interrupted', reason='Host interrupted; collect/recover this device before retrying')
                matrix['status'] = 'interrupted'
                save()
                report()
                raise
            if index + 1 < len(cases):
                time.sleep(profile['workload']['cooldown_seconds'])
    matrix['status'] = 'completed'
    save()
    report()
    print(json.dumps({'matrix': str(manifest), 'report': str(output / 'matrix_report.html'),
                      'status': 'completed', 'scope': 'exploratory matched workload differences'}, indent=2))
    return 0
