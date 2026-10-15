import copy
import importlib.util
import json
import re
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from test_svg_charts import large_panels

from generate_report import generate, load_run
from generate_matrix_report import summarize, render
from report_details import observation_summary
from test_measurement_contract import CONTRACT


def write_fixture(root, identifier, scenario='baseline', rate=20, cpu_offset=0):
    directory = root / identifier
    directory.mkdir(parents=True, exist_ok=True)
    run = {'run_id': identifier, 'platform': 'ios', 'native_platform': 'ios', 'scenario': scenario,
           'evidence_kind': 'synthetic_report_fixture', 'measurement_contract': CONTRACT,
           'build_identity': 'synthetic-binary', 'build_type': 'release', 'sdk_version': 'fixture',
           'cache_isolation': 'fresh_install', 'device': {'model': 'synthetic-only', 'simulator': True},
           'environment': {'thermal_state': 0, 'low_power_mode': False},
           'requested_config': {'measurement': {'sample_interval_ms': 1000}},
           'config': {'rate_per_second': rate, 'duration_seconds': 1, 'thread_count': 2,
                      'enable_log': True, 'enable_rum': False, 'enable_trace': False}}
    (directory / 'run.json').write_text(json.dumps(run))
    (directory / 'summary.json').write_text(json.dumps({'run_id': identifier, 'status': 'completed'}))
    event = {'run_id': identifier, 'scenario': scenario, 'phase': 'complete', 'duration_ms': 1000, 'value': rate,
             'measurement_contract_version': 1, 'log_count': rate if scenario != 'baseline' else 0, 'rum_action_count': 0,
             'rum_resource_count': 0, 'rum_error_count': 0, 'http_success_count': 0, 'http_failure_count': 0,
             'http_response_body_bytes': 0, 'uploaded_count': None}
    for prefix, scope, factor in [('sample_duration', 'producer_iteration_including_http', 10),
                                  ('sdk_api_duration', 'ios_adapter_groups', 2),
                                  ('http_duration', 'request_execution_through_response_body', 8)]:
        event.update({prefix + '_p95_ns': factor * 1e6, prefix + '_p99_ns': (factor+1)*1e6,
                      prefix + '_scope': scope, prefix + '_count': rate,
                      prefix + '_quantile_method': 'nearest_rank', prefix + '_relative_error_bound': 0})
    (directory / 'stress.jsonl').write_text(json.dumps(event)+'\n')
    rows = []
    for ms, interval, cpu, memory, threads, disk in [(250, 250, 10, 2, 2, 2), (1000, 750, 30, 4, 10, 1)]:
        rows.append({'run_id': identifier, 'scenario': scenario, 'phase': 'measured', 'elapsed_ms': ms,
                     'sample_interval_ms': interval, 'cpu_process_pct_total': cpu+cpu_offset,
                     'memory_phys_footprint_bytes': memory*1048576, 'thread_count': threads,
                     'disk_run_dir_bytes': disk*1048576, 'disk_usable_bytes': (disk+8)*1048576,
                     'network_process_rx_bytes': None, 'network_process_tx_bytes': None,
                     'metric_availability': {'network_process_rx_bytes': {'reason': 'No per-process byte counter collected; HTTP workload bytes are separate'}}})
    (directory / 'resource_samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    return directory


class ReportDetailTests(unittest.TestCase):
    def test_resource_timelines_omit_network_detail_and_preserve_raw_samples(self):
        from report_presentation import comparison_timelines, timelines
        rows = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': 1000,
                 'network_workload_rx_bytes_per_sec': value,
                 'network_workload_tx_bytes_per_sec': 0,
                 'network_total_rx_bytes_per_sec': value,
                 'network_total_tx_bytes_per_sec': 0,
                 'network_process_rx_bytes': 1000}
                for end, value in ((1000, 1000), (2000, None), (3000, 0))]
        data = {'run': {'platform': 'ios'}, 'resource_samples': rows, 'frame_samples': []}
        original = copy.deepcopy(data)
        for rendered in (timelines(data), comparison_timelines([('C1 baseline', data)])):
            self.assertNotIn('Workload HTTP RX', rendered)
            self.assertNotIn('Device physical interfaces', rendered)
            self.assertNotIn('Process RX counter', rendered)
            self.assertIn('CPU curves use complete windows', rendered)
        self.assertEqual(data, original)

    def test_cpu_overlay_uses_complete_windows_mean_legend_and_gaps(self):
        from report_presentation import comparison_timelines
        rows = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': dt,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': value,
                 'cpu_process_pct_single_core': value * 10}
                for end, dt, value in ((10995, 995, 5), (11995, 1000, 10), (12005, 10, 1000))]
        data = {'run': {'platform': 'ios', 'scenario': 'baseline'}, 'resource_samples': rows}
        original = copy.deepcopy(data)
        html = comparison_timelines([('C1 baseline', data)])
        self.assertIn('<strong>12.46%</strong>', html)
        self.assertNotIn('1000.00%', html)
        self.assertIn('Time since first measured interval start (s)', html)
        self.assertEqual(data, original)
        rows[:] = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': 1000,
                   'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': value}
                  for end, value in ((1000, 1), (2000, None), (3000, 3))]
        html = comparison_timelines([('C1 baseline', data)])
        cpu = html.split('aria-label="Process CPU / all active cores time series"', 1)[1].split('</svg>', 1)[0]
        self.assertEqual(cpu.count('<polyline'), 2)

    def test_cpu_timeline_does_not_drop_missing_timing_before_validation(self):
        from report_presentation import comparison_timelines, timelines
        valid = {'phase': 'measured', 'elapsed_ms': 1000, 'sample_interval_ms': 1000,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': 10,
                 'memory_phys_footprint_bytes': 1024}
        missing = {**valid, 'cpu_process_pct_total': 20}
        missing.pop('elapsed_ms')
        baseline = {'run': {'platform': 'ios'}, 'resource_samples': [valid], 'frame_samples': []}
        incomplete = {'run': {'platform': 'ios'}, 'resource_samples': [valid, missing], 'frame_samples': []}
        original = copy.deepcopy(incomplete)
        rendered = comparison_timelines([('baseline', baseline), ('incomplete', incomplete)])
        cpu = rendered.split('<h4>Process CPU / all active cores</h4>', 1)[1].split('</div></div>', 1)[0]
        self.assertEqual(cpu.count('<polyline'), 1)
        self.assertIn('incomplete <strong>15.00%</strong>', cpu)
        single = timelines(incomplete)
        self.assertNotIn('<h4>Process CPU / all active cores</h4>', single)
        self.assertIn('<h4>Physical footprint</h4>', single)
        self.assertEqual(incomplete, original)

    def test_fps_delta_uses_relative_percent_and_display_bound_preserves_source(self):
        from report_presentation import resource_charts
        paired = [{}, {'render_fps_relative_pct': 3}, {'render_fps_relative_pct': 6.47e-12}]
        original = copy.deepcopy(paired)
        html = resource_charts(['C1', 'C2', 'C3'],
                               [{'render_fps': 60}, {'render_fps': 61.2}, {'render_fps': 60 + 1e-10}],
                               paired_metrics=paired, baseline_indices=[None, 0, 0])
        self.assertIn('Δ +2.00%', html)
        self.assertIn('Δ |change| &lt;0.01%', html)
        self.assertNotIn('Δ +2.00 pp', html)
        self.assertEqual(paired, original)

    def test_cpu_denominators_share_one_wide_chart_with_separate_deltas(self):
        from report_presentation import resource_charts
        chart = resource_charts(['C1', 'C2'], [
            {'cpu_process_pct_total': 8.7, 'cpu_process_pct_single_core': 34.8},
            {'cpu_process_pct_total': 26.9, 'cpu_process_pct_single_core': 107.6}],
            paired_metrics=[{}, {'cpu_process_pct_total_delta': 18.2,
                                  'cpu_process_pct_single_core_delta': 72.8}],
            baseline_indices=[None, 0])
        self.assertEqual(large_panels(chart).count('aria-label="Process CPU by denominator"'), 1)
        self.assertIn('class="chart-card chart-card-compact"', chart)
        self.assertIn('All active cores', chart)
        self.assertIn('One core', chart)
        self.assertIn('Δ +18.20 pp', chart)
        self.assertIn('Δ +72.80 pp', chart)
        self.assertNotIn('aria-label="Process CPU / all active cores"', chart)
        self.assertNotIn('aria-label="Process CPU / one core"', chart)

    def test_sdk_only_stress_charts_omit_baseline(self):
        from report_presentation import stress_chart_data
        specs = stress_chart_data(['baseline', 'sdk_light'], [
            {'actual_rate_per_second': 20, 'sdk_api_duration_p95_ms': None, 'log_count': 0},
            {'actual_rate_per_second': 19, 'sdk_api_duration_p95_ms': .33, 'log_count': 1200}],
            [20, 20], scenarios=['baseline', 'sdk_light'])
        by_title = {spec['title']: spec for spec in specs}
        self.assertEqual(by_title['Stress Throughput: Target vs Actual']['labels'], ['baseline', 'sdk_light'])
        self.assertEqual(by_title['SDK Call Group Tail Duration']['labels'], ['sdk_light'])
        self.assertEqual(by_title['SDK Call Group Tail Duration']['series'][0]['values'], [.33])
        self.assertEqual(by_title['SDK Generated Calls']['labels'], ['sdk_light'])
        self.assertEqual(by_title['SDK Generated Calls']['series'][0]['values'], [1200])

    def test_capacity_units_convert_storage_to_gb_and_memory_to_gib(self):
        from report_presentation import chart_unit, comparison_timelines, bars
        from report_details import disk_table
        rows = [{'phase': 'measured', 'elapsed_ms': 1000, 'disk_usable_bytes': 140858.32 * 1048576,
                 'disk_run_dir_bytes': 2000000, 'memory_phys_footprint_bytes': 2 * 1024 ** 3}]
        data = {'run': {'platform': 'ios'}, 'resource_samples': rows, 'frame_samples': []}
        original = copy.deepcopy(data)
        rendered = comparison_timelines([('baseline', data)])
        disk = rendered.split('<h4>Free disk space</h4>', 1)[1].split('</div></div>', 1)[0]
        self.assertIn('<strong>147.70 GB</strong>', disk)
        self.assertIn('159.52 GB', disk)
        self.assertNotIn('MiB', disk)
        memory = rendered.split('<h4>Physical footprint</h4>', 1)[1].split('</div></div>', 1)[0]
        self.assertIn('<strong>2.00 GiB</strong>', memory)
        self.assertEqual(chart_unit('storage_bytes', [-2e12, None]), (' TB', 1e-12))
        self.assertEqual(chart_unit('storage_bytes', [None, 0]), (' B', 1))
        self.assertEqual(chart_unit(' MiB', [2048, None]), (' GiB', 1 / 1024))
        table = disk_table([{'label': 'baseline', 'disk_usable_bytes_min': 147700000000,
                            'disk_run_dir_bytes_growth': -2000000}])
        self.assertIn('147.70 GB', table)
        self.assertIn('-2.00 MB', table)
        self.assertIn('N/A', table)
        missing = bars('Disk', ['a', 'b'], [{'label': 'free', 'color': '#123456',
                                          'values': [None, 147700000000]}], 'storage_bytes', show_missing=True)
        self.assertIn('147.70 GB', missing)
        self.assertIn('N/A', missing)
        self.assertEqual(data, original)

    def test_semantic_byte_units_use_adaptive_chart_labels(self):
        from report_presentation import bars, chart_unit
        series = [{'label': 'UID', 'color': '#64748b', 'values': [1348908, None]}]
        original = copy.deepcopy(series)
        chart = bars('Traffic', ['baseline', 'pending'], series, 'bytes', show_missing=True)
        self.assertIn('1.35 MB', chart)
        self.assertIn('N/A', chart)
        self.assertNotIn('bytes</text>', chart)
        self.assertEqual(series, original)
        self.assertEqual(chart_unit('bytes', [1348908]), (' MB', 1 / 1000000))
        self.assertEqual(chart_unit('B/s', [2048]), (' KB/s', 1 / 1000))

    def test_small_memory_chart_uses_readable_units_without_changing_source(self):
        from report_presentation import timelines, bars, chart_unit, chart_number
        data = {'resource_samples': [{'phase': 'measured', 'elapsed_ms': 1000,
                                    'memory_phys_footprint_bytes': 1024}], 'frame_samples': []}
        original = copy.deepcopy(data)
        html = timelines(data)
        self.assertIn('1.08 KiB', html)
        self.assertIn('0.27 KiB', html)
        self.assertIn('<strong>1.00 KiB</strong>', html)
        self.assertNotIn('0.00 MiB', html)
        self.assertEqual(data, original)
        series = [{'label': 'delta', 'color': '#123456', 'values': [-1 / 1024, None]}]
        result = bars('Memory delta', ['a', 'b'], series, ' MiB')
        self.assertIn('-1.00 KiB', result)
        self.assertIn('N/A', result)
        self.assertEqual(series[0]['values'], [-1 / 1024, None])
        self.assertEqual(chart_unit(' MiB', [1 / 1048576]), (' B', 1048576))
        self.assertEqual(chart_unit(' MiB', [1 / 1024, 128]), (' MiB', 1))
        self.assertEqual(chart_unit(' MiB', [None]), (' MiB', 1))
        self.assertEqual(chart_number(0, '%'), '0.00%')
        self.assertEqual(chart_number(-0.0001, ' ms'), '-0.0001 ms')
        small = bars('CPU', ['a'], [{'label': 'CPU', 'color': '#123456', 'values': [0.0001]}], '%')
        self.assertIn('0.0001%', small)
        self.assertIn('>0.0001</text>', small)

    def test_comparison_timeline_marks_missing_run_without_zero_line(self):
        from report_presentation import comparison_timelines
        first = {'run': {'scenario': 'baseline'},
                 'resource_samples': [{'phase': 'measured', 'elapsed_ms': 11000,
                                       'cpu_process_pct_total': 10,
                                       'disk_sdk_database_bytes': 1}], 'frame_samples': []}
        second = {'run': {'scenario': 'sdk_light'},
                  'resource_samples': [{'phase': 'measured', 'elapsed_ms': 12000,
                                        'memory_pss_kb': 1024,
                                        'disk_sdk_database_bytes': 2048}], 'frame_samples': []}
        original = copy.deepcopy((first, second))
        chart = comparison_timelines([('C1 baseline', first), ('C2 sdk_light', second)])
        cpu = chart.split('<h4>Process CPU / all active cores</h4>', 1)[1].split('</div></div>', 1)[0]
        self.assertEqual(cpu.count('<polyline'), 1)
        self.assertIn('C2 sdk_light · legacy interval samples <strong>N/A</strong>', cpu)
        storage = chart.split('<h4>SDK SQLite + sidecars</h4>', 1)[1].split('</div></div>', 1)[0]
        self.assertNotIn('C1 baseline', storage)
        self.assertIn('C2 sdk_light', storage)
        self.assertEqual((first, second), original)

    def test_async_load_evidence_keeps_issued_completed_and_rejected_separate(self):
        path = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        spec = importlib.util.spec_from_file_location('android_perf_report_test', path)
        android_report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(android_report)
        with tempfile.TemporaryDirectory() as temporary:
            directory = write_fixture(Path(temporary), 'async')
            path = directory / 'stress.jsonl'
            event = json.loads(path.read_text())
            event.update(sample_target_count=20, sample_attempted_count=18, value=18,
                         sample_completed_count=16, sample_failed_count=2,
                         sample_not_started_count=2, sample_backpressure_count=1,
                         sample_inflight_count=0, sample_inflight_peak=4, max_inflight_samples=4,
                         production_duration_ms=1000, issued_rate_per_second=18,
                         completed_rate_per_second=8, actual_rate_per_second=9, duration_ms=2000,
                         metric='scenario.completed', tags={'rate_per_sec':'20'})
            path.write_text(json.dumps(event)+'\n')
            generate(directory)
            html = (directory / 'report.html').read_text()
            for label in ('Issued sample/s', 'Capacity rejected', 'Not started', 'Peak in flight'):
                self.assertIn(label, html)
            summary = summarize([directory])
            metrics = summary['groups'][0]['metrics']
            self.assertEqual(metrics['actual_rate_per_second']['median'], 8)
            self.assertEqual(metrics['issued_rate_per_second']['median'], 18)
            self.assertEqual(metrics['sample_backpressure_count']['median'], 1)
            self.assertEqual(android_report.stress_actual(event), 8)
            self.assertEqual(android_report.stress_actual({'actual_rate_per_second':9}),9)
            self.assertIn('Capacity rejected', android_report.load_evidence_table([event], 'zh'))

    def test_android_missing_record_density_is_not_invented(self):
        path = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        spec = importlib.util.spec_from_file_location('android_perf_report_missing_test', path)
        android_report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(android_report)
        self.assertIsNone(android_report.estimate_records_per_sample([]))
        self.assertEqual(android_report.estimate_records_per_sample([('sdk_light', {
            'value': 2, 'log_count': 6})]), 3)

    def test_vertical_bars_keep_values_multiline_labels_and_missing_scope_cards(self):
        from report_presentation import stress_charts
        html = stress_charts(['baseline\nlight 20 sample/s'], [{'actual_rate_per_second':19.7}], [20])
        self.assertIn('19.7', html)
        self.assertIn('light 20 sample/s', html)
        self.assertIn('N/A — no recorded values for this chart.', html)
        self.assertEqual(html.count('<h4>'), 6)

    def test_disk_observation_boundaries_and_missing_endpoint(self):
        rows = [{'phase': 'warmup', 'elapsed_ms': 0, 'disk_run_dir_bytes': 999},
                {'phase': 'measured', 'elapsed_ms': 100, 'disk_run_dir_bytes': 20, 'disk_usable_bytes': 100},
                {'phase': 'measured', 'elapsed_ms': 400, 'disk_run_dir_bytes': 10, 'disk_usable_bytes': 90},
                {'phase': 'drain', 'elapsed_ms': 500, 'disk_run_dir_bytes': 999}]
        result = observation_summary(list(reversed(rows)))
        self.assertEqual(result['disk_run_dir_bytes_growth'], -10)
        self.assertEqual(result['disk_observation_span_ms'], 300)
        rows[2]['disk_run_dir_bytes'] = None
        self.assertIsNone(observation_summary(rows)['disk_run_dir_bytes_growth'])
        self.assertIsNone(observation_summary(rows)['disk_run_dir_bytes_end'])
        self.assertIsNone(observation_summary(rows)['disk_observation_span_ms'])

    def test_disk_span_requires_two_valid_disk_observations_and_preserves_missing_boundaries(self):
        rows = [{'phase': 'measured', 'elapsed_ms': time, 'disk_run_dir_bytes': value,
                 'disk_usable_bytes': 100} for time, value in [(0, None), (100, 0), (200, 10), (300, -1)]]
        result = observation_summary(rows)
        self.assertEqual(result['disk_sample_count'], 2)
        self.assertEqual(result['disk_observation_span_ms'], 100)
        self.assertIsNone(result['disk_run_dir_bytes_start'])
        self.assertIsNone(result['disk_run_dir_bytes_end'])
        self.assertIsNone(result['disk_run_dir_bytes_growth'])
        for row in rows:
            row.pop('disk_run_dir_bytes')
        result = observation_summary(rows)
        self.assertEqual(result['disk_sample_count'], 0)
        self.assertIsNone(result['disk_observation_span_ms'])
        self.assertEqual(result['disk_usable_bytes_min'], 100)

    def test_single_report_has_units_scopes_events_disk_and_missing_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = write_fixture(Path(temporary), 'single')
            result = generate(directory, lang='zh')
            html = (directory / 'report.html').read_text()
            self.assertEqual(result['resource_statistics']['cpu_process_pct_total']['avg'], 25)
            self.assertEqual(result['disk_statistics']['disk_run_dir_bytes_growth'], -1048576)
            self.assertIsNone(result['resource_statistics']['network_process_rx_bytes']['avg'])
            for label in ('Memory peak MiB', 'Threads peak', 'Sample P99 ms', 'HTTP P99 ms',
                          'SDK Generated Calls', 'Minimum free disk', 'Network and Availability'):
                self.assertIn(label, html)
            self.assertIn('<html lang="zh">', html)
            self.assertIn('data-lang="en"', html)
            self.assertIn('阶段', html)
            self.assertNotIn('<script>alert', html)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_historical_accepted_count_is_ignored_and_uploaded_count_is_preserved(self):
        from report_details import extra_metrics, network_table
        from generate_word_report import build_analysis, render_docx
        from docx import Document
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = write_fixture(root, 'legacy-counts', scenario='sdk_light')
            stress = path / 'stress.jsonl'
            event = json.loads(stress.read_text())
            event.update(uploaded_count=17, accepted_count=13)
            stress.write_text(json.dumps(event) + '\n')
            original = stress.read_bytes()
            metrics = extra_metrics(event, {}, [], 'ios')
            self.assertEqual(metrics['uploaded_count'], 17)
            self.assertNotIn('accepted_count', metrics)
            table = network_table([{'label': 'sdk', **metrics}])
            self.assertIn('SDK uploaded events', table)
            self.assertIn('>17</td>', table)
            self.assertNotIn('SDK accepted events', table)
            for lang in ('en', 'zh'):
                generate(path, lang=lang)
                grouped = summarize([path])
                for report in ((path / 'report.html').read_text(), render(grouped, [path], lang=lang)):
                    self.assertIn('SDK uploaded events', report)
                    self.assertNotIn('SDK accepted events', report)
                    self.assertNotIn('SDK 接收事件数', report)
                self.assertEqual(grouped['groups'][0]['metrics']['uploaded_count']['median'], 17)
                self.assertNotIn('accepted_count', grouped['groups'][0]['metrics'])
                analysis = build_analysis([path])
                self.assertEqual(analysis['runs'][0]['metrics']['uploaded_count'], 17)
                self.assertNotIn('accepted_count', analysis['runs'][0]['metrics'])
                output = root / ('counts-' + lang + '.docx')
                render_docx(analysis, output, lang=lang)
                doc = Document(output)
                text = '\n'.join([p.text for p in doc.paragraphs] +
                                 [cell.text for table in doc.tables for row in table.rows for cell in row.cells])
                self.assertIn('SDK uploaded events' if lang == 'en' else 'SDK 上传事件数', text)
                uploaded_rows = [row for table in doc.tables for row in table.rows
                                 if row.cells[0].text == ('SDK uploaded events' if lang == 'en' else 'SDK 上传事件数')]
                self.assertEqual(uploaded_rows[0].cells[2].text, '17.000')
                self.assertNotIn('accepted_count', text)
                self.assertNotIn('SDK accepted events', text)
                self.assertNotIn('SDK 接收事件数', text)
            self.assertEqual(stress.read_bytes(), original)
            self.assertIsNone(extra_metrics({}, {}, [], 'ios')['uploaded_count'])

    def test_repeated_means_peaks_counts_and_baseline_rates_stay_separate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = [write_fixture(root, f'base-{i}', cpu_offset=n) for i, n in enumerate((0, 10, 20))]
            paths += [write_fixture(root, 'base-medium', rate=80), *[write_fixture(root, f'sdk-{i}', scenario='sdk_light') for i in range(3)]]
            summary = summarize(paths)
            self.assertEqual(summary['runs'][0]['status_dimensions']['delivery'], 'unknown')
            self.assertEqual(summary['runs'][0]['status_dimensions']['verdict'], 'not_applicable')
            self.assertEqual(len(summary['groups']), 3)
            group = summary['groups'][0]
            self.assertEqual(group['metrics']['cpu_process_pct_total']['median'], 35)
            # Each 1 s CPU window integrates the 250/750 ms boundary intervals.
            self.assertEqual(group['metrics']['cpu_process_pct_total_max'], {'median': 35, 'min': 25, 'max': 45, 'count': 3})
            self.assertEqual(summary['groups'][2]['metrics']['log_count']['median'], 20)  # not 60
            self.assertEqual(group['metrics']['thread_count']['median'], 8)
            self.assertEqual(group['metrics']['disk_run_dir_bytes_growth']['median'], -1048576)
            self.assertEqual(group['metrics']['network_process_rx_bytes_end']['count'], 0)
            self.assertEqual([g['conditions']['config']['rate_per_second'] for g in summary['groups']], [20, 80, 20])
            html = render(summary, paths, lang='zh')
            self.assertIn('Repeated medians with min–max', html)
            self.assertIn('n=3', html)
            self.assertIn('Legacy api_call scope', html)
            keys = ('summary', 'environment', 'cases', 'performance', 'comparisons',
                    'specialized', 'correctness', 'evidence')
            positions = [html.index(f'id="section-{key}"') for key in keys]
            self.assertEqual(positions, sorted(positions))
            self.assertEqual(html.count('class="report-section"'), len(keys))
            self.assertIn('id="stress"', html)
            self.assertIn('id="raw"', html)
            self.assertIn('Per-run status dimensions', html)


