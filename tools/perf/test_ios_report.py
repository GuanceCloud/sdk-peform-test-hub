"""Exercise the actual native HTML renderer with Foundation, without a device/SDK."""
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from report_presentation import STYLE, document
from report_assets.svg_charts import build_grouped_bar_chart, build_time_series_chart
from ios_report_presentation import CHARTS, align_samples, grid

ROOT = Path(__file__).resolve().parents[2]
CSS = ROOT / 'tools/perf/report_assets/report.css'
SPEC = ROOT / 'tools/perf/ios_report_charts.json'


class SharedReportStyleTests(unittest.TestCase):
    def test_chinese_host_html_is_localized_before_scripts_run(self):
        report = document('SDK Performance Report', [
            '<section class="report-section" id="section-summary"><h2>Summary</h2>'
            '<h3>Upload boundary</h3><h4>SDK SQLite + sidecars</h4>'
            '<pre>Summary</pre><span data-no-i18n>Summary</span></section>'
        ], lang='zh')
        visible = report.split('<script', 1)[0]
        self.assertIn('<title>SDK 性能报告</title>', visible)
        self.assertIn('<h2>汇总</h2>', visible)
        self.assertIn('<h3>上传边界</h3>', visible)
        self.assertIn('<h4>SDK SQLite 及附属文件</h4>', visible)
        self.assertNotIn('<h3>Upload boundary</h3>', visible)
        self.assertIn('<pre>Summary</pre><span data-no-i18n>Summary</span>', visible)
        self.assertIn('id="report-original-content"', report)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for the language-switch check')
    def test_server_localized_report_switches_between_chinese_and_english(self):
        script = '''
const fs = require('fs');
const vm = require('vm');
const content = {innerHTML: '<h2>汇总</h2>'};
const source = {textContent: JSON.stringify({title: 'SDK Performance Report', content: '<h2>Summary</h2>'})};
const dictionary = {textContent: '{}'};
const buttons = ['en', 'zh'].map(lang => ({dataset: {lang}, setAttribute() {}, addEventListener(_, fn) {this.click = fn;}}));
const document = {
  title: 'SDK 性能报告', documentElement: {lang: 'zh'},
  getElementById(id) {return {'report-content': content, 'report-original-content': source, 'report-translations': dictionary}[id];},
  querySelectorAll(selector) {return selector === '[data-lang]' ? buttons : [];}
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {document});
if (content.innerHTML !== '<h2>汇总</h2>') throw Error('initial Chinese content changed');
buttons[0].click();
if (content.innerHTML !== '<h2>Summary</h2>' || document.title !== 'SDK Performance Report') throw Error('English switch failed');
buttons[1].click();
if (content.innerHTML !== '<h2>汇总</h2>' || document.title !== 'SDK 性能报告') throw Error('Chinese switch failed');
'''
        result = subprocess.run(['node', '-e', script, str(ROOT / 'tools/perf/report_assets/report.js')],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_shared_charts_keep_nonfinite_and_boolean_values_unavailable(self):
        rows = [{'elapsed_ms': 1000, 'cpu': 10},
                {'elapsed_ms': 2000, 'cpu': float('inf')},
                {'elapsed_ms': 3000, 'cpu': True}]
        line = build_time_series_chart('CPU', rows, [
            {'key': 'cpu', 'label': 'CPU', 'color': '#2563eb'}], lambda value: f'{value:.1f}')
        self.assertIn('10.0', line)
        self.assertNotIn('inf', line.lower())
        bar = build_grouped_bar_chart('CPU', ['good', 'bad'], [
            {'label': 'CPU', 'color': '#2563eb', 'values': [10, float('nan')]}], lambda value: f'{value:.1f}')
        self.assertIn('N/A', bar)
        self.assertNotIn('nan', bar.lower())

    def test_android_and_host_adapters_embed_the_same_offline_style(self):
        self.assertEqual(STYLE, CSS.read_text())
        self.assertIn('<style>' + STYLE + '</style>', document('Report', []))
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = Path(temporary)
            (run_dir / 'run.json').write_text(json.dumps({
                'run_id': 'synthetic-style-fixture', 'platform': 'android',
                'framework': 'native', 'evidence_kind': 'synthetic_report_fixture'}))
            (run_dir / 'summary.json').write_text(json.dumps({
                'run_id': 'synthetic-style-fixture', 'status': 'failed'}))
            generator = ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
            result = subprocess.run([sys.executable, str(generator), str(run_dir)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('<style>' + STYLE + '</style>', (run_dir / 'report.html').read_text())

    def test_chart_contract_covers_every_android_chart_slot(self):
        self.assertEqual([len(CHARTS[key]) for key in ('stress', 'resources', 'overhead', 'timelines')], [4, 4, 2, 6])
        self.assertEqual([c['title'] for c in CHARTS['stress']],
                         ['Stress Throughput: Target vs Actual', 'Stress Completion Ratio', 'API Tail Latency', 'SDK Event Volume'])
        rows = [{'chart_id': name} for name in ('baseline', 'sdk_light', 'sdk_medium')]
        text = grid('stress', rows)
        self.assertEqual(text.count('<svg'), 4)
        self.assertEqual(text.count('>baseline</text>'), 4)
        self.assertIn('RUM error', text)
        self.assertNotIn('<title>', text)  # Missing event counts never become zero bars.

    def test_aligned_timeline_keeps_samples_and_breaks_at_scenario_boundaries(self):
        segments = []
        for index, scenario in enumerate(('baseline', 'sdk_light', 'sdk_medium')):
            segments.append((scenario, str(index), [
                {'run_id': str(index), 'phase': 'warmup', 'elapsed_ms': 99999, 'cpu_process_pct_total': 99999},
                {'run_id': str(index), 'phase': 'measured', 'elapsed_ms': 6000, 'sample_interval_ms': 1000, 'cpu_process_pct_total': index+1},
                {'run_id': str(index), 'phase': 'measured', 'elapsed_ms': 7000, 'sample_interval_ms': 1000, 'cpu_process_pct_total': index+2}]))
        original = json.dumps(segments, sort_keys=True)
        aligned = align_samples(segments)
        self.assertEqual([row['elapsed_ms'] for row in aligned], [1000, 2000, 3000, 4000, 5000, 6000])
        self.assertEqual(json.dumps(segments, sort_keys=True), original)
        text = grid('timelines', aligned)
        cpu = re.search(r'<svg[^>]*aria-label="CPU Usage">(.*?)</svg>', text).group(1)
        self.assertEqual(cpu.count('<polyline'), 3)
        for stage in ('baseline', 'sdk_light', 'sdk_medium'):
            self.assertIn('>'+stage+'</text>', cpu)
        self.assertNotIn('99999', text)
        self.assertEqual(text.count('<svg'), 6)
        self.assertIn('Device RX/s<strong> N/A', text)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'), 'Native renderer requires macOS Foundation')
class NativeReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        folder = Path(cls.build.name)
        main = folder / 'main.m'
        main.write_text('''#import "PerfReport.h"
int main(int argc, const char **argv) { @autoreleasepool {
    NSURL *root = [NSURL fileURLWithPath:@(argv[1])];
    NSData *data = [NSData dataWithContentsOfURL:[root URLByAppendingPathComponent:@"input.json"]];
    NSDictionary *input = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    NSString *style = [NSString stringWithContentsOfFile:@(argv[2]) encoding:NSUTF8StringEncoding error:nil];
    NSDictionary *charts = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfFile:@(argv[3])] options:0 error:nil];
    NSString *html = [PerfReport comparison:input[@"result"] run:input[@"run"] directory:root style:style charts:charts];
    return [html writeToURL:[root URLByAppendingPathComponent:@"report.html"] atomically:YES encoding:NSUTF8StringEncoding error:nil] ? 0 : 1;
} }
''')
        sources = ROOT / 'ios/FTPerfTestApp/Sources'
        cls.binary = folder / 'render'
        result = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                                 '-framework', 'Foundation', '-I', str(sources), str(main),
                                 str(sources / 'PerfReport.m'), str(sources / 'PerfReportSections.m'),
                                 '-o', str(cls.binary)],
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr[-4000:])
        shutil.copy2(ROOT / 'tools/perf/report_assets/sections.json', folder / 'sections.json')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def render(self, groups=None, cases=None):
        result = {'run_id': '<script>unsafe</script>', 'status': 'stopped',
                  'groups': groups or [], 'cases': cases or [],
                  'configuration': {'clientToken': 'private-token-value', 'workload': {'duration_seconds': 60}}}
        (self.root / 'input.json').write_text(json.dumps({'result': result, 'run': {'request_url': 'private-url-value'}}))
        subprocess.run([str(self.binary), str(self.root), str(CSS), str(SPEC)], check=True, capture_output=True, timeout=15)
        return (self.root / 'report.html').read_text()

    def test_empty_partial_report_has_standard_sections_and_escapes_private_data(self):
        text = self.render()
        self.assertIn('<style>' + STYLE + '</style>', text)
        self.assertIn('<h1>FT Perf Data Report</h1>', text)
        sections = [f"id='section-{key}'" for key in
                    ('summary', 'environment', 'cases', 'performance', 'comparisons',
                     'specialized', 'correctness', 'evidence')]
        self.assertEqual([text.index(section) for section in sections], sorted(text.index(section) for section in sections))
        self.assertEqual(text.count("class='report-section'"), 8)
        self.assertIn('N/A', text)
        self.assertIn('&lt;script&gt;', text)
        self.assertIn('stopped', text)
        self.assertNotIn('<script>', text)
        self.assertNotIn('private-token-value', text)
        self.assertNotIn('private-url-value', text)
        self.assertEqual(re.findall(r'<h4>(.*?)</h4>', text),
                         [chart['title'] for section in ('stress', 'resources', 'timelines', 'overhead') for chart in CHARTS[section]])
        self.assertEqual(text.count("viewBox='0 0 1040"), 16)
        self.assertIn('File descriptor counts are N/A', text)

    def test_negative_deltas_and_missing_values_keep_their_meaning(self):
        text = self.render(groups=[{'scenario': 'sdk_light', 'rate': 20, 'completed_runs': 1,
                                   'cpu_pct': 5, 'footprint_bytes': 1048576, 'delta_cpu_pct': -5, 'delta_cpu_total_pct': -5,
                                   'delta_footprint_bytes': -1048576, 'delta_fps': None,
                                   'actual_rate': 0, 'throughput_ratio': 0, 'api_p95_ns': 2000000}])
        self.assertIn('sdk_light: -5.00', text)
        self.assertIn('sdk_light: -1.00', text)
        self.assertIn('-1048576 bytes (-1.00 MiB)', text)
        self.assertIn('sdk_light: 0.00/s', text)
        self.assertIn('sdk_light: 2.00 ms', text)
        self.assertIn('Exploratory same-process deltas only', text)
        self.assertNotIn('height=\'-', text)
        self.assertIn('FD peak delta<strong> N/A</strong>', text)

    def test_scenario_charts_compare_three_named_stages_with_mean_and_peak(self):
        groups = [dict(scenario=scenario, tier=tier, rate=rate, cpu_total_pct=mean,
                       cpu_total_pct_peak=peak, footprint_bytes=mean*1048576,
                       footprint_peak_bytes=peak*1048576)
                  for scenario, tier, rate, mean, peak in [
                      ('sdk_medium', 'medium', 80, 30, 45),
                      ('baseline', 'medium', 80, 800, 900),
                      ('sdk_light', 'light', 20, 20, 35),
                      ('baseline', 'light', 20, 10, 15)]]
        for group in groups:
            group.update(actual_rate=group['rate']*.9, throughput_ratio=.9, api_p95_ns=1000, api_p99_ns=2000,
                         log_count=0 if group['scenario']=='baseline' else 30, rum_action_count=10, rum_resource_count=20, rum_error_count=0)
        text = self.render(groups=groups)
        cpu = re.search(r"<svg[^>]*aria-label='Scenario CPU'>(.*?)</svg>", text).group(1)
        memory = re.search(r"<svg[^>]*aria-label='Scenario Memory'>(.*?)</svg>", text).group(1)
        for chart in re.findall(r"<svg[^>]*>(.*?)</svg>", text)[:8]:
            self.assertLess(chart.index('>baseline</text>'), chart.index('>sdk_light</text>'))
            self.assertLess(chart.index('>sdk_light</text>'), chart.index('>sdk_medium</text>'))
            self.assertNotIn('C1', chart)
            self.assertNotIn('900.00', chart)
        self.assertIn('baseline: 10.00%', cpu)
        self.assertIn('baseline: 15.00%', cpu)
        self.assertIn('sdk_medium: 45.00%', cpu)
        self.assertIn('sdk_light: 35.00 MiB', memory)
        self.assertIn('CPU mean / all cores', text)
        self.assertIn('CPU peak / all cores', text)
        self.assertIn('light-load SDK-off', text)

    def test_missing_light_baseline_is_not_replaced_by_medium_baseline(self):
        text = self.render(groups=[dict(scenario='baseline', tier='medium', cpu_total_pct=900),
                                   dict(scenario='sdk_light', tier='light', cpu_total_pct=20)])
        cpu = re.search(r"<svg[^>]*aria-label='Scenario CPU'>(.*?)</svg>", text).group(1)
        self.assertIn('>baseline</text>', cpu)
        self.assertIn('>sdk_medium</text>', cpu)
        self.assertIn('N/A', cpu)
        self.assertNotIn('900.00', cpu)

    def test_timelines_use_measured_completed_runs_and_keep_clocks_separate(self):
        cases = []
        for identifier, status, cpu in [('first', 'completed', 11), ('second', 'completed', 22), ('failed', 'failed', 98765)]:
            directory = self.root / 'runs' / identifier
            directory.mkdir(parents=True)
            samples = [{'phase': 'warmup', 'elapsed_ms': 1000, 'cpu_process_pct_single_core': 99999},
                       {'phase': 'measured', 'elapsed_ms': 2000, 'cpu_process_pct_single_core': cpu}]
            (directory / 'resource_samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in samples))
            (directory / 'compatibility.jsonl').write_text(json.dumps({'case_id': 'probe', 'status': 'passed', 'details': {'clientToken': 'private-native-value'}})+'\n')
            cases.append({'case_id': identifier, 'run_id': identifier, 'path': 'runs/'+identifier, 'status': status,
                          'scenario': 'baseline', 'tier': 'light', 'repetition': 2 if identifier=='second' else 1})
        text = self.render(cases=cases)
        self.assertEqual(text.count("<div class='chart-card'><h4>CPU Usage</h4><svg"), 2)
        self.assertIn('<title>11.00%</title>', text)
        self.assertIn('<title>22.00%</title>', text)
        self.assertNotIn('99999', text)
        self.assertNotIn('98765', text)
        self.assertNotIn('private-native-value', text)
        self.assertIn('probe', text)

    def test_native_timeline_has_three_bands_and_six_separate_cpu_paths(self):
        cases = []
        for index, scenario in enumerate(('baseline', 'sdk_light', 'sdk_medium')):
            directory = self.root / 'runs' / scenario
            directory.mkdir(parents=True)
            samples = [{'phase': 'measured', 'run_id': scenario, 'elapsed_ms': elapsed,
                        'sample_interval_ms': 1000, 'cpu_process_pct_total': index+1,
                        'cpu_process_pct_single_core': (index+1)*4} for elapsed in (6000, 7000)]
            (directory / 'resource_samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in samples))
            cases.append({'case_id': scenario, 'run_id': scenario, 'scenario': scenario, 'tier': 'light',
                          'repetition': 1, 'path': 'runs/'+scenario, 'status': 'completed'})
        text = self.render(cases=cases)
        cpu = re.search(r"<svg[^>]*aria-label='CPU Usage'>(.*?)</svg>", text).group(1)
        self.assertEqual(cpu.count('<polyline'), 6)
        for stage in ('baseline', 'sdk_light', 'sdk_medium'):
            self.assertIn('>'+stage+'</text>', cpu)
        self.assertEqual(text.count('<svg'), 16)


if __name__ == '__main__':
    unittest.main()
