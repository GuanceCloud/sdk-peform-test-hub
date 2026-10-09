"""Script budget assessment, paired image content and pre-device profile validation."""
import hashlib
import http.client
import json
from pathlib import Path
import struct
import tempfile
import unittest
from urllib.parse import urlsplit
import zlib

from http_fixture import browsing_image, workload_fixture
from portable_report_core import workload_throughput
from profile_contract import ROOT, resolve_profile
from test_profile_contract import arguments


def event():
    counts = dict(steps=30, logs=23, actions=13, views=3, scrolls=8, http=30, images=2)
    return dict(load_basis='scripted_budget_v1', duration_ms=60000, planned_duration_ms=60000,
                sample_target_count=30, sample_completed_count=30,
                workload_budgets={key: dict(planned=value, completed=value) for key, value in counts.items()})


def pixels(body):
    assert body[:8] == b'\x89PNG\r\n\x1a\n'
    offset, compressed, dimensions, palette, color_type = 8, bytearray(), None, None, None
    while offset < len(body):
        length = struct.unpack('>I', body[offset:offset + 4])[0]
        kind, data = body[offset + 4:offset + 8], body[offset + 8:offset + 8 + length]
        crc = struct.unpack('>I', body[offset + 8 + length:offset + 12 + length])[0]
        assert crc == zlib.crc32(kind + data) & 0xffffffff
        if kind == b'IHDR':
            dimensions = struct.unpack('>II', data[:8])
            color_type = data[9]
        if kind == b'PLTE': palette = data
        if kind == b'IDAT': compressed.extend(data)
        offset += length + 12
    assert offset == len(body)
    raw = zlib.decompress(compressed)
    width, height = dimensions
    channels = 1 if color_type == 3 else 3
    assert len(raw) == height * (width * channels + 1)
    decoded = bytearray()
    for y in range(height):
        start = y * (width * channels + 1)
        assert raw[start] == 0, 'Expected unfiltered rows'
        row = raw[start + 1:start + 1 + width * channels]
        if color_type == 3:
            assert palette is not None
            for index in row: decoded.extend(palette[index * 3:index * 3 + 3])
        else: decoded.extend(row)
    return dimensions, decoded


