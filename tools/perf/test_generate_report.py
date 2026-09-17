import copy
import json
from pathlib import Path
import tempfile
import unittest

from generate_report import comparison, generate, load_run, redact, summarize_frames, summarize_resources, table
from report_presentation import format_bytes
from test_measurement_contract import CONTRACT


class ReportTests(unittest.TestCase):
    def test_byte_display_keeps_raw_values_and_binary_units(self):
        for value, expected in [(0, '0 bytes (0 B)'), (1023, '1,023 bytes (1,023 B)'),
                                (1024, '1,024 bytes (1 KiB)'), (1048576, '1,048,576 bytes (1 MiB)'),
                                (-1073741824, '-1,073,741,824 bytes (-1 GiB)'),
                                (1536.25, '1,536.25 bytes (1.5 KiB)'), (None, 'N/A')]:
            self.assertEqual(format_bytes(value), expected)

    def test_byte_table_formatting_does_not_relabel_percentages_or_counts(self):
        rows = [{'metric': 'memory_phys_footprint_bytes_delta', 'median': -1048576, 'count': 3},
                {'metric': 'memory_phys_footprint_bytes_relative_pct', 'median': -10, 'count': 3},
                {'metric': 'Physical footprint (bytes)', 'median': 1048576, 'count': 3}]
        text = table(rows, [('metric', 'Metric'), ('median', 'Median'), ('count', 'Count')])
        self.assertIn('-1,048,576 bytes (-1 MiB)', text)
        self.assertIn('1,048,576 bytes (1 MiB)', text)
        self.assertNotIn('-10 bytes', text)
        self.assertNotIn('3 bytes', text)
        self.assertIn('1,024 bytes (1 KiB)', table([{'image_payload_bytes': 1024}], [('image_payload_bytes', 'Bytes')]))
        self.assertIn('1,024 bytes (1 KiB)', table([{'parameter': 'replay.imagePolicy.maxFrameBytes', 'requested': 1024}], [('requested', 'Requested')]))

    def test_weighted_cpu_and_missing_memory(self):
        rows = [{'phase': 'warmup', 'cpu_process_pct_total': 99, 'sample_interval_ms': 5000},
                {'phase': 'measured', 'cpu_process_pct_total': 10, 'sample_interval_ms': 1000},
                {'phase': 'measured', 'cpu_process_pct_total': 30, 'sample_interval_ms': 3000}]
        summary = summarize_resources(rows)
        self.assertEqual(summary['cpu_process_pct_total']['avg'], 25)
        self.assertIsNone(summary['memory_phys_footprint_bytes']['avg'])
        self.assertEqual(summary['memory_phys_footprint_bytes']['sample_count'], 0)

    def test_p95_uses_merged_frames_not_average_of_percentiles(self):
        rows = [{'phase': 'measured', 'frame_times_ms': [10]*19, 'frame_count': 19, 'foreground_duration_ms': 190},
                {'phase': 'measured', 'frame_times_ms': [100], 'frame_count': 1, 'foreground_duration_ms': 100}]
        self.assertEqual(summarize_frames(rows)['frame_time_p95_ms'], 10)
        self.assertAlmostEqual(summarize_frames(rows)['render_fps'], 20000/290)

    def test_rejects_different_workloads_and_failed_runs(self):
        base = {'run': {'scenario': 'baseline', 'platform': 'ios', 'native_platform': 'ios', 'device': {'model': 'fixture'},
                        'http_workload_id': 'fixed-512-bytes', 'config': {'rate_per_second': 20, 'thread_count': 2,
                        'enable_log': True, 'enable_rum': True, 'enable_trace': True, 'duration_seconds': 60}},
                'summary': {'status': 'completed'}, 'resource_samples': []}
        current = copy.deepcopy(base); current['run']['scenario'] = 'sdk_medium'; current['run']['config']['rate_per_second'] = 80
        result = comparison(current, base)
        self.assertFalse(result['eligible']); self.assertIn('Different or missing workload rate_per_second', result['reasons'])
        current['run']['config']['rate_per_second'] = 20; current['summary']['status'] = 'interrupted'
        self.assertFalse(comparison(current, base)['eligible'])

    def test_artifact_identity_and_html_escaping(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': '<script>alert(1)</script>', 'platform': 'ios'}))
            generate(root)
            text = (root / 'report.html').read_text()
            self.assertNotIn('<script>alert(1)</script>', text)
            self.assertIn('&lt;script&gt;', text)
            self.assertIn('N/A', text)
            self.assertIn('<h1>IOS SDK Performance Report</h1>', text)
            (root / 'stress.jsonl').write_text('{"run_id":"another-run"}\n')
            with self.assertRaises(ValueError):
                load_run(root)

    def test_sensitive_config_redaction(self):
        self.assertEqual(redact({'clientToken': 'secret', 'dataway_url': 'private', 'client_token_present': True,
                                 'http_response_body_bytes': 123}),
                         {'clientToken': '[redacted]', 'dataway_url': '[redacted]', 'client_token_present': True,
                         'http_response_body_bytes': 123})

    def test_compatibility_report_preserves_scope_and_observations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': 'ui', 'platform': 'ios', 'run_kind': 'compatibility', 'performance_eligible': False}))
            (root / 'summary.json').write_text(json.dumps({'run_id': 'ui', 'status': 'completed', 'acceptance_status': 'pending'}))
            (root / 'compatibility.jsonl').write_text(json.dumps({'run_id': 'ui', 'case_id': 'webview.bridge', 'status': 'passed',
                'reason': 'Invocation only', 'details': {'bridge_present': True, 'invoked': True, 'clientToken': 'do-not-export'}}) + '\n')
            generate(root)
            text = (root / 'report.html').read_text()
            self.assertIn('SDK Compatibility Evidence', text)
            self.assertIn('bridge_present', text)
            self.assertIn('not acceptance passed', text)
            self.assertNotIn('do-not-export', text)
            self.assertNotIn('Throughput and API latency', text)
            self.assertNotIn('Measured resource statistics', text)

    def test_log_only_pair_does_not_require_an_unused_http_fixture(self):
        baseline = {'run': {'run_id': 'baseline', 'scenario': 'baseline', 'platform': 'ios', 'native_platform': 'ios',
                           'device': {'model': 'fixture'}, 'build_type': 'release', 'build_identity': 'fixture', 'sdk_version': 'fixture',
                           'environment': {'thermal_state': 0, 'low_power_mode': False}, 'measurement_contract': CONTRACT, 'cache_isolation': 'fresh_install',
                           'requested_config': {'measurement': {'sample_interval_ms': 1000}},
                           'config': {'rate_per_second': 20, 'thread_count': 2, 'duration_seconds': 60,
                                      'enable_log': True, 'enable_rum': False, 'enable_trace': False}},
                    'summary': {'status': 'completed'}, 'resource_samples': []}
        current = copy.deepcopy(baseline); current['run']['run_id'] = 'sdk'; current['run']['scenario'] = 'sdk_light'
        self.assertTrue(comparison(current, baseline)['eligible'])
        current['run']['config']['enable_rum'] = True; baseline['run']['config']['enable_rum'] = True
        result = comparison(current, baseline)
        self.assertFalse(result['eligible']); self.assertIn('HTTP workload identity not recorded', result['reasons'])
        current['run']['config']['enable_rum'] = False; baseline['run']['config']['enable_rum'] = False
        current['run']['requested_config']['measurement']['sample_interval_ms'] = 5000
        self.assertIn('Different or missing measurement sample interval', comparison(current, baseline)['reasons'])


if __name__ == '__main__':
    unittest.main()
