import json
import copy
import importlib.util
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_svg_charts import large_panels
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from sdk_traffic import aggregate_window, load_sdk_traffic, normalize_window, presentation, comparison_charts, scenario_totals, traffic_totals_chart, traffic_display_charts, uid_network_chart, traffic_record, render_report, matrix_traffic_presentation, render_matrix_report, evidence_presentation, phase_traffic_presentation, render_phase_traffic

ROOT = Path(__file__).resolve().parents[2]
RENDERERS = ROOT / 'android/ft-perf-test-app/tools/perf'


def snapshot(tx=120, rx=20, attempts=2, samples=2):
    return {'schema_version': 1, 'session_id': 'synthetic-session', 'state': 'active',
            'incomplete': False, 'in_flight_uploads': 0, 'omitted_records': 0,
            'counters': {'log.upload_end.observations': attempts,
                         'log.upload_end.request_body_bytes': tx,
                         'log.upload_end.request_body_bytes.samples': samples,
                         'log.upload_end.response_body_bytes': rx,
                         'log.upload_end.response_body_bytes.samples': samples}}


class SdkTrafficTests(unittest.TestCase):
    def test_network_bandwidth_uses_per_run_medians_and_retains_missing_observations(self):
        records, pairs, groups = self.repeated_traffic_fixture()
        for record, avg, peak in zip(records, (10, 30, 20, 80, 100, 50), (20, 90, 40, 200, 150, 120)):
            record['model']['scenario_totals'][0]['network_rate'] = {'avg': avg, 'max': peak}
        original = copy.deepcopy(records)
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs, repetition_groups=groups)
        self.assertEqual(view['bandwidth_chart']['series'][0]['values'], [20, 50])
        self.assertEqual(view['bandwidth_chart']['series'][1]['values'], [40, 120])
        self.assertEqual(view['network_chart']['series'][1]['values'], [None, 200])
        self.assertEqual([series['label'] for series in view['network_chart']['series']],
                         ['Total network', 'Total network Δ vs baseline', 'RUM', 'Log', 'Replay'])
        self.assertEqual(view['network_chart']['series'][2]['not_applicable'], [True, False])
        self.assertEqual(view['network_headers'][-3:], ['RUM', 'Log', 'Replay'])
        self.assertIn('n=3/3', view['network_rows'][1][3])
        self.assertEqual(records, original)
        records[1]['model']['scenario_totals'][0]['network_rate']['avg'] = None
        view = matrix_traffic_presentation(records, 'en', repetition_groups=groups)
        self.assertEqual(view['bandwidth_chart']['series'][0]['values'], [20, 65])
        self.assertIn('n=2/3', view['network_rows'][1][3])
        for record in records:
            record['model']['scenario_totals'][0]['network_rate'] = {'avg': 0, 'max': 0}
        view = matrix_traffic_presentation(records, 'en', repetition_groups=groups)
        self.assertEqual(view['bandwidth_chart']['series'][0]['values'], [0, 0])
        records[1]['model']['scenario_totals'][0]['metrics']['network_total'] = {
            **records[1]['model']['scenario_totals'][0]['metrics']['uid'], 'scope': 'host_physical_interfaces'}
        view = matrix_traffic_presentation(records, 'en', repetition_groups=groups)
        self.assertIsNone(view['bandwidth_chart']['series'][0]['values'][1])
        self.assertIsNone(view['network_chart']['series'][1]['values'][1])

    def test_sdk_body_totals_take_median_of_per_run_aggregates_and_keep_partial(self):
        records, pairs, groups = self.repeated_traffic_fixture()
        for record, value in zip(records[1::2], (1000, 2000, 100)):
            record['model']['lifecycle_windows'] = [{'case_id': record['run_id'],
                'phase': 'measured_and_drain', 'source': 'synthetic diagnostics',
                'aggregate': {'observed_total_bytes': value, 'status': 'complete', 'missing_components': []}}]
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs, repetition_groups=groups)
        sdk = view['cases'][1]['metrics']['sdk_http_body']
        self.assertEqual(sdk['value'], 1000)
        self.assertEqual(sdk['statistics'], {'median': 1000, 'min': 100, 'max': 2000, 'count': 3})
        records[1]['model']['lifecycle_windows'][0]['aggregate']['status'] = 'partial'
        view = matrix_traffic_presentation(records, 'en', repetition_groups=groups)
        self.assertEqual(view['cases'][1]['metrics']['sdk_http_body']['status'], 'partial')

    def test_deferred_uploads_remain_missing_in_measurement_and_visible_in_drain(self):
        before = snapshot(tx=0, rx=0, attempts=0, samples=0)
        before['counters']['log.upload_start.observations'] = 0
        after = snapshot()
        after['counters']['log.upload_start.observations'] = 2
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': 'case', 'platform': 'ios', 'scenario': 'sdk_light'}))
            (root / 'sdk_diagnostics.json').write_text(json.dumps({
                'schema_version': 1, 'run_id': 'case', 'status': 'collected',
                'duration_ms': 65000, 'summary': after}))
            events = [{'run_id': 'case', 'scenario': 'sdk_light', 'measurement_phase': phase,
                       'sdk_traffic_window': {'start': {'elapsed_realtime_ms': start, 'summary': before},
                                              'end': {'elapsed_realtime_ms': end, 'summary': final}}}
                      for phase, start, end, final in [('measured', 0, 60000, before), ('drain', 60000, 65000, after)]]
            original = copy.deepcopy(events)
            model = load_sdk_traffic(root, events)
            measured = model['windows'][1]['rows'][0]
            self.assertIsNone(measured['tx']['value'])
            self.assertIn('recorded in drain', measured['tx']['availability_reason'])
            self.assertEqual(model['windows'][2]['rows'][0]['tx']['value'], 120)
            self.assertEqual(model['windows'][0]['rows'][0]['tx']['value'], 120)
            record = {'run_id': 'case', 'scenario': 'sdk_light', 'model': model}
            view = phase_traffic_presentation([record], 'en', {'case': 'C2 sdk_light [r1]'})
            self.assertEqual(len(view['rows']), 3)
            self.assertIn('N/A', view['rows'][1][3])
            self.assertIn('120.00 B', view['rows'][2][3])
            self.assertIn('2 completed requests', view['rows'][2][3])
            html = render_phase_traffic([record], 'zh')
            self.assertIn('SDK 分阶段流量', html)
            self.assertIn('上传数据已记录在排空阶段', html)
            from report_presentation import document
            localized = document('Report', [render_phase_traffic([record], 'en')], lang='zh')
            visible = localized.split('<script', 1)[0]
            self.assertIn('SDK 分阶段流量', visible)
            self.assertIn('上传排空', visible)
            self.assertIn('2 <span>已完成请求</span>', visible)
            self.assertIn('SDK traffic by phase', localized.split('id="report-original-content"', 1)[1])
            self.assertEqual(events, original)
            error_events = copy.deepcopy(events)
            error_events[0]['sdk_traffic_window']['end']['summary']['last_error'] = 'diagnostic_probe_error'
            errored = load_sdk_traffic(root, error_events)['windows'][1]['rows'][0]
            self.assertNotIn('recorded in drain', errored['tx']['availability_reason'])

    def repeated_traffic_fixture(self):
        records, pairs = [], {}
        for repetition, (baseline, sdk) in enumerate(((100, 400), (1000, 1100), (2000, 2200)), 1):
            for scenario, value in (('baseline', baseline), ('sdk_light', sdk)):
                identifier = f'{scenario}-{repetition}'
                records.append({'run_id': identifier, 'scenario': scenario,
                    'model': {'scenario_totals': [{'case_id': identifier, 'scenario': scenario, 'label': identifier,
                        'metrics': {'uid': {'value': value, 'status': 'complete'},
                                    'rum': {'value': repetition * 10, 'status': 'complete'},
                                    'log': {'value': None, 'status': 'unavailable'},
                                    'replay': {'value': None, 'status': 'unavailable'}}}]}})
            pairs[f'sdk_light-{repetition}'] = {'eligible': True, 'baseline_run_id': f'baseline-{repetition}'}
        groups = [{'group_id': scenario, 'label': f'C{index} {scenario}', 'scenario': scenario,
                   'run_ids': [f'{scenario}-{repetition}' for repetition in range(1, 4)]}
                  for index, scenario in enumerate(('baseline', 'sdk_light'), 1)]
        return records, pairs, groups

    def test_traffic_repetitions_match_resource_groups_and_pair_before_median(self):
        records, pairs, groups = self.repeated_traffic_fixture()
        original = copy.deepcopy(records)
        for lang in ('en', 'zh'):
            view = matrix_traffic_presentation(records, lang, baseline_pairs=pairs, repetition_groups=groups)
            spec = view['display_chart']
            self.assertEqual(spec['labels'], ['C1 baseline', 'C2 sdk_light'])
            self.assertEqual(spec['series'][0]['values'], [1000, 1100])
            self.assertEqual(spec['series'][1]['values'], [None, 200])  # Not 1100 - 1000.
            self.assertEqual(spec['series'][2]['values'], [None, 20])
            self.assertEqual(view['cases'][1]['metrics']['uid']['statistics'],
                             {'median': 1100, 'min': 400, 'max': 2200, 'count': 3})
            self.assertIn('n=3/3', view['rows'][1][3])
            self.assertIn('+200.00 B', view['rows'][1][3])
            rendered = render_matrix_report(records, lang, baseline_pairs=pairs, repetition_groups=groups)
            self.assertIn('C2 sdk_light', rendered)
            self.assertNotIn('sdk_light-3', rendered)
            self.assertIn('n=3/3', rendered)
        # Without explicit configuration grouping the appendix retains all six runs.
        individual = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs)
        self.assertEqual(len(individual['rows']), 6)
        self.assertEqual(individual['display_chart']['series'][1]['values'], [None, 300, None, 100, None, 200])
        self.assertEqual(records, original)

    def test_repeated_traffic_keeps_missing_partial_and_scope_evidence(self):
        records, pairs, groups = self.repeated_traffic_fixture()
        records[1]['model']['scenario_totals'][0]['metrics']['uid']['status'] = 'partial'
        records[3]['model']['scenario_totals'][0]['metrics']['rum'] = {'value': None, 'status': 'unavailable'}
        pairs['sdk_light-3']['eligible'] = False
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs, repetition_groups=groups)
        self.assertTrue(view['display_chart']['series'][0]['partial'][1])
        self.assertEqual(view['display_chart']['series'][1]['values'], [None, 100])
        self.assertIn('n=1/3', view['rows'][1][3])
        self.assertIn('n=2/3', view['rows'][1][4])
        self.assertIn('N/A; n=0/3', view['rows'][1][5])
        self.assertTrue(view['rows'][1][2].startswith('≥ '))
        # A configuration alone is insufficient to pool unlike measurement scopes.
        for field, value in (('scope', 'device_physical_interfaces'), ('unit', 'B/s'), ('phase', 'warmup')):
            with self.subTest(field=field):
                candidates = copy.deepcopy(records)
                metrics = candidates[3]['model']['scenario_totals'][0]['metrics']
                metrics['network_total'] = {**metrics['uid'], 'scope': 'application_uid', field: value}
                incompatible = matrix_traffic_presentation(candidates, 'en', baseline_pairs=pairs, repetition_groups=groups)
                self.assertIsNone(incompatible['display_chart']['series'][0]['values'][1])
                self.assertIsNone(incompatible['display_chart']['series'][1]['values'][1])
                self.assertIn('incompatible', incompatible['cases'][1]['metrics']['uid']['availability_reason'])

    def test_repeated_traffic_respects_explicit_configuration_boundaries(self):
        records, pairs, groups = self.repeated_traffic_fixture()
        # Identical scenario names do not authorize pooling different configurations.
        groups.append({**groups[1], 'group_id': 'other-load', 'label': 'C3 sdk_light', 'run_ids': ['sdk_light-3']})
        groups[1]['run_ids'] = ['sdk_light-1', 'sdk_light-2']
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs, repetition_groups=groups)
        self.assertEqual(view['display_chart']['labels'], ['C1 baseline', 'C2 sdk_light', 'C3 sdk_light'])
        self.assertEqual(view['display_chart']['series'][0]['values'], [1000, 750, 2200])
        self.assertEqual(view['display_chart']['series'][1]['values'], [None, 200, 200])

    def test_ios_total_network_integrates_rates_and_preserves_scope_and_missing(self):
        event = {'phase': 'complete', 'scenario': 'sdk_light'}
        model = {'identity': {'platform': 'ios'}, 'windows': []}
        samples = [dict(scenario='sdk_light', phase='measured', sample_interval_ms=dt,
                        network_total_rx_bytes_per_sec=rx, network_total_tx_bytes_per_sec=10,
                        network_workload_rx_bytes_per_sec=999999)
                   for dt, rx in ((1000, 100), (3000, 200))]
        samples.append(dict(samples[0], phase='warmup', network_total_rx_bytes_per_sec=999999))
        original = copy.deepcopy(samples)
        def group():
            return scenario_totals(model, [event], samples, {}, None)[1]
        result = group()
        self.assertEqual(result['metrics']['network_total']['value'], 740)
        self.assertEqual(result['metrics']['network_total']['scope'], 'device_physical_interfaces')
        self.assertEqual(result['metrics']['network_total']['status'], 'complete')
        self.assertEqual(result['network_rate']['avg'], 185)
        self.assertEqual(result['network_rate']['max'], 210)
        self.assertIsNone(result['metrics']['uid']['value'])
        self.assertEqual(samples, original)
        samples[1]['network_total_rx_bytes_per_sec'] = None
        self.assertEqual(group()['metrics']['network_total']['value'], 110)
        self.assertEqual(group()['metrics']['network_total']['status'], 'partial')
        samples[0]['network_total_tx_bytes_per_sec'] = None
        self.assertIsNone(group()['metrics']['network_total']['value'])
        samples[0].update(network_total_tx_bytes_per_sec=0, network_total_rx_bytes_per_sec=0)
        self.assertEqual(group()['metrics']['network_total']['value'], 0)

    def test_cocos_ios_total_uses_contiguous_interfaces_not_cumulative_totals(self):
        event = {'phase': 'complete', 'scenario': 'sdk_light'}
        model = {'identity': {'platform': 'ios', 'framework': 'cocos'}, 'windows': []}
        samples = [dict(run_id='r', scenario='sdk_light', phase=phase, elapsed_ms=ms,
                        sample_interval_ms=1000, network_device_interfaces={'en0': {'rx': rx, 'tx': tx}})
                   for phase, ms, rx, tx in (('warmup', 1000, 10000, 20000),
                                             ('measured', 2000, 10100, 20200),
                                             ('measured', 3000, 10200, 20500))]
        def metric(rows):
            return scenario_totals(model, [event], rows, {}, 'r')[1]['metrics']['network_total']
        self.assertEqual(metric(samples)['value'], 700)
        self.assertEqual(metric(samples)['status'], 'complete')
        for mutation in ('reset', 'interface', 'gap', 'run', 'explicit_missing'):
            rows = copy.deepcopy(samples)
            if mutation == 'reset': rows[2]['network_device_interfaces']['en0']['rx'] = 1
            if mutation == 'interface': rows[2]['network_device_interfaces']['pdp_ip0'] = {'rx': 10, 'tx': 20}
            if mutation == 'gap': rows[2]['elapsed_ms'] = 4000
            if mutation == 'run': rows[1]['run_id'] = 'another'
            if mutation == 'explicit_missing': rows[2]['network_total_rx_bytes_per_sec'] = None
            with self.subTest(mutation=mutation):
                self.assertNotEqual(metric(rows)['status'], 'complete')
                self.assertEqual(metric(rows)['value'], None if mutation == 'run' else 300)

    def test_process_total_does_not_fill_gaps_with_device_traffic(self):
        event = {'phase': 'complete', 'scenario': 'sdk_light'}
        model = {'identity': {'platform': 'ios'}, 'windows': []}
        samples = [dict(scenario='sdk_light', phase='measured', sample_interval_ms=1000,
                        network_process_rx_bytes_per_sec=rx, network_process_tx_bytes_per_sec=10,
                        network_total_rx_bytes_per_sec=99999, network_total_tx_bytes_per_sec=99999)
                   for rx in (20, None)]
        metric = scenario_totals(model, [event], samples, {}, None)[1]['metrics']['network_total']
        self.assertEqual((metric['value'], metric['scope'], metric['status']), (30, 'process', 'partial'))

    def test_simulator_physical_traffic_is_host_background_not_app_delta(self):
        model = {'identity': {'platform': 'ios'}, 'simulator': True, 'windows': []}
        event = {'phase': 'complete', 'scenario': 'sdk_light'}
        samples = [dict(scenario='sdk_light', phase='measured', sample_interval_ms=1000,
                        network_total_rx_bytes_per_sec=200, network_total_tx_bytes_per_sec=100)]
        group = scenario_totals(model, [event], samples, {}, None)[1]
        self.assertEqual(group['metrics']['network_total']['value'], 300)
        self.assertEqual(group['metrics']['network_total']['scope'], 'host_physical_interfaces')
        chart = traffic_totals_chart({**model, 'scenario_totals': [group]}, 'en')
        self.assertIn('Host', chart['series'][0]['label'])
        samples[0].update(network_process_rx_bytes_per_sec=20, network_process_tx_bytes_per_sec=10)
        group = scenario_totals(model, [event], samples, {}, None)[1]
        self.assertEqual(group['metrics']['network_total']['scope'], 'process')
        self.assertEqual(group['metrics']['network_total']['value'], 30)

        records, pairs, groups = self.repeated_traffic_fixture()
        for record in records:
            metrics = record['model']['scenario_totals'][0]['metrics']
            metrics['network_total'] = {**metrics['uid'], 'scope': 'host_physical_interfaces'}
        for lang in ('en', 'zh'):
            for repetitions in (None, groups):
                view = matrix_traffic_presentation(records, lang, baseline_pairs=pairs,
                                                   repetition_groups=repetitions)
                series = view['display_chart']['series']
                self.assertEqual(len(series), 4)  # No misleading host-network delta bar.
                self.assertEqual([s['label'] for s in series[1:]], ['RUM', 'Log', 'Replay'])
                self.assertEqual(series[0]['values'], [1000, 1100] if repetitions else [100, 400, 1000, 1100, 2000, 2200])
                self.assertIn('loopback' if lang == 'en' else '回环', view['display_chart']['note'])
                self.assertTrue(all(row[3].startswith('N/A') for row in view['rows']))

    def test_simulator_identity_reaches_traffic_normalization(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': 'r', 'platform': 'ios',
                                                       'device': {'simulator': True}}))
            (root / 'resource_samples.jsonl').write_text(json.dumps({
                'scenario': 'sdk_light', 'phase': 'measured', 'sample_interval_ms': 1000,
                'network_total_rx_bytes_per_sec': 200, 'network_total_tx_bytes_per_sec': 100}) + '\n')
            model = load_sdk_traffic(root, [{'phase': 'complete', 'scenario': 'sdk_light'}])
            self.assertEqual(model['scenario_totals'][1]['metrics']['network_total']['scope'],
                             'host_physical_interfaces')

    def test_total_network_pair_rejects_different_scopes(self):
        records = []
        for identifier, scenario, value in (('base', 'baseline', 1000), ('sdk', 'sdk_light', 1500)):
            records.append({'run_id': identifier, 'scenario': scenario,
                'model': {'scenario_totals': [{'case_id': identifier, 'scenario': scenario,
                    'metrics': {'network_total': {'value': value, 'status': 'complete',
                                                  'scope': 'device_physical_interfaces'}}}]}})
        pairs = {'sdk': {'eligible': True, 'baseline_run_id': 'base'}}
        view = matrix_traffic_presentation(records, 'zh', baseline_pairs=pairs)
        self.assertEqual(view['display_chart']['series'][1]['values'], [None, 500])
        self.assertIn('设备总流量', view['rows'][1][1])
        self.assertEqual(view['rows'][1][3], '+500.00 B')
        records[0]['model']['scenario_totals'][0]['metrics']['network_total']['scope'] = 'process'
        view = matrix_traffic_presentation(records, 'zh', baseline_pairs=pairs)
        self.assertIsNone(view['display_chart']['series'][1]['values'][1])
        self.assertEqual(view['rows'][1][3], 'N/A')

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx unavailable')
    def test_ios_native_and_cocos_total_network_reaches_html_and_word(self):
        from test_matrix_report import MatrixReportTests
        fixture = MatrixReportTests()
        fixture.setUp()
        try:
            for framework in ('native', 'cocos'):
                def identity(run):
                    run.update(platform='ios' if framework == 'native' else 'cocos',
                               native_platform='ios', framework=framework)
                    run['device']['simulator'] = False  # Physical-interface scope is the assertion under test.
                path = fixture.run_fixture(framework, changes=identity)
                samples = [dict(run_id=framework, scenario='baseline', phase='measured',
                                sample_interval_ms=dt, cpu_process_pct_total=10,
                                network_total_rx_bytes_per_sec=rx, network_total_tx_bytes_per_sec=10)
                           for dt, rx in ((250, 100), (750, 200))]
                (path / 'resource_samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in samples))
                for lang in ('en', 'zh'):
                    output = fixture.root / f'{framework}-{lang}.docx'
                    commands = [
                        [str(ROOT / 'tools/perf/generate_report.py'), str(path), '--lang', lang],
                        [str(ROOT / 'tools/perf/generate_matrix_report.py'), str(path), '--output', str(fixture.root / 'matrix'), '--lang', lang],
                        [str(ROOT / 'tools/perf/generate_word_report.py'), str(path), '--output', str(output), '--lang', lang]]
                    for command in commands:
                        result = subprocess.run([sys.executable, *command], capture_output=True, text=True, timeout=30)
                        self.assertEqual(result.returncode, 0, result.stderr)
                    with ZipFile(output) as archive:
                        word = ''.join(ET.fromstring(archive.read('word/document.xml')).itertext())
                    for rendered in ((path / 'report.html').read_text(), (fixture.root / 'matrix/matrix_report.html').read_text(), word):
                        self.assertNotIn('185.00 B', rendered)
                        self.assertIn('应用流量不可用' if lang == 'zh' else 'App traffic unavailable', rendered)
                    analysis = json.loads(output.with_suffix('.analysis.json').read_text())
                    metric = analysis['sdk_traffic'][0]['model']['scenario_totals'][0]['metrics']['network_total']
                    self.assertEqual((metric['value'], metric['scope']), (185, 'device_physical_interfaces'))
        finally:
            fixture.tearDown()

    def test_replay_low_value_and_whole_session_duration_are_distinct(self):
        end = snapshot(tx=229864, rx=2940, attempts=30, samples=30)
        end['counters'] = {key.replace('log.', 'replay.'): value for key, value in end['counters'].items()}
        measured = normalize_window('sdk_light / measured', end, duration_ms=60068)
        measured.update(phase='measured', case_id='sdk_light')
        record = {'model': {'windows': [normalize_window('whole_session', end, duration_ms=80224), measured]}}
        notes = ' '.join(evidence_presentation(record, 'en')['notes'])
        self.assertIn('Whole diagnostic session: 80.224 s', notes)
        self.assertIn('sdk_light / measured: 60.068 s', notes)
        self.assertIn('232,804 B (232.80 KB)', notes)
        self.assertIn('not saved-image payload or a compression ratio', notes)
        self.assertEqual(measured['rows'][2]['tx']['value'], 229864)
        end['counters'].pop('replay.upload_end.response_body_bytes.samples')
        record['model']['windows'][1] = dict(normalize_window('measured', end, duration_ms=60068), phase='measured')
        self.assertIn('≥ 229,864 B', ' '.join(evidence_presentation(record, 'en')['notes']))

    def test_default_html_entry_points_retain_traffic_charts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_fixture(root)
            run_id = 'synthetic-traffic'
            events, samples = [], []
            for index, scenario in enumerate(('baseline', 'sdk_light', 'sdk_medium'), 1):
                event = {'run_id': run_id, 'scenario': scenario, 'case_id': scenario,
                         'repetition': 1, 'phase': 'complete', 'measurement_phase': 'measured',
                         'duration_ms': 4000, 'value': 40, 'target_rate_per_second': 10}
                if scenario != 'baseline':
                    end = snapshot(120 * index, 20 * index)
                    for channel in ('rum', 'replay'):
                        end['counters'].update({key.replace('log.', channel + '.'): value
                                               for key, value in snapshot(60 * index, 10 * index)['counters'].items()})
                    # A missing response size remains a known subtotal in the chart.
                    if scenario == 'sdk_medium':
                        end['counters'].pop('rum.upload_end.response_body_bytes')
                        end['counters'].pop('rum.upload_end.response_body_bytes.samples')
                    event['sdk_traffic_window'] = {
                        'start': {'elapsed_realtime_ms': 0, 'summary': dict(snapshot(), counters={})},
                        'end': {'elapsed_realtime_ms': 4000, 'summary': end}}
                events.append(event)
                for interval, rate in ((1000, 100 * index), (3000, 300 * index)):
                    samples.append({'run_id': run_id, 'scenario': scenario, 'phase': 'measured',
                                    'sample_interval_ms': interval,
                                    'network_uid_rx_bytes_delta': rate * interval / 1000,
                                    'network_uid_tx_bytes_delta': 0,
                                    'network_uid_rx_bytes_per_sec': rate,
                                    'network_uid_tx_bytes_per_sec': 0})
            samples.append(dict(samples[0], phase='warmup', network_uid_rx_bytes_per_sec=999999))
            for name, rows in (('stress', events), ('resource_samples', samples)):
                (root / (name + '.jsonl')).write_text(''.join(json.dumps(row) + '\n' for row in rows))
            for lang in ('en', 'zh'):
                for entry in (ROOT / 'tools/perf/generate_report.py', RENDERERS / 'generate_perf_report.py'):
                    with self.subTest(lang=lang, entry=entry.name):
                        subprocess.run([sys.executable, str(entry), str(root), '--lang', lang],
                                       check=True, capture_output=True)
                        model = json.loads((root / 'report_summary.json').read_text())['sdk_traffic']
                        rendered = (root / 'report.html').read_text()
                        groups = [g for g in model['scenario_totals'] if g.get('case_id') is not None]
                        for title in (('总网络流量与 SDK HTTP 正文流量', '网络带宽对比') if lang == 'zh' else
                                      ('Total network and SDK HTTP body traffic', 'Network bandwidth comparison')):
                            self.assertIn(title, rendered)
                        for channel in ('RUM', 'Log', 'Replay'):
                            self.assertIn(channel, rendered)
                        self.assertIn('250.00 B/s', rendered)
                        self.assertIn('900.00 B/s', rendered)
                        self.assertEqual([g['uid_rate']['avg'] for g in model['scenario_totals']], [250, 500, 750])
                        self.assertEqual([g['uid_rate']['max'] for g in model['scenario_totals']], [300, 600, 900])

    def test_four_bar_totals_join_exact_cases_and_preserve_missing(self):
        events, samples, windows = [], [], []
        for scenario, uid in [('sdk_medium', 3000), ('baseline', 1000), ('sdk_light', 2000)]:
            events.append({'phase': 'complete', 'measurement_phase': 'measured', 'scenario': scenario,
                           'case_id': scenario, 'repetition': 1})
            samples.append({'phase': 'measured', 'scenario': scenario, 'sample_interval_ms': 1000,
                            'network_uid_rx_bytes_delta': uid / 4, 'network_uid_tx_bytes_delta': uid * 3 / 4})
            window = normalize_window(scenario, snapshot(), duration_ms=1000)
            window.update(phase='measured', case_id=scenario, repetition=1)
            windows.append(window)
        # Warmup does not contribute to UID totals.
        samples.append(dict(samples[0], phase='warmup', network_uid_rx_bytes_delta=999999))
        model = {'windows': windows}
        model['scenario_totals'] = scenario_totals(model, events, samples, {}, None)
        chart = traffic_totals_chart(model, 'zh')
        self.assertEqual(chart['labels'], ['baseline [r1]', 'light [r1]', 'medium [r1]'])
        self.assertEqual([s['label'] for s in chart['series']], ['总网络流量', 'RUM', 'Log', 'Replay'])
        self.assertEqual(chart['series'][0]['values'], [1000, 2000, 3000])
        self.assertEqual(chart['series'][1]['values'], [None, None, None])
        self.assertEqual(chart['series'][2]['values'], [140, 140, 140])
        # Reusing a case ID cannot silently associate pooled UID data with repeats.
        events.append(dict(events[-1], repetition=2))
        groups = scenario_totals(model, events, samples, {}, None)
        self.assertTrue(all(g['metrics']['uid']['value'] is None for g in groups if g['scenario'] == 'sdk_light'))

    def test_four_bar_partial_uid_and_sdk_and_missing_scenarios(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = self.make_fixture(root)
            end = events[0]['sdk_traffic_window']['end']['summary']
            end['counters'].pop('log.upload_end.response_body_bytes')
            end['counters'].pop('log.upload_end.response_body_bytes.samples')
            model = load_sdk_traffic(root, events)
            samples = [{'scenario': 'sdk_light.r1', 'phase': 'measured', 'sample_interval_ms': 1000,
                        'network_uid_rx_bytes_delta': rx, 'network_uid_tx_bytes_delta': 80} for rx in (20, None)]
            model['scenario_totals'] = scenario_totals(model, events, samples, {}, 'synthetic-traffic')
            chart = traffic_totals_chart(model, 'en')
            self.assertEqual(len(model['scenario_totals']), 3)  # Missing reasons remain in normalized evidence.
            self.assertEqual(chart['labels'], ['light.r1'])
            self.assertEqual(chart['series'][0]['values'], [100])
            self.assertTrue(chart['series'][0]['partial'][0])
            self.assertEqual(chart['series'][2]['values'], [100])
            self.assertTrue(chart['series'][2]['partial'][0])
            self.assertIsNone(chart['series'][3]['values'][0])
            self.assertEqual(uid_network_chart(model, 'en')['labels'], chart['labels'])
            self.assertEqual(len(presentation(model, 'en')['comparison']['rows']), 1)

    def test_uid_rates_preserve_missing_direction_and_summary_provenance(self):
        event = {'phase': 'complete', 'measurement_phase': 'measured',
                 'scenario': 'sdk_light', 'case_id': 'sdk_light'}
        model = {'windows': []}
        samples = [{'phase': 'measured', 'scenario': 'sdk_light', 'sample_interval_ms': 1000,
                    'network_uid_rx_bytes_per_sec': 100, 'network_uid_tx_bytes_per_sec': None}]
        recorded = {'phase': 'measured', 'coverage_ms': 1000, 'network_uid_coverage_ms': 1000,
                    'network_uid_total_bytes_delta_sum': 100,
                    'network_uid_total_bytes_per_sec_avg': 100,
                    'network_uid_total_bytes_per_sec_max': 200}
        resources = {'scenario_summaries': {'sdk_light': recorded}}
        group = scenario_totals(model, [event], samples, resources, None)[1]
        self.assertIsNone(group['uid_rate']['avg'])  # Never replace incomplete raw data with a summary.
        group = scenario_totals(model, [event], [], resources, None)[1]
        self.assertEqual((group['uid_rate']['avg'], group['uid_rate']['max']), (100, 200))
        self.assertIn('resource_summary.json', group['uid_rate']['source'])
        recorded['phase'] = 'warmup'
        self.assertIsNone(scenario_totals(model, [event], [], resources, None)[1]['uid_rate']['avg'])
        samples[0]['network_uid_tx_bytes_per_sec'] = 0
        repeated = scenario_totals(model, [event, dict(event, repetition=2)], samples, resources, None)
        self.assertTrue(all(g['uid_rate']['avg'] is None for g in repeated))

    def test_aggregate_sums_both_directions_and_all_channels_once(self):
        end = snapshot()
        for channel in ('rum', 'replay', 'other'):
            end['counters'].update({key.replace('log.', channel + '.'): value
                                    for key, value in snapshot()['counters'].items()})
        result = normalize_window('whole_session', end, duration_ms=2000)['aggregate']
        self.assertEqual(result['total_bytes'], 560)
        self.assertEqual(result['observed_average_bytes_per_second'], 280)
        self.assertEqual(result['status'], 'complete')

    def test_aggregate_partial_values_are_never_complete_totals(self):
        end = snapshot()
        end['counters'].pop('log.upload_end.response_body_bytes')
        end['counters'].pop('log.upload_end.response_body_bytes.samples')
        result = normalize_window('whole_session', end, duration_ms=2000)['aggregate']
        self.assertEqual(result['observed_total_bytes'], 120)
        self.assertEqual(result['observed_average_bytes_per_second'], 60)
        self.assertIsNone(result['total_bytes'])
        self.assertEqual(result['status'], 'partial')
        self.assertIn('log.rx', result['missing_components'])

    def test_aggregate_unavailable_zero_invalid_duration_and_error(self):
        self.assertIsNone(normalize_window('missing', {})['aggregate']['observed_total_bytes'])
        zero = normalize_window('zero', snapshot(0, 0), duration_ms=1000)['aggregate']
        self.assertEqual(zero['observed_total_bytes'], 0)
        self.assertEqual(zero['observed_average_bytes_per_second'], 0)
        self.assertIsNone(normalize_window('no-time', snapshot(), duration_ms=0)['aggregate']['observed_average_bytes_per_second'])
        self.assertIsNone(normalize_window('error', snapshot(), error='collector_error')['aggregate']['observed_total_bytes'])

    def test_chart_projection_excludes_warmup_preserves_repetitions_and_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = self.make_fixture(root)
            events[0]['repetition'] = 1
            warmup = copy.deepcopy(events[0])
            warmup['measurement_phase'] = 'warmup'
            repeat = copy.deepcopy(events[0])
            repeat['repetition'] = 2
            repeat['sdk_traffic_window']['end']['summary'] = snapshot(120, 20, 4, 4)
            charts = comparison_charts(load_sdk_traffic(root, [warmup, *events, repeat]), 'zh')
            self.assertEqual(len(charts), 2)
            self.assertEqual(len(charts[0]['labels']), 2)
            self.assertIn('[r1]', charts[0]['labels'][0])
            self.assertIn('[r2]', charts[0]['labels'][1])
            self.assertEqual(charts[0]['series'][0]['values'], [120, 0])
            self.assertEqual(len(charts[0]['series']), 1)
            self.assertNotIn('/ log', ' '.join(charts[0]['labels']))
            self.assertEqual(charts[1]['series'][0]['values'][0], 60)

    def test_chart_renderer_keeps_na_zero_and_escaped_tooltips(self):
        spec = importlib.util.spec_from_file_location('android_traffic_report', RENDERERS / 'generate_perf_report.py')
        renderer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(renderer)
        html = renderer.build_grouped_bar_chart('SDK traffic', ['case <1>', 'case 2'],
                [{'label': 'TX', 'color': '#0891b2', 'values': [0, 100]},
                 {'label': 'RX', 'color': '#be123c', 'values': [None, None]}],
                renderer.fmt_bytes, show_missing=True)
        self.assertEqual(large_panels(html).count('<rect '), 2)
        self.assertEqual(large_panels(html).count('>N/A</text>'), 2)
        self.assertIn('case &lt;1&gt; · TX: 0.00 B', html)
        self.assertIn('RX</span>', html)
        missing = renderer.build_sdk_traffic_charts({'windows': []}, 'zh')
        self.assertIn('N/A', missing)
        self.assertNotIn('<rect ', missing)

    def test_totals_scope_rates_and_missing_channels(self):
        result = normalize_window('measured', snapshot(), duration_ms=2000)
        row = result['rows'][0]
        self.assertEqual(row['tx']['value'], 120)
        self.assertEqual(row['rx']['average_bytes_per_second'], 10)
        self.assertEqual(row['tx']['sample_count'], 2)
        self.assertIsNone(result['rows'][1]['tx']['value'])
        self.assertEqual(result['measurement'], 'exploratory')

    def test_warmup_excluded_and_true_zero_kept(self):
        row = normalize_window('measured', snapshot(120, 20, 3, 3), snapshot(), 1000)['rows'][0]
        self.assertEqual(row['tx']['value'], 0)
        self.assertEqual(row['completed_attempts'], 1)
        self.assertEqual(row['tx']['sample_count'], 1)

    def test_partial_missing_reset_and_wrong_session(self):
        for after, before, error in [(snapshot(samples=1), None, None),
                                     (snapshot(tx=-1), None, None),
                                     (snapshot(tx=float('nan')), None, None),
                                     (snapshot(tx=True), None, None),
                                     (snapshot(tx=2), snapshot(), None),
                                     (snapshot(), dict(snapshot(), session_id='other'), None),
                                     (snapshot(), None, 'collector_error')]:
            row = normalize_window('test', after, before, 1000, error)['rows'][0]
            self.assertIsNone(row['tx']['value'])
            self.assertTrue(row['tx']['availability_reason'])

    def test_open_attempts_and_omitted_details_remain_visible(self):
        end = dict(snapshot(), state='stopped', incomplete=True, in_flight_uploads=1, omitted_records=10)
        result = normalize_window('whole_session', end, duration_ms=1000)
        self.assertEqual(result['rows'][0]['tx']['value'], 120)
        self.assertTrue(result['incomplete'])
        self.assertEqual(result['omitted_records'], 10)
        self.assertEqual(result['in_flight_uploads'], 1)
        self.assertEqual(result['aggregate']['status'], 'partial')
        self.assertEqual(result['aggregate']['observed_total_bytes'], 140)
        self.assertIsNone(result['aggregate']['total_bytes'])

    def test_channel_completeness_uses_reconciled_channel_attempts(self):
        end = snapshot()
        end['counters'] = {key.replace('log.', 'replay.'): value for key, value in end['counters'].items()}
        end['counters'].update({'replay.upload_start.observations': 2,
                                'log.upload_start.observations': 1})
        end['in_flight_uploads'] = 1
        result = normalize_window('measured', end, duration_ms=1000)
        replay = next(row for row in result['rows'] if row['channel'] == 'replay')
        self.assertEqual(aggregate_window({**result, 'rows': [replay]})['status'], 'complete')
        self.assertEqual(result['aggregate']['status'], 'partial')
        self.assertEqual(result['rows'][0]['in_flight_uploads'], 1)
        self.assertEqual(result['rows'][0]['completed_attempts'], 0)
        self.assertIsNone(result['rows'][0]['tx']['value'])
        self.assertIn('No completed upload', result['rows'][0]['tx']['availability_reason'])
        # Never upgrade legacy or inconsistent snapshots to channel-complete.
        for gauge in (2, None):
            result = normalize_window('measured', dict(end, in_flight_uploads=gauge), duration_ms=1000)
            self.assertIsNone(result['rows'][2]['in_flight_uploads'])
        end['counters'].pop('replay.upload_start.observations')
        result = normalize_window('measured', end, duration_ms=1000)
        self.assertIsNone(result['rows'][2]['in_flight_uploads'])
        self.assertEqual(aggregate_window({**result, 'rows': [result['rows'][2]]})['status'], 'partial')

    def test_sparse_no_upload_reason_survives_repetition_presentation(self):
        records, pairs, groups = self.repeated_traffic_fixture()
        reason = 'No completed upload in this window; transferred bytes are unknown'
        for record in records:
            record['model']['scenario_totals'][0]['metrics']['log']['availability_reason'] = reason
        for lang in ('en', 'zh'):
            view = matrix_traffic_presentation(records, lang, baseline_pairs=pairs, repetition_groups=groups)
            self.assertEqual(view['cases'][1]['metrics']['log']['availability_reason'], reason)
            self.assertIn('此窗口无上传完成记录' if lang == 'zh' else reason, str(view['rows']))

    def make_fixture(self, root):
        (root / 'run.json').write_text(json.dumps({'run_id': 'synthetic-traffic', 'platform': 'android', 'device': {'model': 'Synthetic fixture'}, 'config': {}}))
        (root / 'summary.json').write_text('{"status":"completed"}')
        (root / 'sdk_diagnostics.json').write_text(json.dumps({'schema_version': 1, 'run_id': 'synthetic-traffic', 'collector_version': '0.1.0-alpha01', 'summary': dict(snapshot(220, 40, 4, 4), state='stopped'), 'duration_ms': 4000}))
        stress = [{'scenario': 'sdk_light', 'case_id': 'sdk_light.r1', 'phase': 'complete', 'measurement_phase': 'measured',
                   'metric': 'scenario.completed', 'value': 20, 'duration_ms': 2000, 'tags': {'rate_per_sec': 10},
                   'sdk_traffic_window': {'start': {'elapsed_realtime_ms': 100, 'summary': snapshot()},
                                          'end': {'elapsed_realtime_ms': 2100, 'summary': snapshot(220, 40, 4, 4)}}}]
        (root / 'stress.jsonl').write_text(json.dumps(stress[0]) + '\n')
        return stress

    def test_matrix_case_is_searchable_and_linkable_in_traffic_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stress = self.make_fixture(root)
            run = json.loads((root / 'run.json').read_text())
            run['matrix_case_id'] = 'light-replay-r1'
            (root / 'run.json').write_text(json.dumps(run))
            record = traffic_record(root, run, stress, {'execution': 'completed'})
            for lang in ('en', 'zh'):
                rendered = render_report(record, lang)
                self.assertIn('id="sdk-traffic-synthetic-traffic"', rendered)
                self.assertIn('light-replay-r1', rendered)

    def test_matrix_traffic_shows_completed_cases_only(self):
        records = []
        for case_id, scenario, replay_enabled, uid, replay in (
                ('light-baseline-r1', 'baseline', False, 1000, None),
                ('light-sdk-r1', 'sdk_light', False, 2000, None),
                ('light-replay-r1', 'sdk_light', True, 3000, 230),
                ('medium-baseline-r1', 'baseline', False, 4000, None),
                ('medium-sdk-r1', 'sdk_medium', False, 5000, None)):
            metrics = {'uid': {'value': uid, 'status': 'complete'},
                       'rum': {'value': None, 'status': 'unavailable'},
                       'log': {'value': None, 'status': 'unavailable'},
                       'replay': {'value': replay, 'status': 'complete' if replay else 'unavailable'}}
            records.append({'run_id': case_id + '-run', 'matrix_case_id': case_id,
                            'scenario': scenario, 'replay_enabled': replay_enabled,
                            'load_rate_per_second': 80 if case_id.startswith('medium') else 20,
                            'model': {'scenario_totals': [{'case_id': scenario, 'scenario': scenario,
                                                           'metrics': metrics}]}})
        view = matrix_traffic_presentation(records, 'en')
        self.assertEqual(len(view['chart']['labels']), 5)
        self.assertEqual([series['label'] for series in view['chart']['series']], ['Total network', 'RUM', 'Log', 'Replay'])
        self.assertEqual(view['chart']['series'][0]['values'], [1000, 2000, 3000, 4000, 5000])
        self.assertEqual(view['chart']['series'][3]['values'], [None, None, 230, None, None])
        self.assertIn('Baseline', view['chart']['labels'][0])
        self.assertIn('Light', view['chart']['labels'][2])
        self.assertIn('Medium', view['chart']['labels'][4])
        self.assertEqual([series['label'] for series in view['display_chart']['series']],
                         ['Total network', 'Total network Δ vs baseline', 'RUM', 'Log', 'Replay'])
        self.assertEqual(len(view['display_chart']['labels']), 5)
        self.assertEqual(view['display_chart']['series'][1]['not_applicable'],
                         [True, False, False, True, False])
        html = render_matrix_report(records, 'en')
        plotted_cases = {rect.attrib['data-case']
                         for raw in re.findall(r'<svg.*?</svg>', large_panels(html), re.S)
                         for rect in ET.fromstring(raw).findall('rect')}
        self.assertEqual(plotted_cases, {label.replace('\n', ' ') for label in view['display_chart']['labels']})
        self.assertIn('Total network and SDK HTTP body traffic', html)
        self.assertIn('Network bandwidth comparison', html)
        self.assertNotIn('right axis', html)
        self.assertNotIn('medium-replay-r1', html)
        self.assertIn('230.00 B', html)
        short = matrix_traffic_presentation(records, 'en', case_labels={
            'light-baseline-r1-run': 'C1 baseline', 'light-sdk-r1-run': 'C2 sdk_light'})
        self.assertEqual(short['display_chart']['labels'][:2], ['C1 baseline', 'C2 sdk_light'])
        self.assertEqual([row[0] for row in short['rows'][:2]], ['C1 baseline', 'C2 sdk_light'])
        self.assertNotIn('sample/s', short['display_chart']['labels'][0])
        records[0]['model']['scenario_totals'][0]['metrics']['replay'] = {'value': 777, 'status': 'complete'}
        baseline_observed = matrix_traffic_presentation(records, 'en')
        self.assertEqual(baseline_observed['rows'][0][-1], '777.00 B')
        self.assertIsNone(baseline_observed['display_chart']['series'][4]['values'][0])
        self.assertNotIn('baseline-r1 · Replay:', render_matrix_report(records, 'en'))
        records[0]['model']['scenario_totals'][0]['metrics']['uid']['value'] = 1348908
        svg = render_matrix_report(records, 'en').split('<svg ', 1)[1].split('</svg>', 1)[0]
        self.assertIn(' MB', svg)
        self.assertNotIn('bytes', svg)

    def test_matrix_table_scales_units_and_retains_exact_evidence(self):
        def record(identifier, scenario, total, rum=None, log=None, replay=None):
            return {'run_id': identifier, 'scenario': scenario,
                    'model': {'scenario_totals': [{'case_id': identifier, 'scenario': scenario,
                              'metrics': {key: {'value': value, 'status': 'partial' if key == 'replay' else 'complete'}
                                          for key, value in [('uid', total), ('rum', rum), ('log', log), ('replay', replay)]}}]}}

        records = [record('base', 'baseline', 1322405),
                   record('sdk', 'sdk_light', 2509775, 571051, 119066, 40807)]
        original = copy.deepcopy(records)
        pairs = {'sdk': {'eligible': True, 'baseline_run_id': 'base'}}
        for lang in ('en', 'zh'):
            view = matrix_traffic_presentation(records, lang, baseline_pairs=pairs)
            self.assertEqual(view['rows'][0][2:], ['1.32 MB', 'N/A', 'N/A', 'N/A', 'N/A'])
            self.assertEqual(view['rows'][1][2:],
                             ['2.51 MB', '+1.19 MB', '571.05 KB', '119.07 KB', '≥ 40.81 KB'])
            self.assertEqual(view['exact_rows'][1][2:],
                             ['2,509,775 B', '+1,187,370 B', '571,051 B', '119,066 B', '≥ 40,807 B'])
            rendered = render_matrix_report(records, lang, part='table', baseline_pairs=pairs)
            self.assertIn('title="+1,187,370 B">+1.19 MB</td>', rendered)
            self.assertIn('title="≥ 40,807 B">≥ 40.81 KB</td>', rendered)
        self.assertEqual(records, original)
        records = [record('base', 'baseline', 2000000000),
                   record('sdk', 'sdk_light', 1000000000, 1000, 0, None)]
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs)
        self.assertEqual(view['rows'][1][2:], ['1.00 GB', '-1.00 GB', '1.00 KB', '0.00 B', 'N/A'])
        self.assertEqual(view['display_chart']['series'][1]['values'], [None, -1000000000])

    def test_matrix_uid_delta_uses_validated_pair_and_shared_axis(self):
        from report_presentation import matrix_traffic_bar

        def record(identifier, scenario, uid):
            return {'run_id': identifier, 'scenario': scenario,
                    'model': {'scenario_totals': [{'case_id': identifier, 'scenario': scenario,
                              'metrics': {'uid': {'value': uid, 'status': 'complete'},
                                          'rum': {'value': 500, 'status': 'complete'}}}]}}

        records = [record('base', 'baseline', 1000), record('other', 'baseline', 9000),
                   record('sdk', 'sdk_light', 1500)]
        pairs = {'sdk': {'eligible': True, 'baseline_run_id': 'base'}}
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs)
        spec = view['display_chart']
        self.assertEqual(spec['series'][1]['values'], [None, None, 500])
        self.assertEqual(view['rows'][2][3], '+500.00 B')
        rendered = matrix_traffic_bar(spec)
        svg = ET.fromstring('<svg' + rendered.split('<svg', 1)[1].split('</svg>', 1)[0] + '</svg>')
        bars = {rect.find('title').text: rect for rect in svg.findall('rect')}
        delta = next(rect for title, rect in bars.items() if 'Total network Δ vs baseline' in title)
        rum = next(rect for title, rect in bars.items() if ' · RUM:' in title)
        uid = next(rect for title, rect in bars.items() if 'sdk · Total network:' in title)
        self.assertEqual(delta.get('height'), rum.get('height'))
        self.assertEqual(delta.get('y'), rum.get('y'))
        self.assertLess(float(uid.get('x')), float(delta.get('x')))
        self.assertLess(float(delta.get('x')), float(rum.get('x')))
        self.assertNotIn('right axis', rendered)

        # Negative differences extend below zero and retain their signed value.
        records[2]['model']['scenario_totals'][0]['metrics']['uid']['value'] = 500
        view = matrix_traffic_presentation(records, 'en', baseline_pairs=pairs)
        self.assertEqual(view['display_chart']['series'][1]['values'][-1], -500)
        self.assertEqual(view['rows'][-1][3], '-500.00 B')
        rendered = matrix_traffic_bar(view['display_chart'])
        self.assertIn('Total network Δ vs baseline: -500.00 B', rendered)

        # Pair eligibility, completeness and baseline identity are required independently.
        for invalid in ('ineligible', 'missing', 'partial', 'wrong_scenario', 'duplicate'):
            with self.subTest(invalid=invalid):
                candidates, links = copy.deepcopy(records), copy.deepcopy(pairs)
                if invalid == 'ineligible': links['sdk']['eligible'] = False
                if invalid == 'missing': links['sdk']['baseline_run_id'] = 'absent'
                if invalid == 'partial': candidates[0]['model']['scenario_totals'][0]['metrics']['uid']['status'] = 'partial'
                if invalid == 'wrong_scenario': candidates[0]['model']['scenario_totals'][0]['scenario'] = 'sdk_light'
                if invalid == 'duplicate': candidates.append(copy.deepcopy(candidates[0]))
                unavailable = matrix_traffic_presentation(candidates, 'en', baseline_pairs=links)
                self.assertIsNone(unavailable['display_chart']['series'][1]['values'][2])
                self.assertEqual(unavailable['rows'][2][3], 'N/A')

    def test_matrix_traffic_presentation_contract_across_native_and_cocos_hosts(self):
        from report_presentation import sdk_traffic_bar
        with self.assertRaisesRegex(ValueError, 'raw bytes or B/s'):
            sdk_traffic_bar({'title': 'Invalid traffic', 'labels': ['case'], 'unit': 'MiB',
                             'series': [{'label': 'Replay', 'color': '#7c3aed', 'values': [1]}]})
        for raw_platform, native_platform, framework in (
                ('android', 'android', 'native'), ('ios', 'ios', 'native'),
                ('cocos', 'android', 'cocos'), ('cocos', 'ios', 'cocos')):
            with self.subTest(platform=raw_platform, native=native_platform):
                identity = {'raw_platform': raw_platform, 'platform': native_platform,
                            'framework': framework}
                records = []
                for case_id, scenario, uid, replay in (
                        ('baseline-r1', 'baseline', 1348908, None),
                        ('light-r1', 'sdk_light', 6795102, 232804),
                        ('medium-r1', 'sdk_medium', 9440165, None)):
                    metrics = {'uid': {'value': uid, 'status': 'complete'},
                               'rum': {'value': None, 'status': 'unavailable'},
                               'log': {'value': None, 'status': 'unavailable'},
                               'replay': {'value': replay,
                                          'status': 'partial' if replay is not None else 'unavailable'}}
                    records.append({'run_id': case_id, 'matrix_case_id': case_id,
                                    'identity': identity, 'scenario': scenario,
                                    'model': {'scenario_totals': [{'case_id': case_id,
                                                                   'scenario': scenario, 'metrics': metrics}]}})
                view = matrix_traffic_presentation(records, 'en')
                html = render_matrix_report(records, 'en')
                active = large_panels(html)
                svgs = re.findall(r'<svg.*?</svg>', active, re.S)
                self.assertIn('data-bar-chart', html)
                plotted_cases = {rect.attrib['data-case'] for raw in svgs
                                 for rect in ET.fromstring(raw).findall('rect')}
                self.assertEqual(plotted_cases, {label.replace('\n', ' ') for label in view['display_chart']['labels']})
                self.assertIn('1.35 MB', active)
                self.assertIn('≥ 232.80 KB', html)
                self.assertIn('Network bandwidth comparison', html)
                self.assertNotIn('baseline-r1 · Replay:', svgs[0])
                self.assertTrue(all('bytes' not in svg for svg in svgs))
                self.assertEqual(view['rows'][1][-1], '≥ 232.80 KB')
                self.assertEqual(view['rows'][-1][-1], 'N/A')
                self.assertNotIn('medium-replay-r1', html)
                self.assertIn('<th>Replay</th>', html)

    def test_cocos_network_and_bandwidth_span_rows_for_four_groups(self):
        from report_assets.svg_charts import cocos_bar_layout, uses_cocos_bar_layout
        for native in ('android', 'ios'):
            with self.subTest(native=native):
                records = self.repeated_traffic_fixture()[0][:4]
                for index, record in enumerate(records, 1):
                    record['identity'] = {'platform': native, 'framework': 'cocos', 'raw_platform': 'cocos'}
                    record['model']['scenario_totals'][0]['network_rate'] = {'avg': index * 10, 'max': index * 20}
                original = copy.deepcopy(records)
                with cocos_bar_layout():
                    markup = render_matrix_report(records, 'en', part='chart')
                    self.assertTrue(uses_cocos_bar_layout(), 'Traffic rendering must restore its caller context')
                self.assertEqual(len(re.findall(r'class="chart-card chart-card-wide"', markup)), 2)
                self.assertEqual(markup.count('data-bar-groups="4"'), 2)
                self.assertNotIn('min-width:', markup)
                self.assertIn('bar-panels-small', markup)
                panel = large_panels(markup)
                view = matrix_traffic_presentation(records, 'en')
                plotted = {rect.attrib['data-case'] for raw in re.findall(r'<svg.*?</svg>', panel, re.S)
                           for rect in ET.fromstring(raw).findall('rect')}
                self.assertEqual(plotted, {label.replace('\n', ' ') for label in view['network_chart']['labels']})
                self.assertEqual(records, original)

    def test_traffic_chart_uses_per_value_units_and_spaced_labels(self):
        from report_presentation import sdk_traffic_bar
        values = (1, 1500, 1_500_000, 1_500_000_000)
        spec = {'title': 'Traffic', 'labels': ['case 1', 'case 2'], 'unit': 'bytes',
                'series': [{'label': label, 'color': '#123456',
                            'values': [value, None], 'partial': [index == 3, False]}
                           for index, (label, value) in enumerate(zip(('UID', 'RUM', 'Log', 'Replay'), values))]}
        html = sdk_traffic_bar(spec)
        for label in ('1.00 B', '1.50 KB', '1.50 MB', '≥ 1.50 GB'):
            self.assertIn(label, html)
        self.assertIn('N/A', html)
        self.assertNotIn(' bytes', html)
        bar_x = [float(value) for value in re.findall(
            r'<rect x="([\d.]+)" y="[\d.]+" width="[\d.]+" height="[\d.]+" rx="2"', large_panels(html))]
        self.assertEqual(len(bar_x), 4)
        self.assertGreaterEqual(min(right - left for left, right in zip(bar_x, bar_x[1:])), 80)
        sdk_only = {**spec, 'series': spec['series'][1:]}
        sdk_x = [float(value) for value in re.findall(
            r'<rect x="([\d.]+)" y="[\d.]+" width="[\d.]+" height="[\d.]+" rx="2"',
            large_panels(sdk_traffic_bar(sdk_only)))]
        self.assertGreaterEqual(min(right - left for left, right in zip(sdk_x, sdk_x[1:])), 80)
        rate = copy.deepcopy(spec)
        rate['unit'] = 'B/s'
        self.assertIn('1.50 KB/s', sdk_traffic_bar(rate))

    def test_matrix_traffic_excludes_invalid_and_unexecuted_manifest_cases(self):
        from generate_matrix_report import collect_inputs, summarize
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_dir = root / 'run'
            run_dir.mkdir()
            stress = self.make_fixture(run_dir)
            run = json.loads((run_dir / 'run.json').read_text())
            run['matrix_case_id'] = 'light-observed'
            (run_dir / 'run.json').write_text(json.dumps(run))
            stress[0]['run_id'] = 'synthetic-traffic'
            (run_dir / 'stress.jsonl').write_text(json.dumps(stress[0]) + '\n')
            manifest = root / 'matrix.json'
            manifest.write_text(json.dumps({'platform': 'android', 'cases': [
                {'matrix_case_id': 'baseline-pending', 'scenario': 'baseline', 'status': 'pending'},
                {'matrix_case_id': 'light-observed', 'scenario': 'sdk_light',
                 'run_dir': 'run', 'status': 'completed'},
                {'matrix_case_id': 'medium-pending', 'scenario': 'sdk_medium', 'status': 'pending'},
            ]}))
            paths, links, planned = collect_inputs([], [manifest])
            summary = summarize(paths, links, planned_excluded=planned)
            self.assertEqual(summary['traffic_case_order'], {})
            self.assertEqual(summary['sdk_traffic'], [])
            self.assertEqual(len(summary['pending']), 2)
            self.assertIsNone(matrix_traffic_presentation(
                summary['sdk_traffic'], 'en', summary['traffic_case_order']))

    def test_windows_reject_missing_start_and_cross_run_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stress = self.make_fixture(root)
            stress[0]['sdk_traffic_window']['start']['summary'] = {}
            result = load_sdk_traffic(root, stress)
            self.assertIsNone(result['windows'][1]['rows'][0]['tx']['value'])
            data = json.loads((root / 'sdk_diagnostics.json').read_text())
            data['run_id'] = 'other'
            (root / 'sdk_diagnostics.json').write_text(json.dumps(data))
            self.assertIsNone(load_sdk_traffic(root, [])['windows'][0]['rows'][0]['tx']['value'])

    def test_html_word_use_identical_model_in_both_languages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stress = self.make_fixture(root)
            for lang in ('en', 'zh'):
                for renderer in ('generate_perf_report.py', 'generate_perf_word_report.py'):
                    command = [sys.executable, str(RENDERERS / renderer), str(root), '--lang', lang]
                    command.append('--legacy-layout')
                    subprocess.run(command, check=True, capture_output=True)
                html_model = json.loads((root / 'report_measurement.json').read_text())['sdk_traffic']
                word_model = json.loads((root / 'performance-bottleneck-report.sdk-traffic.json').read_text())
                self.assertEqual(html_model, word_model)
                self.assertEqual(html_model['windows'][1]['rows'][0]['tx']['value'], 100)
                html = (root / 'report.html').read_text()
                xml = ZipFile(root / 'performance-bottleneck-report.docx').read('word/document.xml')
                word = ''.join(ET.fromstring(xml).itertext())
                for window in presentation(html_model, lang)['windows']:
                    self.assertIn(window['overview'], html)
                    self.assertIn(window['overview'], word)
                    for row in window['rows']:
                        for cell in row:
                            self.assertIn(cell, html)
                            self.assertIn(cell, word)
                self.assertNotIn('{{', word)

    def test_legacy_reports_keep_missing_traffic(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = load_sdk_traffic(root, [])
            self.assertIsNone(result['windows'][0]['rows'][0]['tx']['value'])


if __name__ == '__main__':
    unittest.main()


class TrafficAvailabilityTests(unittest.TestCase):
    def test_zero_completions_do_not_manufacture_zero_bytes(self):
        window = normalize_window('measured', snapshot(), snapshot(), 1000)
        row = window['rows'][0]
        self.assertEqual(row['completed_attempts'], 0)
        self.assertIsNone(row['tx']['value'])
        self.assertIn('No completed upload', row['tx']['availability_reason'])

    def test_disabled_replay_does_not_hide_unexpected_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'run.json').write_text(json.dumps({'run_id': 'r', 'platform': 'cocos',
                'native_platform': 'ios', 'scenario': 'sdk_light', 'config': {'enable_session_replay': False}}))
            end = snapshot()
            (root / 'sdk_diagnostics.json').write_text(json.dumps({'schema_version': 1, 'run_id': 'r', 'summary': end}))
            model = load_sdk_traffic(root, [])
            row = model['windows'][0]['rows'][2]
            self.assertIsNone(row['tx']['value'])
            self.assertIn('disabled by configuration', row['tx']['availability_reason'])
            end['counters'].update({k.replace('log.', 'replay.'): v for k, v in snapshot()['counters'].items()})
            (root / 'sdk_diagnostics.json').write_text(json.dumps({'schema_version': 1, 'run_id': 'r', 'summary': end}))
            row = load_sdk_traffic(root, [])['windows'][0]['rows'][2]
            self.assertEqual(row['tx']['value'], 120)
            self.assertIsNone(row['tx']['availability_reason'])