if __name__ == '__main__':
    unittest.main()


class ReportImprovementTests(unittest.TestCase):
    def test_annotations_subtract_bar_values_and_keep_zero_negative_and_missing(self):
        from report_presentation import resource_charts
        from report_assets.svg_charts import cocos_bar_layout
        mib = 1048576
        labels = ['C1 baseline', 'C2 sdk_light', 'C3 sdk_medium', 'C4 sdk_light']
        metrics = [{'memory_native_heap_allocated_bytes': mean*mib,
                    'memory_native_heap_allocated_bytes_max': peak*mib,
                    'cpu_process_pct_total_max': cpu, 'cpu_process_pct_single_core_max': cpu*4}
                   for mean, peak, cpu in ((10, 12, 8), (12, 20, 10), (9, 11, 7), (13, 21, 11))]
        metrics[1].update(cpu_process_pct_total_max=8, cpu_process_pct_single_core_max=28)
        pairs = [{}, {'memory_native_heap_allocated_bytes_delta': 1.5*mib,
                      'memory_native_heap_allocated_bytes_max_delta': 3*mib,
                      'cpu_process_pct_total_max_delta': 0,
                      'cpu_process_pct_single_core_max_delta': -4},
                 {'memory_native_heap_allocated_bytes_delta': 0,
                  'memory_native_heap_allocated_bytes_max_delta': -2*mib}, {}]
        original = copy.deepcopy((metrics, pairs))
        output = resource_charts(labels, metrics, paired_metrics=pairs, include_peaks=True,
                                 native_platform='android', baseline_indices=[None, 0, 0, 0])

        def chart(markup, title):
            return next(ET.fromstring(raw) for raw in re.findall(r'<svg.*?</svg>', markup, re.S)
                        if ET.fromstring(raw).attrib['aria-label'] == title)

        heap = chart(large_panels(output), 'Native heap allocated')
        peaks = {rect.attrib['data-case']: rect.find('title').text for rect in heap.findall('rect')
                 if rect.attrib['data-series'] == 'Per-run peak · median across runs'}
        self.assertIn('Δ +8.00 MiB', peaks['C2 sdk_light'])
        self.assertIn('Δ -1.00 MiB', peaks['C3 sdk_medium'])
        self.assertNotIn('Δ', peaks['C1 baseline'])
        self.assertNotIn('Δ', peaks['C4 sdk_light'])
        cpu = chart(large_panels(output), 'Process CPU peaks by denominator')
        titles = [rect.find('title').text for rect in cpu.findall('rect')]
        self.assertTrue(any('All active cores' in title and 'Δ 0.00 pp' in title for title in titles))
        self.assertTrue(any('One core' in title and 'Δ -4.00 pp' in title for title in titles))
        self.assertEqual((metrics, pairs), original)
        with cocos_bar_layout():
            preserved = resource_charts(labels, metrics, paired_metrics=pairs, include_peaks=True,
                                        native_platform='android', baseline_indices=[None, 0, 0, 0])
        legacy = chart(preserved, 'Native heap allocated')
        legacy_peaks = [rect.find('title').text for rect in legacy.findall('rect')
                        if 'Per-run peak · median across runs' in rect.find('title').text]
        self.assertEqual(len(legacy_peaks), 4)
        self.assertTrue(all('Δ' not in title for title in legacy_peaks))

    def test_bar_delta_requires_explicit_visible_baseline_and_metric_pair(self):
        from report_presentation import resource_charts
        metrics = [{'cpu_process_pct_total': 10}, {'cpu_process_pct_total': 18}]
        pairs = [{}, {'cpu_process_pct_total_delta': 3}]
        for references in (None, [None, None], [None, 2], [None, 1]):
            output = resource_charts(['C1', 'C2'], metrics, paired_metrics=pairs,
                                     baseline_indices=references)
            self.assertNotIn('Δ +', output)
        for absent in (None, float('nan')):
            output = resource_charts(['C1', 'C2'], metrics,
                                     paired_metrics=[{}, {'cpu_process_pct_total_delta': absent}],
                                     baseline_indices=[None, 0])
            self.assertNotIn('Δ +', output)

    def test_gameplay_counters_remain_missing_for_history_and_render_real_counts(self):
        from report_details import extra_metrics, events_table, GAME_FIELDS
        missing = extra_metrics({}, {}, [], 'cocos')
        self.assertTrue(all(missing[key] is None for key in GAME_FIELDS))
        event = dict(zip(GAME_FIELDS, [96, 188, 172, 4, 4]))
        metrics = extra_metrics(event, {}, [], 'cocos')
        self.assertEqual({key: metrics[key] for key in GAME_FIELDS}, event)
        html = events_table([{'label': 'gameplay', **metrics}])
        for label in ['Game moves', 'Game shots', 'Game hits', 'Rounds completed']:
            self.assertIn(label, html)
        self.assertIn('172.00', html)
        self.assertIn('Planned', events_table([{'label':'historical'}]))

    def test_availability_distinguishes_zero_missing_and_reason(self):
        from report_presentation import throughput_availability
        self.assertEqual(throughput_availability({}, {'actual_rate_per_second': 0})['rate_availability'], 'Available')
        self.assertEqual(throughput_availability({}, {})['rate_availability'], 'Unverified')
        self.assertEqual(throughput_availability({'rate_availability_reason': 'No duration'}, {})['rate_availability'], 'No duration')

    def test_phase_resources_use_independent_weighted_windows(self):
        from generate_report import summarize_resource_phases
        rows = [{'phase': 'measured', 'sample_interval_ms': 1000, 'cpu_process_pct_total': 10},
                {'phase': 'drain', 'sample_interval_ms': 1000, 'cpu_process_pct_total': 20},
                {'phase': 'drain', 'sample_interval_ms': 3000, 'cpu_process_pct_total': 40},
                {'phase': 'drain', 'sample_interval_ms': 1000, 'cpu_process_pct_total': None}]
        result = summarize_resource_phases(rows)
        self.assertEqual(result['measured']['cpu_process_pct_total']['avg'], 10)
        self.assertEqual(result['drain']['cpu_process_pct_total']['avg'], 35)
        self.assertEqual(result['drain']['cpu_process_pct_total']['coverage_ms'], 4000)
        self.assertIsNone(result['warmup']['cpu_process_pct_total']['avg'])
        self.assertEqual(rows[1]['phase'], 'drain')

    def test_replay_sparse_skip_counts_require_observer_coverage(self):
        from replay_evidence import replay_statistics
        rows = [{'phase': 'measured', 'availability': 'observed', 'capture_attempt_count': 1,
                 'image_saved_count': 1, 'observation_window_ms': 1000},
                {'phase': 'measured', 'availability': 'observed', 'capture_attempt_count': 1,
                 'image_saved_count': 0, 'skip_approx_static': 1, 'observation_window_ms': 1000}]
        result = replay_statistics(rows)
        self.assertEqual(result['replay_capture_attempt_count'], 2)
        self.assertEqual(result['replay_skip_approx_static_count'], 1)
        self.assertEqual(result['replay_capture_outcome_balance'], 0)
        self.assertEqual(result['replay_observed_saved_fps'], .5)
        self.assertIsNone(result['replay_saved_fps'])
        rows[1]['availability'] = 'unavailable'
        self.assertIsNone(replay_statistics(rows)['replay_capture_skipped_count'])

    def test_word_delta_units_and_peak_units(self):
        from generate_word_report import metric_info
        self.assertEqual(metric_info('disk_sdk_database_bytes_delta', 'en')[1:], ('bytes', 1))
        self.assertEqual(metric_info('thread_count_peak_delta', 'en')[1], 'count')
        self.assertEqual(metric_info('cocos_active_nodes_peak', 'en')[1], 'count')
        self.assertEqual(metric_info('memory_phys_footprint_bytes_peak_delta', 'en')[1], 'MiB')


class WordAvailabilityLocalizationTests(unittest.TestCase):
    def test_availability_and_phase_notes_share_html_translations(self):
        from generate_word_report import reason_text
        from report_details import PHASE_NOTE
        self.assertEqual(reason_text('Available', 'zh'), '可用')
        self.assertIn('排空', reason_text(PHASE_NOTE, 'zh'))
        self.assertEqual(reason_text('unrecognized evidence', 'zh'), 'unrecognized evidence')
