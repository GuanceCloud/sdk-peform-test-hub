import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from generate_matrix_report import collect_inputs
from generate_word_report import build_analysis, main, metric_row, render_docx
import test_matrix_report as matrix_fixtures


class WordReportTests(unittest.TestCase):
    def setUp(self):
        self.fixture = matrix_fixtures.MatrixReportTests()
        self.fixture.setUp()
        self.root = self.fixture.root

    def tearDown(self):
        self.fixture.tearDown()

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

    def test_matrix_links_resolve_relative_and_reject_conflicts(self):
        path = self.fixture.run_fixture('run')
        manifest = self.root/'matrix.json'
        manifest.write_text(json.dumps({'cases': [{'run_dir': 'run', 'baseline_run_id': 'base1'}, {'status': 'pending'}]}))
        paths, links, planned = collect_inputs([], [manifest])
        self.assertEqual(paths, [path]); self.assertEqual(links, {'run': 'base1'}); self.assertEqual(len(planned), 1)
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
        self.assertIn('仅功能证据', paragraphs)
        self.assertIn('未形成最优配置结论', paragraphs)
        self.assertIn('N/A', paragraphs)
        self.assertGreaterEqual(len(doc.inline_shapes), 6)
        with ZipFile(output) as archive:
            self.assertNotIn('Android SDK 机型性能瓶颈分析报告', archive.read('word/document.xml').decode())

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_failed_input_produces_diagnostic_document_with_nonzero_exit(self):
        path = self.fixture.run_fixture('failed')
        (path/'summary.json').write_text(json.dumps({'run_id': 'failed', 'status': 'interrupted'}))
        output = self.root/'failed.docx'
        with patch('builtins.print'):
            result = main([str(path), '--output', str(output)])
        self.assertEqual(result, 1)
        evidence = json.loads(output.with_suffix('.analysis.json').read_text())
        self.assertFalse(evidence['groups']); self.assertEqual(len(evidence['excluded']), 1)
        self.assertTrue(output.is_file())


if __name__ == '__main__':
    unittest.main()
