"""Same-device Cocos scheduling using synthetic artifacts, never a device."""
from contextlib import nullcontext, redirect_stdout
import argparse
import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from preserved_compare import cocos_cases, execute_compare
from profile_contract import resolve_profile
from runner_cli import add_common_arguments, normalize
import test_matrix_report
import test_ios_upload_boundary
from upload_settlement import require_settled_upload


class CocosCompareTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_matrix_report.MatrixReportTests(); self.fixture.setUp()
        self.output = self.fixture.root / 'comparison'
        self.calls = []; self.pending = None
        self.profile = {'workload': {'light_rate_per_second': 20, 'medium_rate_per_second': 80,
                                    'repetitions': 1, 'cooldown_seconds': 0}}

    def tearDown(self):
        self.fixture.tearDown()

    def case(self, args, profile, source_environment):
        index = len(self.calls); identifier = 'case-' + str(index)
        self.calls.append((args.scenario, args.baseline_rate, args.replay, source_environment))
        self.fixture.root = args.output; args.output.mkdir(parents=True, exist_ok=True)
        def edit(run):
            run.update(scenario=args.scenario, matrix_case_id=source_environment['FT_PERF_MATRIX_CASE_ID'],
                       baseline_run_id=source_environment.get('FT_PERF_BASELINE_RUN_ID'),
                       replay_control_run_id=source_environment.get('FT_PERF_REPLAY_CONTROL_RUN_ID'))
            run.update(sdk_versions={'core': 'fixture'}, execution_policy='exploratory_preserved_storage_v1', acceptance_gate='pending')
            run['requested_config']['workload'] = profile['workload'].copy()
            run['effective_config'] = {'sdk': {'rum': {'sampleRate': 1}, **({'replay': {'captureFps': 1}} if args.replay else {})}}
            run['config'].update(rate_per_second=args.baseline_rate, enable_session_replay=args.replay)
            run['requested_config']['replay_enabled'] = args.replay
        directory = self.fixture.run_fixture(identifier, changes=edit)
        summary = test_ios_upload_boundary.UploadBoundaryTests().settled_sdk()
        summary['run_id'] = summary['upload_completion']['run_id'] = identifier
        if args.scenario == 'baseline': summary['upload_completion']['status'] = 'not_required'
        if index == self.pending:
            summary.update(status='upload_pending', workload_status='completed')
            summary['upload_completion'].update(status='timeout', next_round_blocked=True)
        (directory / 'summary.json').write_text(json.dumps(summary))
        print(json.dumps({'run_dir': str(directory), 'run_id': identifier,
                          'workload_status': summary.get('workload_status', 'completed'),
                          'upload_completion': summary['upload_completion']}))
        return 0

    def execute(self, tiers=None, compare_replay=False, resolution=None,
                recover_case=None, pending_policy=None, run_case=None):
        args = SimpleNamespace(fresh_install=False, device='existing-device', platform='ios',
                               framework='cocos', target='simulator', output=self.output, tiers=tiers,
                               compare_replay=compare_replay, resolution=resolution)
        if pending_policy is not None:
            args.pending_upload_policy = pending_policy
        with redirect_stdout(io.StringIO()), patch('sys.stderr', new_callable=io.StringIO):
            return execute_compare(args, self.profile, run_case or self.case, lambda path: nullcontext({}), cocos_cases,
                                   recover_case=recover_case)

    def test_initial_baseline_marker_keeps_three_groups_and_full_metric_repetitions(self):
        from generate_report import load_run
        from generate_word_report import build_analysis
        self.profile['workload'].update(repetitions=3, duration_seconds=60, warmup_seconds=0)
        originals = {}
        def recorded_case(args, profile, source_environment):
            launch_id = f'launch-{len(self.calls)}'
            previous = f'case-{len(self.calls) - 1}' if self.calls else None
            args.output = args.output / launch_id / 'runs'
            captured = io.StringIO()
            with redirect_stdout(captured): code = self.case(args, profile, source_environment)
            result = json.loads(captured.getvalue())
            path = Path(result['run_dir']); run = json.loads((path / 'run.json').read_text())
            boundary = {'version': 1, 'policy': 'settled_preserved_process_v1',
                        'launch_id': launch_id, 'previous_run_id': previous,
                        'history_settled': True, 'sdk_storage_retained': True}
            run.update(schema_version=3, host_launch_id=launch_id, process_boundary=boundary,
                       cache_isolation='fresh_install' if previous is None else 'preserved',
                       isolation_evidence={'version': 1, 'launch_id': launch_id,
                           'sdk_initialized_before_run': False, 'performance_runs_in_process': 1})
            run['config']['duration_seconds'] = 60
            (path / 'run.json').write_text(json.dumps(run))
            event = json.loads((path / 'stress.jsonl').read_text())
            event.update(duration_ms=60000, value=args.baseline_rate * 60,
                         sample_completed_count=args.baseline_rate * 60)
            (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
            resource = json.loads((path / 'resource_samples.jsonl').read_text())
            resource['sample_interval_ms'] = 60000
            (path / 'resource_samples.jsonl').write_text(json.dumps(resource) + '\n')
            frame = json.loads((path / 'frame_samples.jsonl').read_text())
            frame.update(foreground_duration_ms=60000, frame_count=3600,
                         frame_times_ms=[1000 / 60] * 3600)
            (path / 'frame_samples.jsonl').write_text(json.dumps(frame) + '\n')
            (path.parent.parent / 'launch.json').write_text(json.dumps({
                'framework': 'cocos', 'platform': 'ios', 'native_platform': 'ios', 'target': 'simulator',
                'mode': 'single', 'scenario': args.scenario, 'launch_id': launch_id,
                'run_dir': str(path), 'process_boundary': boundary}))
            originals.update({file: file.read_bytes() for file in path.iterdir() if file.is_file()})
            print(json.dumps(result)); return code
        self.assertEqual(self.execute(['medium'], compare_replay=True, run_case=recorded_case), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertEqual(len(matrix['cases']), 9)
        self.assertEqual(len(summary['groups']), 3)
        self.assertEqual([g['valid_repetitions'] for g in summary['groups']], [3, 3, 3])
        self.assertEqual({g['conditions']['cache_isolation'] for g in summary['groups']}, {'preserved'})
        self.assertTrue(all(row['valid_count'] == 3 and row['verdict'] == 'pass'
                            for row in summary['assessment']['validity_checks']))
        self.assertEqual(sum(row['pair']['eligible'] for row in summary['runs']), 6)
        self.assertEqual(sum(row['replay_pair']['eligible'] for row in summary['runs']), 3)
        paths = [Path(c['run_dir']) for c in matrix['cases']]
        self.assertEqual(load_run(paths[0])['run']['cache_isolation_evidence']['reported_value'], 'fresh_install')
        links = {c['run_id']: {k: c[k] for k in ('baseline_run_id', 'replay_control_run_id') if c.get(k)}
                 for c in matrix['cases'] if c.get('baseline_run_id')}
        word = build_analysis(paths, links, acceptance_policy='default')
        for key in ('groups', 'runs', 'assessment'):
            self.assertEqual(summary[key], word[key])
        self.assertEqual({file: file.read_bytes() for file in originals}, originals)


    def test_wait_recovers_final_case_and_retains_evidence_in_matrix(self):
        from test_upload_settlement_v4 import boundary
        self.pending = 2  # Last case: no next launch can collect its recovery.
        recovered = []
        def recover(child):
            self.assertIsNone(child.app)
            self.assertIsNone(child.profile)
            source = self.output / 'runs' / 'case-2'
            destination = child.output / 'runs' / child.run_id
            destination.mkdir(parents=True)
            (destination / 'run.json').write_bytes((source / 'run.json').read_bytes())
            completed = boundary()
            completed['run_id'] = child.run_id
            completed['queue_snapshot']['upload_success_count'] = 20
            attempt = {'run_id': child.run_id, 'attempt_id': 'verified-recovery', 'status': 'completed',
                       'identity_verified': True, 'config_verified': True, 'storage_owner_verified': True,
                       'upload_completion': completed}
            (destination / 'upload-recovery.jsonl').write_text(json.dumps(attempt) + '\n')
            recovered.append(child.run_id)
            print(json.dumps({'run_id': child.run_id, 'settled': True, 'evidence': str(destination)}))
            return 0
        self.assertEqual(self.execute(['light'], recover_case=recover, pending_policy='wait'), 0)
        self.assertEqual(recovered, ['case-2'])
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][-1]['local_upload_settlement'], 'recovered')
        original = self.output / 'runs' / 'case-2'
        self.assertEqual(json.loads((original / 'summary.json').read_text())['upload_completion']['status'], 'timeout')
        self.assertTrue((original / 'upload-recovery.jsonl').is_file())
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        row = next(row for row in summary['runs'] if row['run_id'] == 'case-2')
        self.assertEqual(row['status_dimensions']['delivery'], 'confirmed')

    def test_failed_recovery_retains_attempt_and_stops_before_next_case(self):
        self.pending = 1
        def recover(child):
            source = self.output / 'runs' / 'case-1'
            attempt = {'run_id': child.run_id, 'attempt_id': 'failed-recovery',
                       'status': 'pending', 'upload_completion': {'status': 'timeout'}}
            (source / 'upload-recovery.jsonl').write_text(json.dumps(attempt) + '\n')
            print(json.dumps({'settled': False, 'evidence': str(source)}))
            return 1
        self.assertEqual(self.execute(recover_case=recover, pending_policy='wait'), 1)
        self.assertEqual(len(self.calls), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][1]['status'], 'upload_pending')
        self.assertIn('did not settle', matrix['cases'][1]['reason'])
        self.assertEqual(matrix['cases'][2]['status'], 'pending')
        self.assertTrue((self.output / 'runs' / 'case-1' / 'upload-recovery.jsonl').is_file())

    def test_six_cases_have_same_load_and_explicit_replay_control(self):
        self.assertEqual(self.execute(), 0)
        self.assertEqual([(s, r, replay) for s, r, replay, _ in self.calls], [
            ('baseline', 20, False), ('sdk_light', 20, False), ('sdk_light', 20, True),
            ('baseline', 80, False), ('sdk_medium', 80, False), ('sdk_medium', 80, True)])
        self.assertEqual(self.calls[2][3]['FT_PERF_REPLAY_CONTROL_RUN_ID'], 'case-1')
        self.assertEqual(self.calls[5][3]['FT_PERF_REPLAY_CONTROL_RUN_ID'], 'case-4')
        self.assertEqual(self.calls[5][3]['FT_PERF_BASELINE_RUN_ID'], 'case-3')
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual((matrix['platform'], matrix['native_platform']), ('cocos', 'ios'))

    def test_light_tier_keeps_replay_control_and_baseline_links(self):
        self.assertEqual(self.execute(['light']), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['tiers'], ['light'])
        self.assertEqual([(case['scenario'], case['replay_enabled']) for case in matrix['cases']],
                         [('baseline', False), ('sdk_light', False), ('sdk_light', True)])
        self.assertEqual(matrix['cases'][2]['baseline_run_id'], matrix['cases'][0]['run_id'])
        self.assertEqual(matrix['cases'][2]['replay_control_run_id'], matrix['cases'][1]['run_id'])

    def test_explicit_replay_comparison_uses_cocos_schedule_and_profile(self):
        parser = argparse.ArgumentParser()
        add_common_arguments(parser)
        args = normalize(parser, parser.parse_args([
            '--platform', 'ios', '--framework', 'cocos', '--target', 'device',
            '--mode', 'compare', '--compare-replay', '--tiers', 'light', '--repetitions', '1',
            '--profile', str(Path(__file__).resolve().parents[2] / 'cocos/configs/gameplay-scripted-creator2.json')]))
        self.profile, args.resolution = resolve_profile(args)
        self.profile['workload']['cooldown_seconds'] = 0
        self.assertEqual(self.profile['creator_version'], '2.4.9')
        self.assertTrue(args.resolution['invocation']['compare_replay'])
        self.assertEqual(self.execute(['light'], compare_replay=True, resolution=args.resolution), 0)
        self.assertEqual([(s, r, replay) for s, r, replay, _ in self.calls], [
            ('baseline', 1, False), ('sdk_light', 1, False), ('sdk_light', 1, True)])
        self.assertEqual(self.calls[2][3]['FT_PERF_BASELINE_RUN_ID'], 'case-0')
        self.assertEqual(self.calls[2][3]['FT_PERF_REPLAY_CONTROL_RUN_ID'], 'case-1')
        self.assertEqual(json.loads((self.output / 'profiles/core.json').read_text()), self.profile)

    def test_explicit_replay_comparison_rejects_zero_rum_sampling_before_execution(self):
        path = self.fixture.root / 'rum-off.json'
        path.write_text(json.dumps({'schema_version': 2, 'platform': 'ios', 'framework': 'cocos',
            'extensions': {'cocos': {'creator_version': '2.4.9', 'sdk_config': {
                'rum': {'sampleRate': 0}, 'replay': {'sampleRate': 0}}}}}))
        parser = argparse.ArgumentParser()
        add_common_arguments(parser)
        args = normalize(parser, parser.parse_args([
            '--platform', 'ios', '--framework', 'cocos', '--target', 'device',
            '--mode', 'compare', '--compare-replay', '--profile', str(path)]))
        with self.assertRaisesRegex(ValueError, 'requires RUM enabled'):
            resolve_profile(args)
        self.assertEqual(self.calls, [])

    def test_pending_upload_retains_measurement_and_stops_before_next_case(self):
        self.pending = 1
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.calls), 2)
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertEqual(len(summary['runs']), 2)
        self.assertEqual(summary['pending'], [])
        self.assertEqual(summary['report_status']['verdict'], 'inconclusive')
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][2]['status'], 'pending')
        report = (self.output / 'matrix_report.html').read_text().split('<script', 1)[0]
        self.assertNotIn('Pending planned cases', report)
        self.assertNotIn(matrix['cases'][2]['matrix_case_id'], report)

    def test_android_uses_android_queue_fields_despite_legacy_cocos_platform(self):
        summary = test_ios_upload_boundary.UploadBoundaryTests().settled_sdk()
        queue = summary['upload_completion']['queue_snapshot']
        queue.update(storage_record_count=0, pending_worker_count=0, discard_count=0)
        queue.pop('database_record_count', None); queue.pop('http_400_count', None)
        run = {'platform': 'cocos', 'native_platform': 'android',
               'scenario': 'sdk_light', 'run_id': summary['run_id']}
        require_settled_upload(run, summary)
        queue['pending_worker_count'] = 1
        with self.assertRaises(RuntimeError): require_settled_upload(run, summary)

    def test_startup_failure_keeps_manifest_without_comparison_report(self):
        with patch.object(self, 'case', side_effect=RuntimeError('Synthetic startup failure')):
            self.assertEqual(self.execute(), 1)
        self.assertFalse((self.output / 'matrix_summary.json').exists())
        self.assertFalse((self.output / 'matrix_report.html').exists())
        self.assertEqual(json.loads((self.output / 'matrix.json').read_text())['cases'][0]['status'], 'failed')

    def test_background_stop_explains_invalid_case_and_does_not_start_next_case(self):
        original = self.case
        def stopped(args, profile, source_environment):
            capture = io.StringIO()
            with redirect_stdout(capture):
                code = original(args, profile, source_environment)
            result = json.loads(capture.getvalue())
            path = Path(result['run_dir']) / 'summary.json'
            summary = json.loads(path.read_text())
            summary.update(status='stopped', workload_status='stopped', stop_reason='background')
            path.write_text(json.dumps(summary))
            print(json.dumps(result))
            return code
        with patch.object(self, 'case', side_effect=stopped):
            self.assertEqual(self.execute(['light']), 1)
        self.assertEqual(len(self.calls), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertIn('host stop_reason=background', matrix['cases'][0]['reason'])
        self.assertIn('foreground', matrix['cases'][0]['reason'])


if __name__ == '__main__': unittest.main()
