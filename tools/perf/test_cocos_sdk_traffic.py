"""Native diagnostic exports keep one report model when hosted by Cocos."""
import importlib.util
import json
import unittest

from generate_matrix_report import render, summarize
from generate_report import generate
from generate_word_report import build_analysis, render_docx
from report_sections import SECTIONS
from sdk_traffic import load_sdk_traffic
import test_matrix_report as matrix_fixtures
from test_sdk_traffic import snapshot


class CocosSdkTrafficTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = matrix_fixtures.MatrixReportTests()
        self.fixtures.setUp()

    def tearDown(self):
        self.fixtures.tearDown()

    def fixture(self, native, *, invalid=False, missing=False):
        identifier = 'cocos-' + native + ('-invalid' if invalid else '-missing' if missing else '')
        def configure(run):
            run.update(native_platform=native, evidence_kind='synthetic_report_fixture',
                       native_sdk_versions={'sdk': '1.6.8-alpha.8' if native == 'ios' else '1.7.6-alpha07',
                                            'diagnostics': '1.6.8-alpha.8' if native == 'ios' else '0.1.0-alpha01'})
        path = self.fixtures.run_fixture(identifier, baseline='unavailable-baseline', changes=configure)
        source = 'GuanceSDK/Diagnostics FTDiagnostics' if native == 'ios' else 'ft-diagnostics FTDiagnostics'
        (path / 'sdk_diagnostics.json').write_text(json.dumps({
            'schema_version': 1, 'run_id': identifier, 'collector_source': source,
            'collector_version': '1.6.8-alpha.8' if native == 'ios' else '0.1.0-alpha01',
            'duration_ms': 3000, 'summary': snapshot(720, 120, 6, 6)}))
        measured = json.loads((path / 'stress.jsonl').read_text())
        measured.update(case_id='sdk_light.r1', measurement_phase='measured', repetition=1,
                        sdk_traffic_window={
                            'start': {'elapsed_realtime_ms': 1000, 'summary': snapshot(120, 20, 1, 1)},
                            'end': {'elapsed_realtime_ms': 2000, 'summary': snapshot(360, 60, 3, 3)}})
        if invalid:
            measured['duration_ms'] = 200
        if missing:
            measured['sdk_traffic_window']['end']['summary']['counters'].pop('log.upload_end.response_body_bytes.samples')
        events = [
            {'run_id': identifier, 'scenario': 'sdk_light', 'case_id': 'sdk_light.r1',
             'phase': 'warmup_complete', 'measurement_phase': 'warmup',
             'sdk_traffic_window': {
                 'start': {'elapsed_realtime_ms': 0, 'summary': dict(snapshot(), counters={})},
                 'end': {'elapsed_realtime_ms': 1000, 'summary': snapshot(120, 20, 1, 1)}}},
            measured,
            {'run_id': identifier, 'scenario': 'sdk_light', 'case_id': 'sdk_light.r1',
             'phase': 'drain_complete', 'measurement_phase': 'drain',
             'sdk_traffic_window': {
                 'start': {'elapsed_realtime_ms': 2000, 'summary': snapshot(360, 60, 3, 3)},
                 'end': {'elapsed_realtime_ms': 3000, 'summary': snapshot(720, 120, 6, 6)}}}]
        (path / 'stress.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in events))
        (path / 'summary.json').write_text(json.dumps({
            'run_id': identifier, 'status': 'upload_pending',
            'workload_status': 'completed', 'delivery_status': 'pending'}))
        resource = json.loads((path / 'resource_samples.jsonl').read_text())
        resource['scenario'] = 'sdk_light.r1'
        if native == 'android':
            resource.pop('memory_phys_footprint_bytes')
            resource.update(memory_pss_kb=2048, network_uid_rx_bytes_delta=900,
                            network_uid_tx_bytes_delta=100, network_uid_rx_bytes_per_sec=900,
                            network_uid_tx_bytes_per_sec=100)
        (path / 'resource_samples.jsonl').write_text(json.dumps(resource) + '\n')
        return path, events

    def test_native_diagnostics_match_single_matrix_and_word_for_both_cocos_targets(self):
        for native in ('android', 'ios'):
            for variant in ('complete', 'missing', 'invalid'):
                with self.subTest(native=native, variant=variant):
                    path, events = self.fixture(native, invalid=variant == 'invalid', missing=variant == 'missing')
                    raw = {file.name: file.read_bytes() for file in path.iterdir()}
                    single = generate(path)
                    matrix = summarize([path])
                    word = build_analysis([path])
                    expected = load_sdk_traffic(path, events)
                    self.assertEqual(single['sdk_traffic'], expected)
                    self.assertEqual(matrix['sdk_traffic'][0], single['sdk_traffic_evidence'])
                    self.assertEqual(word['sdk_traffic'], matrix['sdk_traffic'])
                    self.assertEqual(single['identity'], {'platform': native, 'framework': 'cocos', 'raw_platform': 'cocos'})
                    self.assertEqual(word['report_status'], matrix['report_status'])
                    self.assertEqual(single['status_dimensions'], matrix['sdk_traffic'][0]['status_dimensions'])
                    self.assertEqual(single['status_dimensions']['delivery'], 'pending')
                    self.assertNotEqual(single['status_dimensions']['verdict'], 'pass')
                    self.assertEqual(expected['windows'][0]['aggregate']['observed_total_bytes'], 840)
                    measured = next(window for window in expected['windows'] if window.get('phase') == 'measured')
                    self.assertEqual(measured['aggregate']['observed_total_bytes'], 240 if variant == 'missing' else 280)
                    self.assertEqual(measured['aggregate']['duration_ms'], 1000)
                    self.assertIn('FTDiagnostics', measured['source'])
                    totals = next(row for row in expected['scenario_totals'] if row['case_id'] == 'sdk_light.r1')
                    self.assertEqual(totals['metrics']['uid']['value'], 1000 if native == 'android' else None)
                    self.assertEqual(totals['metrics']['log']['value'], 240 if variant == 'missing' else 280)
                    if variant == 'missing':
                        self.assertEqual(totals['metrics']['log']['status'], 'partial')
                        self.assertIsNone(measured['rows'][0]['rx']['value'])
                    self.assertEqual(bool(matrix['excluded']), variant == 'invalid')
                    label = 'Cocos / ' + ('Android' if native == 'android' else 'iOS') + ' SDK transport traffic'
                    self.assertIn(label, (path / 'report.html').read_text())
                    self.assertIn(label, render(matrix, [path]))
                    self.assertIn('native_sdk_versions', (path / 'report.html').read_text())
                    if variant != 'invalid':
                        versions = matrix['groups'][0]['conditions']['native_sdk_versions']
                        self.assertEqual(versions, word['groups'][0]['conditions']['native_sdk_versions'])
                        self.assertIn(versions['sdk'], render(matrix, [path]))
                    for name, value in raw.items():
                        self.assertEqual((path / name).read_bytes(), value, 'Reports must preserve raw legacy identity/evidence')

    def test_android_native_probe_cumulative_uid_shape_reaches_all_report_models(self):
        path, events = self.fixture('android')
        # Sanitized shape of the native probe export: cumulative counters only,
        # including an explicit warmup boundary and a short final measured row.
        intervals = [('warmup', 1003.114, 1003.114, 107308, 51860),
                     ('warmup', 1036.676, 33.562, 107308, 51860),
                     ('measured', 2038.929, 1002.253, 122688, 61752),
                     ('measured', 3050.946, 1012.017, 138068, 71643),
                     ('measured', 3072.506, 21.56, 138068, 71643),
                     ('drain', 15339.959, 12267.453, 145063, 287519)]
        rows = [dict(run_id='cocos-android', scenario='sdk_light.r1', phase=phase,
                     elapsed_ms=elapsed, sample_interval_ms=interval,
                     network_uid_rx_bytes=rx, network_uid_tx_bytes=tx,
                     resource_collector='android_native_resource_probe_v1')
                for phase, elapsed, interval, rx, tx in intervals]
        raw = ''.join(json.dumps(row) + '\n' for row in rows)
        (path / 'resource_samples.jsonl').write_text(raw)
        single = generate(path)
        matrix = summarize([path])
        word = build_analysis([path])
        self.assertEqual(single['sdk_traffic_evidence'], matrix['sdk_traffic'][0])
        self.assertEqual(matrix['sdk_traffic'], word['sdk_traffic'])
        totals = next(item for item in single['sdk_traffic']['scenario_totals'] if item['case_id'] == 'sdk_light.r1')
        self.assertEqual(totals['metrics']['uid']['value'], 50543)
        self.assertEqual(totals['metrics']['uid']['status'], 'complete')
        self.assertAlmostEqual(totals['metrics']['uid']['coverage_ms'], 2035.83)
        self.assertAlmostEqual(totals['uid_rate']['avg'], 50543 * 1000 / 2035.83)
        self.assertEqual((path / 'resource_samples.jsonl').read_text(), raw)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_cocos_android_and_ios_diagnostic_values_render_in_both_formats(self):
        from docx import Document
        paths = [self.fixture(native)[0] for native in ('android', 'ios')]
        analysis = build_analysis(paths)
        html = render(summarize(paths), paths)
        output = self.fixtures.root / 'cocos-diagnostics.docx'
        render_docx(analysis, output)
        doc = Document(output)
        paragraphs = '\n'.join(p.text for p in doc.paragraphs)
        for label in ('Cocos / Android SDK transport traffic: cocos-android',
                      'Cocos / iOS SDK transport traffic: cocos-ios',
                      'GuanceSDK/Diagnostics FTDiagnostics 1.6.8-alpha.8',
                      '≥ 840.00 B', '≥ 280.00 B'):
            self.assertIn(label, html)
            self.assertIn(label, paragraphs)
        self.assertEqual([p.text for p in doc.paragraphs if p.style.name == 'Heading 1'],
                         [en for _, en, _ in SECTIONS])
        self.assertEqual([html.index('<h2>' + en + '</h2>') for _, en, _ in SECTIONS],
                         sorted(html.index('<h2>' + en + '</h2>') for _, en, _ in SECTIONS))

    def test_corrupt_cocos_diagnostics_are_unavailable_in_all_presentations(self):
        path, _ = self.fixture('ios')
        (path / 'sdk_diagnostics.json').write_text('{bad')
        single = generate(path)
        matrix = summarize([path])
        word = build_analysis([path])
        self.assertIsNone(single['sdk_traffic'])
        self.assertEqual(matrix['sdk_traffic'], word['sdk_traffic'])
        self.assertEqual(single['sdk_traffic_evidence'], matrix['sdk_traffic'][0])
        self.assertIn('SDK traffic artifact could not be normalized', render(matrix, [path]))
        self.assertEqual(len(matrix['runs']), 1)


if __name__ == '__main__':
    unittest.main()
