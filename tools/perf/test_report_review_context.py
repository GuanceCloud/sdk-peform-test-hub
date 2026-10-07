"""Identity, provenance and presentation checks; synthetic files, no device work."""
import copy
import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

from generate_matrix_report import summarize, render
from generate_word_report import build_analysis, render_docx
from report_review_context import attach_review_context
import test_matrix_report as matrix_fixtures

class ReviewContextTests(unittest.TestCase):
    def setUp(self):
        self.fixture = matrix_fixtures.MatrixReportTests(); self.fixture.setUp()
        self.run = self.fixture.run_fixture('review-base')
        self.root = self.fixture.root
        self.context = {'schema_version': 1, 'report_run_ids': ['review-base'],
            'sources': [{'source_id': 'raw-run', 'path': 'review-base/run.json',
                         'sha256': hashlib.sha256((self.run / 'run.json').read_bytes()).hexdigest()}],
            'blocks': [{'section': 'correctness',
                'title': {'en': 'Observed availability states', 'zh': '观测数据状态'},
                'note': {'en': 'Data quality is separate from performance acceptance.', 'zh': '数据质量与性能验收分开判断。'},
                'columns': [{'key': 'state', 'label': {'en': 'State', 'zh': '状态'}},
                            {'key': 'value', 'label': {'en': 'Evidence', 'zh': '证据'}}],
                'rows': [{'state': {'en': 'True zero', 'zh': '真实零'}, 'value': '0'},
                         {'state': {'en': 'Not applicable', 'zh': '不适用'}, 'value': 'N/A'}],
                'source_ids': ['raw-run']}]}
        self.path = self.root / 'review.json'
        self.write()

    def tearDown(self):
        self.fixture.tearDown()

    def write(self):
        self.path.write_text(json.dumps(self.context, ensure_ascii=False))

    def test_same_review_in_html_and_word_analysis_without_metric_or_verdict_changes(self):
        original = summarize([self.run])
        grouped = summarize([self.run], review_context=self.path)
        word = build_analysis([self.run], review_context=self.path)
        self.assertEqual(grouped['review_context'], word['review_context'])
        for key in original:
            self.assertEqual(grouped[key], original[key], key)
            self.assertEqual(word[key], original[key], key)
        self.assertTrue(grouped['review_context']['source_hashes_verified'])
        for language, title in [('en', 'Observed availability states'), ('zh', '观测数据状态')]:
            html = render(grouped, [self.run], language)
            self.assertIn(title, html)
            self.assertEqual(html.count('class="report-section"'), 8)
            self.assertIn('data-review-en=', html)

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx optional Word dependency unavailable')
    def test_review_in_word_without_metric_or_verdict_changes(self):
        from docx import Document
        word = build_analysis([self.run], review_context=self.path)
        for language, title in [('en', 'Observed availability states'), ('zh', '观测数据状态')]:
            target = self.root / (language + '.docx')
            render_docx(word, target, language)
            doc = Document(target)
            self.assertEqual(sum(p.style.name == 'Heading 1' for p in doc.paragraphs), 8)
            self.assertIn(title, '\n'.join(p.text for p in doc.paragraphs))
            self.assertIn('0', '\n'.join(c.text for t in doc.tables for r in t.rows for c in r.cells))

    def test_source_drift_and_wrong_run_identity_fail_before_annotation(self):
        summary = summarize([self.run])
        before = copy.deepcopy(summary)
        (self.run / 'run.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'source changed'):
            attach_review_context(summary, self.path)
        self.assertEqual(summary, before)
        self.context['report_run_ids'] = ['another-run']; self.write()
        with self.assertRaisesRegex(ValueError, 'different report run IDs'):
            attach_review_context(summary, self.path)

    def test_unknown_sections_sources_and_duplicate_identity_rejected(self):
        original = copy.deepcopy(self.context)
        for field, value, error in [('section', 'new-ninth-section', 'Unknown review'),
                                    ('source_ids', ['unverified'], 'unknown source')]:
            self.context = copy.deepcopy(original); self.context['blocks'][0][field] = value; self.write()
            with self.assertRaisesRegex(ValueError, error):
                summarize([self.run], review_context=self.path)
        self.context = copy.deepcopy(original); self.context['report_run_ids'] *= 2; self.write()
        with self.assertRaisesRegex(ValueError, 'unique strings'):
            summarize([self.run], review_context=self.path)

    def test_labels_are_escaped_and_language_values_are_not_executable(self):
        payload = '<img src=x onerror="alert(1)">'
        self.context['blocks'][0]['rows'][0]['value'] = {'en': payload, 'zh': '零值'}; self.write()
        html = render(summarize([self.run], review_context=self.path), [self.run], 'en')
        self.assertNotIn(payload, html)
        self.assertIn('&lt;img src=x', html)
        self.assertIn('el.textContent = lang === "zh" ? el.dataset.reviewZh : el.dataset.reviewEn;', html)

    def test_default_reports_do_not_acquire_review_claims(self):
        self.assertNotIn('review_context', summarize([self.run]))
        self.assertNotIn('review_context', build_analysis([self.run]))

if __name__ == '__main__':
    unittest.main()
