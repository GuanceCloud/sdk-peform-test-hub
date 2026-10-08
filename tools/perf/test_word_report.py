import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from generate_matrix_report import collect_inputs
from generate_report import generate, load_run
from generate_word_report import build_analysis, main, metric_row, render_docx
from report_sections import SECTIONS
from sdk_traffic import load_sdk_traffic
import test_matrix_report as matrix_fixtures


class WordReportTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_verdict_diagnostics_match_shared_projection(self):
        from docx import Document
        from report_presentation import verdict_diagnostics
        paths = [self.fixture.run_fixture('source-base'),
                 self.fixture.run_fixture('source-sdk', baseline='source-base')]
        analysis = build_analysis(paths)
        for lang in ('en', 'zh'):
            output = self.root / f'diagnostics-{lang}.docx'
            render_docx(analysis, output, lang)
            tables = [[[cell.text for cell in row.cells] for row in table.rows]
                      for table in Document(output).tables]
            header = 'Diagnostic source' if lang == 'en' else '诊断来源'
            diagnostic = next(table for table in tables if header in table[0])
            self.assertEqual(diagnostic[1:], [[row[key] for key in ('scope', 'source', 'evidence')]
                             for row in verdict_diagnostics(analysis, lang)])

    def setUp(self):
        self.fixture = matrix_fixtures.MatrixReportTests()
        self.fixture.setUp()
        self.root = self.fixture.root

    def tearDown(self):
        self.fixture.tearDown()

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_repeated_traffic_html_and_word_share_grouped_values_and_raw_evidence(self):
        from docx import Document
        from generate_matrix_report import render
        from test_sdk_traffic import SdkTrafficTests
        traffic, pairs, _ = SdkTrafficTests().repeated_traffic_fixture()
        paths = [self.fixture.run_fixture(record['run_id'], baseline=pairs.get(record['run_id'], {}).get('baseline_run_id'))
                 for record in traffic]
        analysis = build_analysis(paths)
        by_run = {record['run_id']: record for record in traffic}
        for record in analysis['sdk_traffic']:
            record['model']['scenario_totals'] = by_run[record['run_id']]['model']['scenario_totals']
        for lang in ('en', 'zh'):
            output = self.root / f'repeated-traffic-{lang}.docx'
            render_docx(analysis, output, lang)
            tables = [[[cell.text for cell in row.cells] for row in table.rows]
                      for table in Document(output).tables]
            header = 'Total network' if lang == 'en' else '总网络流量'
            traffic_tables = [table for table in tables if header in table[0]
                              and ('Δ vs baseline' if lang == 'en' else '相对基线增量') in table[0]]
            self.assertEqual([len(table) for table in traffic_tables], [3, 7])
            grouped = traffic_tables[0]
            self.assertEqual(grouped[1][0], 'C1 baseline')
            self.assertEqual(grouped[2][0], 'C2 sdk_light')
            self.assertIn('+200.00 B; n=3/3', grouped[2][2])
            html = render(analysis, lang=lang)
            chart = html.split('id="sdk-traffic-matrix"', 1)[1].split('</svg>', 1)[0]
            self.assertIn('C1 baseline', chart)
            self.assertIn('C2 sdk_light', chart)
            self.assertNotIn('[r', chart)
            self.assertIn('200.00 B', chart)
            self.assertIn('C2 sdk_light [r3]', html)
            for row in grouped[1:]:
                for cell in row[2:]:
                    self.assertIn(cell, html)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_direct_android_word_command_uses_shared_sections_and_analysis(self):
        from docx import Document
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
            run['config'] = {'scenario': 'baseline', 'baseline_rate_per_second': 20,
                             'duration_seconds': 1, 'thread_count': 1,
                             'enable_log': True, 'enable_rum': True, 'enable_trace': True}
        path = self.fixture.run_fixture('android-direct-word', changes=android)
        output = self.root / 'android-direct-word.docx'
        command = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_word_report.py'
        result = subprocess.run([sys.executable, str(command), str(path), str(output)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.text for p in Document(output).paragraphs if p.style.name == 'Heading 1'],
                         [en for _, en, _ in SECTIONS])
        analysis = json.loads(output.with_suffix('.analysis.json').read_text())
        self.assertEqual(analysis['groups'][0]['valid_repetitions'], 1)
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_direct_android_word_command_retains_pending_evidence(self):
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
        path = self.fixture.run_fixture('android-pending-word', changes=android)
        (path / 'summary.json').write_text(json.dumps({
            'run_id': 'android-pending-word', 'status': 'upload_pending',
            'workload_status': 'completed', 'delivery_status': 'pending'}))
        output = self.root / 'android-pending-word.docx'
        command = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_word_report.py'
        result = subprocess.run([sys.executable, str(command), str(path), str(output)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(output.is_file())
        analysis = json.loads(output.with_suffix('.analysis.json').read_text())
        self.assertEqual(analysis['groups'][0]['valid_repetitions'], 1)
        self.assertFalse(analysis['excluded'])
        self.assertEqual(analysis['runs'][0]['status_dimensions']['delivery'], 'pending')
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_word_charts_support_sdk_only_series_with_a_baseline(self):
        baseline = self.fixture.run_fixture('chart-baseline')
        sdk = self.fixture.run_fixture('chart-sdk', baseline='chart-baseline')
        output = self.root / 'paired-charts.docx'
        render_docx(build_analysis([baseline, sdk]), output)
        self.assertTrue(output.is_file())

    def test_word_capacity_units_preserve_signed_values_and_missing_data(self):
        values = {'median': 147700000000, 'min': 147600000000, 'max': 148000000000, 'count': 3}
        self.assertEqual(metric_row('disk_usable_bytes_min', values, 'en')[1:4],
                         ['GB', '147.700', '147.600 – 148.000'])
        self.assertEqual(metric_row('disk_run_dir_bytes_growth', {'median': -2000000, 'min': -3000000, 'max': -1000000}, 'en')[1:4],
                         ['MB', '-2.000', '-3.000 – -1.000'])
        memory = {'median': 2 * 1024 ** 3, 'min': 1024 ** 3, 'max': 3 * 1024 ** 3}
        self.assertEqual(metric_row('memory_phys_footprint_bytes', memory, 'en')[1:4],
                         ['GiB', '2.000', '1.000 – 3.000'])
        self.assertEqual(metric_row('disk_usable_bytes_min', {}, 'en')[2], 'N/A')

    def test_units_keep_cpu_points_memory_and_ratios_distinct(self):
        values = {'median': 1048576, 'min': 524288, 'max': 2097152, 'count': 3}
        self.assertEqual(metric_row('memory_phys_footprint_bytes_delta', values, 'en')[1:4], ['MiB', '1.000', '0.500 – 2.000'])
        values.update(median=5, min=4, max=6)
        self.assertEqual(metric_row('cpu_process_pct_total_delta', values, 'en')[1:3], ['pp', '5.000'])
        values.update(median=.95)
        self.assertEqual(metric_row('throughput_ratio', values, 'en')[1:3], ['%', '95.000'])
        self.assertEqual(metric_row('replay_saved_fps', {}, 'en')[2], 'N/A')

    def test_recomputed_values_redaction_and_source_hashes(self):
        def private_config(run):
            run['requested_config']['sdk_config']['sdk'] = {'clientToken': 'PRIVATE_SENTINEL'}
        path = self.fixture.run_fixture('run', changes=private_config)
        (path/'report_summary.json').write_text(json.dumps({'metrics': {'cpu_process_pct_total': 99999}}))
        result = build_analysis([path])
        self.assertEqual(result['groups'][0]['metrics']['cpu_process_pct_total']['median'], 10)
        self.assertNotIn('PRIVATE_SENTINEL', json.dumps(result))
        self.assertTrue(all(len(row['sha256']) == 64 for row in result['source_files']))
        self.assertEqual(result['acceptance_gate'], 'not_evaluated')
        self.assertIsNone(result['recommendation'])

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_word_opening_configuration_uses_shared_case_label(self):
        from docx import Document
        path = self.fixture.run_fixture('case', changes=lambda run: run.update(matrix_case_id='light-baseline-r1'))
        analysis = build_analysis([path])
        self.assertEqual(analysis['source_case_ids']['case'], 'light-baseline-r1')
        output = self.root / 'case-overview.docx'
        render_docx(analysis, output, 'en')
        report = Document(output)
        self.assertIn('Configuration Overview', [paragraph.text for paragraph in report.paragraphs])
        rows = [' | '.join(cell.text for cell in row.cells) for table in report.tables for row in table.rows]
        self.assertTrue(any('C1 baseline' in row and 'light-baseline-r1' in row and 'off' in row for row in rows))

    def test_shared_resource_comparison_units_are_not_lost_in_word(self):
        from generate_report import METRICS
        from generate_word_report import metric_info
        for lang in ('en', 'zh'):
            for key in METRICS:
                for suffix in ('', '_delta', '_peak_delta'):
                    with self.subTest(lang=lang, metric=key + suffix):
                        self.assertTrue(metric_info(key + suffix, lang)[1])
            for key in ('network_uid_total_bytes_per_sec_delta', 'network_uid_rx_bytes_per_sec_delta',
                        'network_uid_tx_bytes_per_sec_delta'):
                self.assertEqual(metric_info(key, lang)[1], 'B/s')
            self.assertEqual(metric_info('fd_count_peak_delta', lang)[1], 'count')
            self.assertEqual(metric_info('thread_count_peak_delta', lang)[1], 'count')
            self.assertEqual(metric_info('collector_duration_ms_delta', lang)[1], 'ms')
            self.assertEqual(metric_info('memory_pss_kb_peak_delta', lang)[1:], ('MiB', 1024))
            self.assertEqual(metric_info('sample_inflight_peak', lang)[1:], ('count', 1))

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_word_shows_shared_throughput_count_source(self):
        from docx import Document
        path = self.fixture.run_fixture('count-source')
        event = json.loads((path / 'stress.jsonl').read_text())
        event.update(sample_completed_count=16, completed_rate_per_second=999)
        (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
        analysis = build_analysis([path])
        self.assertEqual(analysis['runs'][0]['metrics']['actual_rate_per_second'], 16)
        output = self.root / 'count-source.docx'
        render_docx(analysis, output, 'en')
        cells = '\n'.join(cell.text for table in Document(output).tables
                          for row in table.rows for cell in row.cells)
        self.assertIn('sample_completed_count', cells)
        self.assertNotIn('legacy_attempted_value', cells)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_word_uses_matrix_acceptance_verdict_from_the_same_profile(self):
        from docx import Document
        path = self.fixture.run_fixture('one-round')
        group_id = build_analysis([path])['groups'][0]['group_id']
        profile = {'schema_version': 1, 'profile_id': 'synthetic-word-fixture',
                   'version': 'fixture-v1',
                   'target': {'platform': 'cocos', 'device_tier': 'fixture-tier',
                              'device_models': ['unit-test-only']},
                   'cases': {group_id: {
                       'delivery_policy': 'not_required', 'comparison_required': False,
                       'rules': [{'metric_id': 'cpu_process_pct_total',
                                  'definition': {'version': '1', 'unit': '%',
                                                 'scope': 'measured_process_all_active_cores',
                                                 'method': 'median_of_duration_weighted_run_means'},
                                  'operator': 'max', 'limit': 11, 'min_valid_count': 3,
                                  'min_coverage_ms_per_run': 1000}]}}}
        analysis = build_analysis([path], acceptance_profile=profile, assessment_scope='acceptance')
        self.assertEqual(analysis['acceptance_gate'], 'evaluated')
        self.assertEqual(analysis['report_status']['threshold_version'], 'fixture-v1')
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')
        output = self.root / 'acceptance.docx'
        render_docx(analysis, output, 'en')
        paragraphs = '\n'.join(paragraph.text for paragraph in Document(output).paragraphs)
        self.assertIn('Rule version: synthetic-word-fixture · fixture-v1', paragraphs)
        self.assertIn('Performance verdict: Cannot determine whether performance meets the limits', paragraphs)
        self.assertIn('This report evaluates the declared versioned acceptance rules', paragraphs)
        self.assertNotIn('Device acceptance is not evaluated', paragraphs)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_android_run_uses_shared_eight_section_word_model(self):
        from docx import Document
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
            run['config'] = {'scenario': 'baseline', 'baseline_rate_per_second': 20,
                             'duration_seconds': 1, 'thread_count': 1,
                             'enable_log': True, 'enable_rum': True, 'enable_trace': True}
            run.pop('requested_config')
        path = self.fixture.run_fixture('android', changes=android)
        raw_run = json.loads((path / 'run.json').read_text())
        raw_run.pop('scenario')
        (path / 'run.json').write_text(json.dumps(raw_run))
        event = json.loads((path / 'stress.jsonl').read_text())
        event['sample_count'] = event.pop('value')
        (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
        (path / 'sdk_applied_config.json').write_text(json.dumps({
            'schema_version': 1, 'run_id': 'android',
            'evidence_level': 'api_calls_returned_no_sdk_internal_readback',
            'FTSDKConfig': {'debug': False}}))
        analysis = build_analysis([path])
        self.assertEqual(len(analysis['groups']), 1)
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')
        self.assertFalse(analysis['groups'][0]['conditions']['applied_config']['FTSDKConfig']['debug'])
        self.assertTrue(any(row['file'] == 'sdk_applied_config.json' for row in analysis['source_files']))
        output = self.root / 'android.docx'
        render_docx(analysis, output, 'en')
        doc = Document(output)
        self.assertEqual([p.text for p in doc.paragraphs if p.style.name == 'Heading 1'],
                         [en for _, en, _ in SECTIONS])
        self.assertIn('Android', doc.paragraphs[0].text)
        self.assertIn('Workload achievement: Workload achievement needs more evidence', '\n'.join(p.text for p in doc.paragraphs))
        self.assertIn('api_calls_returned_no_sdk_internal_readback', '\n'.join(p.text for p in doc.paragraphs))

    def test_android_applied_config_rejects_unknown_schema(self):
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
        path = self.fixture.run_fixture('android', changes=android)
        (path / 'sdk_applied_config.json').write_text(json.dumps({
            'schema_version': 2, 'run_id': 'android'}))
        with self.assertRaisesRegex(ValueError, 'unsupported schema_version'):
            load_run(path)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_pending_android_run_supports_exploratory_statistics_without_confirming_delivery(self):
        from docx import Document
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
        path = self.fixture.run_fixture('pending-android', changes=android)
        raw_run = json.loads((path / 'run.json').read_text())
        raw_run['requested_config']['sdk_config']['sdk'] = {'clientToken': 'PRIVATE_SENTINEL'}
        (path / 'run.json').write_text(json.dumps(raw_run))
        resource = json.loads((path / 'resource_samples.jsonl').read_text())
        resource['memory_pss_kb'] = 2048
        (path / 'resource_samples.jsonl').write_text(json.dumps(resource) + '\n')
        (path / 'summary.json').write_text(json.dumps({
            'run_id': 'pending-android', 'status': 'upload_pending',
            'workload_status': 'completed', 'delivery_status': 'pending'}))
        snapshot = {'schema_version': 1, 'session_id': 'synthetic-session',
                    'state': 'stopped', 'incomplete': True, 'in_flight_uploads': 1,
                    'counters': {'log.upload_end.observations': 1,
                                 'log.upload_end.request_body_bytes': 120,
                                 'log.upload_end.request_body_bytes.samples': 1,
                                 'log.upload_end.response_body_bytes': 20,
                                 'log.upload_end.response_body_bytes.samples': 1}}
        (path / 'sdk_diagnostics.json').write_text(json.dumps({
            'schema_version': 1, 'run_id': 'pending-android',
            'summary': snapshot, 'duration_ms': 1000}))
        analysis = build_analysis([path])
        self.assertNotIn('PRIVATE_SENTINEL', json.dumps(analysis))
        self.assertEqual(analysis['groups'][0]['valid_repetitions'], 1)
        self.assertFalse(analysis['excluded'])
        single = generate(path)
        self.assertEqual(analysis['report_status'], single['report_status'])
        self.assertEqual(analysis['runs'][0]['metrics']['cpu_process_pct_total'],
                         single['resource_statistics']['cpu_process_pct_total']['avg'])
        self.assertEqual(analysis['runs'][0]['metrics']['memory_pss_kb'],
                         single['resource_statistics']['memory_pss_kb']['avg'])
        self.assertEqual((analysis['report_status']['execution'],
                          analysis['report_status']['measurement'],
                          analysis['report_status']['delivery']),
                         ('completed', 'exploratory', 'pending'))
        traffic = analysis['android_sdk_traffic'][0]['model']
        self.assertEqual(analysis['android_sdk_traffic'][0]['status_dimensions']['delivery'], 'pending')
        self.assertEqual(traffic, load_sdk_traffic(path, load_run(path)['stress']))
        self.assertEqual(traffic['windows'][0]['aggregate']['status'], 'partial')
        self.assertTrue(any(row['file'] == 'sdk_diagnostics.json' for row in analysis['source_files']))
        output = self.root / 'pending-android.docx'
        render_docx(analysis, output, 'en')
        document = Document(output)
        self.assertEqual([p.text for p in document.paragraphs if p.style.name == 'Heading 1'],
                         [en for _, en, _ in SECTIONS])
        paragraphs = '\n'.join(p.text for p in document.paragraphs)
        self.assertIn('Total network and SDK HTTP body traffic', paragraphs)
        self.assertIn('C1 baseline · Device and versions', paragraphs)
        self.assertIn('C1 baseline · Case and configuration', paragraphs)
        self.assertNotIn('140.00 B', paragraphs)
        self.assertIn('Delivery status is reported separately from workload completion', paragraphs)
        table_text = '\n'.join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
        self.assertIn('Android PSS', table_text)
        self.assertIn('2.000', table_text)
        chinese = self.root / 'pending-android-zh.docx'
        render_docx(analysis, chinese, 'zh')
        chinese_text = '\n'.join(p.text for p in Document(chinese).paragraphs)
        self.assertIn('总网络流量与 SDK HTTP 正文流量', chinese_text)
        self.assertIn('整轮入库', chinese_text)

        # A stopped workload with pending delivery remains excluded and readable.
        (path / 'summary.json').write_text(json.dumps({
            'run_id': 'pending-android', 'status': 'upload_pending',
            'workload_status': 'stopped', 'delivery_status': 'pending'}))
        stopped = build_analysis([path])
        self.assertFalse(stopped['groups'])
        self.assertEqual(stopped['excluded'][0]['run_id'], 'pending-android')
        self.assertNotIn('excluded_run_context', stopped)
        with self.assertRaisesRegex(ValueError, 'No completed runs'):
            render_docx(stopped, self.root / 'stopped.docx')

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_malformed_android_traffic_is_reported_as_unavailable(self):
        from docx import Document
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
        path = self.fixture.run_fixture('bad-traffic', changes=android)
        (path / 'sdk_diagnostics.json').write_text('{broken')
        analysis = build_analysis([path])
        item = analysis['android_sdk_traffic'][0]
        self.assertIsNone(item['model'])
        self.assertIn('could not be normalized', item['unavailable_reason'])
        output = self.root / 'bad-traffic.docx'
        render_docx(analysis, output, 'en')
        text = '\n'.join(p.text for p in Document(output).paragraphs)
        self.assertIn('SDK traffic artifact could not be normalized', text)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_pending_ios_proxy_traffic_matches_single_model_and_rejects_wrong_run(self):
        from docx import Document
        def ios(run):
            run['platform'] = 'ios'
            run['scenario'] = 'sdk_light'
        path = self.fixture.run_fixture('pending-ios', changes=ios)
        (path / 'summary.json').write_text(json.dumps({
            'run_id': 'pending-ios', 'status': 'upload_pending',
            'workload_status': 'completed', 'delivery_status': 'pending'}))
        proxy = {'schema_version': 1, 'run_id': 'pending-ios',
                 'status': 'observed_partial', 'acknowledgement_level': 'http_response_only',
                 'tagged_flow_count': 1, 'mixed_run_flow_count': 2,
                 'unattributed_flow_count': 3, 'whole_round_delivery_confirmed': False,
                 'successful_http_response_count': 1,
                 'failed_or_missing_response_count': 0,
                 'scope': 'Tagged HTTP body bytes only; headers are unavailable.',
                 'by_channel': {'rum': {'flows': 1, 'tx_coverage_complete': True,
                                        'tx_http_body_bytes': 123, 'rx_coverage_complete': True,
                                        'rx_http_body_bytes': 0}}}
        (path / 'sdk_proxy_traffic.json').write_text(json.dumps(proxy))
        analysis = build_analysis([path])
        self.assertEqual(analysis['external_proxy_traffic'], [proxy])
        single_status = generate(path)['report_status']
        for key in ('execution', 'measurement', 'delivery', 'verdict'):
            self.assertEqual(analysis['report_status'][key], single_status[key])
        # Grouped analysis additionally reports the absent comparison baseline;
        # it must keep the same delivery and acceptance status as the single run.
        self.assertFalse(analysis['runs'][0]['pair']['eligible'])
        self.assertTrue(any(row['file'] == 'sdk_proxy_traffic.json' for row in analysis['source_files']))
        output = self.root / 'pending-ios.docx'
        render_docx(analysis, output, 'en')
        document = Document(output)
        paragraphs = '\n'.join(paragraph.text for paragraph in document.paragraphs)
        self.assertNotIn('External SDK proxy traffic', paragraphs)
        self.assertIn('Total network and SDK HTTP body traffic', paragraphs)
        self.assertEqual(analysis['external_proxy_traffic'][0]['by_channel']['rum']['tx_http_body_bytes'], 123)
        proxy['run_id'] = 'another-run'
        (path / 'sdk_proxy_traffic.json').write_text(json.dumps(proxy))
        with self.assertRaisesRegex(ValueError, 'another run'):
            build_analysis([path])

    def test_matrix_links_resolve_relative_and_reject_conflicts(self):
        path = self.fixture.run_fixture('run')
        manifest = self.root/'matrix.json'
        manifest.write_text(json.dumps({'platform': 'cocos', 'cases': [{'run_dir': 'run', 'baseline_run_id': 'base1'}, {'status': 'pending'}]}))
        paths, links, planned = collect_inputs([], [manifest])
        self.assertEqual(paths, [path]); self.assertEqual(links, {'run': 'base1'}); self.assertEqual(len(planned), 1)
        analysis = build_analysis(paths, links, planned)
        self.assertEqual(analysis['report_status']['planned_count'], 1)
        self.assertEqual(analysis['report_status']['excluded_count'], 0)
        self.assertEqual(analysis['pending'], [])
        self.assertEqual(analysis['excluded'], [])
        self.assertEqual(analysis['report_status']['measurement'], 'exploratory')
        second = self.root/'matrix2.json'
        second.write_text(json.dumps({'cases': [{'run_dir': 'run', 'baseline_run_id': 'base2'}]}))
        with self.assertRaisesRegex(ValueError, 'conflicting baseline'):
            collect_inputs([], [manifest, second])

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_docx_has_platform_configuration_limits_and_no_false_replay_application(self):
        from docx import Document
        def edit(run):
            run['effective_config'] = {'sdk': {'sdk_initialized': False}}
            run['engine'].update(configured_fps=60, render_scale_requested=.75, render_scale_effective=.75)
        path = self.fixture.run_fixture('baseline', changes=edit)
        output = self.root/'report.docx'
        render_docx(build_analysis([path]), output, 'zh')
        doc = Document(output)
        self.assertEqual(doc.paragraphs[0].style.name, 'Title')
        self.assertFalse(doc.styles['Title'].element.xpath('./w:pPr/w:pBdr'))
        self.assertIn('Cocos', doc.paragraphs[0].text)
        config = next(table for table in doc.tables if any(row.cells[0].text == '游戏 FPS' for row in table.rows))
        rows = {row.cells[0].text: [c.text for c in row.cells] for row in config.rows}
        self.assertEqual(rows['Replay 采集 FPS'][2], 'N/A')
        self.assertEqual(rows['渲染比例'][1:], ['0.75', '0.75'])
        paragraphs = '\n'.join(p.text for p in doc.paragraphs)
        self.assertEqual([p.text for p in doc.paragraphs if p.style.name == 'Heading 1'],
                         [zh for _, _, zh in SECTIONS])
        self.assertIn('仅功能证据', paragraphs)
        self.assertIn('资源实测值与基线差值由用户自行判断', paragraphs)
        self.assertIn('报告有效性：报告数据证据不足', paragraphs)
        self.assertIn('负载达成：需补充证据或复测', paragraphs)
        self.assertIn('缺少负载评估证据', paragraphs)
        self.assertIn('N/A', paragraphs)
        # SDK-only call charts are omitted for an SDK-off baseline.
        self.assertGreaterEqual(len(doc.inline_shapes), 4)
        status = next(table for table in doc.tables if table.cell(0, 0).text == '运行')
        self.assertEqual([cell.text for cell in status.rows[0].cells], ['运行', '执行', '测量', '上传'])
        with ZipFile(output) as archive:
            self.assertNotIn('Android SDK 机型性能瓶颈分析报告', archive.read('word/document.xml').decode())

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_failed_input_does_not_produce_comparison_document(self):
        path = self.fixture.run_fixture('failed')
        (path/'summary.json').write_text(json.dumps({'run_id': 'failed', 'status': 'interrupted'}))
        output = self.root/'failed.docx'
        with patch('builtins.print'):
            result = main([str(path), '--output', str(output)])
        self.assertEqual(result, 1)
        self.assertFalse(output.is_file())
        self.assertFalse(output.with_suffix('.analysis.json').is_file())


if __name__ == '__main__':
    unittest.main()
