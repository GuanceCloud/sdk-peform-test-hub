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


def execute_compare(args, profile, run_case, fixture_context=None, case_factory=None):
    """Matched exploratory cases: fresh processes, settled queues, retained storage."""
    from generate_report import load_run, comparison
    from generate_matrix_report import summarize, render, run_statistics
    if args.fresh_install:
        raise RuntimeError('Preserved comparison cannot delete SDK storage')
    if not args.device or args.device == 'booted':
        raise RuntimeError('Comparison requires one resolved device identifier')
    selected_device = args.device
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / 'matrix.json'
    if manifest.exists():
        raise RuntimeError('Comparison output already contains a matrix; choose a new --output')
    tiers = tuple(getattr(args, 'tiers', None) or ('light', 'medium'))
    cases = (case_factory or paired_cases)(profile['workload'], tiers)
    (output / 'profiles').mkdir(exist_ok=True)
    (output / 'profiles/core.json').write_text(json.dumps(profile, indent=2) + '\n')
    matrix = {'schema_version': 1, 'platform': args.platform, 'suite': 'core', 'tiers': list(tiers),
              'simulator': args.target == 'simulator',
              'device_id': selected_device, 'target': args.target,
              'performance_eligible': False, 'isolation': 'settled_preserved_process_v1',
              'status': 'running', 'cases': cases}
    if getattr(args, 'framework', 'native') == 'cocos':
        matrix.update(platform='cocos', native_platform=args.platform, framework='cocos')
    def save():
        temporary = manifest.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(matrix, indent=2) + '\n')
        temporary.replace(manifest)
    def report():
        paths = [Path(c['run_dir']) for c in cases if c.get('run_dir')]
        links = {c['run_id']: c['baseline_run_id'] for c in cases if c.get('baseline_run_id') and c.get('run_id')}
        summary = summarize(paths, links, allowed_platforms=(matrix['platform'],),
                            acceptance_policy='default')
        if summary['runs']:
            (output / 'matrix_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
            if summary['acceptance_input']:
                (output / 'resolved_acceptance_profile.json').write_text(
                    json.dumps(summary['acceptance_input']['profile'], indent=2) + '\n')
            (output / 'matrix_report.html').write_text(render(summary, paths, lang='zh'))
    save()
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
                    code = run_case(child, profile, source_environment=environment)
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
                data = load_run(directory)
                statistics = run_statistics(data)
                if not statistics['valid']:
                    raise RuntimeError('Invalid measured case: ' + '; '.join(statistics['reasons']))
                run = data['run']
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
                    require_settled_upload(run, data['summary'])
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
