"""Synthetic coverage for the specialized iOS network report presentation."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from generate_ios_network_report import generate
from report_sections import SECTIONS


class IOSNetworkReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.run_dir = self.root / 'fixture-run'
        self.run_dir.mkdir()
        self.run = {'run_id': 'fixture-run', 'platform': 'ios', 'scenario': 'sdk_light', 'synthetic': True,
                    'http_workload_id': 'synthetic-fixed', 'build_type': 'debug',
                    'device': {'model': 'synthetic-simulator'}}
        (self.run_dir / 'run.json').write_text(json.dumps(self.run))
        self.matrix = self.root / 'matrix.json'
        self.matrix.write_text(json.dumps({'cases': [{'run_dir': 'fixture-run'}]}))
        self.summary = {'status': 'upload_pending', 'delivery_status': 'pending',
                        'upload_completion': {'http_400_count': 1}}
        self.analysis = {'groups': [{'conditions': {'scenario': 'sdk_light', 'config': {'rate_per_second': 20}},
                                     'metrics': {'network_workload_tx_bytes_per_sec': {'median': 1024},
                                                 'network_workload_rx_bytes_per_sec': {'median': 512}},
                                     'valid_repetitions': 1, 'run_ids': ['fixture-run'],
                                     'paired_deltas': {}, 'paired_repetitions': 0,
                                     'independent_baselines': 0, 'concerns': ['delivery pending']}],
                         'excluded': []}

    def generate(self, lang='zh'):
        with patch('generate_ios_network_report.load_run', return_value={'run': self.run, 'summary': self.summary}), \
             patch('generate_ios_network_report.summarize', return_value=self.analysis):
            return generate(self.matrix, self.root / 'output', lang=lang)

    def test_diagnostics_and_process_counters_are_visible_without_proxy(self):
        self.analysis['groups'][0]['group_id'] = 'group-light'
        model = {'lifecycle_windows': [{'case_id': 'sdk_light', 'phase': 'measured_and_drain',
                    'source': 'synthetic diagnostics', 'aggregate': {'observed_total_bytes': 140,
                        'status': 'complete', 'missing_components': []}}],
                 'lifecycle_scenario_totals': [{'case_id': 'sdk_light', 'scenario': 'sdk_light',
                    'metrics': {'network_total': {'value': 2000, 'status': 'complete', 'scope': 'process',
                                    'phase': 'measured_and_drain', 'collector': 'synthetic_pid'},
                                'rum': {'value': 140, 'status': 'complete', 'phase': 'measured_and_drain'}}}]}
        self.analysis['sdk_traffic'] = [{'run_id': 'fixture-run', 'scenario': 'sdk_light', 'model': model}]
        report = self.generate(lang='en')
        result = json.loads((report.parent / 'network_summary.json').read_text())
        self.assertEqual(result['sdk_upload_availability'], 'complete_http_body_observation')
        self.assertEqual(result['proxy_availability'], 'not_collected_in_source_runs')
        self.assertEqual(result['rows'][0]['sdk_upload_bytes'], 140)
        self.assertEqual(result['rows'][0]['combined_app_network_bytes'], 2000)
        self.assertIn('measurement', report.read_text())
        model['lifecycle_windows'][0]['aggregate']['status'] = 'partial'
        report = self.generate(lang='en')
        result = json.loads((report.parent / 'network_summary.json').read_text())
        self.assertIsNone(result['rows'][0]['sdk_upload_bytes'])
        self.assertEqual(result['rows'][0]['sdk_http_body_observation']['value'], 140)

    def test_proxy_is_partial_evidence_in_all_eight_sections(self):
        self.run.update(sdk_version='unified-1', session_replay_version='unified-1', diagnostics_version='unified-1')
        proxy = {'schema_version': 1, 'source': 'mitmproxy_external_forwarding_proxy',
                 'run_id': 'fixture-run', 'by_channel': {'rum': {'flows': 2, 'tx_http_body_bytes': 123,
                                                                'rx_http_body_bytes': None,
                                                                'tx_coverage_complete': True,
                                                                'rx_coverage_complete': False}},
                 'unattributed_flow_count': 1, 'mixed_run_flow_count': 0}
        (self.run_dir / 'sdk_proxy_traffic.json').write_text(json.dumps(proxy))
        report = self.generate()
        html = report.read_text()
        environment = html.split('id="section-environment"', 1)[1].split('</section>', 1)[0]
        self.assertIn('GuanceSDK: unified-1', environment)
        self.assertNotIn('GuanceSDK/', environment)
        positions = [html.index(f'id="section-{name}"') for name, _, _ in SECTIONS]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('123 bytes', html)
        self.assertNotIn('外部代理观测', html)
        self.assertIn('合成数据预览', html)
        self.assertIn('待确认', html)
        model = json.loads((report.parent / 'network_summary.json').read_text())
        self.assertEqual(model['sdk_upload_availability'], 'partial_http_body_observation')
        self.assertIsNone(model['rows'][0]['sdk_upload_bytes'])
        self.assertEqual(model['proxy_observations'][0]['tx_http_body_bytes'], 123)
        self.assertIn('fixture-run/sdk_proxy_traffic.json', model['source_hashes'])
        self.assertEqual(model['status_dimensions_by_run']['fixture-run']['delivery'], 'pending')

    def test_proxy_identity_mismatch_is_rejected(self):
        proxy = {'schema_version': 1, 'source': 'mitmproxy_external_forwarding_proxy',
                 'run_id': 'another-run', 'by_channel': {}}
        (self.run_dir / 'sdk_proxy_traffic.json').write_text(json.dumps(proxy))
        with self.assertRaisesRegex(ValueError, 'does not match run identity'):
            self.generate()

    def test_unattributed_capture_is_visible_without_inventing_sdk_bytes(self):
        proxy = {'schema_version': 1, 'source': 'mitmproxy_external_forwarding_proxy',
                 'run_id': 'fixture-run', 'by_channel': {},
                 'unattributed_flow_count': 3, 'mixed_run_flow_count': 1}
        (self.run_dir / 'sdk_proxy_traffic.json').write_text(json.dumps(proxy))
        report = self.generate()
        model = json.loads((report.parent / 'network_summary.json').read_text())
        self.assertEqual(model['sdk_upload_availability'], 'capture_without_attributed_flows')
        self.assertEqual(model['proxy_observations'][0]['unknown_flows'], 3)
        self.assertIsNone(model['rows'][0]['sdk_upload_bytes'])
        self.assertNotIn('unattributed_only', report.read_text())

    def test_english_variant_uses_the_same_sections_and_values(self):
        chinese = self.generate()
        chinese_model = json.loads((chinese.parent / 'network_summary.json').read_text())
        english = self.generate(lang='en')
        html = english.read_text()
        self.assertIn('<html lang="en">', html)
        self.assertIn('Synthetic preview; not performance acceptance.', html)
        self.assertNotIn('SDK HTTP body bytes (TX + RX; recorded window)', html)
        self.assertNotIn('class="language-switch"', html)
        self.assertEqual(html.count('class="report-section"'), len(SECTIONS))
        self.assertEqual(chinese_model, json.loads((english.parent / 'network_summary.json').read_text()))


if __name__ == '__main__':
    unittest.main()
