"""Same-input model checks across single, grouped, Word and specialized reports."""
import json
import unittest

from generate_ios_network_report import generate as generate_network
from generate_matrix_report import summarize, render
from generate_report import comparison, generate, load_run
from generate_word_report import build_analysis
import test_matrix_report as matrix_fixtures


class ReportEntryParityTests(unittest.TestCase):
    def test_android_sample_timing_mismatch_rejects_comparison_in_all_reports(self):
        baseline = self.run_fixture('android', 'timing-base')
        current = self.run_fixture('android', 'timing-sdk', baseline='timing-base')
        for path, enabled in [(baseline, False), (current, True)]:
            run = json.loads((path / 'run.json').read_text())
            run['config']['android_diagnostics'] = {'sample_timings': enabled}
            (path / 'run.json').write_text(json.dumps(run))
        reason = 'Different Android diagnostic sample timing flag'
        single = comparison(load_run(current), load_run(baseline))
        self.assertFalse(single['eligible'])
        self.assertIn(reason, single['reasons'])
        grouped, word = summarize([baseline, current]), build_analysis([baseline, current])
        self.assertEqual(grouped['runs'], word['runs'])
        pair = next(run['pair'] for run in grouped['runs'] if run['run_id'] == 'timing-sdk')
        self.assertFalse(pair['eligible'])
        self.assertIn(reason, pair['reasons'])

    def test_timed_ios_cpu_window_peaks_agree_without_rewriting_raw_samples(self):
        path = self.run_fixture('ios', 'cpu-boundary')
        rows = [{'run_id': path.name, 'phase': 'measured', 'elapsed_ms': end,
                 'sample_interval_ms': dt, 'cpu_process_pct_total': value,
                 'cpu_process_pct_single_core': value * 10}
                for end, dt, value in ((10995, 995, 5), (11995, 1000, 10), (12005, 10, 1000))]
        raw = ''.join(json.dumps(row) + '\n' for row in rows)
        (path / 'resource_samples.jsonl').write_text(raw)
        single, grouped, word = generate(path), summarize([path]), build_analysis([path])
        cpu = single['resource_statistics']['cpu_process_pct_total']
        self.assertAlmostEqual(cpu['max'], 14.95)
        self.assertEqual(grouped['runs'][0]['metrics']['cpu_process_pct_total_max'], cpu['max'])
        self.assertEqual(word['groups'][0]['metrics']['cpu_process_pct_total_max']['median'], cpu['max'])
        self.assertEqual(grouped['runs'][0]['resource_peak_provenance'],
                         word['runs'][0]['resource_peak_provenance'])
        self.assertEqual(cpu['raw_interval_max'], 1000)
        self.assertEqual((path / 'resource_samples.jsonl').read_text(), raw)

    def setUp(self):
        self.fixtures = matrix_fixtures.MatrixReportTests()
        self.fixtures.setUp()

    def tearDown(self):
        self.fixtures.tearDown()

    def run_fixture(self, platform, name, *, pending=False, invalid=False, missing_cpu=False,
                    baseline=None, cpu=10, compatibility_failed=False):
        def configure(run):
            run['platform'] = platform
            run['native_platform'] = 'android' if platform == 'android' else 'ios'
            run['evidence_kind'] = 'synthetic_report_fixture'
            if platform == 'android':
                run['config'].update(scenario='baseline', baseline_rate_per_second=20)

        path = self.fixtures.run_fixture(name, cpu=cpu, baseline=baseline, changes=configure)
        sample = json.loads((path / 'resource_samples.jsonl').read_text())
        sample['memory_resident_bytes'] = 3 * 1048576
        if platform == 'android':
            sample['memory_pss_kb'] = 2048
        if missing_cpu:
            sample.pop('cpu_process_pct_total')
        (path / 'resource_samples.jsonl').write_text(json.dumps(sample) + '\n')
        if platform == 'android' and baseline:
            run = json.loads((path / 'run.json').read_text())
            run['config'].update(scenario='sdk_light', light_rate_per_second=20)
            (path / 'run.json').write_text(json.dumps(run))
        if pending:
            (path / 'summary.json').write_text(json.dumps({
                'run_id': name, 'status': 'upload_pending',
                'workload_status': 'completed', 'delivery_status': 'pending'}))
        if invalid:
            event = json.loads((path / 'stress.jsonl').read_text())
            event['duration_ms'] = 500
            (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
        if compatibility_failed:
            (path / 'compatibility.jsonl').write_text(json.dumps({
                'run_id': name, 'case_id': 'fixture.probe', 'status': 'failed'}) + '\n')
        return path

    def test_status_and_metric_facts_agree_for_native_and_framework_runs(self):
        for platform in ('android', 'ios', 'cocos'):
            for variant in ('valid', 'pending', 'invalid', 'missing_cpu'):
                with self.subTest(platform=platform, variant=variant):
                    path = self.run_fixture(platform, f'{platform}-{variant}',
                                            pending=variant == 'pending',
                                            invalid=variant == 'invalid',
                                            missing_cpu=variant == 'missing_cpu')
                    single = generate(path)
                    grouped = summarize([path], allowed_platforms=('android', 'ios', 'cocos'))
                    word = build_analysis([path])
                    row = (grouped['runs'] or grouped['excluded'])[0]
                    self.assertEqual(single['status_dimensions'], row['status_dimensions'])
                    self.assertEqual(grouped['report_status'], word['report_status'])
                    if variant == 'invalid':
                        self.assertEqual(single['status_dimensions']['measurement'], 'invalid')
                        self.assertFalse(grouped['runs'])
                    else:
                        self.assertEqual(grouped['groups'][0]['valid_repetitions'], 1)
                        expected = single['resource_statistics']['cpu_process_pct_total']['avg']
                        self.assertEqual(row['metrics']['cpu_process_pct_total'], expected)
                        self.assertEqual(word['groups'][0]['metrics']['cpu_process_pct_total']['median'], expected)
                        self.assertEqual(row['metrics']['actual_rate_per_second'],
                                         single['throughput_provenance'][0]['actual_rate_per_second'])
                        self.assertEqual(row['metrics']['actual_rate_per_second'], 20)
                        self.assertEqual(row['throughput_provenance']['count_source'],
                                         single['throughput_provenance'][0]['count_source'])
                        for metric in ('memory_resident_bytes',
                                       'memory_pss_kb' if platform == 'android' else 'memory_phys_footprint_bytes'):
                            self.assertEqual(row['metrics'][metric],
                                             single['resource_statistics'][metric]['avg'])
                            self.assertEqual(row['metric_coverage_ms'][metric],
                                             single['resource_statistics'][metric]['coverage_ms'])
                        if platform == 'android':
                            self.assertEqual(row['metrics']['memory_pss_kb'], 2048)
                            self.assertEqual(row['metrics']['memory_resident_bytes'], 3 * 1048576)
                        if variant == 'missing_cpu':
                            self.assertIsNone(expected)

    def test_network_report_preserves_grouped_invalid_status(self):
        path = self.run_fixture('ios', 'ios-network-invalid', invalid=True)
        matrix = self.fixtures.root / 'network-matrix.json'
        matrix.write_text(json.dumps({'cases': [{'run_dir': str(path)}]}))
        output = self.fixtures.root / 'network-output'
        generate_network(matrix, output, lang='en')
        grouped = summarize([path])
        network = json.loads((output / 'network_summary.json').read_text())
        self.assertEqual(network['status_dimensions_by_run'][path.name],
                         grouped['excluded'][0]['status_dimensions'])
        self.assertEqual(network['report_status'], grouped['report_status'])
        self.assertEqual(network['status_dimensions_by_run'][path.name]['measurement'], 'invalid')

    def test_successful_upload_and_recovery_are_shared_without_rewriting_history(self):
        from test_upload_settlement_v4 import boundary
        for recovery in (False, True):
            with self.subTest(recovery=recovery):
                path = self.run_fixture('android', 'settled-' + str(recovery), baseline='sdk-off')
                completed = boundary()
                completed['run_id'] = path.name
                completed['queue_snapshot']['upload_success_count'] = 441
                summary = {'run_id': path.name, 'status': 'completed', 'workload_status': 'completed',
                           'delivery_status': 'unknown', 'measurement_status': 'exploratory',
                           'verdict': 'inconclusive', 'upload_completion': completed}
                if recovery:
                    attempt = {'run_id': path.name, 'attempt_id': 'recovery-1', 'status': 'completed',
                               'identity_verified': True, 'config_verified': True,
                               'storage_owner_verified': True, 'upload_completion': completed}
                    (path / 'upload-recovery.jsonl').write_text(json.dumps(attempt) + '\n')
                    summary.update(status='upload_pending', delivery_status='pending',
                                   upload_completion={'version': 4, 'run_id': path.name, 'status': 'timeout'})
                raw = json.dumps(summary)
                (path / 'summary.json').write_text(raw)
                single = generate(path, lang='zh')
                grouped = summarize([path], allowed_platforms=('android', 'ios', 'cocos'))
                word = build_analysis([path])
                dimensions = single['status_dimensions']
                self.assertEqual(dimensions['delivery'], 'confirmed')
                self.assertEqual(dimensions['verdict'], 'inconclusive')
                self.assertEqual(grouped['runs'][0]['status_dimensions'], dimensions)
                self.assertEqual(word['runs'][0]['status_dimensions'], dimensions)
                self.assertEqual(word['report_status']['delivery'], 'confirmed')
                html = render(grouped, [path], lang='zh')
                for content in (html, (path / 'report.html').read_text()):
                    self.assertIn('上传正常', content)
                    self.assertIn('本测试不要求后端入库回执', content)
                self.assertIn('初次上传排空', html)
                self.assertIn('后续恢复', html)
                if not recovery:
                    self.assertIn('未执行恢复', html)
                else:
                    self.assertEqual(load_run(path)['summary']['upload_completion']['status'], 'timeout')
                    attempt['identity_verified'] = False
                    (path / 'upload-recovery.jsonl').write_text(json.dumps(attempt) + '\n')
                    self.assertEqual(generate(path)['status_dimensions']['delivery'], 'pending')
                self.assertEqual((path / 'summary.json').read_text(), raw)

    def test_recovery_cannot_hide_original_or_prior_attempt_transport_loss(self):
        from test_upload_settlement_v4 import boundary
        for field in ('discard_count', 'upload_rejected_count', 'http_400_count'):
            for loss_scope in ('original', 'prior_attempt'):
                with self.subTest(field=field, loss_scope=loss_scope):
                    path = self.run_fixture('android', field + '-' + loss_scope, baseline='sdk-off')
                    completed = boundary()
                    completed['run_id'] = path.name
                    completed['queue_snapshot']['upload_success_count'] = 441
                    attempt = {'run_id': path.name, 'attempt_id': 'settled', 'status': 'completed',
                               'identity_verified': True, 'config_verified': True,
                               'storage_owner_verified': True, 'upload_completion': completed}
                    failed = json.loads(json.dumps(completed))
                    failed.update(status='failed', next_round_blocked=True)
                    failed['queue_snapshot'][field] = 1
                    original = {'version': 4, 'run_id': path.name, 'status': 'timeout'}
                    attempts = []
                    if loss_scope == 'original':
                        original = failed
                    else:
                        attempts.append({**attempt, 'attempt_id': 'lost', 'status': 'failed',
                                         'upload_completion': failed})
                    attempts.append(attempt)
                    (path / 'upload-recovery.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in attempts))
                    raw = json.dumps({'run_id': path.name, 'status': 'upload_pending',
                                      'workload_status': 'completed', 'measurement_status': 'exploratory',
                                      'delivery_status': 'unknown', 'upload_completion': original})
                    (path / 'summary.json').write_text(raw)
                    single = generate(path)
                    grouped = summarize([path])
                    word = build_analysis([path])
                    self.assertEqual(single['status_dimensions']['delivery'], 'unknown')
                    self.assertTrue(single['status_dimensions']['delivery_evidence_reasons'])
                    self.assertEqual(grouped['runs'][0]['status_dimensions'], single['status_dimensions'])
                    self.assertEqual(word['runs'][0]['status_dimensions'], single['status_dimensions'])
                    self.assertEqual((path / 'summary.json').read_text(), raw)

    def test_matched_pair_and_repetitions_use_the_same_raw_values(self):
        baseline = self.run_fixture('ios', 'ios-off', cpu=10)
        current = self.run_fixture('ios', 'ios-on', baseline='ios-off', cpu=14)
        other = self.run_fixture('ios', 'ios-on-2', baseline='ios-off', cpu=18)
        # The second SDK run shares a baseline, so the median is exploratory;
        # it does not create a second independent baseline.
        single = generate(current, baseline)
        grouped = summarize([baseline, current, other])
        word = build_analysis([baseline, current, other])
        by_id = {row['run_id']: row for row in grouped['runs']}
        self.assertEqual(single['comparison']['eligible'], by_id['ios-on']['pair']['eligible'])
        self.assertEqual(single['comparison']['baseline_run_id'], by_id['ios-on']['pair']['baseline_run_id'])
        self.assertEqual(single['comparison']['deltas']['cpu_process_pct_total']['absolute'],
                         by_id['ios-on']['pair']['metrics']['cpu_process_pct_total_delta'])
        sdk_group = next(group for group in grouped['groups'] if group['conditions']['scenario'] == 'sdk_light')
        word_group = next(group for group in word['groups'] if group['conditions']['scenario'] == 'sdk_light')
        self.assertEqual(sdk_group['metrics']['cpu_process_pct_total'],
                         {'median': 16, 'min': 14, 'max': 18, 'count': 2})
        self.assertEqual(word_group['metrics'], sdk_group['metrics'])
        self.assertEqual(sdk_group['independent_baselines'], 1)

        mismatched = self.run_fixture('ios', 'ios-mismatched', baseline='ios-off', cpu=20)
        recorded = json.loads((mismatched / 'run.json').read_text())
        recorded['config']['rate_per_second'] = 80
        (mismatched / 'run.json').write_text(json.dumps(recorded))
        single_bad = generate(mismatched, baseline)['comparison']
        grouped_bad = summarize([baseline, mismatched])
        pair_bad = next(row['pair'] for row in grouped_bad['runs'] if row['run_id'] == 'ios-mismatched')
        self.assertFalse(single_bad['eligible'])
        self.assertEqual(single_bad['reasons'], pair_bad['reasons'])
        self.assertEqual(single_bad['deltas'], {})

    def test_compatibility_failure_invalidates_all_applicable_models(self):
        path = self.run_fixture('cocos', 'cocos-compat-failed', compatibility_failed=True)
        single = generate(path)
        grouped = summarize([path])
        word = build_analysis([path])
        self.assertEqual(single['status_dimensions']['measurement'], 'invalid')
        self.assertEqual(single['status_dimensions'], grouped['excluded'][0]['status_dimensions'])
        self.assertEqual(single['status_dimensions'], word['excluded'][0]['status_dimensions'])


if __name__ == '__main__':
    unittest.main()
