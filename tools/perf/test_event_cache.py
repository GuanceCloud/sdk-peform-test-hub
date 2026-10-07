"""Actual-backend event-cache occupancy stays distinct from SQLite and disk I/O."""
import importlib.util
import json
import unittest

from generate_matrix_report import render, summarize
from generate_report import generate
from generate_word_report import build_analysis, metric_row, render_docx
import test_matrix_report as matrix_fixtures


class EventCacheReportTests(unittest.TestCase):
    def setUp(self):
        self.fixture = matrix_fixtures.MatrixReportTests()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def cache_run(self, platform):
        def identity(run):
            run['platform'] = run['native_platform'] = platform
            run['framework'] = 'native'
            run['evidence_kind'] = 'synthetic_report_fixture'
        path = self.fixture.run_fixture(platform, changes=identity)
        rows = []
        for elapsed, interval, total in ((1000, 1000, 2000), (4000, 3000, 4000)):
            rows.append({'run_id': platform, 'phase': 'measured', 'elapsed_ms': elapsed,
                         'sample_interval_ms': interval, 'disk_sdk_event_cache_bytes': total,
                         'disk_sdk_database_bytes': 0 if platform == 'android' else total,
                         'sdk_event_cache_files': {'storage_types': ['file_datastore', 'sqlite']
                             if platform == 'android' else ['sqlite'], 'total_bytes': total,
                             'retained_history_included': True, 'snapshot_atomic': False},
                         'metric_availability': {'disk_sdk_event_cache_bytes': {
                             'status': 'measured', 'source': 'synthetic_file_stat', 'scope': 'SDK event cache'}}})
        (path / 'resource_samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    def test_single_matrix_and_word_share_cache_values_and_storage_provenance(self):
        paths = [self.cache_run(platform) for platform in ('android', 'ios')]
        single = generate(paths[0], lang='zh')
        self.assertEqual(single['resource_statistics']['disk_sdk_event_cache_bytes']['avg'], 3500)
        self.assertEqual(single['resource_statistics']['disk_sdk_database_bytes']['avg'], 0)
        self.assertIn('SDK 事件缓存占用', (paths[0] / 'report.html').read_text())
        html_model = summarize(paths)
        word_model = build_analysis(paths)
        for left, right in zip(html_model['runs'], word_model['runs']):
            self.assertEqual(left['metrics']['disk_sdk_event_cache_bytes'], 3500)
            self.assertEqual(left['metrics'], right['metrics'])
            self.assertEqual(left['sdk_event_cache_evidence'], right['sdk_event_cache_evidence'])
            self.assertEqual(left['sdk_event_cache_evidence']['last_measured_snapshot']['files']['total_bytes'], 4000)
        visible = render(html_model, lang='zh')
        self.assertIn('SDK 事件缓存占用', visible)
        self.assertIn('FileDataStore', visible)
        self.assertIn('历史残留', visible)
        self.assertEqual(metric_row('disk_sdk_event_cache_bytes',
                                   {'median': 3500, 'min': 3500, 'max': 3500}, 'zh')[1:3], ['KB', '3.500'])
        if importlib.util.find_spec('docx'):
            from docx import Document
            output = self.fixture.root / 'event-cache.docx'
            render_docx(word_model, output, 'zh')
            document = Document(output)
            visible = '\n'.join(p.text for p in document.paragraphs) + '\n'.join(
                cell.text for table in document.tables for row in table.rows for cell in row.cells)
            self.assertIn('SDK 事件缓存占用', visible)
            self.assertIn('3.500', visible)

    def test_missing_scan_retains_reason_and_coverage_and_never_becomes_zero(self):
        path = self.cache_run('android')
        rows = [json.loads(line) for line in (path / 'resource_samples.jsonl').read_text().splitlines()]
        rows[1]['disk_sdk_event_cache_bytes'] = None
        rows[1]['sdk_event_cache_files']['total_bytes'] = None
        rows[1]['metric_availability']['disk_sdk_event_cache_bytes'] = {
            'status': 'unavailable', 'reason': 'metadata scan exceeded time budget'}
        (path / 'resource_samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        model = generate(path)
        stats = model['resource_statistics']['disk_sdk_event_cache_bytes']
        self.assertEqual(stats['avg'], 2000)
        self.assertEqual(stats['coverage_ms'], 1000)
        self.assertEqual(model['sdk_event_cache_evidence']['last_measured_snapshot']['availability']['reason'],
                         'metadata scan exceeded time budget')
        self.assertIsNone(model['sdk_event_cache_evidence']['last_measured_snapshot']['files']['total_bytes'])


if __name__ == '__main__':
    unittest.main()
