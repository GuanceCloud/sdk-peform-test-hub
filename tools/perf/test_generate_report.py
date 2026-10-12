import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from generate_report import comparison, generate, load_run, redact, summarize_frames, summarize_resources, table
from report_presentation import format_bytes
from report_sections import SECTIONS
from sdk_traffic import load_sdk_traffic
from test_measurement_contract import CONTRACT


class ReportTests(unittest.TestCase):
    def test_cocos_first_run_marker_requires_verified_preserved_storage_launch(self):
        for platform in ('android', 'ios'):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'launch-one' / 'runs' / 'run-one'
                path.mkdir(parents=True)
                boundary = {'version': 1, 'policy': 'settled_preserved_process_v1',
                            'launch_id': 'launch-one', 'previous_run_id': None,
                            'history_settled': True, 'sdk_storage_retained': True}
                run = {'schema_version': 3, 'run_id': 'run-one', 'platform': 'cocos',
                       'native_platform': platform, 'scenario': 'baseline',
                       'host_launch_id': 'launch-one', 'cache_isolation': 'fresh_install',
                       'execution_policy': 'exploratory_preserved_storage_v1',
                       'process_boundary': boundary,
                       'isolation_evidence': {'version': 1, 'launch_id': 'launch-one',
                           'sdk_initialized_before_run': False, 'performance_runs_in_process': 1}}
                launch = {'framework': 'cocos', 'platform': platform, 'native_platform': platform,
                          'target': 'device', 'mode': 'single', 'scenario': 'baseline',
                          'launch_id': 'launch-one', 'run_dir': str(path), 'process_boundary': boundary}
                sidecar = path.parent.parent / 'launch.json'
                def write(source, recorded):
                    (path / 'run.json').write_text(json.dumps(source))
                    sidecar.write_text(json.dumps(recorded))
                write(run, launch)
                original = {file: file.read_bytes() for file in (path / 'run.json', sidecar)}
                data = load_run(path)
                self.assertEqual(data['run']['cache_isolation'], 'preserved')
                self.assertEqual(data['run']['cache_isolation_evidence']['reported_value'], 'fresh_install')
                self.assertIs(data['run']['cache_isolation_evidence']['clean_sdk_storage_verified'], False)
                self.assertTrue(any('legacy Cocos first-run marker' in value for value in data['normalization_sources']))
                self.assertEqual({file: file.read_bytes() for file in original}, original)
                variants = [
                    ('missing previous identity', 'run', lambda v: v['process_boundary'].pop('previous_run_id')),
                    ('previous run', 'run', lambda v: v['process_boundary'].update(previous_run_id='older')),
                    ('forced boundary', 'run', lambda v: v['process_boundary'].update(policy='forced_preserved_process_v1')),
                    ('storage unverified', 'run', lambda v: v['process_boundary'].update(sdk_storage_retained=False)),
                    ('multiple process runs', 'run', lambda v: v['isolation_evidence'].update(performance_runs_in_process=2)),
                    ('SDK already initialized', 'run', lambda v: v['isolation_evidence'].update(sdk_initialized_before_run=True)),
                    ('launch mismatch', 'launch', lambda v: v.update(launch_id='other')),
                    ('sidecar policy conflict', 'launch', lambda v: v['process_boundary'].update(sdk_storage_retained=False)),
                    ('isolation identity conflict', 'run', lambda v: v['isolation_evidence'].update(launch_id='other')),
                    ('unknown execution policy', 'run', lambda v: v.update(execution_policy='unknown')),
                ]
                for label, source, mutate in variants:
                    with self.subTest(reject=label):
                        values = {'run': copy.deepcopy(run), 'launch': copy.deepcopy(launch)}
                        mutate(values[source]); write(values['run'], values['launch'])
                        data = load_run(path)
                        self.assertEqual(data['run']['cache_isolation'], 'fresh_install')
                        self.assertNotIn('cache_isolation_evidence', data['run'])
                write(run, launch); sidecar.unlink()
                self.assertEqual(load_run(path)['run']['cache_isolation'], 'fresh_install')

    def test_native_execution_provenance_preserves_legacy_scalar_device_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            raw = json.dumps({'run_id': 'native-run', 'platform': 'ios', 'scenario': 'baseline',
                              'device': 'legacy-device', 'build_identity': 'sha256:' + 'a' * 64,
                              'isolation_evidence': {'version': 1, 'launch_id': 'native-launch', 'process_id': 123}})
            (path / 'run.json').write_text(raw)
            data = load_run(path)
            self.assertTrue(data['execution_provenance']['recorded'])
            self.assertEqual(data['execution_provenance']['build_identity_scope'], 'executable')
            self.assertEqual(data['execution_provenance']['sources'], ['run.json'])
            self.assertEqual((path / 'run.json').read_text(), raw)

    def test_creator2_execution_identity_uses_linked_caller_diagnostics_without_rewriting_raw_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'launch-one' / 'runs' / 'run-one'
            path.mkdir(parents=True)
            run = {'run_id': 'run-one', 'platform': 'cocos', 'native_platform': 'android',
                   'scenario': 'baseline', 'creator_version': '2.4.9',
                   'build_identity': 'cocos2-source-sha256:' + 'a' * 64,
                   'device': {'simulator': False}, 'host_launch_id': 'launch-one',
                   'process_boundary': {'launch_id': 'launch-one'},
                   'isolation_evidence': {'version': 1, 'launch_id': 'launch-one', 'process_id': None}}
            launch = {'launch_id': 'launch-one', 'framework': 'cocos', 'platform': 'android',
                      'native_platform': 'android', 'target': 'device', 'mode': 'single',
                      'scenario': 'baseline', 'process_boundary': {'launch_id': 'launch-one'},
                      'run_dir': str(path)}
            diagnostics = {'schema_version': 1, 'run_id': 'run-one', 'summary': {
                'schema_version': 1, 'platform': 'android', 'process_scope': 'caller_process', 'process_id': 123}}
            files = {path / 'run.json': run, path.parent.parent / 'launch.json': launch,
                     path / 'sdk_diagnostics.json': diagnostics}
            for file, value in files.items():
                file.write_text(json.dumps(value))
            originals = {file: file.read_bytes() for file in files}
            data = load_run(path)
            self.assertEqual(data['execution_provenance'], {
                'recorded': True, 'launch_id': 'launch-one', 'process_id': 123,
                'build_identity_scope': 'creator2_source',
                'sources': ['run.json', '../../launch.json', 'sdk_diagnostics.json:summary.process_id'],
                'reasons': []})
            self.assertIsNone(data['run']['isolation_evidence']['process_id'])
            self.assertNotIn('synthetic', data['run'])
            self.assertEqual({file: file.read_bytes() for file in files}, originals)
            mutations = [
                ('diagnostic run', 'diagnostics', lambda value: value.update(run_id='another-run')),
                ('diagnostic platform', 'diagnostics', lambda value: value['summary'].update(platform='ios')),
                ('diagnostic scope', 'diagnostics', lambda value: value['summary'].update(process_scope='all_processes')),
                ('invalid PID', 'diagnostics', lambda value: value['summary'].update(process_id=True)),
                ('missing PID', 'diagnostics', lambda value: value['summary'].pop('process_id')),
                ('launch mismatch', 'launch', lambda value: value.update(launch_id='another-launch')),
                ('target mismatch', 'launch', lambda value: value.update(target='simulator')),
                ('isolation mismatch', 'run', lambda value: value['isolation_evidence'].update(launch_id='another-launch')),
                ('process conflict', 'run', lambda value: value['isolation_evidence'].update(process_id=456)),
                ('invalid raw PID', 'run', lambda value: value['isolation_evidence'].update(process_id=0)),
                ('invalid digest', 'run', lambda value: value.update(build_identity='cocos2-source-sha256:missing')),
                ('wrong Creator', 'run', lambda value: value.update(creator_version='3.8.8')),
                ('synthetic flag', 'run', lambda value: value.update(synthetic=True)),
                ('synthetic fixture', 'run', lambda value: value.update(evidence_kind='synthetic_report_fixture')),
            ]
            for label, artifact, mutate in mutations:
                with self.subTest(label=label):
                    values = {'run': copy.deepcopy(run), 'launch': copy.deepcopy(launch),
                              'diagnostics': copy.deepcopy(diagnostics)}
                    mutate(values[artifact])
                    for file, key in ((path / 'run.json', 'run'),
                                      (path.parent.parent / 'launch.json', 'launch'),
                                      (path / 'sdk_diagnostics.json', 'diagnostics')):
                        file.write_text(json.dumps(values[key]))
                    provenance = load_run(path)['execution_provenance']
                    self.assertFalse(provenance['recorded'])
                    self.assertTrue(provenance['reasons'])

    def test_missing_cocos_target_uses_only_the_owned_runner_launch_sidecar(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'launch-one' / 'runs' / 'run-one'
            path.mkdir(parents=True)
            run = {'run_id': 'run-one', 'platform': 'cocos', 'native_platform': 'android',
                   'scenario': 'sdk_light', 'device': {'simulator': None},
                   'host_launch_id': 'launch-one', 'process_boundary': {'launch_id': 'launch-one'}}
            raw = json.dumps(run)
            (path / 'run.json').write_text(raw)
            launch = {'launch_id': 'launch-one', 'framework': 'cocos', 'platform': 'android',
                      'native_platform': 'android', 'target': 'simulator', 'mode': 'single',
                      'scenario': 'sdk_light', 'process_boundary': {'launch_id': 'launch-one'},
                      'run_dir': str(path)}
            sidecar = path.parent.parent / 'launch.json'
            sidecar.write_text(json.dumps(launch))
            data = load_run(path)
            self.assertIs(data['run']['device']['simulator'], True)
            self.assertEqual(data['run']['device']['simulator_source'], 'runner_verified_target')
            self.assertEqual(data['normalization_sources'], ['../../launch.json'])
            self.assertEqual((path / 'run.json').read_text(), raw)
            for mismatch in ({'launch_id': 'another'}, {'framework': 'native'},
                             {'native_platform': 'ios'}, {'scenario': 'baseline'},
                             {'process_boundary': {}}, {'run_dir': '/another/run'}, {'target': 'unknown'}):
                sidecar.write_text(json.dumps({**launch, **mismatch}))
                self.assertIsNone(load_run(path)['run']['device']['simulator'])
            sidecar.write_text(json.dumps(launch))
            run['device']['simulator'] = False
            (path / 'run.json').write_text(json.dumps(run))
            self.assertIs(load_run(path)['run']['device']['simulator'], False)
            self.assertEqual(load_run(path)['normalization_sources'], [])

    def test_direct_android_command_defaults_to_shared_report_and_preserves_custom_path(self):
        renderer = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = Path(temporary) / 'run'
            run_dir.mkdir()
            (run_dir / 'run.json').write_text(json.dumps({
                'run_id': 'android-direct-fixture', 'platform': 'android',
                'evidence_kind': 'synthetic_report_fixture'}))
            (run_dir / 'summary.json').write_text(json.dumps({
                'run_id': 'android-direct-fixture', 'status': 'upload_pending',
                'workload_status': 'completed', 'delivery_status': 'pending'}))
            custom_html = Path(temporary) / 'custom.html'
            result = subprocess.run([sys.executable, str(renderer), str(run_dir), str(custom_html)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(custom_html.read_bytes(), (run_dir / 'report.html').read_bytes())
            rendered = custom_html.read_text()
            self.assertEqual(re.findall(r'<section class="report-section" id="section-([a-z]+)">', rendered),
                             [key for key, _, _ in SECTIONS])
            evidence = json.loads((run_dir / 'report_summary.json').read_text())
            self.assertEqual(evidence['run_id'], 'android-direct-fixture')
            self.assertEqual(evidence['report_status']['verdict'], 'inconclusive')

    def test_disk_evidence_uses_decimal_capacity_and_retains_raw_bytes(self):
        self.assertEqual(format_bytes(147700000000, decimal=True),
                         '147,700,000,000 bytes (147.7 GB)')
        rendered = table([{'metric': 'disk_usable_bytes', 'median': 147700000000}],
                         [('metric', 'Metric'), ('median', 'Median')])
        self.assertIn('147,700,000,000 bytes (147.7 GB)', rendered)
        self.assertNotIn('GiB', rendered)

    def test_byte_display_keeps_raw_values_and_binary_units(self):
        for value, expected in [(0, '0 bytes (0 B)'), (1023, '1,023 bytes (1,023 B)'),
                                (1024, '1,024 bytes (1 KiB)'), (1048576, '1,048,576 bytes (1 MiB)'),
                                (-1073741824, '-1,073,741,824 bytes (-1 GiB)'),
                                (1536.25, '1,536.25 bytes (1.5 KiB)'), (None, 'N/A')]:
            self.assertEqual(format_bytes(value), expected)

    def test_byte_table_formatting_does_not_relabel_percentages_or_counts(self):
        rows = [{'metric': 'memory_phys_footprint_bytes_delta', 'median': -1048576, 'count': 3},
                {'metric': 'memory_phys_footprint_bytes_relative_pct', 'median': -10, 'count': 3},
                {'metric': 'Physical footprint (bytes)', 'median': 1048576, 'count': 3}]
        text = table(rows, [('metric', 'Metric'), ('median', 'Median'), ('count', 'Count')])
        self.assertIn('-1,048,576 bytes (-1 MiB)', text)
        self.assertIn('1,048,576 bytes (1 MiB)', text)
        self.assertNotIn('-10 bytes', text)
        self.assertNotIn('3 bytes', text)
        self.assertIn('1,024 bytes (1 KiB)', table([{'image_payload_bytes': 1024}], [('image_payload_bytes', 'Bytes')]))
        self.assertIn('1,024 bytes (1 KiB)', table([{'parameter': 'replay.imagePolicy.maxFrameBytes', 'requested': 1024}], [('requested', 'Requested')]))

    def test_weighted_cpu_and_missing_memory(self):
        rows = [{'phase': 'warmup', 'cpu_process_pct_total': 99, 'sample_interval_ms': 5000},
                {'phase': 'measured', 'cpu_process_pct_total': 10, 'sample_interval_ms': 1000},
                {'phase': 'measured', 'cpu_process_pct_total': 30, 'sample_interval_ms': 3000}]
        summary = summarize_resources(rows)
        self.assertEqual(summary['cpu_process_pct_total']['avg'], 25)
        self.assertIsNone(summary['memory_phys_footprint_bytes']['avg'])
        self.assertEqual(summary['memory_phys_footprint_bytes']['sample_count'], 0)

    def test_p95_uses_merged_frames_not_average_of_percentiles(self):
        rows = [{'phase': 'measured', 'frame_times_ms': [10]*19, 'frame_count': 19, 'foreground_duration_ms': 190},
                {'phase': 'measured', 'frame_times_ms': [100], 'frame_count': 1, 'foreground_duration_ms': 100}]
        self.assertEqual(summarize_frames(rows)['frame_time_p95_ms'], 10)
        self.assertAlmostEqual(summarize_frames(rows)['render_fps'], 20000/290)

    def test_rejects_different_workloads_and_failed_runs(self):
        base = {'run': {'scenario': 'baseline', 'platform': 'ios', 'native_platform': 'ios', 'device': {'model': 'fixture'},
                        'http_workload_id': 'fixed-512-bytes', 'config': {'rate_per_second': 20, 'thread_count': 2,
                        'enable_log': True, 'enable_rum': True, 'enable_trace': True, 'duration_seconds': 60}},
                'summary': {'status': 'completed'}, 'resource_samples': []}
        current = copy.deepcopy(base); current['run']['scenario'] = 'sdk_medium'; current['run']['config']['rate_per_second'] = 80
        result = comparison(current, base)
        self.assertFalse(result['eligible']); self.assertIn('Different or missing workload rate_per_second', result['reasons'])
        current['run']['config']['rate_per_second'] = 20; current['summary']['status'] = 'interrupted'
        self.assertFalse(comparison(current, base)['eligible'])

    def test_artifact_identity_and_html_escaping(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': '<script>alert(1)</script>', 'platform': 'ios'}))
            generate(root)
            text = (root / 'report.html').read_text()
            self.assertNotIn('<script>alert(1)</script>', text)
            self.assertIn('&lt;script&gt;', text)
            self.assertIn('N/A', text)
            self.assertIn('<h1>IOS SDK Performance Report</h1>', text)
            self.assertEqual(re.findall(r'<section class="report-section" id="section-([a-z]+)">', text),
                             [key for key, _, _ in SECTIONS])
            (root / 'stress.jsonl').write_text('{"run_id":"another-run"}\n')
            with self.assertRaises(ValueError):
                load_run(root)

    def test_ios_proxy_observation_is_retained_without_confirming_delivery(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': 'proxy-run', 'platform': 'ios'}))
            (root / 'summary.json').write_text(json.dumps({'run_id': 'proxy-run', 'status': 'upload_pending',
                'workload_status': 'completed', 'upload_completion': {'status': 'pending'}}))
            (root / 'sdk_proxy_traffic.json').write_text(json.dumps({'run_id': 'proxy-run',
                'status': 'observed_partial', 'acknowledgement_level': 'http_response_only',
                'tagged_flow_count': 1, 'whole_round_delivery_confirmed': False,
                'by_channel': {'rum': {'flows': 1, 'tx_http_body_bytes': 123, 'rx_http_body_bytes': 4}}}))
            generate(root)
            text = (root / 'report.html').read_text()
            visible = text.split('<script', 1)[0]
            self.assertNotIn('External SDK proxy traffic', visible)
            self.assertNotIn('observed_partial', visible)
            self.assertIn('href="report_summary.json"', visible)
            self.assertIn('queue emptiness does not prove server ingestion', text)
            self.assertFalse(json.loads((root / 'report_summary.json').read_text())['external_proxy_traffic']['whole_round_delivery_confirmed'])

    def test_chinese_ios_html_renders_static_headings_without_javascript(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({
                'run_id': 'zh-heading-fixture', 'platform': 'ios', 'scenario': 'sdk_light'}))
            (root / 'summary.json').write_text(json.dumps({
                'run_id': 'zh-heading-fixture', 'status': 'upload_pending',
                'workload_status': 'completed', 'delivery_status': 'pending',
                'upload_completion': {'status': 'pending'}}))
            (root / 'sdk_proxy_traffic.json').write_text(json.dumps({
                'run_id': 'zh-heading-fixture', 'schema_version': 1,
                'status': 'observed_partial', 'by_channel': {}}))
            (root / 'sdk_transport_receipts.jsonl').write_text(json.dumps({
                'run_id': 'zh-heading-fixture', 'response_status': 200,
                'response_sent': True, 'performance_events': [{
                    'run_id': 'zh-heading-fixture', 'phase': 'measured',
                    'measurement': 'log', 'producer': 0, 'index': 1}]}) + '\n')
            generate(root, lang='zh')
            visible = (root / 'report.html').read_text().split('<script', 1)[0]
            for title in ('上传边界',):
                self.assertIn(f'<h3>{title}</h3>', visible)
            self.assertNotIn('SDK 传输回执', visible)
            self.assertNotIn('sdk_transport', json.loads((root / 'report_summary.json').read_text()))
            self.assertIn('<h2>汇总</h2>', visible)
            self.assertNotIn('<h3>Upload boundary</h3>', visible)

    def test_android_shared_report_uses_the_existing_sdk_traffic_model(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_id = 'android-traffic-fixture'
            (root / 'run.json').write_text(json.dumps({'run_id': run_id, 'platform': 'android',
                                                       'scenario': 'sdk_light', 'synthetic': True}))
            (root / 'summary.json').write_text(json.dumps({'run_id': run_id, 'status': 'upload_pending',
                                                           'workload_status': 'completed'}))
            snapshot = {'schema_version': 1, 'session_id': 'fixture-session', 'state': 'stopped',
                        'incomplete': True, 'in_flight_uploads': 1, 'counters': {
                            'log.upload_end.observations': 1,
                            'log.upload_end.request_body_bytes': 120,
                            'log.upload_end.request_body_bytes.samples': 1,
                            'log.upload_end.response_body_bytes': 20,
                            'log.upload_end.response_body_bytes.samples': 1}}
            (root / 'sdk_diagnostics.json').write_text(json.dumps({
                'schema_version': 1, 'run_id': run_id, 'summary': snapshot, 'duration_ms': 1000}))
            event = {'run_id': run_id, 'scenario': 'sdk_light', 'case_id': 'sdk_light.r1',
                     'phase': 'complete', 'measurement_phase': 'measured', 'repetition': 1}
            (root / 'stress.jsonl').write_text(json.dumps(event) + '\n')
            (root / 'resource_samples.jsonl').write_text(json.dumps({
                'run_id': run_id, 'phase': 'measured', 'sample_interval_ms': 1000,
                'memory_pss_kb': 2048}) + '\n')
            expected = load_sdk_traffic(root, [event])
            report = generate(root)
            html = (root / 'report.html').read_text()
            self.assertEqual(report['sdk_traffic'], expected)
            self.assertEqual(report['duration_statistics'][0]['case_id'], 'sdk_light.r1')
            self.assertEqual(report['duration_statistics'][0]['repetition'], 1)
            self.assertIn('Total network and SDK HTTP body traffic', html)
            self.assertIn('Network bandwidth comparison', html)
            self.assertIn('Android PSS', html)
            self.assertIn('2,097,152 bytes (2 MiB)', html)
            self.assertNotIn('≥ 140.00 B', html)
            self.assertNotIn('Direction and channel details', html)
            self.assertEqual(report['status_dimensions']['delivery'], 'pending')

    def test_android_shared_cli_uses_per_case_targets_and_portable_throughput(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_id = 'android-mixed-targets'
            (root / 'run.json').write_text(json.dumps({
                'run_id': run_id, 'platform': 'android', 'synthetic': True,
                'config': {'scenario': 'full', 'baseline_rate_per_second': 20,
                           'light_rate_per_second': 20, 'medium_rate_per_second': 80}}))
            (root / 'summary.json').write_text(json.dumps({'run_id': run_id, 'status': 'completed'}))
            events = [
                {'run_id': run_id, 'scenario': 'baseline', 'phase': 'complete',
                 'case_id': 'baseline.r1', 'repetition': 1, 'sample_completed_count': 10,
                 'value': 20, 'duration_ms': 1000, 'completed_rate_per_second': 999},
                {'run_id': run_id, 'scenario': 'sdk_medium', 'phase': 'complete',
                 'case_id': 'sdk_medium.r1', 'repetition': 1, 'sample_completed_count': 64,
                 'value': 80, 'duration_ms': 4000, 'completed_rate_per_second': 999},
            ]
            (root / 'stress.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in events))
            command = [sys.executable, str(Path(__file__).with_name('generate_report.py')), str(root)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((root / 'report_summary.json').read_text())
            provenance = report['throughput_provenance']
            self.assertEqual([row['actual_rate_per_second'] for row in provenance], [10, 16])
            self.assertEqual([row['throughput_ratio'] for row in provenance], [0.5, 0.2])
            self.assertEqual([row['count_source'] for row in provenance],
                             ['sample_completed_count', 'sample_completed_count'])
            rendered = (root / 'report.html').read_text()
            self.assertIn('Per-case throughput provenance', rendered)
            self.assertIn('baseline · 20 sample/s', rendered)
            self.assertIn('sdk_medium · 80 sample/s', rendered)
            self.assertEqual(re.findall(r'<section class="report-section" id="section-([a-z]+)">', rendered),
                             [key for key, _, _ in SECTIONS])
            baseline = root / 'baseline'
            baseline.mkdir()
            (baseline / 'run.json').write_text(json.dumps({
                'run_id': 'android-baseline', 'platform': 'android', 'scenario': 'baseline',
                'config': {'scenario': 'baseline', 'baseline_rate_per_second': 20}}))
            (baseline / 'summary.json').write_text(json.dumps({
                'run_id': 'android-baseline', 'status': 'completed'}))
            compared = subprocess.run([*command, '--baseline', str(baseline)], capture_output=True, text=True)
            self.assertEqual(compared.returncode, 0, compared.stderr)
            self.assertFalse(json.loads((root / 'report_summary.json').read_text())['comparison']['eligible'])

    def test_sensitive_config_redaction(self):
        self.assertEqual(redact({'clientToken': 'secret', 'dataway_url': 'private', 'client_token_present': True,
                                 'http_response_body_bytes': 123}),
                         {'clientToken': '[redacted]', 'dataway_url': '[redacted]', 'client_token_present': True,
                         'http_response_body_bytes': 123})

    def test_compatibility_report_preserves_scope_and_observations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': 'ui', 'platform': 'ios', 'run_kind': 'compatibility', 'performance_eligible': False}))
            (root / 'summary.json').write_text(json.dumps({'run_id': 'ui', 'status': 'completed', 'acceptance_status': 'pending'}))
            (root / 'compatibility.jsonl').write_text(json.dumps({'run_id': 'ui', 'case_id': 'webview.bridge', 'status': 'passed',
                'reason': 'Invocation only', 'details': {'bridge_present': True, 'invoked': True, 'clientToken': 'do-not-export'}}) + '\n')
            generate(root)
            text = (root / 'report.html').read_text()
            self.assertIn('SDK Compatibility Evidence', text)
            self.assertIn('Workload and report validity', text)
            self.assertIn('Workload evaluation evidence is unavailable', text)
            self.assertEqual(json.loads((root / 'report_summary.json').read_text())['report_status']['verdict'], 'inconclusive')
            self.assertIn('bridge_present', text)
            self.assertIn('not acceptance passed', text)
            self.assertEqual(text.count('N/A — no applicable or verified data.'), 2)
            self.assertNotIn('do-not-export', text)
            self.assertNotIn('Throughput and API latency', text)
            self.assertNotIn('Measured resource statistics', text)

    def test_log_only_pair_does_not_require_an_unused_http_fixture(self):
        baseline = {'run': {'run_id': 'baseline', 'scenario': 'baseline', 'platform': 'ios', 'native_platform': 'ios',
                           'device': {'model': 'fixture'}, 'build_type': 'release', 'build_identity': 'fixture', 'sdk_version': 'fixture',
                           'environment': {'thermal_state': 0, 'low_power_mode': False}, 'measurement_contract': CONTRACT, 'cache_isolation': 'fresh_install',
                           'requested_config': {'measurement': {'sample_interval_ms': 1000}},
                           'config': {'rate_per_second': 20, 'thread_count': 2, 'duration_seconds': 60,
                                      'enable_log': True, 'enable_rum': False, 'enable_trace': False}},
                    'summary': {'status': 'completed'}, 'resource_samples': []}
        current = copy.deepcopy(baseline); current['run']['run_id'] = 'sdk'; current['run']['scenario'] = 'sdk_light'
        self.assertTrue(comparison(current, baseline)['eligible'])
        current['run']['config']['enable_rum'] = True; baseline['run']['config']['enable_rum'] = True
        result = comparison(current, baseline)
        self.assertFalse(result['eligible']); self.assertIn('HTTP workload identity not recorded', result['reasons'])
        current['run']['config']['enable_rum'] = False; baseline['run']['config']['enable_rum'] = False
        current['run']['requested_config']['measurement']['sample_interval_ms'] = 5000
        self.assertIn('Different or missing measurement sample interval', comparison(current, baseline)['reasons'])


if __name__ == '__main__':
    unittest.main()