class BrowsingWorkloadTests(unittest.TestCase):
    def test_image_pixels_and_body_hash_change_at_fixed_size_and_dimensions(self):
        cases = [('pair-one', phase, cycle, variant) for phase in ('warmup', 'measured')
                 for cycle in range(3) for variant in (0, 1)] + [('pair-two', 'measured', 0, 0)]
        bodies = [browsing_image(*case) for case in cases]
        self.assertEqual({len(body) for body in bodies}, {16384})
        decoded = [pixels(body) for body in bodies]
        self.assertEqual({dimensions for dimensions, _ in decoded}, {(128, 64)})
        self.assertEqual(len({hashlib.sha256(body).digest() for body in bodies}), len(bodies))
        self.assertEqual(len({hashlib.sha256(raw).digest() for _, raw in decoded}), len(bodies))
        self.assertEqual(browsing_image(*cases[0]), bodies[0], 'Paired baseline/SDK content must reproduce')

    def test_v1_image_evidence_remains_reproducible_without_changing_v2_pixels(self):
        old = browsing_image('paired-run', 'measured', 0, 0, revision=1)
        new = browsing_image('paired-run', 'measured', 0, 0)
        self.assertEqual(len(old), 32768)
        self.assertEqual(len(new), 16384)
        old_dimensions, old_pixels = pixels(old)
        new_dimensions, new_pixels = pixels(new)
        self.assertEqual(old_dimensions, new_dimensions)
        self.assertEqual(len(new_pixels), 128 * 64 * 3)
        self.assertNotEqual(old_pixels, new_pixels)
        with self.assertRaises(ValueError): browsing_image(revision=3)

    def test_historical_v1_reports_keep_the_recorded_script_target(self):
        from generate_matrix_report import workload_target
        from default_acceptance import metric_definition
        for revision, count in ((1, 19), (2, 30), (3, 30), (4, 30)):
            condition = dict(workload_definition=dict(implementation_id=f'android-native-browsing-v{revision}',
                                                     planned_sample_count=count, planned_duration_ms=60000))
            self.assertEqual(workload_target(condition), count / 60)
            self.assertEqual(metric_definition('throughput_ratio', condition),
                             metric_definition('throughput_ratio', dict(workload_definition=dict(implementation_id='android-native-browsing-v2'))))

    def test_live_fixture_serves_real_images_and_records_sanitized_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'http.jsonl'
            with workload_fixture(path, 'browsing_v4') as environment:
                url = urlsplit(environment['FT_PERF_HTTP_URL'])
                connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
                try:
                    hashes = []
                    for cycle in (0, 1):
                        connection.request('GET', f'/workload?image=0&identity=paired-run&phase=measured&cycle={cycle}')
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.getheader('Content-Type'), 'image/png')
                        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                        body = response.read(); self.assertEqual(len(body), 16384)
                        hashes.append(hashlib.sha256(body).hexdigest())
                    self.assertNotEqual(*hashes)
                    connection.request('GET', '/workload'); self.assertEqual(len(connection.getresponse().read()), 4096)
                    connection.request('GET', '/workload?image=0'); response = connection.getresponse()
                    self.assertEqual(response.status, 400); response.read()
                finally: connection.close()
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([row['content_sha256'] for row in rows if row['network_image']], hashes)
            self.assertNotIn('paired-run', path.read_text())

    def test_historical_fixture_bodies_keep_recorded_sizes(self):
        for revision in (1, 2, 3):
            with self.subTest(revision=revision), tempfile.TemporaryDirectory() as directory:
                with workload_fixture(Path(directory) / 'http.jsonl', f'browsing_v{revision}') as environment:
                    url = urlsplit(environment['FT_PERF_HTTP_URL'])
                    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
                    try:
                        connection.request('GET', '/workload')
                        self.assertEqual(len(connection.getresponse().read()), 4096 if revision == 3 else 32768)
                        connection.request('GET', '/workload?image=0&identity=paired-run&phase=measured&cycle=0')
                        self.assertEqual(len(connection.getresponse().read()), 32768 if revision == 1 else 16384)
                    finally:
                        connection.close()

    def test_script_uses_planned_steps_instead_of_reserved_legacy_rate(self):
        row = workload_throughput({'light': dict(event=event(), target_rate_per_second=1)})['light']
        self.assertAlmostEqual(row['target_rate_per_second'], 30 / 60)
        self.assertAlmostEqual(row['actual_rate_per_second'], 30 / 60)
        self.assertEqual(row['throughput_ratio'], 1)

    def test_missing_images_cannot_be_hidden_by_successful_total_steps(self):
        source = event(); source['workload_budgets']['images']['completed'] = 1
        row = workload_throughput({'light': dict(event=source, target_rate_per_second=1)})['light']
        self.assertEqual(row['throughput_ratio'], .5)
        del source['workload_budgets']['images']
        row = workload_throughput({'light': dict(event=source, target_rate_per_second=1)})['light']
        self.assertIsNone(row['throughput_ratio'])
        self.assertIn('images', row['ratio_availability_reason'])

    def test_light_http_budget_requires_all_thirty_requests(self):
        source = event(); source['workload_budgets']['http']['completed'] = 29
        row = workload_throughput({'light': dict(event=source)})['light']
        self.assertAlmostEqual(row['throughput_ratio'], 29 / 30)
        source['workload_budgets']['http']['completed'] = 4
        row = workload_throughput({'light': dict(event=source)})['light']
        self.assertAlmostEqual(row['throughput_ratio'], 4 / 30)

    def test_tail_duration_and_inconsistent_counts_are_not_accepted_as_full_load(self):
        source = event(); source['duration_ms'] = 75000
        row = workload_throughput({'light': dict(event=source)})['light']
        self.assertAlmostEqual(row['throughput_ratio'], .8)
        source['sample_completed_count'] = 31
        self.assertIsNone(workload_throughput({'light': dict(event=source)})['light']['throughput_ratio'])

    def test_new_profile_resolves_and_rejects_unsupported_requests_before_devices(self):
        profile = ROOT / 'android/configs/native-browsing.json'
        base = ['--profile', str(profile), '--mode', 'compare']
        host, evidence = resolve_profile(arguments('android', base, platform='android'))
        self.assertEqual(host['scenario_workload']['kind'], 'browsing_v5')
        self.assertEqual(host['workload']['medium_rate_per_second'], 50)
        self.assertEqual(evidence['resolved_config']['workload']['warmup_seconds'], 60)
        for extra in (['--light-rate', '3'], ['--duration-seconds', '61'], ['--warmup-seconds', '10'], ['--medium-rate', '1']):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                resolve_profile(arguments('android', base + extra, platform='android'))
        with self.assertRaises(ValueError): resolve_profile(arguments('ios', base))
        for revision in (1, 2, 3):
            with self.subTest(revision=revision), tempfile.TemporaryDirectory() as directory:
                old = json.loads(profile.read_text())
                old['extensions']['android']['scenario_workload']['kind'] = f'browsing_v{revision}'
                path = Path(directory) / 'old-profile.json'
                path.write_text(json.dumps(old))
                with self.assertRaises(ValueError):
                    resolve_profile(arguments('android', ['--profile', str(path), '--mode', 'compare'], platform='android'))

    def test_single_matrix_and_word_share_script_ratio_and_budget_counts(self):
        from generate_report import generate
        from generate_matrix_report import summarize, render
        from generate_word_report import build_analysis
        from test_matrix_report import MatrixReportTests
        fixture = MatrixReportTests(); fixture.setUp()
        try:
            def configure(run):
                run.update(platform='android', native_platform='android', scenario='baseline')
                run['config'].update(scenario='baseline', baseline_rate_per_second=1, light_rate_per_second=1,
                                     medium_rate_per_second=50, duration_seconds=60)
                run['measurement_contract'].update(workload_revision='android-native-browsing-v4', sample_unit='planned_business_step')
                run['workload_definition'] = dict(implementation_id='android-native-browsing-v4', tier='light',
                    planned_sample_count=30, planned_duration_ms=60000)
            path = fixture.run_fixture('scripted', changes=configure, resource_duration=60000)
            image_evidence = dict(run_id='scripted', phase='measured', body_bytes=16384, unique_body=True,
                                  unique_pixels=True, decoded=True, displayed=True)
            (path / 'network-images.jsonl').write_text(json.dumps(image_evidence) + '\n')
            source = json.loads((path / 'stress.jsonl').read_text()); source.update(event())
            source['workload_budgets']['images']['completed'] = 1
            (path / 'stress.jsonl').write_text(json.dumps(source) + '\n')
            single, matrix, word = generate(path), summarize([path]), build_analysis([path])
            self.assertEqual(single['throughput_provenance'][0]['throughput_ratio'], .5)
            self.assertEqual(matrix['runs'][0]['metrics']['throughput_ratio'], .5)
            self.assertEqual(word['runs'][0]['metrics']['throughput_ratio'], .5)
            self.assertEqual(matrix['runs'][0]['network_images'], word['runs'][0]['network_images'])
            self.assertIs(word['runs'][0]['network_images'][0]['unique_body'], True)
            from generate_report import redact
            self.assertEqual(redact({'unique_body': 'private payload'}), {'unique_body': '[redacted]'})
            self.assertEqual(matrix['groups'][0]['metrics']['budget_images_completed']['median'], 1)
            self.assertIn('Browsing workload budgets', render(matrix, [path]))
            run = json.loads((path / 'run.json').read_text())
            run['measurement_contract']['workload_revision'] = 'android-native-browsing-v5'
            run['workload_definition']['implementation_id'] = 'android-native-browsing-v5'
            (path / 'run.json').write_text(json.dumps(run))
            source['workload_revision'] = 'android-native-browsing-v5'
            source['workload_budgets']['errors'] = dict(planned=0, completed=0)
            (path / 'stress.jsonl').write_text(json.dumps(source) + '\n')
            single, matrix, word = generate(path), summarize([path]), build_analysis([path])
            self.assertEqual(single['throughput_provenance'][0]['throughput_ratio'], .5)
            for report in (matrix, word):
                self.assertEqual(report['runs'][0]['metrics']['throughput_ratio'], .5)
                self.assertEqual(report['runs'][0]['metrics']['budget_errors_completed'], 0)
                self.assertEqual(report['runs'][0]['metrics']['budget_errors_planned'], 0)
            self.assertIn('Errors', render(matrix, [path]))
        finally: fixture.tearDown()


if __name__ == '__main__': unittest.main()
