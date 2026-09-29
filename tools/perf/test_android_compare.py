"""Android same-device scheduling and queue gates, using synthetic artifacts."""
from contextlib import redirect_stdout, nullcontext
import copy
import io
import json
from pathlib import Path
from unittest.mock import patch
import unittest
import test_ios_compare
from test_runner_parity import arguments
from profile_contract import resolve_profile
from preserved_compare import execute_compare
from upload_settlement import require_settled_upload


class AndroidCompareTests(test_ios_compare.PreservedCompareTests):
    delta_chart_label = "Process CPU by denominator"
    def fake_case(self, args, profile, source_environment):
        self.assertEqual(args.device, 'emulator-test')
        capture = io.StringIO()
        with redirect_stdout(capture):
            code = super().fake_case(args, profile, source_environment)
        result = json.loads(capture.getvalue())
        directory = Path(result['run_dir'])
        run = json.loads((directory / 'run.json').read_text())
        run.update(platform='android', native_platform='android')
        run['config'].update(scenario=args.scenario, baseline_rate_per_second=args.baseline_rate,
                             light_rate_per_second=20, medium_rate_per_second=80)
        (directory / 'run.json').write_text(json.dumps(run))
        resources = json.loads((directory / 'resource_samples.jsonl').read_text())
        resources['memory_pss_kb'] = 1024 * len(self.calls)
        resources.pop('memory_phys_footprint_bytes', None)
        (directory / 'resource_samples.jsonl').write_text(json.dumps(resources) + '\n')
        summary = json.loads((directory / 'summary.json').read_text())
        summary['upload_completion']['queue_snapshot'].update(storage_record_count=0,
            pending_worker_count=0, discard_count=0, http_400_count=None)
        (directory / 'summary.json').write_text(json.dumps(summary))
        print(json.dumps(result))
        return code

    def execute(self, tiers=None, run_case=None):
        command = ['--mode', 'compare', '--repetitions', '1', '--duration-seconds', '1',
            '--warmup-seconds', '0', '--cooldown-seconds', '0', '--output', str(self.output)]
        if tiers:
            command += ['--tiers', *tiers]
        args = arguments(command)
        args.device = 'emulator-test'
        profile, _ = resolve_profile(args)
        with redirect_stdout(io.StringIO()), patch('sys.stderr', new_callable=io.StringIO):
            return execute_compare(args, profile, run_case or self.fake_case,
                                   fixture_context=lambda path: nullcontext({}))

    def test_session_and_all_cases_pin_one_device(self):
        self.assertEqual(self.execute(), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['device_id'], 'emulator-test')
        self.assertEqual({case['device_id'] for case in matrix['cases']}, {'emulator-test'})
        self.assertEqual(matrix['build_identity'], 'fixture-binary')
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        paired = [r for r in summary['runs'] if r['pair']['eligible']]
        self.assertEqual([r['pair']['metrics']['memory_pss_kb_delta'] for r in paired], [1024, 1024])

    def test_light_tier_runs_one_paired_round_in_unified_compare(self):
        self.assertEqual(self.execute(['light']), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['tiers'], ['light'])
        self.assertEqual([(case['scenario'], case['rate']) for case in matrix['cases']],
                         [('baseline', 20), ('sdk_light', 20)])
        self.assertEqual(matrix['cases'][1]['baseline_run_id'], matrix['cases'][0]['run_id'])
        self.assertTrue((self.output / 'matrix_report.html').is_file())

    def test_preflight_failure_reports_its_reason_without_run_json(self):
        def blocked_case(args, _profile, source_environment):
            directory = args.output / 'blocked' / 'run'
            directory.mkdir(parents=True)
            (directory / 'summary.json').write_text(json.dumps({
                'run_id': 'blocked', 'status': 'failed', 'workload_status': 'failed',
                'reason': 'Previous SDK round has unconfirmed delivery'}))
            print(json.dumps({'run_dir': str(directory), 'status': 'failed',
                              'workload_status': 'failed',
                              'reason': 'Previous SDK round has unconfirmed delivery'}))
            return 1

        self.assertEqual(self.execute(['light'], blocked_case), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][0]['status'], 'failed')
        self.assertEqual(matrix['cases'][0]['reason'], 'Previous SDK round has unconfirmed delivery')
        self.assertEqual(matrix['cases'][1]['status'], 'pending')
        self.assertFalse((self.output / 'matrix_summary.json').exists())
        self.assertFalse((self.output / 'matrix_report.html').exists())

    def test_completed_measurement_survives_failed_drain_without_changing_raw_evidence(self):
        from generate_report import load_run
        from generate_matrix_report import summarize, render
        self.assertEqual(self.execute(), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        paths = [Path(case['run_dir']) for case in matrix['cases']]
        run_path = paths[-1] / 'run.json'
        run = json.loads(run_path.read_text())
        run['schema_version'] = 3
        run_path.write_text(json.dumps(run))
        path = paths[-1] / 'summary.json'
        raw = json.loads(path.read_text())
        raw.update(status='failed', workload_status='completed', delivery_status='pending')
        raw['upload_completion'].update(status='unverified', next_round_blocked=True)
        path.write_text(json.dumps(raw))
        before = path.read_bytes()
        summary = summarize(paths)
        self.assertEqual(len(summary['runs']), 4)
        row = next(r for r in summary['runs'] if r['run_id'] == raw['run_id'])
        self.assertTrue(row['pair']['eligible'])
        self.assertFalse(row['pair']['strict_eligible'])
        self.assertEqual(row['workflow_status'], 'failed')
        self.assertEqual(row['upload_status'], 'unverified')
        self.assertEqual(row['status_dimensions']['delivery'], 'pending')
        self.assertIn('upload settlement failed for some runs', render(summary, paths))
        self.assertEqual(path.read_bytes(), before)
        data = load_run(paths[-1])
        with self.assertRaises(RuntimeError):
            require_settled_upload(data['run'], data['summary'])
        for change in ({'workload_status': 'failed'}, {'upload_completion': {}}):
            path.write_text(json.dumps({**raw, **change}))
            result = summarize(paths)
            self.assertEqual(len(result['runs']), 3)
            self.assertTrue(result['excluded'])


class AndroidSettlementTests(unittest.TestCase):
    def test_missing_pending_and_discarded_work_never_authorize_next_round(self):
        from test_ios_upload_boundary import UploadBoundaryTests, RUN
        run = {'platform': 'android', 'run_id': RUN, 'scenario': 'sdk_light'}
        summary = UploadBoundaryTests().settled_sdk()
        summary['upload_completion']['queue_snapshot'].update(storage_record_count=0,
            pending_worker_count=0, discard_count=0, http_400_count=None)
        require_settled_upload(run, summary)
        for key in ('storage_record_count', 'replay_pending_file_count', 'pending_worker_count',
                    'inflight_request_count', 'discard_count', 'upload_rejected_count'):
            for value in (None, 1, -1, '0', False):
                with self.subTest(key=key, value=value):
                    altered = copy.deepcopy(summary)
                    altered['upload_completion']['queue_snapshot'][key] = value
                    with self.assertRaises(RuntimeError): require_settled_upload(run, altered)


if __name__ == '__main__':
    unittest.main()
