import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

import publish_report_oss as publisher

TARGET = publisher.Target('example-report-bucket', 'reports/performance/',
                          'https://reports.example.invalid/reports/performance/')


class PublishReportOssTest(unittest.TestCase):
    def setUp(self):
        self.objects, self.writes = {}, []

    def make_bundle(self, root, platform='android', framework='native', creator_version=None):
        compare = root / 'compare'
        run = compare / 'runs/round-1'
        run.mkdir(parents=True)
        conditions = {'platform': platform, 'framework': framework, 'native_platform': platform,
                      'sdk_versions': {'rum': '1.0', 'replay': '2.0'}}
        if framework == 'cocos':
            conditions['platform'] = 'cocos'
            del conditions['framework']
            if creator_version is not None:
                conditions['creator_version'] = creator_version
        (compare / 'matrix_summary.json').write_text(json.dumps({'groups': [{'conditions': conditions}]}))
        report = compare / 'matrix_report.html'
        report.write_text('<!doctype html><a href="matrix_summary.json">Data</a>'
                          '<a href="runs/round-1/stress.jsonl">Evidence</a><a href="#metrics">Metrics</a>')
        (compare / 'matrix.json').write_text('{"cases": []}')
        (run / 'run.json').write_text(json.dumps({**conditions, 'run_id': 'round-1'}))
        (run / 'stress.jsonl').write_text('{"sample":1}\n{incomplete')
        (run / 'sdk-inner.log').write_text('SDK upload completed\n')
        (run / 'report.html').write_text('<!doctype html><p>Child report</p>')
        (root / '.DS_Store').write_bytes(b'metadata')
        return report

    def oss(self, *args):
        if args[1] == 'list-objects-v2':
            return json.dumps({'Contents': [{'Key': key} for key in self.objects]}) + '\n0.1(s) elapsed\n'
        self.assertEqual(args[1], 'put-object')
        key = args[args.index('--key') + 1]
        path = Path(args[args.index('--body') + 1].removeprefix('file://'))
        if '--forbid-overwrite' in args:
            self.assertNotIn(key, self.objects)
        self.objects[key] = (path.read_bytes(), {
            'Content-Type': args[args.index('--content-type') + 1],
            'Content-Disposition': args[args.index('--content-disposition') + 1],
        })
        self.writes.append(key)
        return '{}'

    def fetch(self, url, timeout):
        key = TARGET.prefix + url.removeprefix(TARGET.base_url).split('?', 1)[0]
        body, headers = self.objects[key]
        response = io.BytesIO(body)
        response.headers = headers
        return response

    def invoke(self, source, publish=True):
        argv = ['publish_report_oss.py', str(source)] + (['--publish'] if publish else [])
        with patch.object(publisher, 'target_from_env', return_value=TARGET), patch('sys.argv', argv), \
                patch.object(publisher, 'run_oss', side_effect=self.oss), \
                patch.object(publisher, 'urlopen', side_effect=self.fetch), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            publisher.main()
        return output.getvalue()

    def prepare(self, source, snapshot):
        snapshot.mkdir()
        return publisher.prepare_archive(source, snapshot)[1]

    def test_target_requires_matching_explicit_environment(self):
        with self.assertRaisesRegex(ValueError, 'Missing report publishing environment'):
            publisher.target_from_env({})
        env = {'FT_PERF_REPORT_OSS_BUCKET': TARGET.bucket, 'FT_PERF_REPORT_OSS_PREFIX': TARGET.prefix,
               'FT_PERF_REPORT_BASE_URL': TARGET.base_url}
        self.assertEqual(publisher.target_from_env(env), TARGET)
        with self.assertRaisesRegex(ValueError, 'HTTPS URL ending in the OSS prefix'):
            publisher.target_from_env({**env, 'FT_PERF_REPORT_BASE_URL': 'https://example.invalid/other/'})

    def test_complete_archive_preserves_files_and_indexes_only_final_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            output = self.invoke(root)
            manifests = [key for key in self.objects if key.endswith('/publication.json')]
            self.assertEqual(len(manifests), 1)
            manifest = json.loads(self.objects[manifests[0]][0])
            prefix = publisher.publication_prefix(TARGET, manifest)
            self.assertTrue(prefix.startswith(TARGET.prefix + 'android/batch/archive-'))
            self.assertEqual(manifest['entry_point'], 'compare/matrix_report.html')
            originals = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*')
                         if p.is_file() and p.name != '.DS_Store'}
            self.assertEqual({info['path'] for info in manifest['files']}, set(originals))
            for info in manifest['files']:
                body = self.objects[prefix + info['path']][0]
                self.assertEqual(body, originals[info['path']])
                self.assertEqual(hashlib.sha256(body).hexdigest(), info['sha256'])
                self.assertEqual(len(body), info['size_bytes'])
            self.assertEqual(self.writes[-4:], [prefix + 'compare/matrix_report.html', manifests[0],
                                              TARGET.prefix + 'index.html', TARGET.prefix])
            page = self.objects[TARGET.prefix][0].decode()
            self.assertEqual(page.count('<li>'), 1)
            self.assertIn(publisher.object_url(TARGET, prefix + manifest['entry_point']), page)
            self.assertNotIn('runs/round-1/report.html', page)
            self.assertIn('SDK Combination Performance Reports', page)
            self.assertIn('lang="en"', page)
            self.assertIn('Files: 7', output)

    def test_repeat_skips_files_and_repairs_missing_archive_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            self.invoke(root)
            count = len(self.writes)
            self.invoke(root)
            self.assertEqual(self.writes[count:], [TARGET.prefix + 'index.html', TARGET.prefix])
            raw_key = next(key for key in self.objects if key.endswith('/stress.jsonl'))
            del self.objects[raw_key]
            count = len(self.writes)
            self.invoke(root)
            self.assertEqual(self.writes[count:], [raw_key, TARGET.prefix + 'index.html', TARGET.prefix])

    def test_raw_evidence_change_creates_new_archive_and_keeps_old_index_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            self.invoke(root)
            old_keys = set(self.objects)
            (root / 'compare/runs/round-1/sdk-inner.log').write_text('New diagnostic evidence\n')
            self.invoke(root)
            self.assertTrue(old_keys <= set(self.objects))
            self.assertEqual(self.objects[TARGET.prefix][0].decode().count('<li>'), 2)

    def test_dry_run_and_sensitive_preflight_never_write_oss(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            self.assertIn('Dry run only', self.invoke(root, publish=False))
            self.assertEqual(self.objects, {})
            (root / 'private.json').write_text('{"client_token":"\\u0070rivate-value-123"}')
            with self.assertRaisesRegex(ValueError, 'credential.*private.json'):
                self.invoke(root)
            self.assertEqual(self.writes, [])

    def test_failed_file_verification_cannot_publish_manifest_or_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            with patch.object(publisher, 'verify', side_effect=RuntimeError('wrong bytes')), \
                    self.assertRaisesRegex(RuntimeError, 'wrong bytes'):
                self.invoke(root)
            self.assertTrue(self.writes)
            self.assertFalse(any(key.endswith('/publication.json') for key in self.writes))
            self.assertNotIn(TARGET.prefix, self.writes)
            self.assertNotIn('<li>', publisher.homepage(list(self.objects), TARGET))

    def test_nested_html_input_archives_entire_batch_for_native_and_cocos(self):
        for framework, platform in (('native', 'android'), ('native', 'ios'), ('cocos', 'android'), ('cocos', 'ios')):
            with self.subTest(framework=framework, platform=platform), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                owner = platform if framework == 'native' else framework
                root = base / 'perf-results' / owner / 'batch'
                report = self.make_bundle(root, platform, framework)
                manifest = self.prepare(report, base / 'snapshot')
                scope = platform if framework == 'native' else framework + '/' + platform
                self.assertTrue(publisher.publication_prefix(TARGET, manifest).startswith(TARGET.prefix + scope + '/batch/'))
                self.assertEqual(manifest['entry_point'], 'compare/matrix_report.html')
                self.assertEqual(len(manifest['files']), 7)

    def test_snapshot_freezes_original_files_and_ignores_ds_store(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / 'batch'
            report = self.make_bundle(root)
            first = self.prepare(root, base / 'first')
            (root / '.DS_Store').write_bytes(b'changed metadata')
            second = self.prepare(root, base / 'second')
            self.assertEqual(first['revision'], second['revision'])
            original = (base / 'first/compare/matrix_report.html').read_bytes()
            report.write_text('<!doctype html><p>changed report</p>')
            self.assertEqual((base / 'first/compare/matrix_report.html').read_bytes(), original)

    def test_cocos_archive_routes_recorded_creator_versions_for_both_platforms(self):
        for platform in ('android', 'ios'):
            for version in ('2.4.9', '3.8.8'):
                with self.subTest(platform=platform, version=version), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory) / 'batch'
                    self.make_bundle(root, platform, 'cocos', version)
                    self.invoke(root)
                    key = next(key for key in self.objects if f'cocos/{platform}/{version}/batch/' in key
                               and key.endswith('/publication.json'))
                    manifest = json.loads(self.objects[key][0])
                    self.assertEqual(manifest['creator_version'], version)
                    with patch.object(publisher, 'urlopen', side_effect=self.fetch):
                        publications = publisher.load_publications(list(self.objects), TARGET)
                    self.assertIn(manifest, publications)
                    page = self.objects[TARGET.prefix][0].decode()
                    self.assertIn(f'Creator {version}', page)
                    self.assertIn(f'cocos/{platform}/{version}/batch</a>', page)
                    self.assertIn('id="platform-cocos-android"', page)
                    self.assertIn('id="platform-cocos-ios"', page)

    def test_cocos_rejects_mixed_missing_or_unsafe_creator_metadata_before_upload(self):
        for versions in (('2.4.9', '3.8.8'), ('2.4.9', None), ('../../private',)):
            with self.subTest(versions=versions), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'batch'
                self.make_bundle(root, 'android', 'cocos')
                summary = root / 'compare/matrix_summary.json'
                summary.write_text(json.dumps({'groups': [{'conditions': {
                    'platform': 'cocos', 'native_platform': 'android', 'creator_version': version}}
                    for version in versions]}))
                with self.assertRaisesRegex(ValueError, 'Creator version'):
                    self.invoke(root)
                self.assertEqual(self.writes, [])

    def test_missing_or_escaping_final_links_fail_preflight(self):
        for href in ('missing.json', '../../outside.json', 'file:///tmp/report.json', '/tmp/report.json'):
            with self.subTest(href=href), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'batch'
                report = self.make_bundle(root)
                report.write_text(f'<!doctype html><a href="{href}">Evidence</a>')
                with self.assertRaises(ValueError):
                    self.invoke(root)
                self.assertEqual(self.writes, [])

    def test_local_assets_and_binary_downloads_are_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            report = self.make_bundle(root)
            (report.parent / 'report.css').write_text('body { color: black; }')
            (report.parent / 'evidence.bin').write_bytes(b'\xff\x00\xfe')
            report.write_text('<!doctype html><link rel="stylesheet" href="report.css">'
                              '<a href="evidence.bin">Download</a>')
            self.invoke(root)
            key = next(key for key in self.objects if key.endswith('/evidence.bin'))
            self.assertEqual(self.objects[key][0], b'\xff\x00\xfe')
            self.assertEqual(self.objects[key][1]['Content-Type'], 'application/octet-stream')
            self.assertTrue(self.objects[key][1]['Content-Disposition'].startswith('attachment'))

    def test_symlinks_and_reserved_manifest_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            link = root / 'link'
            link.symlink_to(root / 'compare')
            with self.assertRaisesRegex(ValueError, 'symbolic link'):
                self.invoke(root)
            link.unlink()
            (root / 'publication.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'reserved'):
                self.invoke(root)
            self.assertEqual(self.writes, [])

    def test_ambiguous_final_reports_require_explicit_html_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            (root / 'matrix_report.html').write_text('<!doctype html><p>Another report</p>')
            with self.assertRaisesRegex(ValueError, 'pass its HTML path explicitly'):
                publisher.select_input(root)

    def test_multiple_sdk_combinations_allowed_but_mixed_targets_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            report = self.make_bundle(root)
            summary = report.parent / 'matrix_summary.json'
            summary.write_text(json.dumps({'groups': [{'conditions': {'platform': 'android', 'sdk_version': v}}
                                                      for v in ('1.0', '2.0')]}))
            self.invoke(root, publish=False)
            for conditions in ([{'platform': 'android'}, {'platform': 'ios'}],
                               [{'platform': 'android'}, {'platform': 'android', 'framework': 'cocos'}]):
                summary.write_text(json.dumps({'groups': [{'conditions': c} for c in conditions]}))
                with self.assertRaisesRegex(ValueError, 'mixes'):
                    self.invoke(root)

    def test_manifest_must_point_inside_its_own_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'batch'
            self.make_bundle(root)
            self.invoke(root)
            key = next(key for key in self.objects if key.endswith('/publication.json'))
            body, headers = self.objects[key]
            manifest = json.loads(body)
            manifest['entry_point'] = '../report.html'
            self.objects[key] = (json.dumps(manifest).encode(), headers)
            with patch.object(publisher, 'urlopen', side_effect=self.fetch), \
                    self.assertRaisesRegex(ValueError, 'Invalid archive publication'):
                publisher.load_publications(list(self.objects), TARGET)

    def test_homepage_preserves_legacy_links_without_package_labels(self):
        paths = ['ft-sdk/1.0/android/old-run/abc/report.html',
                 'cloudcare-cocos-sdk/1.0/ios/old-cocos/abc/matrix_report.html',
                 'android/new-run/def/matrix_report.html', 'cocos/android/new-cocos/def/matrix_report.html']
        keys = [TARGET.prefix + p for p in paths]
        page = publisher.homepage(keys + [TARGET.prefix + 'android/incomplete/archive-123456789abc/report.html'], TARGET)
        for path in paths:
            self.assertIn(TARGET.base_url + path, page)
        self.assertEqual(page.count('<li>'), 4)
        self.assertIn('>android/old-run</a>', page)
        self.assertIn('>cocos/ios/old-cocos</a>', page)

    def test_listing_handles_pagination(self):
        responses = [json.dumps({'IsTruncated': True, 'NextContinuationToken': 'next',
                                 'Contents': {'Key': TARGET.prefix + 'one.json'}}),
                     json.dumps({'Contents': [{'Key': TARGET.prefix + 'two.json'}]})]
        with patch.object(publisher, 'run_oss', side_effect=responses) as oss:
            self.assertEqual(publisher.list_object_keys(TARGET), [TARGET.prefix + 'two.json', TARGET.prefix + 'one.json'])
            self.assertIn('--continuation-token', oss.call_args.args)

    def test_homepage_links_directly_uploaded_batches_without_compare_as_version(self):
        paths = ['android/pixel10-batch/compare/matrix_report.html',
                 'ios/iphone-batch/matrix_report.html',
                 'cocos/android/game-batch/compare/matrix_report.html',
                 'cocos/ios/game-single/report.html']
        keys = [TARGET.prefix + path for path in paths]
        page = publisher.homepage(keys + [TARGET.prefix + 'android/pixel10-batch/compare/runs/round-1/report.html'], TARGET)
        for path in paths:
            self.assertIn(TARGET.base_url + path, page)
        self.assertEqual(page.count('<li>'), 4)
        self.assertIn('>android/pixel10-batch</a>', page)
        self.assertIn('>cocos/android/game-batch</a>', page)
        self.assertNotIn(' · compare', page)

    def test_homepage_separates_cocos_and_hides_archive_labels_without_changing_urls(self):
        manifest = {'platform': 'ios', 'framework': 'native',
                    'run': 'device-light-replay-20261009-223933',
                    'revision': 'archive-a7324e7d8fd1', 'entry_point': 'compare/matrix_report.html'}
        paths = ['android/device-light-replay-20261009-154318/compare/matrix_report.html',
                 'android/device-medium-replay-20261010-002201-96963/compare/matrix_report.html',
                 'cocos/android/device-light-replay-20261008-120000/compare/matrix_report.html']
        page = publisher.homepage([TARGET.prefix + path for path in paths], TARGET, [manifest])
        android = page.split('id="platform-android"', 1)[1].split('</section>', 1)[0]
        ios = page.split('id="platform-ios"', 1)[1].split('</section>', 1)[0]
        cocos = page.split('id="framework-cocos"', 1)[1].split('</section>', 1)[0]
        self.assertIn('<h2 id="heading-android">Android</h2><span>2 reports</span>', android)
        self.assertIn('<h2 id="heading-ios">iOS</h2><span>1 report</span>', ios)
        self.assertNotIn(manifest['run'], android)
        self.assertNotIn('device-medium', ios)
        self.assertLess(android.index('device-medium'), android.index('device-light-replay-20261009'))
        self.assertNotIn('class="framework">Cocos</span>', android)
        self.assertIn('class="framework">Cocos</span>', cocos)
        self.assertIn('Version not recorded', cocos)
        self.assertIn('<h3 id="heading-cocos-ios">iOS</h3><span>0 reports</span>', cocos)
        self.assertIn('No published reports yet.', cocos)
        self.assertIn('id="report-search"', page)
        self.assertIn('<option value="cocos">Cocos</option>', page)
        self.assertIn('datetime="2026-10-09T22:39:33"', ios)
        for path in paths:
            self.assertIn(TARGET.base_url + path, page)
        archive_url = publisher.object_url(TARGET, publisher.publication_prefix(TARGET, manifest)
                                           + manifest['entry_point'])
        self.assertIn(archive_url, ios)
        visible = []

        class VisibleText(HTMLParser):
            def handle_data(self, data):
                visible.append(data)

        VisibleText().feed(page)
        self.assertNotIn('archive-', ''.join(visible))
        self.assertNotIn('pixel10', page)

    def test_homepage_groups_creator_versions_and_preserves_versioned_direct_links(self):
        paths = ['cocos/android/2.4.9/old-run/compare/matrix_report.html',
                 'cocos/android/3.8.8/new-run/report.html',
                 'cocos/ios/3.8.8/ios-run/compare/matrix_report.html']
        page = publisher.homepage([TARGET.prefix + path for path in paths], TARGET)
        android = page.split('id="platform-cocos-android"', 1)[1].split('</article>', 1)[0]
        ios = page.split('id="platform-cocos-ios"', 1)[1].split('</article>', 1)[0]
        self.assertLess(android.index('<h4>Creator 3.8.8</h4>'), android.index('<h4>Creator 2.4.9</h4>'))
        self.assertNotIn('ios-run', android)
        self.assertNotIn('Creator 2.4.9', ios)
        for path in paths:
            self.assertIn(TARGET.base_url + path, page)
        self.assertEqual(page.count('<li>'), 3)

    def test_single_report_directory_is_archived_with_its_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'single-run'
            root.mkdir()
            (root / 'run.json').write_text('{"platform":"ios","run_id":"round-1"}')
            (root / 'report.html').write_text('<!doctype html><a href="run.json">Metadata</a>')
            (root / 'sdk-inner.log').write_text('diagnostic evidence')
            self.invoke(root)
            key = next(key for key in self.objects if key.endswith('/publication.json'))
            manifest = json.loads(self.objects[key][0])
            self.assertEqual(manifest['entry_point'], 'report.html')
            self.assertEqual(manifest['run'], 'single-run')
            self.assertEqual(len(manifest['files']), 3)

    def test_future_operating_systems_and_frameworks_publish_from_recorded_metadata(self):
        combinations = [('flutter', 'android'), ('react_native', 'ios'), ('unity', 'windows'),
                        ('native', 'harmonyos'), ('native', 'macos'), ('new_framework', 'new_os')]
        with tempfile.TemporaryDirectory() as directory:
            for index, (framework, platform) in enumerate(combinations):
                with self.subTest(framework=framework, platform=platform):
                    owner = platform if framework == 'native' else framework
                    root = Path(directory) / 'perf-results' / owner / f'device-light-replay-20261010-12000{index}'
                    report = self.make_bundle(root, platform, framework)
                    self.invoke(report)
                    marker = next(key for key in self.objects if key.endswith('/publication.json') and root.name in key)
                    manifest = json.loads(self.objects[marker][0])
                    scope = platform if framework == 'native' else framework + '/' + platform
                    self.assertIn(f'/{scope}/{root.name}/archive-', marker)
                    self.assertEqual(manifest['platform'], platform)
                    self.assertEqual(manifest['framework'], framework)
                    self.assertEqual(manifest['entry_point'], 'compare/matrix_report.html')
            with patch.object(publisher, 'urlopen', side_effect=self.fetch):
                manifests = publisher.load_publications(list(self.objects), TARGET)
            self.assertEqual(len(manifests), len(combinations))
            page = publisher.homepage(list(self.objects), TARGET, manifests)
            for title in ('Flutter', 'React Native', 'Unity', 'HarmonyOS', 'Windows', 'macOS', 'New Os'):
                self.assertIn(title, page)
            self.assertEqual(page.count('<li>'), len(combinations))

    def test_direct_future_framework_paths_and_no_placeholder_platforms(self):
        paths = ['windows/device-light-replay-20261010-120000/compare/matrix_report.html',
                 'flutter/android/device-light-replay-20261010-130000/compare/matrix_report.html',
                 'react_native/ios/device-light-replay-20261010-140000/matrix_report.html',
                 'unity/macos/device-light-replay-20261010-150000/compare/matrix_report.html']
        page = publisher.homepage([TARGET.prefix + path for path in paths], TARGET)
        for path in paths:
            self.assertIn(TARGET.base_url + path, page)
        self.assertEqual(page.count('<li>'), 4)
        self.assertIn('id="platform-windows"', page)
        self.assertIn('id="platform-macos"', page)
        self.assertNotIn('id="platform-harmonyos"', page)

    def test_generic_targets_retain_path_validation(self):
        for framework, platform in (('../flutter', 'android'), ('native', '../windows'),
                                    ('flutter', 'windows/escape'), ('', 'macos')):
            with self.subTest(framework=framework, platform=platform), self.assertRaises(ValueError):
                publisher.publication_prefix(TARGET, {'framework': framework, 'platform': platform,
                                                     'run': 'batch', 'revision': 'archive-123456789abc'})

    def test_remote_verification_requires_correct_bytes_type_and_attachment(self):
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
                    publisher.verify('https://example.invalid/evidence.json',
                                     expected_sha256=hashlib.sha256(expected).hexdigest(),
                                     content_type='application/json', attachment=True)


if __name__ == '__main__':
    unittest.main()
