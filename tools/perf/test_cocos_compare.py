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
        print(json.dumps({'run_dir': str(directory)}))
        return 0

    def execute(self, tiers=None, compare_replay=False, resolution=None):
        args = SimpleNamespace(fresh_install=False, device='existing-device', platform='ios',
                               framework='cocos', target='simulator', output=self.output, tiers=tiers,
                               compare_replay=compare_replay, resolution=resolution)
        with redirect_stdout(io.StringIO()), patch('sys.stderr', new_callable=io.StringIO):
            return execute_compare(args, self.profile, self.case, lambda path: nullcontext({}), cocos_cases)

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
