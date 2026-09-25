import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from measurement_contract import (android_resource_summary, contract, duration_metrics,
                                  duration_statistics, status_dimensions, weighted_metric, uid_rates)
from report_sections import SECTIONS

CONTRACT = {
    'version': 1, 'collector_version': 'synthetic-v1', 'cpu_total_denominator': 'cpu_core_count',
    'resource_phase': 'measured', 'resource_aggregation': 'duration_weighted',
    'scheduler': 'skip_missed_slots_wait_one_step', 'sample_unit': 'producer_iteration_attempt',
    'event_count_scope': 'generated_calls_not_delivery',
    'throughput_window': 'measured_including_inflight_completion',
    'warmup_seconds': 0, 'drain_seconds': 3, 'workload_revision': 'synthetic-v1',
}


class MeasurementContractTests(unittest.TestCase):
    def test_uid_interval_normalization_preserves_missing_resets_and_case_boundaries(self):
        rows = [dict(run_id='one', scenario='sdk_light', elapsed_ms=t, sample_interval_ms=1000,
                     network_uid_rx_bytes=rx, network_uid_tx_bytes=tx)
                for t, rx, tx in ((0, 100, 200), (1000, 130, 240), (2000, 120, None),
                                  (4000, 180, 300), (5000, 200, 350), (6000, 230, 380))]
        rows[4].update(network_uid_rx_bytes_delta=None, network_uid_rx_bytes_per_sec=None)
        rows[5]['run_id'] = 'two'
        original = copy.deepcopy(rows)
        result = uid_rates(rows)
        self.assertEqual((result[1]['network_uid_rx_bytes_delta'], result[1]['network_uid_tx_bytes_per_sec']), (30, 40))
        for index in (0, 2, 3, 4, 5):
            self.assertIsNone(result[index]['network_uid_rx_bytes_delta'])
            self.assertIsNone(result[index]['network_uid_rx_bytes_per_sec'])
        self.assertEqual(result[4]['network_uid_tx_bytes_delta'], 50)
        self.assertIsNone(result[4]['network_uid_total_bytes_per_sec'])
        self.assertEqual(rows, original)

    def test_status_dimensions_preserve_pending_and_reject_unproved_pass(self):
        run = {'threshold_version': 'synthetic-v1'}
        pending = {'status': 'upload_pending', 'workload_status': 'completed',
                   'delivery_status': 'pending', 'verdict': 'inconclusive'}
        self.assertEqual({key: value for key, value in status_dimensions(run, pending).items()
                          if key != 'sources'},
                         {'execution': 'completed', 'measurement': 'exploratory',
                          'delivery': 'pending', 'verdict': 'inconclusive'})
        historical = status_dimensions({}, {'status': 'completed'})
        self.assertEqual((historical['measurement'], historical['delivery'], historical['verdict']),
                         ('exploratory', 'unknown', 'not_applicable'))
        interrupted = status_dimensions({}, {'status': 'upload_pending', 'workload_status': 'interrupted'})
        self.assertEqual((interrupted['execution'], interrupted['measurement']), ('stopped', 'invalid'))
        claimed = status_dimensions(run, {'status': 'completed', 'measurement_status': 'valid',
                                          'delivery_status': 'confirmed', 'verdict': 'pass',
                                          'upload_completion': {'queue_empty': True}})
        self.assertEqual((claimed['delivery'], claimed['verdict']), ('unknown', 'inconclusive'))
        boolean_only = status_dimensions(run, {'status': 'completed', 'measurement_status': 'valid',
                                               'delivery_status': 'confirmed', 'verdict': 'pass',
                                               'upload_completion': {'whole_round_delivery_confirmed': True}})
        self.assertEqual((boolean_only['delivery'], boolean_only['verdict']), ('unknown', 'inconclusive'))
        no_upload_needed = status_dimensions({**run, 'scenario': 'baseline'}, {'status': 'completed', 'measurement_status': 'valid',
                                                    'delivery_status': 'not_required', 'verdict': 'pass'})
        self.assertEqual(no_upload_needed['verdict'], 'inconclusive')
        self.assertIn('threshold version alone', no_upload_needed['sources']['verdict'])
        sdk_run = status_dimensions({**run, 'scenario': 'sdk_light'}, {'status': 'completed',
                                    'measurement_status': 'valid', 'delivery_status': 'not_required',
                                    'verdict': 'pass'})
        self.assertEqual((sdk_run['delivery'], sdk_run['verdict']), ('unknown', 'inconclusive'))
        self.assertEqual(status_dimensions({}, {'status': 'completed', 'measurement_status': 'valid',
                                                 'delivery_status': 'not_required', 'verdict': 'pass'})['verdict'],
                         'inconclusive')

    def test_weighted_coverage_and_unavailable_sentinels(self):
        rows = [
            {'phase': 'warmup', 'sample_interval_ms': 10000, 'cpu': 99},
            {'phase': 'measured', 'sample_interval_ms': 1000, 'cpu': 10},
            {'phase': 'measured', 'sample_interval_ms': 3000, 'cpu': 30},
            {'phase': 'drain', 'sample_interval_ms': 10000, 'cpu': 99},
            {'phase': 'measured', 'sample_interval_ms': 1000, 'cpu': -1},
            {'phase': 'measured', 'sample_interval_ms': 0, 'cpu': 99},
            {'phase': 'measured', 'sample_interval_ms': float('inf'), 'cpu': 99},
            {'phase': 'measured', 'sample_interval_ms': 1000, 'cpu': True},
        ]
        value = weighted_metric(rows, 'cpu')
        self.assertEqual((value['avg'], value['max'], value['coverage_ms'], value['sample_count']), (25, 30, 4000, 2))
        value = weighted_metric([{'phase': 'measured', 'sample_interval_ms': 1000, 'rx': None,
                                 'metric_availability': {'rx': {'reason': 'No process counter'}}}], 'rx')
        self.assertIsNone(value['avg'])
        self.assertEqual(value['availability_reason'], 'No process counter')

    def test_old_android_duration_never_becomes_sdk_latency(self):
        row = {'value': 100, 'api_call_p95_ns': 2_000_000_000}
        stats = duration_statistics(row, 'android')
        self.assertEqual(stats['sample_duration']['p95_ns'], 2_000_000_000)
        self.assertIsNone(stats['sdk_api_duration']['p95_ns'])
        self.assertIsNone(stats['http_duration']['p95_ns'])
        self.assertEqual(duration_metrics(row, 'android')['sample_duration_p95_ms'], 2000)
        self.assertEqual(contract({'platform': 'android'})['version'], 0)
        self.assertEqual(contract({'platform': 'android'})['resource_aggregation'], 'legacy_arithmetic')

    def test_explicit_timings_are_not_subtracted_or_pooled(self):
        row = {'measurement_contract_version': 1, 'sample_duration_p95_ns': 9e9,
               'sample_duration_scope': 'producer_iteration_including_http',
               'http_duration_p95_ns': 8e9, 'http_duration_scope': 'request_execution_through_response_body'}
        self.assertIsNone(duration_statistics(row, 'ios')['sdk_api_duration']['p95_ns'])

    def test_android_recomputes_raw_v1_and_discards_unverified_overhead(self):
        rows = [{'scenario': 'baseline', 'phase': 'measured', 'sample_interval_ms': ms, 'cpu_process_pct_total': cpu}
                for cpu, ms in ((10, 1000), (30, 3000))]
        original = {'cpu_process_pct_total_avg': 20, 'estimated_overhead_vs_baseline': {'sdk_light': {'delta': 20}}}
        result = android_resource_summary(rows, original, {'measurement_contract': CONTRACT})
        self.assertEqual(result['cpu_process_pct_total_avg'], 25)
        self.assertEqual(result['scenario_summaries']['baseline']['coverage_ms'], 4000)
        self.assertEqual(result['estimated_overhead_vs_baseline'], {})
        legacy = android_resource_summary(rows, original, {})
        self.assertEqual(legacy['cpu_process_pct_total_avg'], 20)
        self.assertEqual(original['estimated_overhead_vs_baseline']['sdk_light']['delta'], 20)

    def test_pairing_requires_contract_build_environment_and_identity(self):
        from generate_report import comparison
        base = {'run': {'run_id': 'base', 'platform': 'ios', 'native_platform': 'ios', 'scenario': 'baseline',
                        'measurement_contract': CONTRACT, 'device': {'model': 'synthetic'},
                        'environment': {'thermal_state': 0, 'low_power_mode': False}, 'sdk_version': 'fixture',
                        'build_type': 'release', 'build_identity': 'same-binary', 'cache_isolation': 'fresh_install',
                        'requested_config': {'measurement': {'sample_interval_ms': 1000}},
                        'config': {'rate_per_second': 20, 'duration_seconds': 1, 'thread_count': 1,
                                   'enable_log': True, 'enable_rum': False, 'enable_trace': False}},
                'summary': {'status': 'completed'}, 'resource_samples': []}
        current = copy.deepcopy(base); current['run'].update(run_id='sdk', scenario='sdk_light', baseline_run_id='base')
        exploratory = comparison(current, base)
        self.assertTrue(exploratory['eligible'])
        self.assertFalse(exploratory['strict_eligible'])
        self.assertIn('Current delivery is not verified as confirmed', exploratory['strict_reasons'])
        confirmed_claim = copy.deepcopy(current)
        confirmed_claim['summary'].update(measurement_status='valid', delivery_status='confirmed')
        base['summary'].update(measurement_status='valid', delivery_status='not_required')
        self.assertFalse(comparison(confirmed_claim, base)['strict_eligible'])
        definition = {'schema_version': 1, 'implementation_id': 'synthetic-v1', 'http_timeout_ms': 5000}
        current['run']['workload_definition'] = copy.deepcopy(definition)
        base['run']['workload_definition'] = copy.deepcopy(definition)
        self.assertNotIn('Versioned workload definition is unavailable', comparison(current, base)['strict_reasons'])
        current['run']['workload_definition']['http_timeout_ms'] = 10000
        self.assertIn('Versioned workload definitions differ', comparison(current, base)['strict_reasons'])
        current['run']['workload_definition']['http_timeout_ms'] = 5000
        for key in ('measurement_contract', 'build_identity', 'environment'):
            broken = copy.deepcopy(current); del broken['run'][key]
            self.assertFalse(comparison(broken, base)['eligible'], key)
        for key, value in [('baseline_run_id', 'wrong'), ('cache_isolation', 'same_process_preserved')]:
            broken = copy.deepcopy(current); broken['run'][key] = value
            self.assertEqual(comparison(broken, base)['deltas'], {})
        for key in ('scheduler', 'warmup_seconds', 'workload_revision'):
            broken = copy.deepcopy(current); broken['run']['measurement_contract'][key] = 'different'
            self.assertFalse(comparison(broken, base)['eligible'], key)

    def test_android_html_legacy_scope_and_metadata(self):
        renderer = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': 'synthetic-legacy'}))
            (root / 'summary.json').write_text('{}')
            (root / 'stress.jsonl').write_text(json.dumps({'scenario': 'sdk_light', 'phase': 'complete',
                'metric': 'scenario.completed', 'value': 20, 'duration_ms': 1000, 'api_call_p95_ns': 2e9, 'tags': {'rate_per_sec': 20}})+'\n')
            subprocess.run([sys.executable, str(renderer), str(root), '--lang', 'zh'], check=True, capture_output=True)
            text = (root / 'report.html').read_text()
            self.assertIn('Sample 长尾耗时（包含 HTTP）', text)
            self.assertNotIn('SDK 调用长尾耗时用于观察', text)
            self.assertEqual(re.findall(r'<section class="report-section" id="section-([a-z]+)">', text),
                             [key for key, _, _ in SECTIONS])
            evidence = json.loads((root / 'report_measurement.json').read_text())
            self.assertEqual(evidence['measurement_contract']['version'], 0)
            self.assertIsNone(evidence['status_dimensions']['execution'])
            self.assertIsNone(evidence['duration_statistics'][0]['sdk_api_duration']['p95_ns'])


if __name__ == '__main__':
    unittest.main()
