import json
import copy
import importlib.util
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from sdk_traffic import load_sdk_traffic, normalize_window, presentation, comparison_charts, scenario_totals, traffic_totals_chart, uid_network_chart, traffic_record, render_report, matrix_traffic_presentation, render_matrix_report, evidence_presentation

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
    def test_replay_low_value_and_whole_session_duration_are_distinct(self):
        end = snapshot(tx=229864, rx=2940, attempts=30, samples=30)
        end['counters'] = {key.replace('log.', 'replay.'): value for key, value in end['counters'].items()}
        measured = normalize_window('sdk_light / measured', end, duration_ms=60068)
        measured.update(phase='measured', case_id='sdk_light')
        record = {'model': {'windows': [normalize_window('whole_session', end, duration_ms=80224), measured]}}
        notes = ' '.join(evidence_presentation(record, 'en')['notes'])
        self.assertIn('Whole diagnostic session: 80.224 s', notes)
        self.assertIn('sdk_light / measured: 60.068 s', notes)
        self.assertIn('232,804 B = 0.222019 MiB', notes)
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
                        title = traffic_totals_chart(model, lang)['title']
                        chart = re.search(r'<div class="chart-card">\s*<h4>' + re.escape(title)
                                          + r'</h4>.*?</svg>.*?<div class="legend">.*?</div>', rendered, re.S)
                        self.assertIsNotNone(chart, 'Default report lost the four-series SVG chart')
                        chart = chart.group()
                        self.assertEqual(chart.count('<rect '), 9)
                        self.assertEqual(chart.count('>N/A</text>'), 3)
                        self.assertEqual(re.findall(r'</i>([^<]+)</span>', chart), ['UID', 'RUM', 'Log', 'Replay'])
                        for label in ('baseline [r1]', 'light [r1]', 'medium [r1]'):
                            self.assertIn(label, chart)
                        self.assertIn('≥ ', chart)
                        self.assertIn('场景 UID 网络' if lang == 'zh' else 'Scenario UID Network', rendered)
                        self.assertIn('各测试场景 SDK 平均流速' if lang == 'zh' else 'Average SDK traffic rate by test scenario', rendered)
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
        self.assertEqual([s['label'] for s in chart['series']], ['UID', 'RUM', 'Log', 'Replay'])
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
        self.assertEqual(html.count('<rect '), 2)
        self.assertEqual(html.count('>N/A</text>'), 2)
        self.assertIn('case &lt;1&gt; · TX: 0.00 B', html)
        self.assertIn('RX</span>', html)
        missing = renderer.build_sdk_traffic_charts({'windows': []}, 'zh')
        self.assertIn('各测试场景 SDK 平均流速', missing)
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
                self.assertIn('<h3 id="sdk-traffic-synthetic-traffic">', rendered)
                self.assertIn('light-replay-r1 · synthetic-traffic', rendered)

    def test_matrix_traffic_shows_baseline_light_medium_and_pending_together(self):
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
        pending = [{'matrix_case_id': 'medium-replay-r1', 'scenario': 'sdk_medium',
                    'replay_enabled': True, 'rate': 80, 'case_status': 'pending'}]
        view = matrix_traffic_presentation(records, pending, 'en')
        self.assertEqual(len(view['chart']['labels']), 6)
        self.assertEqual([series['label'] for series in view['chart']['series']], ['UID', 'RUM', 'Log', 'Replay'])
        self.assertEqual(view['chart']['series'][0]['values'], [1000, 2000, 3000, 4000, 5000, None])
        self.assertEqual(view['chart']['series'][3]['values'], [None, None, 230, None, None, None])
        self.assertIn('Baseline', view['chart']['labels'][0])
        self.assertIn('Light', view['chart']['labels'][2])
        self.assertIn('Medium', view['chart']['labels'][5])
        html = render_matrix_report(records, pending, 'en')
        self.assertEqual(html.count('<svg '), 1)
        self.assertIn('medium-replay-r1 (pending)', html)
        self.assertIn('230.00 B', html)
        records[0]['model']['scenario_totals'][0]['metrics']['uid']['value'] = 1348908
        svg = render_matrix_report(records, pending, 'en').split('<svg ', 1)[1].split('</svg>', 1)[0]
        self.assertIn(' MiB', svg)
        self.assertNotIn('bytes', svg)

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
                pending = [{'matrix_case_id': 'medium-replay-r1', 'scenario': 'sdk_medium',
                            'case_status': 'pending', 'platform': raw_platform}]
                view = matrix_traffic_presentation(records, pending, 'en')
                html = render_matrix_report(records, pending, 'en')
                svg = html.split('<svg ', 1)[1].split('</svg>', 1)[0]
                self.assertEqual(html.count('<svg '), 1)
                self.assertIn('1.29 MiB', svg)
                self.assertIn('≥ 0.22 MiB', svg)
                self.assertNotIn('bytes', svg)
                self.assertEqual(view['rows'][1][-1], '≥ 232,804.00 B')
                self.assertEqual(view['rows'][-1][-1], 'N/A')
                self.assertIn('medium-replay-r1 (pending)', html)
                self.assertIn('≥ 232,804.00 B', html)

    def test_matrix_traffic_keeps_interleaved_pending_manifest_order(self):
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
            self.assertEqual(summary['traffic_case_order'], {'synthetic-traffic': 1})
            self.assertNotIn('matrix_order', summary['sdk_traffic'][0])
            view = matrix_traffic_presentation(
                summary['sdk_traffic'], summary['pending'], 'en', summary['traffic_case_order'])
            self.assertEqual([label.split('\n')[-1] for label in view['chart']['labels']],
                             ['baseline-pending (pending)', 'light-observed',
                              'medium-pending (pending)'])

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
