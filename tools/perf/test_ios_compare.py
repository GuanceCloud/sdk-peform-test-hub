"""Scheduler regressions using sanitized run artifacts; no device operations."""
from contextlib import nullcontext, redirect_stdout
import io
import json
import re
from pathlib import Path
import sys
import unittest
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from unittest.mock import patch

import test_matrix_report
import test_ios_upload_boundary

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import simulator_matrix
import run as ios_runner


class PreservedCompareTests(unittest.TestCase):
    # Paired values now share the core CPU chart; the old delta title is a
    # comparison-table heading, not an SVG aria-label.
    delta_chart_label = "Process CPU by denominator"
    def setUp(self):
        self.fixture = test_matrix_report.MatrixReportTests()
        self.fixture.setUp()
        self.output = self.fixture.root / 'comparison'
        self.calls = []
        self.fail_at = None

    def tearDown(self):
        self.fixture.tearDown()

    def fake_case(self, args, profile, source_environment):
        self.assertFalse(args.fresh_install)
        index = len(self.calls)
        self.calls.append((args.scenario, args.baseline_rate, source_environment.copy()))
        self.fixture.root = args.output
        args.output.mkdir(parents=True, exist_ok=True)
        identifier = 'case-' + str(index)
        launch = 'launch-' + str(index)
        def edit(run):
            run.update(platform='ios', scenario=args.scenario, cache_isolation='preserved',
                       matrix_case_id=source_environment['FT_PERF_MATRIX_CASE_ID'],
                       baseline_run_id=source_environment.get('FT_PERF_BASELINE_RUN_ID'),
                       isolation_evidence={'version': 1, 'launch_id': launch,
                           'sdk_initialized_before_run': False, 'performance_runs_in_process': 1},
                       process_boundary={'version': 1, 'policy': 'settled_preserved_process_v1',
                           'launch_id': launch, 'history_settled': True, 'sdk_storage_retained': True,
                           'previous_run_id': 'case-' + str(index - 1) if index else None})
            run['config']['rate_per_second'] = args.baseline_rate
        path = self.fixture.run_fixture(identifier, cpu=1 + index, changes=edit)
        summary = test_ios_upload_boundary.UploadBoundaryTests().settled_sdk()
        summary['run_id'] = summary['upload_completion']['run_id'] = identifier
        if args.scenario == 'baseline':
            summary['upload_completion']['status'] = 'not_required'
        if index == self.fail_at:
            summary['status'] = 'failed'
            summary['upload_completion']['status'] = 'timeout'
        (path / 'summary.json').write_text(json.dumps(summary))
        print(json.dumps({'run_dir': str(path), 'status': summary['status'], 'sdk_storage_retained': True}))
        return 1 if index == self.fail_at else 0

    def execute(self):
        parser = ios_runner.parser()
        args = ios_runner.normalize(parser, parser.parse_args(['--target', 'simulator', '--mode', 'compare',
            '--repetitions', '1', '--duration-seconds', '1', '--warmup-seconds', '0',
            '--cooldown-seconds', '0', '--output', str(self.output)]))
        profile, _ = ios_runner.resolve_profile(args)
        args.device = 'test-device'
        fixture = {'FT_PERF_HTTP_URL': 'http://127.0.0.1:1234/workload', 'FT_PERF_HTTP_WORKLOAD_ID': 'local-fixed-512-v1'}
        with patch('simulator_runner.resolve_device', return_value=args.device), \
                patch('simulator_runner.validate_app'), \
                patch('simulator_runner.device_lock', return_value=nullcontext()), \
                patch('http_fixture.workload_fixture', return_value=nullcontext(fixture)), \
                patch('simulator_runner.run_case', side_effect=self.fake_case), \
                redirect_stdout(io.StringIO()), patch('sys.stderr', new_callable=io.StringIO):
            return simulator_matrix.execute_compare(args, profile)

    def test_four_cases_link_each_rate_and_generate_nonempty_deltas(self):
        self.assertEqual(self.execute(), 0)
        self.assertEqual([(s, r) for s, r, _ in self.calls],
                         [('baseline', 20), ('sdk_light', 20), ('baseline', 80), ('sdk_medium', 80)])
        self.assertEqual(self.calls[1][2]['FT_PERF_BASELINE_RUN_ID'], 'case-0')
        self.assertEqual(self.calls[3][2]['FT_PERF_BASELINE_RUN_ID'], 'case-2')
        self.assertNotIn('FT_PERF_BASELINE_RUN_ID', self.calls[2][2])
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertEqual(summary['acceptance_gate'], 'evaluated')
        self.assertEqual(summary['acceptance_policy_source']['kind'], 'project_default')
        resolved = json.loads((self.output / 'resolved_acceptance_profile.json').read_text())
        self.assertEqual(resolved, summary['acceptance_input']['profile'])
        self.assertEqual(summary['report_status']['verdict'], 'inconclusive')
        paired = [r for r in summary['runs'] if r['pair']['eligible']]
        self.assertEqual(len(paired), 2)
        self.assertTrue(all(r['pair']['metrics']['cpu_process_pct_total_delta'] == 1 for r in paired))
        self.assertTrue(all(not r['pair']['strict_eligible'] for r in paired))
        labels = re.findall(r'aria-label="([^"]+)"', (self.output / 'matrix_report.html').read_text())
        self.assertIn(self.delta_chart_label, labels)

    def test_failure_stops_before_next_baseline_and_retains_partial_report(self):
        self.fail_at = 1
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.calls), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['status'], 'failed')
        self.assertEqual(matrix['cases'][2]['status'], 'pending')
        self.assertTrue(Path(matrix['cases'][1]['run_dir']).exists())
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertTrue(summary['excluded'])

    def test_fixed_fixture_does_not_accept_sdk_uploads(self):
        from http_fixture import workload_fixture
        output = self.fixture.root / 'http.jsonl'
        with workload_fixture(output) as environment:
            url = environment['FT_PERF_HTTP_URL']
            with urlopen(url, timeout=3) as response:
                self.assertEqual(response.read(), b'x' * 512)
            with self.assertRaises(HTTPError) as rejected:
                urlopen(Request(url, data=b'test-only'), timeout=3)
            self.assertEqual(rejected.exception.code, 405)
            rejected.exception.close()
        rows = [json.loads(line) for line in output.read_text().splitlines()]
        self.assertEqual([r['kind'] for r in rows], ['workload'])


if __name__ == '__main__':
    unittest.main()
