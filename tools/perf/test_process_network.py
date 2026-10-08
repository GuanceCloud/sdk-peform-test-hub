import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ios/tools'))
from process_network import parse_counter
from process_network_evidence import load_process_network, process_network_window, process_network_timeline
from sdk_traffic import load_sdk_traffic, matrix_traffic_presentation


class ProcessNetworkTests(unittest.TestCase):
    def fixture(self, root):
        run = {'run_id': 'case', 'package': 'app.test', 'platform': 'ios', 'scenario': 'sdk_light',
               'device': {'simulator': True}, 'isolation_evidence': {'launch_id': 'launch', 'process_id': 42}}
        metadata = {'schema_version': 1, 'collector': 'macos_nettop_pid_v1', 'run_id': 'case',
                    'launch_id': 'launch', 'pid': 42, 'bundle_id': 'app.test', 'interval_ms': 1000,
                    'interfaces': 'all_including_loopback', 'protocols': ['tcp', 'udp'],
                    'boundary_policy': 'first_sample_at_or_after_phase_boundary', 'error': None}
        samples = [{'time_ms': i * 1000 + 100, 'monotonic_ms': i * 1000, 'pid': 42,
                    'rx_bytes': i * 100, 'tx_bytes': i * 50} for i in range(6)]
        events = [{'run_id': 'case', 'scenario': 'sdk_light', 'phase': phase,
                   'measurement_phase': 'measured', 'time_ms': when}
                  for phase, when in [('start', 1000), ('complete', 4000)]]
        folder = root / 'process-network'; folder.mkdir()
        (root / 'run.json').write_text(json.dumps(run))
        (folder / 'metadata.json').write_text(json.dumps(metadata))
        (folder / 'samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in samples))
        return run, metadata, samples, events

    def test_csv_column_order_and_pid_identity(self):
        columns, value = parse_counter(',bytes_out,bytes_in,', 42, None)
        self.assertIsNone(value)
        _, value = parse_counter('App.42,100,200,', 42, columns)
        self.assertEqual(value, {'rx_bytes': 200, 'tx_bytes': 100})
        self.assertIsNone(parse_counter('App.142,100,200,', 42, columns)[1])
        for line in ('App.42,-1,200,', 'App.42,1 MiB,200,', 'App.42,'):
            with self.assertRaises(ValueError):
                parse_counter(line, 42, columns)

    def test_timeline_uses_validated_host_samples_without_modifying_app_samples(self):
        from report_presentation import comparison_timelines
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); run, _, _, events = self.fixture(root)
            resources = [{'run_id': 'case', 'phase': 'measured', 'time_ms': 1100,
                          'elapsed_ms': 100, 'cpu_process_pct_total': 2,
                          'network_process_rx_bytes': None, 'network_process_tx_bytes': None}]
            original = copy.deepcopy(resources)
            evidence = load_process_network(root, run)
            rows, reason = process_network_timeline(evidence, events, run, resources)
            self.assertIsNone(reason)
            self.assertEqual([row['network_process_rx_bytes'] for row in rows], [100, 200, 300, 400])
            self.assertEqual([row['elapsed_ms'] for row in rows], [100, 1100, 2100, 3100])
            self.assertEqual(resources, original)
            html = comparison_timelines([('C2 sdk_light', {'run': run, 'resource_samples': resources,
                                                           'frame_samples': [], 'process_network_samples': rows})])
            self.assertNotIn('Process RX counter', html)
            self.assertNotIn('400.00 B', html)
            self.assertEqual(resources, original)
            broken = copy.deepcopy(evidence); broken['samples'][2]['rx_bytes'] = 0
            self.assertEqual(process_network_timeline(broken, events, run, resources)[0], [])

    def test_counter_difference_uses_observed_window_and_preserves_offsets(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); run, _, _, events = self.fixture(root)
            evidence = load_process_network(root, run)
            metric, rate = process_network_window(evidence, events, 'sdk_light', 'case')
            self.assertEqual(metric['value'], 450)
            self.assertEqual(metric['boundary_offsets_ms'], [100, 100])
            self.assertEqual(metric['coverage_ms'], 3000)
            self.assertEqual(metric['sample_count'], 3)
            self.assertEqual(rate['avg'], 150)
            self.assertEqual(metric['rx_bytes'], 300)
            self.assertEqual(metric['tx_bytes'], 150)
            # Completed connections remain represented by flat cumulative counts.
            for row in evidence['samples']:
                row.update(rx_bytes=100, tx_bytes=200)
            metric, _ = process_network_window(evidence, events, 'sdk_light', 'case')
            self.assertEqual(metric['value'], 0)
            self.assertEqual(metric['status'], 'complete')

    def test_reset_gaps_and_missing_boundaries_never_produce_delta_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); run, _, _, events = self.fixture(root)
            original = load_process_network(root, run)
            for mutate in (lambda rows: rows.pop(2),
                           lambda rows: rows[3].update(rx_bytes=0),
                           lambda rows: rows.__delitem__(slice(4, None)),
                           lambda rows: rows.__delitem__(slice(0, 3))):
                evidence = copy.deepcopy(original); mutate(evidence['samples'])
                metric, _ = process_network_window(evidence, events, 'sdk_light', 'case')
                self.assertIsNone(metric['value'])
                self.assertEqual(metric['status'], 'unavailable')
                self.assertTrue(metric['reason'])
            metric, _ = process_network_window(original, events[:1], 'sdk_light', 'case')
            self.assertIsNone(metric['value'])

    def test_cocos_diagnostics_window_closes_the_recorded_drain(self):
        from process_network import collection_end_ms
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); run, _, _, events = self.fixture(root)
            run.update(platform='cocos', native_platform='ios')
            (root / 'run.json').write_text(json.dumps(run))
            drain = {'run_id': 'case', 'scenario': 'sdk_light', 'phase': 'diagnostics_window',
                     'measurement_phase': 'drain', 'time_ms': 5000}
            rows = [*events, drain]
            metric, _ = process_network_window(load_process_network(root, run), rows,
                                               'sdk_light', 'case', traffic_phase='measured_and_drain')
            self.assertEqual(metric['status'], 'complete')
            self.assertEqual(metric['value'], 600)
            self.assertEqual(metric['coverage_ms'], 4000)
            self.assertEqual(collection_end_ms(rows, 'case'), 5000)
            for altered in ({**drain, 'measurement_phase': 'warmup'},
                            {**drain, 'run_id': 'other'}):
                invalid = [*events, altered]
                unavailable, _ = process_network_window(load_process_network(root, run), invalid,
                    'sdk_light', 'case', traffic_phase='measured_and_drain')
                self.assertEqual(unavailable['status'], 'unavailable')
                self.assertEqual(collection_end_ms(invalid, 'case'), 4000)

    def test_identity_error_and_clock_jump_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); run, metadata, samples, _ = self.fixture(root)
            folder = root / 'process-network'
            for field, value in [('pid', 9), ('run_id', 'other'), ('launch_id', 'other'),
                                 ('bundle_id', 'other'), ('error', 'permission denied'),
                                 ('interfaces', 'external'), ('interval_ms', 2000)]:
                (folder / 'metadata.json').write_text(json.dumps({**metadata, field: value}))
                self.assertIn('error', load_process_network(root, run))
            (folder / 'metadata.json').write_text(json.dumps(metadata))
            samples[2]['time_ms'] += 500
            (folder / 'samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in samples))
            self.assertIn('clock', load_process_network(root, run)['error'])

    def test_shared_model_prefers_pid_and_never_fills_failed_pid_with_background(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); _, metadata, _, events = self.fixture(root)
            (root / 'resource_samples.jsonl').write_text(json.dumps({
                'run_id': 'case', 'scenario': 'sdk_light', 'phase': 'measured',
                'sample_interval_ms': 3000, 'network_total_rx_bytes_per_sec': 99999,
                'network_total_tx_bytes_per_sec': 99999}) + '\n')
            model = load_sdk_traffic(root, events)
            group = next(g for g in model['scenario_totals'] if g['case_id'])
            self.assertEqual(group['metrics']['network_total']['value'], 450)
            self.assertEqual(group['metrics']['network_background']['value'], 599994)
            metadata['error'] = 'collector failed'
            (root / 'process-network/metadata.json').write_text(json.dumps(metadata))
            model = load_sdk_traffic(root, events)
            group = next(g for g in model['scenario_totals'] if g['case_id'])
            self.assertIsNone(group['metrics']['network_total']['value'])

    def test_delta_restored_for_same_collector_with_timing_in_both_languages(self):
        from test_sdk_traffic import SdkTrafficTests
        records, pairs, groups = SdkTrafficTests().repeated_traffic_fixture()
        for record in records:
            metrics = record['model']['scenario_totals'][0]['metrics']
            metric = metrics['network_total'] = dict(metrics['uid'])
            metric.update(scope='process', collector='macos_nettop_pid_v1', coverage_ms=60000,
                          boundary_offsets_ms=[100, 200], observed_start_ms=100, observed_end_ms=60100)
        for lang in ('en', 'zh'):
            for repeats in (None, groups):
                view = matrix_traffic_presentation(records, lang, baseline_pairs=pairs, repetition_groups=repeats)
                self.assertEqual(len(view['display_chart']['series']), 5)
                self.assertTrue(any(value is not None for value in view['display_chart']['series'][1]['values']))
                self.assertIn('1.5', view['display_chart']['note'])
                self.assertIn('60.000 s', str(view['rows']))
        records[1]['model']['scenario_totals'][0]['metrics']['network_total']['collector'] = 'other'
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs)
        self.assertIsNone(view['display_chart']['series'][1]['values'][1])


if __name__ == '__main__':
    unittest.main()
