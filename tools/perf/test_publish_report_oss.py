import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publish_report_oss as publisher


TARGET = publisher.Target('example-report-bucket', 'reports/performance/',
                          'https://reports.example.invalid/reports/performance/')


class PublishReportOssTest(unittest.TestCase):
    def test_target_requires_matching_explicit_environment(self):
        with self.assertRaisesRegex(ValueError, 'Missing report publishing environment'):
            publisher.target_from_env({})
        target = publisher.target_from_env({
            'FT_PERF_REPORT_OSS_BUCKET': TARGET.bucket,
            'FT_PERF_REPORT_OSS_PREFIX': TARGET.prefix,
            'FT_PERF_REPORT_BASE_URL': TARGET.base_url,
        })
        self.assertEqual(target, TARGET)
        with self.assertRaisesRegex(ValueError, 'HTTPS URL ending in the OSS prefix'):
            publisher.target_from_env({
                'FT_PERF_REPORT_OSS_BUCKET': TARGET.bucket,
                'FT_PERF_REPORT_OSS_PREFIX': TARGET.prefix,
                'FT_PERF_REPORT_BASE_URL': 'https://reports.example.invalid/other/',
            })

    def test_versioned_key_comes_from_report_metadata_and_content(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'compare-light-20260929-173300'
            folder.mkdir()
            (folder / 'matrix_summary.json').write_text(json.dumps({
                'groups': [
                    {'conditions': {'platform': 'android', 'sdk_version': '1.7.6-alpha08'}},
                    {'conditions': {'platform': 'android', 'sdk_version': '1.7.6-alpha08'}},
                ],
            }))
            report = folder / 'matrix_report.html'
            content = b'<!doctype html><html><body>Report</body></html>'
            report.write_bytes(content)
            key = publisher.report_key(report, content, TARGET.prefix)
            self.assertIn('/ft-sdk/1.7.6-alpha08/android/compare-light-20260929-173300/', key)
            self.assertTrue(key.endswith('/matrix_report.html'))
            publisher.check_report(content)

    def test_mixed_versions_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'matrix_summary.json').write_text(json.dumps({
                'groups': [
                    {'conditions': {'platform': 'android', 'sdk_version': '1.0'}},
                    {'conditions': {'platform': 'android', 'sdk_version': '2.0'}},
                ],
            }))
            with self.assertRaisesRegex(ValueError, 'mixes platforms or SDK versions'):
                publisher.report_identity(folder / 'matrix_report.html')

    def test_single_run_uses_recorded_run_id(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'run'
            folder.mkdir()
            (folder / 'run.json').write_text(json.dumps({
                'platform': 'ios', 'sdk_version': '1.6.8-alpha.8', 'run_id': 'ios-run-42',
            }))
            self.assertEqual(publisher.report_identity(folder / 'report.html'),
                             ('GuanceSDK', '1.6.8-alpha.8', 'ios', 'ios-run-42'))

    def test_sensitive_or_nonportable_html_refused(self):
        with self.assertRaisesRegex(ValueError, 'credential'):
            publisher.check_report(b'<!doctype html><p>{"client_token":"private-value-123"}</p>')
        with self.assertRaisesRegex(ValueError, 'credential'):
            publisher.check_report(b'<!doctype html><p>{&quot;client_token&quot;:&quot;private-value-123&quot;}</p>')
        with self.assertRaisesRegex(ValueError, 'external resource'):
            publisher.check_report(b'<!doctype html><script src="./report.js"></script>')

    def test_oss_listing_parses_json_with_elapsed_line(self):
        key = TARGET.prefix + 'ft-sdk/1.0/android/run/abc/matrix_report.html'
        response = json.dumps({'Contents': {'Key': key}, 'IsTruncated': 'false'}) + '\n0.1(s) elapsed\n'
        with patch.object(publisher, 'run_oss', return_value=response):
            self.assertEqual(publisher.list_report_keys(TARGET), [key])
        page = publisher.homepage([key], TARGET)
        self.assertIn(TARGET.base_url + 'ft-sdk/1.0/android/run/abc/matrix_report.html', page)


if __name__ == '__main__':
    unittest.main()
