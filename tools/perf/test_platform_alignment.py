"""Regression evidence for additive Android/iOS report alignment."""
import unittest

from generate_report import METRICS, redact, summarize_frames, summarize_resources
from measurement_contract import android_resource_summary
from portable_report_core import compatibility_cases
from sdk_traffic import network_summary_presentation


class PlatformAlignmentTests(unittest.TestCase):
    def test_measured_body_rates_survive_redaction_and_headers_stay_private(self):
        value = {'network_workload_body_bytes_per_sec': {'median': 42},
                 'network_workload_body_bytes_per_sec_max_delta': {'median': 2},
                 'network_workload_rx_body_bytes_per_sec_avg': 21,
                 'request_headers': 'PRIVATE', 'response_body': 'PRIVATE'}
        safe = redact(value)
        self.assertEqual(safe['network_workload_body_bytes_per_sec'], {'median': 42})
        self.assertEqual(safe['network_workload_body_bytes_per_sec_max_delta'], {'median': 2})
        self.assertEqual(safe['network_workload_rx_body_bytes_per_sec_avg'], 21)
        self.assertEqual(safe['request_headers'], '[redacted]')
        self.assertEqual(safe['response_body'], '[redacted]')

    def test_historical_rows_do_not_gain_rss_database_or_body_values(self):
        run = {'measurement_contract': {'version': 1}}
        result = android_resource_summary([{'phase': 'measured', 'sample_interval_ms': 1000,
                                          'memory_pss_kb': 100}], {}, run)
        for key in ('memory_resident_bytes', 'disk_sdk_database_bytes', 'disk_sdk_event_cache_bytes', 'network_workload_body_bytes_per_sec'):
            self.assertIsNone(result[key + '_avg'])
            self.assertEqual(result[key + '_coverage_ms'], 0)

    def test_added_common_resources_keep_units_phase_and_missing_coverage(self):
        rows = [{'phase': phase, 'sample_interval_ms': interval,
                 'memory_resident_bytes': rss, 'disk_sdk_database_bytes': db,
                 'network_workload_body_bytes_per_sec': rate}
                for phase, interval, rss, db, rate in
                [('warmup', 9999, 99999, 99999, 99999), ('measured', 1000, 100, 0, 30),
                 ('measured', 3000, 300, None, None), ('drain', 9999, 99999, 99999, 99999)]]
        shared = summarize_resources(rows)
        self.assertEqual(shared['memory_resident_bytes']['avg'], 250)
        self.assertEqual(shared['memory_resident_bytes']['max'], 300)
        self.assertEqual(shared['disk_sdk_database_bytes']['coverage_ms'], 1000)
        self.assertEqual(shared['network_workload_body_bytes_per_sec']['avg'], 30)
        adapted = android_resource_summary(rows, {}, {'measurement_contract': {'version': 1}})
        for key in ('memory_resident_bytes', 'disk_sdk_database_bytes', 'network_workload_body_bytes_per_sec'):
            self.assertIn(key, METRICS)
            self.assertEqual(adapted[key + '_avg'], shared[key]['avg'])

    def test_android_callbacks_use_the_same_frame_quantiles_as_ios(self):
        row = {'phase': 'measured', 'frame_times_ms': [10, 20, 40], 'frame_count': 3,
               'foreground_duration_ms': 70, 'slow_frame_count': 1}
        android = summarize_frames([{**row, 'source': 'Choreographer_callback'}])
        ios = summarize_frames([{**row, 'source': 'CADisplayLink_callback'}])
        for key in ('render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio'):
            self.assertEqual(android[key], ios[key])
        self.assertEqual(android['frame_time_p95_ms'], 40)
        self.assertIsNone(summarize_frames([])['render_fps'])

    def test_actual_event_cache_is_not_backfilled_from_sqlite_or_io(self):
        rows = [{'phase': 'measured', 'sample_interval_ms': 1000,
                 'disk_sdk_database_bytes': 0, 'disk_sdk_event_cache_bytes': 2048,
                 'disk_sdk_file_datastore_bytes': 2048},
                {'phase': 'measured', 'sample_interval_ms': 3000,
                 'disk_sdk_database_bytes': 0, 'disk_sdk_event_cache_bytes': 4096,
                 'disk_sdk_file_datastore_bytes': 4096},
                {'phase': 'drain', 'sample_interval_ms': 2000,
                 'disk_sdk_event_cache_bytes': 0}]
        shared = summarize_resources(rows)
        self.assertEqual(shared['disk_sdk_event_cache_bytes']['avg'], 3584)
        self.assertEqual(shared['disk_sdk_event_cache_bytes']['max'], 4096)
        self.assertEqual(shared['disk_sdk_database_bytes']['avg'], 0)
        adapted = android_resource_summary(rows, {}, {'measurement_contract': {'version': 1}})
        self.assertEqual(adapted['disk_sdk_event_cache_bytes_avg'], 3584)
        self.assertEqual(adapted['disk_sdk_file_datastore_bytes_coverage_ms'], 4000)
        legacy = summarize_resources([{'phase': 'measured', 'sample_interval_ms': 1000,
                                       'disk_sdk_database_bytes': 500, 'storage_write_bytes': 999}])
        self.assertIsNone(legacy['disk_sdk_event_cache_bytes']['avg'])

    def test_common_probe_identity_does_not_promote_context_console_or_delivery(self):
        result = compatibility_cases([
            {'case_id': 'sdk.init', 'status': 'passed', 'compatibility_contract_version': 1},
            {'case_id': 'compat.sdk.install', 'status': 'passed', 'compatibility_contract_version': 1},
            {'case_id': 'compat.log.custom', 'status': 'passed'},
            {'case_id': 'compat.log.api', 'status': 'passed', 'compatibility_contract_version': 1},
            {'case_id': 'replay.context', 'status': 'observed'},
            {'case_id': 'replay.privacy', 'status': 'pending'},
            {'case_id': 'compat.trace.header', 'status': 'passed', 'details': {'header_count': 0}},
        ])
        cases = result['cases']
        self.assertEqual(cases[0]['common_case_id'], cases[1]['common_case_id'])
        self.assertIsNone(cases[2]['common_case_id'])
        self.assertEqual(cases[3]['common_case_id'], 'log.write')
        self.assertEqual(cases[4]['evidence_scope'], 'recording_context')
        self.assertFalse(cases[6]['criterion_verified'])
        self.assertEqual(result['counts']['observed'], 1)
        self.assertEqual(result['counts']['pending'], 1)
        self.assertTrue(all(row['delivery_status'] == 'unknown' for row in cases))

    def test_device_traffic_never_substitutes_for_missing_application_traffic(self):
        row = {'label': 'C1 baseline', 'scenario': 'baseline', 'state': 'single',
               'metrics': {'uid': {'scope': 'device_physical_interfaces', 'value': 9999,
                                   'status': 'complete'}, 'rum': {}, 'log': {}, 'replay': {}},
               'network_rate': {'avg': 999, 'max': 999}}
        view = network_summary_presentation([row], [99], 'en')
        self.assertEqual(view['network_chart']['series'][0]['values'], [None])


if __name__ == '__main__':
    unittest.main()
