"""Report localization checks use synthetic runs and preserve raw evidence."""
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from generate_matrix_report import render, summarize
from generate_report import generate
from test_report_details import write_fixture
from test_upload_settlement_v4 import boundary


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag not in ('meta', 'link', 'br', 'hr', 'img', 'input'):
            self.stack.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not any(tag in ('script', 'style', 'pre', 'code') or
                   'language-switch' in attrs.get('class', '').split()
                   for tag, attrs in self.stack):
            self.text.append(data)


def english_content(report):
    content = report.split('<body><main>', 1)[1].split('</main>', 1)[0]
    return re.sub(r'^<div class="language-switch".*?</div>', '', content, count=1, flags=re.S)


class ReportLanguageTests(unittest.TestCase):
    def assert_english_fallback(self, chinese, english):
        match = re.search(r'<script type="application/json" id="report-original-content">(.*?)</script>',
                          chinese, re.S)
        self.assertIsNotNone(match)
        original = json.loads(match.group(1))
        self.assertEqual(original['title'], 'SDK Performance Report')
        self.assertEqual(original['content'], english_content(english))
        visible = VisibleText()
        visible.feed(original['content'])
        self.assertNotRegex(' '.join(visible.text), r'[\u3400-\u4dbf\u4e00-\u9fff]')
        self.assertIn('Total network and SDK HTTP body traffic', original['content'])
        self.assertIn('总网络流量与 SDK HTTP 正文流量', chinese.split('<script', 1)[0])
        self.assertIn('原始记录应保留', original['content'])
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node.js is required to exercise the offline language switch')
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
const content = {innerHTML: 'initial Chinese presentation'};
const source = {textContent: JSON.stringify(payload)};
const buttons = ['en', 'zh'].map(lang => ({dataset: {lang}, setAttribute() {},
    addEventListener(_, fn) {this.click = fn;}}));
const document = {
    title: 'SDK 性能报告', documentElement: {lang: 'zh'},
    getElementById(id) {return {'report-content': content, 'report-original-content': source,
        'report-translations': {textContent: '{}'}}[id];},
    querySelectorAll(selector) {return selector === '[data-lang]' ? buttons : [];},
    addEventListener() {}
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'),
    {document, location: {hash: ''}, window: {addEventListener() {}}});
buttons[0].click();
assert.equal(document.documentElement.lang, 'en');
assert.equal(document.title, payload.title);
assert.equal(content.innerHTML, payload.content);
buttons[1].click();
assert.equal(content.innerHTML, 'initial Chinese presentation');
buttons[0].click();
assert.equal(content.innerHTML, payload.content);
'''
        result = subprocess.run([node, '-e', script, str(Path(__file__).parent / 'report_assets/report.js')],
                                input=json.dumps(original), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])

    def test_single_and_matrix_english_fallback_matches_direct_english_on_all_hosts(self):
        targets = [('android', 'android', None), ('ios', 'ios', None),
                   ('cocos', 'android', '2.4.9'), ('cocos', 'ios', '2.4.9'),
                   ('cocos', 'android', '3.8.8'), ('cocos', 'ios', '3.8.8')]
        for platform, native, creator in targets:
            with self.subTest(platform=platform, native=native, creator=creator), tempfile.TemporaryDirectory() as temporary:
                paths = []
                for scenario in ('baseline', 'sdk_light'):
                    path = write_fixture(Path(temporary), scenario, scenario)
                    run = json.loads((path / 'run.json').read_text())
                    run.update(platform=platform, native_platform=native, operator_note='原始记录应保留')
                    if creator:
                        run['creator_version'] = creator
                    if platform == 'android':
                        run['config'].update(scenario=scenario, baseline_rate_per_second=20, light_rate_per_second=20)
                    if scenario != 'baseline':
                        run['baseline_run_id'] = 'baseline'
                        summary = json.loads((path / 'summary.json').read_text())
                        settlement = boundary()
                        settlement.update(run_id=scenario, drain_duration_ms=1234)
                        summary['upload_completion'] = settlement
                        (path / 'summary.json').write_text(json.dumps(summary))
                        (path / 'upload_completion.json').write_text(json.dumps(settlement))
                    (path / 'run.json').write_text(json.dumps(run, ensure_ascii=False))
                    paths.append(path)
                raw = {file: file.read_bytes() for path in paths for file in path.iterdir()}
                for baseline in (None, paths[0]):
                    chinese_model = generate(paths[1], baseline, lang='zh')
                    chinese = (paths[1] / 'report.html').read_text()
                    english_model = generate(paths[1], baseline, lang='en')
                    self.assertEqual(chinese_model, english_model)
                    self.assert_english_fallback(chinese, (paths[1] / 'report.html').read_text())
                summary = summarize(paths)
                chinese = render(summary, paths, 'zh')
                english = render(summary, paths, 'en')
                self.assert_english_fallback(chinese, english)
                self.assertIn('Upload settlement: queue_empty', english)
                self.assertIn('上传排空: queue_empty', chinese.split('<script', 1)[0])
                per_run = chinese.split('id="sdk-traffic-matrix-per-run"', 1)[1].split('</table>', 1)[0]
                self.assertIn('<th>用例</th>', per_run)
                self.assertIn('<th>总网络流量</th>', per_run)
                self.assertEqual(raw, {path: path.read_bytes() for path in raw})

    def test_android_legacy_measurement_heading_obeys_language(self):
        renderer = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        with tempfile.TemporaryDirectory() as temporary:
            path = write_fixture(Path(temporary), 'android-legacy')
            run = json.loads((path / 'run.json').read_text())
            run.update(platform='android', native_platform='android')
            (path / 'run.json').write_text(json.dumps(run))
            for lang, expected in [('en', 'Measurement contract'), ('zh', '指标口径')]:
                output = Path(temporary) / f'legacy-{lang}.html'
                result = subprocess.run([sys.executable, str(renderer), str(path), str(output),
                                         '--lang', lang, '--legacy-layout'],
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr[-2000:])
                markup = output.read_text()
                self.assertIn(f'<summary>{expected}</summary>', markup)
                if lang == 'en':
                    visible = VisibleText()
                    visible.feed(markup)
                    self.assertNotRegex(' '.join(visible.text), r'[\u3400-\u4dbf\u4e00-\u9fff]')


if __name__ == '__main__':
    unittest.main()
