import copy
import importlib.util
import json
from pathlib import Path
import unittest

from compatibility_evidence import collect_compatibility, environment_relation
from generate_matrix_report import render, summarize
from generate_report import generate, load_run
from generate_word_report import build_analysis, metric_row, render_docx
import test_matrix_report as fixtures


class CompatibilityEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.MatrixReportTests()
        self.fixture.setUp()
        self.root = self.fixture.root

    def tearDown(self):
        self.fixture.tearDown()

    def performance(self, identifier, baseline=None):
        def android(run):
            run.update(platform='android', native_platform='android', mode='single', native_version='fixture')
            run['device'].update(release='test-os', abi='test-abi')
        return self.fixture.run_fixture(identifier, baseline=baseline, changes=android)

    def compatibility(self, reference, identifier='compat'):
        path = self.root / identifier
        path.mkdir()
        run = json.loads((reference / 'run.json').read_text())
        run.update(run_id=identifier, mode='compatibility', start_time_ms=1790000000000)
        (path / 'run.json').write_text(json.dumps(run))
        (path / 'summary.json').write_text(json.dumps({'run_id': identifier, 'status': 'completed'}))
        cases = [{'run_id': identifier, 'case_id': f'probe.{i}', 'name': f'Probe {i}',
                  'status': status, 'duration_ms': i, 'reason': f'Recorded reason {i}',
                  'details': {'request_headers': 'PRIVATE_SENTINEL'}}
                 for i, status in enumerate(('passed', 'failed', 'unsupported', 'skipped'))]
        (path / 'compatibility.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in cases))
        return path

    def test_supplement_keeps_performance_scope_and_html_word_evidence_identical(self):
        performance = self.performance('performance')
        compat = self.compatibility(performance)
        original = summarize([performance])
        result = summarize([performance], compatibility_paths=[compat])
        for key in ('groups', 'runs', 'report_status', 'run_report_status', 'excluded'):
            self.assertEqual(original[key], result[key])
        evidence = result['compatibility'][0]
        self.assertEqual(evidence['counts'], dict(passed=1, failed=1, unsupported=1, skipped=1, observed=0, pending=0, unknown=0))
        self.assertEqual(evidence['total'], 4)
        self.assertEqual(evidence['environment_relation'], 'Matching recorded environment')
        self.assertEqual(evidence['matching_run_ids'], ['performance'])
        self.assertTrue(all(len(row['sha256']) == 64 for row in evidence['source_files']))
        self.assertNotIn('PRIVATE_SENTINEL', json.dumps(result))
        before = copy.deepcopy(result)
        html = render(result, [performance], 'en')
        for value in ('Supplemental functional run', 'Probe 3', 'Recorded reason 3', 'Duration ms'):
            self.assertIn(value, html)
        self.assertEqual(before, result)
        word = build_analysis([performance], compatibility_paths=[compat])
        self.assertEqual(word['compatibility'], result['compatibility'])
        if importlib.util.find_spec('docx'):
            from docx import Document
            output = self.root / 'report.docx'
            render_docx(word, output, 'zh')
            text = '\n'.join(p.text for p in Document(output).paragraphs)
            self.assertIn('独立附加兼容性运行', text)
            self.assertIn('已记录环境匹配', text)
            tables = '\n'.join(cell.text for table in Document(output).tables for row in table.rows for cell in row.cells)
            self.assertIn('Probe 3', tables)
            self.assertIn('已通过', tables)

    def test_android_functional_mode_is_not_a_performance_run(self):
        performance = self.performance('performance')
        compat = self.compatibility(performance)
        evidence = generate(compat, lang='en')
        html = (compat / 'report.html').read_text()
        self.assertIn('SDK Compatibility Evidence', html)
        self.assertIn('functional compatibility run', html)
        self.assertEqual(evidence['compatibility'][0]['counts']['failed'], 1)
        self.assertNotIn('Missing measured scenario completion', json.dumps(evidence))

    def test_supplement_requires_identity_checked_cases(self):
        performance = self.performance('performance')
        compat = self.compatibility(performance)
        records = [(load_run(performance), performance)]
        with self.assertRaisesRegex(ValueError, 'Duplicate compatibility run_id'):
            collect_compatibility(records, [compat, compat])
        rows = [json.loads(line) for line in (compat / 'compatibility.jsonl').read_text().splitlines()]
        rows[0]['run_id'] = 'another-run'
        (compat / 'compatibility.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        with self.assertRaisesRegex(ValueError, 'another run'):
            collect_compatibility(records, [compat])
        (compat / 'compatibility.jsonl').write_text('')
        with self.assertRaisesRegex(ValueError, 'No compatibility cases'):
            collect_compatibility(records, [compat])

    def test_environment_missing_or_changed_is_never_presented_as_matching(self):
        path = self.performance('performance')
        run = load_run(path)['run']
        other = copy.deepcopy(run)
        other['build_identity'] = 'different-binary'
        self.assertEqual(environment_relation(other, [run])[0], 'Different recorded environment')
        other = copy.deepcopy(run)
        del other['device']['release']
        self.assertEqual(environment_relation(other, [run])[0], 'Environment match unverified')

    def test_heap_means_peaks_and_paired_deltas_use_measured_samples(self):
        paths = [self.performance('base'), self.performance('sdk', 'base')]
        for index, path in enumerate(paths):
            values = [1 + index, 3 + index]
            rows = [{'run_id': path.name, 'phase': 'measured', 'sample_interval_ms': (250, 750)[i],
                     'elapsed_ms': (250, 1000)[i], 'cpu_process_pct_total': 10,
                     'memory_java_heap_used_bytes': value * 1048576,
                     'memory_native_heap_allocated_bytes': value * 2097152,
                     'memory_private_dirty_kb': value * 1024} for i, value in enumerate(values)]
            rows.append(dict(rows[0], phase='warmup', memory_java_heap_used_bytes=999 * 1048576))
            (path / 'resource_samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        result = summarize(paths)
        sdk = next(group for group in result['groups'] if group['conditions']['scenario'] == 'sdk_light')
        self.assertEqual(sdk['metrics']['memory_java_heap_used_bytes']['median'], 3.5 * 1048576)
        self.assertEqual(sdk['metrics']['memory_java_heap_used_bytes_max']['median'], 4 * 1048576)
        self.assertEqual(sdk['paired_deltas']['memory_java_heap_used_bytes_max_delta']['median'], 1048576)
        self.assertEqual(sdk['paired_deltas']['memory_java_heap_used_bytes_delta']['median'], 1048576)
        self.assertIsNone(sdk['metrics']['memory_pss_kb']['median'])
        html = render(result, paths, 'en')
        self.assertIn('Java heap used', html)
        self.assertIn('Per-run peak · median across runs', html)
        self.assertIn('Coverage ms', html)
        self.assertEqual(metric_row('memory_java_heap_used_bytes_max', sdk['metrics']['memory_java_heap_used_bytes_max'], 'zh')[1:3], ['MiB', '4.000'])
        rows = [json.loads(line) for line in (paths[1] / 'resource_samples.jsonl').read_text().splitlines()]
        rows[1]['memory_java_heap_used_bytes'] = None
        (paths[1] / 'resource_samples.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        incomplete = summarize([paths[1]])['groups'][0]['metrics']
        self.assertIsNone(incomplete['memory_java_heap_used_bytes']['median'])
        self.assertIsNone(incomplete['memory_java_heap_used_bytes_max']['median'])


if __name__ == '__main__':
    unittest.main()
