import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publish_report_oss as publisher


TARGET = publisher.Target('example-report-bucket', 'reports/performance/',
                          'https://reports.example.invalid/reports/performance/')


class PublishReportOssTest(unittest.TestCase):
    def make_report(self, folder, filename='matrix_report.html'):
        (folder / 'run.json').write_text(json.dumps({
            'platform': 'android', 'sdk_version': '1.0', 'run_id': 'run-42',
        }))
        data = {'groups': [{'conditions': {'platform': 'android', 'sdk_version': '1.0'}}]}
        name = 'matrix_summary.json' if filename == 'matrix_report.html' else 'report_summary.json'
        (folder / 'matrix_summary.json').write_text(json.dumps(data))
        (folder / name).write_text(json.dumps(data))
        report = folder / filename
        report.write_text(f'<!doctype html><a href="{name}">Download</a><a href="#json">Evidence</a>')
        return report, name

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
            self.assertIn('/android/compare-light-20260929-173300/', key)
            self.assertTrue(key.endswith('/matrix_report.html'))
            publisher.check_report(content)

    def test_multiple_combination_versions_are_publishable(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'matrix_summary.json').write_text(json.dumps({
                'groups': [
                    {'conditions': {'platform': 'android', 'sdk_version': '1.0', 'session_replay_version': '3.0'}},
                    {'conditions': {'platform': 'android', 'sdk_version': '2.0', 'session_replay_version': '4.0'}},
                ],
            }))
            report = folder / 'matrix_report.html'
            self.assertEqual(publisher.report_identity(report), ('native', 'android', folder.name))
            key = publisher.report_key(report, b'<!doctype html><p>Version comparison</p>', TARGET.prefix)
            self.assertTrue(key.startswith(TARGET.prefix + 'android/' + folder.name + '/'))

    def test_primary_sdk_version_is_not_required_but_target_must_match(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            summary = folder / 'matrix_summary.json'
            summary.write_text(json.dumps({'groups': [{'conditions': {
                'platform': 'android', 'sdk_versions': {'rum-package': '1.0', 'replay-package': '2.0'},
            }}]}))
            self.assertEqual(publisher.report_identity(folder / 'matrix_report.html'),
                             ('native', 'android', folder.name))
            for conditions, message in (
                    ([{'platform': 'android'}, {'platform': 'ios'}], 'mixes platforms'),
                    ([{'platform': 'android'}, {}], 'metadata is missing'),
                    ([{'platform': 'android'}, {'platform': 'android', 'framework': 'cocos'}], 'mixes integration')):
                with self.subTest(message=message):
                    summary.write_text(json.dumps({'groups': [{'conditions': c} for c in conditions]}))
                    with self.assertRaisesRegex(ValueError, message):
                        publisher.report_identity(folder / 'matrix_report.html')

    def test_single_run_uses_recorded_run_id(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'run'
            folder.mkdir()
            (folder / 'run.json').write_text(json.dumps({
                'platform': 'ios', 'sdk_version': '1.6.8-alpha.8', 'run_id': 'ios-run-42',
            }))
            self.assertEqual(publisher.report_identity(folder / 'report.html'),
                             ('native', 'ios', 'ios-run-42'))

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

    def test_download_changes_revision_but_unlinked_files_do_not(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report, name = self.make_report(folder)
            content = report.read_bytes()
            first = publisher.report_key(report, content, TARGET.prefix)
            (folder / name).write_text(json.dumps({
                'groups': [{'conditions': {'platform': 'android', 'sdk_version': '1.0'}}],
                'metrics': {'cpu': 2},
            }))
            second = publisher.report_key(report, content, TARGET.prefix)
            self.assertNotEqual(first, second)
            (folder / 'private.json').write_text('{"password":"private"}')
            self.assertEqual(second, publisher.report_key(report, content, TARGET.prefix))

    def test_nested_comparison_uses_batch_directory_for_native_and_cocos(self):
        for framework, platform in (('native', 'android'), ('native', 'ios'),
                                    ('cocos', 'android'), ('cocos', 'ios')):
            with self.subTest(framework=framework, platform=platform), tempfile.TemporaryDirectory() as directory:
                batch = 'pixel10-light-replay-20261009-154318'
                owner = platform if framework == 'native' else framework
                folder = Path(directory) / 'perf-results' / owner / batch / 'compare'
                folder.mkdir(parents=True)
                report, name = self.make_report(folder)
                conditions = {'platform': platform, 'native_platform': platform,
                              'framework': framework, 'sdk_version': '1.0'}
                if framework == 'cocos':
                    conditions['platform'] = 'cocos'
                    del conditions['framework']  # Historical Cocos exports lack this field.
                (folder / name).write_text(json.dumps({'groups': [{'conditions': conditions}]}))
                scope = platform if framework == 'native' else framework + '/' + platform
                key = publisher.report_key(report, report.read_bytes(), TARGET.prefix)
                self.assertTrue(key.startswith(TARGET.prefix + scope + '/' + batch + '/'))
                self.assertNotIn('/compare/', key)
                page = publisher.homepage([key], TARGET)
                self.assertIn(TARGET.base_url + key.removeprefix(TARGET.prefix), page)
                self.assertIn(scope + '/' + batch, page)

    def test_each_component_version_change_preserves_distinct_legacy_revisions(self):
        with tempfile.TemporaryDirectory() as directory:
            report, _ = self.make_report(Path(directory), 'report.html')
            contents = b'<!doctype html><p>Historical report without metadata</p>'
            first = publisher.report_key(report, contents, TARGET.prefix)
            run = report.parent / 'run.json'
            data = json.loads(run.read_text())
            for field, value in (('sdk_version', '2.0'), ('native_version', '3.0'),
                                 ('session_replay_version', '4.0'), ('diagnostics_version', '5.0'),
                                 ('plugin_version', '6.0'), ('sdk_versions', {'rum': '7.0'}),
                                 ('native_sdk_versions', {'android': {'replay': '8.0'}})):
                with self.subTest(field=field):
                    run.write_text(json.dumps({**data, field: value}))
                    self.assertNotEqual(first, publisher.report_key(report, contents, TARGET.prefix))

    def test_homepage_preserves_old_paths_alongside_new_paths(self):
        paths = ['ft-sdk/1.0/android/old-run/abc/report.html',
                 'cloudcare-cocos-sdk/1.0/ios/old-cocos/abc/matrix_report.html',
                 'android/new-run/def/matrix_report.html',
                 'cocos/android/new-cocos/def/matrix_report.html']
        keys = [TARGET.prefix + path for path in paths]
        page = publisher.homepage(keys + [TARGET.prefix + 'android/new-run/def/matrix_summary.json',
                                          'other-prefix/android/unrelated/abc/report.html'], TARGET)
        for path in paths:
            self.assertIn(TARGET.base_url + path, page)
        self.assertEqual(page.count('<li>'), 4)
        self.assertIn('>android/old-run · abc</a>', page)
        self.assertIn('>cocos/ios/old-cocos · abc</a>', page)
        self.assertIn('<h1>SDK Combination Performance Reports</h1>', page)

    def test_missing_invalid_sensitive_or_unsafe_download_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report, name = self.make_report(folder)
            content = report.read_bytes()
            (folder / name).unlink()
            with self.assertRaisesRegex(ValueError, 'Missing report download'):
                publisher.linked_json(report, content)
            (folder / name).write_text('not JSON')
            with self.assertRaises(json.JSONDecodeError):
                publisher.linked_json(report, content)
            (folder / name).write_text('{"client_token":"\\u0070rivate-value-123"}')
            with self.assertRaisesRegex(ValueError, 'credential'):
                publisher.linked_json(report, content)
            for href in ('../matrix_summary.json', 'run.json', 'file:///tmp/report_summary.json',
                         'matrix_summary.json?token=secret', '%6datrix_summary.json'):
                with self.subTest(href=href), self.assertRaisesRegex(ValueError, 'unsupported local'):
                    publisher.linked_json(report, f'<!doctype html><a href="{href}">Data</a>'.encode())

    def test_symlink_download_outside_report_directory_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'report'
            folder.mkdir()
            report, name = self.make_report(folder)
            (root / 'private.json').write_text('{}')
            (folder / name).unlink()
            (folder / name).symlink_to(root / 'private.json')
            with self.assertRaisesRegex(ValueError, 'leaves the report directory'):
                publisher.linked_json(report, report.read_bytes())

    def test_only_visible_linked_downloads_are_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report, name = self.make_report(folder)
            content = (report.read_bytes() + b'<script type="application/json">'
                       b'{"html":"<a href=\"private.json\">Hidden</a>"}</script>'
                       b'<a href="https://example.invalid">External</a>'
                       b'<A HREF="./matrix_summary.json">Duplicate</A>')
            self.assertEqual(publisher.linked_json(report, content), {name: (folder / name).read_bytes()})

    def test_dry_run_and_preflight_never_call_oss(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report, name = self.make_report(folder)
            with patch.object(publisher, 'target_from_env', return_value=TARGET), \
                    patch('sys.argv', ['publish_report_oss.py', str(report)]), \
                    patch.object(publisher, 'run_oss') as oss, \
                    patch.object(publisher, 'urlopen') as http, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                publisher.main()
                self.assertIn(name, output.getvalue())
                oss.assert_not_called()
                http.assert_not_called()
                (folder / name).unlink()
                with patch('sys.argv', ['publish_report_oss.py', str(report), '--publish']), \
                        self.assertRaisesRegex(ValueError, 'Missing report download'):
                    publisher.main()
                oss.assert_not_called()

    def test_publish_bundle_uploads_download_before_html_and_reuses_objects(self):
        for filename in ('matrix_report.html', 'report.html'):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as directory:
                report, name = self.make_report(Path(directory), filename)
                objects, writes, reads = {}, [], []

                def oss(*args):
                    if args[1] == 'list-objects-v2':
                        return json.dumps({'Contents': [{'Key': key} for key in objects]})
                    self.assertEqual(args[1], 'put-object')
                    key = args[args.index('--key') + 1]
                    path = Path(args[args.index('--body') + 1].removeprefix('file://'))
                    if '--forbid-overwrite' in args:
                        self.assertNotIn(key, objects)
                    objects[key] = (path.read_bytes(), {
                        'Content-Type': args[args.index('--content-type') + 1],
                        'Content-Disposition': args[args.index('--content-disposition') + 1],
                    })
                    writes.append(key)
                    return '{}'

                def fetch(url, timeout):
                    key = TARGET.prefix + url.removeprefix(TARGET.base_url).split('?', 1)[0]
                    body, headers = objects[key]
                    reads.append(key)
                    response = io.BytesIO(body)
                    response.headers = headers
                    return response

                with patch.object(publisher, 'target_from_env', return_value=TARGET), \
                        patch('sys.argv', ['publish_report_oss.py', str(report), '--publish']), \
                        patch.object(publisher, 'run_oss', side_effect=oss), \
                        patch.object(publisher, 'urlopen', side_effect=fetch), \
                        contextlib.redirect_stdout(io.StringIO()):
                    publisher.main()
                    self.assertTrue(writes[0].endswith('/' + name))
                    self.assertTrue(writes[1].endswith('/' + filename))
                    self.assertTrue(reads[0].endswith('/' + name))
                    body, headers = objects[writes[0]]
                    self.assertEqual(body, (report.parent / name).read_bytes())
                    self.assertEqual(headers['Content-Type'], 'application/json; charset=utf-8')
                    self.assertEqual(headers['Content-Disposition'], f'attachment; filename="{name}"')
                    first_writes = len(writes)
                    publisher.main()
                    self.assertEqual(writes[first_writes:], [TARGET.prefix + 'index.html', TARGET.prefix])
                    self.assertNotIn('run.json', [key.rsplit('/', 1)[-1] for key in objects])
                    download_key = writes[0]
                    del objects[download_key]
                    before_repair = len(writes)
                    publisher.main()
                    self.assertEqual(writes[before_repair:],
                                     [download_key, TARGET.prefix + 'index.html', TARGET.prefix])

    def test_failed_download_verification_does_not_publish_html_or_homepage(self):
        with tempfile.TemporaryDirectory() as directory:
            report, name = self.make_report(Path(directory))
            with patch.object(publisher, 'target_from_env', return_value=TARGET), \
                    patch('sys.argv', ['publish_report_oss.py', str(report), '--publish']), \
                    patch.object(publisher, 'list_object_keys', return_value=[]), \
                    patch.object(publisher, 'put_file') as put, \
                    patch.object(publisher, 'verify', side_effect=RuntimeError('download inaccessible')), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaisesRegex(RuntimeError, 'download inaccessible'):
                publisher.main()
            self.assertEqual(put.call_count, 1)
            self.assertTrue(put.call_args.args[1].endswith('/' + name))

    def test_json_verification_requires_correct_bytes_type_and_attachment(self):
        expected = b'{"metrics": {}}'
        for body, headers, message in (
                (b'{}', {'Content-Type': 'application/json', 'Content-Disposition': 'attachment'}, 'differs'),
                (expected, {'Content-Type': 'text/html', 'Content-Disposition': 'attachment'}, 'application/json'),
                (expected, {'Content-Type': 'application/json', 'Content-Disposition': 'inline'}, 'attachment')):
            with self.subTest(message=message):
                response = io.BytesIO(body)
                response.headers = headers
                with patch.object(publisher, 'urlopen', return_value=response), \
                        self.assertRaisesRegex(RuntimeError, message):
                    publisher.verify('https://example.invalid/report_summary.json',
                                     expected_sha256=hashlib.sha256(expected).hexdigest(),
                                     content_type='application/json', attachment=True)


if __name__ == '__main__':
    unittest.main()
