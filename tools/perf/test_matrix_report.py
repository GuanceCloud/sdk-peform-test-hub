import copy
import json
import re
from pathlib import Path
import tempfile
import unittest
from test_svg_charts import large_panels
from unittest.mock import patch

from generate_matrix_report import ios_comparison_panels, ios_network_comparison, ios_network_observations, ios_overhead_charts, ios_resource_observations, ios_scenario_charts, ios_scenario_panels, render, replay_state, replay_statistics, stress_evidence_table, summarize
from ios_report_presentation import scenario_rows
from test_measurement_contract import CONTRACT


class MatrixReportTests(unittest.TestCase):
    def test_chart_order_uses_eligible_pairs_without_changing_ids_or_unpaired_order(self):
        from generate_matrix_report import comparison_group_order, comparison_bar_group_labels, comparison_baseline_indices, traffic_repetition_groups
        groups = [{'group_id': str(index), 'conditions': {'scenario': scenario}, 'run_ids': [str(index)]}
                  for index, scenario in enumerate(('baseline', 'baseline', 'baseline',
                                                    'sdk_light', 'sdk_light', 'sdk_medium'), 1)]
        runs = [{'run_id': str(index), 'group_id': str(index)} for index in range(1, 7)]
        summary = {'groups': groups, 'runs': runs}
        self.assertEqual(comparison_group_order(summary), groups)
        self.assertEqual(comparison_bar_group_labels(summary), {})
        for run, baseline in zip(runs[3:], ('2', '1', '3')):
            run['pair'] = {'eligible': True, 'baseline_run_id': baseline}
        original = copy.deepcopy(summary)
        ordered = comparison_group_order(summary)
        self.assertEqual([group['group_id'] for group in ordered], ['2', '4', '1', '5', '3', '6'])
        self.assertEqual(comparison_baseline_indices(summary, ordered), [None, 0, None, 2, None, 4])
        self.assertEqual(comparison_baseline_indices(summary, [groups[3], None]), [None, None])
        self.assertEqual([group['label'].split()[0] for group in traffic_repetition_groups(groups, ordered)],
                         ['C2', 'C4', 'C1', 'C5', 'C3', 'C6'])
        self.assertEqual(comparison_bar_group_labels(summary), {
            'C1 baseline': 'C1 baseline', 'C2 baseline': 'C2 baseline', 'C3 baseline': 'C3 baseline',
            'C4 sdk_light': 'C2 baseline', 'C5 sdk_light': 'C1 baseline', 'C6 sdk_medium': 'C3 baseline'})
        self.assertEqual(summary, original)
        runs[3]['pair']['eligible'] = False
        self.assertEqual(comparison_group_order(summary)[0], groups[1])
        self.assertNotIn('C4 sdk_light', comparison_bar_group_labels(summary))
        summary['runs'].append({'run_id': 'repeat-6', 'group_id': '6',
                                'pair': {'eligible': True, 'baseline_run_id': '1'}})
        self.assertNotIn('C6 sdk_medium', comparison_bar_group_labels(summary))
        self.assertIsNone(comparison_baseline_indices(summary, groups)[5])

    def test_verdict_diagnostics_preserve_sources_and_strict_pair_reasons(self):
        from report_presentation import status_cards, verdict_diagnostics
        paths = [self.run_fixture('diagnostic-base'),
                 self.run_fixture('diagnostic-sdk', baseline='diagnostic-base')]
        result = summarize(paths, assessment_scope='engineering')
        original = copy.deepcopy(result)
        rows = verdict_diagnostics(result)
        self.assertTrue(any(row['source'].endswith('report_status.threshold_version')
                            and 'No versioned' in row['evidence'] for row in rows))
        strict = next(row for row in rows if row['scope'] == 'diagnostic-sdk'
                      and row['source'].endswith('pair.strict_reasons'))
        for reason in result['runs'][1]['pair']['strict_reasons']:
            self.assertIn(reason, strict['evidence'])
        for lang, heading in [('en', 'Verdict diagnostics'), ('zh', '结论诊断')]:
            rendered = render(result, paths, lang)
            visible = rendered.split('<script', 1)[0]
            self.assertIn(heading, visible)
            self.assertIn('runs[].pair.strict_reasons', visible)
            self.assertIn('diagnostic-sdk', visible)
        self.assertEqual(result, original)
        cards = status_cards({'verdict': 'inconclusive',
                              'sources': {'verdict': 'summary.verdict<script>'}})
        self.assertIn('summary.verdict&lt;script&gt;', cards)
        self.assertIn('Diagnostic source not recorded', cards)

    def test_stress_evidence_distinguishes_event_values_and_measurement_phases(self):
        rows = [
            {'source_run': 'baseline', 'phase': 'start', 'measurement_phase': 'warmup',
             'metric': 'scenario.started', 'value': 1},
            {'source_run': 'baseline', 'phase': 'produce', 'measurement_phase': 'measured',
             'metric': 'scenario.sample.generated', 'value': 21, 'log_count': 0},
            {'source_run': 'baseline', 'phase': 'warmup_complete', 'measurement_phase': 'warmup',
             'sample_count': 200, 'sample_duration_p95_ns': 1234},
            {'source_run': 'baseline', 'phase': 'complete', 'measurement_phase': 'measured',
             'sample_count': 1200, 'sample_duration_p95_ns': 5678, 'sdk_api_duration_p95_ns': None},
        ]
        original = copy.deepcopy(rows)
        html = stress_evidence_table(rows)
        measured = html.split('<h4>Measured completion records</h4>', 1)[1].split('<details>', 1)[0]
        self.assertIn('<td>1200</td>', measured)
        self.assertIn('<td>5678</td>', measured)
        self.assertNotIn('<td>1234</td>', measured)
        self.assertNotIn('scenario.started', measured)
        all_events = html.split('All stress events in source order</summary>', 1)[1]
        self.assertIn('<th>Event value</th><th>Samples</th>', all_events)
        self.assertIn('<td>scenario.started</td><td>1</td><td>N/A</td>', all_events)
        self.assertIn('<td>scenario.sample.generated</td><td>21</td><td>N/A</td><td>0</td>', all_events)
        self.assertIn('SDK-off baselines have no SDK call-group duration', html)
        self.assertEqual(rows, original)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def run_fixture(self, identifier, cpu=10, baseline=None, fps=60, changes=None, resource_duration=1000):
        # Synthetic files live only in a temporary directory; no SDK execution.
        run = {'measurement_contract': copy.deepcopy(CONTRACT), 'build_identity': 'fixture-binary', 'run_id': identifier, 'platform': 'cocos', 'native_platform': 'ios',
               'scenario': 'sdk_light' if baseline else 'baseline', 'baseline_run_id': baseline,
               'device': {'model': 'unit-test-only', 'simulator': True}, 'build_type': 'release',
               'sdk_version': 'fixture', 'session_replay_version': 'fixture', 'creator_version': '3.8.8',
               'http_workload_id': 'synthetic-fixed', 'cache_isolation': 'fresh_install',
               'environment': {'thermal_state': 0, 'low_power_mode': False},
               'engine': {'target_fps': 60, 'quality': 'medium'},
               'config': {'rate_per_second': 20, 'duration_seconds': 1, 'thread_count': 1,
                          'enable_log': True, 'enable_rum': True, 'enable_trace': True},
               'requested_config': {'measurement': {'sample_interval_ms': 1000}, 'replay_enabled': True,
                                    'engine': {'target_fps': 60, 'quality': 'medium'},
                                    'sdk_config': {'replay': {'captureFps': 1, 'imagePolicy': {'quality': 'medium'}}}}}
        if changes:
            changes(run)
        directory = self.root / identifier; directory.mkdir()
        (directory / 'run.json').write_text(json.dumps(run))
        (directory / 'summary.json').write_text(json.dumps({'run_id': identifier, 'status': 'completed'}))
        artifacts = {
            'stress': [{'run_id': identifier, 'scenario': run['scenario'], 'phase': 'complete', 'value': 20, 'duration_ms': 1000}],
            'resource_samples': [{'run_id': identifier, 'phase': 'measured', 'sample_interval_ms': resource_duration,
                                  'cpu_process_pct_total': cpu, 'memory_phys_footprint_bytes': 1048576}],
            'frame_samples': [{'run_id': identifier, 'phase': 'measured', 'source': 'synthetic-update',
                               'frame_count': fps, 'foreground_duration_ms': 1000, 'frame_times_ms': [1000/fps]*fps}],
        }
        for name, rows in artifacts.items():
            (directory / (name+'.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in rows))
        return directory

    def test_creator2_retained_diagnostics_validate_workload_reports_without_strict_acceptance(self):
        from generate_word_report import build_analysis
        paths = []
        for index in range(3):
            identifier, launch_id = f'creator2-{index}', f'launch-{index}'
            def configure(run):
                run.update(native_platform='android', creator_version='2.4.9',
                           build_identity='cocos2-source-sha256:' + 'a' * 64,
                           host_launch_id=launch_id, cache_isolation='preserved_storage',
                           isolation_evidence={'version': 1, 'launch_id': launch_id, 'process_id': None},
                           process_boundary={'version': 1, 'launch_id': launch_id,
                                             'policy': 'settled_preserved_process_v1', 'history_settled': True})
                run['device'].update(simulator=None)
                run['config']['duration_seconds'] = 60
            original = self.run_fixture(identifier, changes=configure)
            path = self.root / launch_id / 'runs' / identifier
            path.parent.mkdir(parents=True)
            original.rename(path)
            (path.parent.parent / 'launch.json').write_text(json.dumps({
                'launch_id': launch_id, 'framework': 'cocos', 'platform': 'android',
                'native_platform': 'android', 'target': 'device', 'mode': 'single',
                'scenario': 'baseline', 'process_boundary': {'launch_id': launch_id}, 'run_dir': str(path)}))
            (path / 'sdk_diagnostics.json').write_text(json.dumps({
                'schema_version': 1, 'run_id': identifier, 'summary': {
                    'schema_version': 1, 'platform': 'android', 'process_scope': 'caller_process',
                    'process_id': 123 + index}}))
            (path / 'summary.json').write_text(json.dumps({
                'run_id': identifier, 'status': 'completed', 'workload_status': 'completed',
                'measurement_status': 'exploratory', 'delivery_status': 'not_required'}))
            event = json.loads((path / 'stress.jsonl').read_text())
            event.update(duration_ms=60000, sample_completed_count=1200)
            (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
            resources = json.loads((path / 'resource_samples.jsonl').read_text())
            resources.update(sample_interval_ms=60000, memory_pss_kb=2048)
            (path / 'resource_samples.jsonl').write_text(json.dumps(resources) + '\n')
            frames = json.loads((path / 'frame_samples.jsonl').read_text())
            frames.update(frame_count=3600, foreground_duration_ms=60000)
            (path / 'frame_samples.jsonl').write_text(json.dumps(frames) + '\n')
            paths.append(path)
        raw_files = {file: file.read_bytes() for path in paths for file in path.iterdir() if file.is_file()}
        result = summarize(paths, acceptance_policy='default')
        self.assertTrue(result['acceptance_input']['target']['recorded_device_execution'])
        self.assertIsNone(result['acceptance_input']['target']['synthetic'])
        self.assertIsNone(result['acceptance_input']['target']['isolation'])
        self.assertEqual(result['assessment']['validity_verdict'], 'pass')
        self.assertEqual(result['assessment']['load_verdict'], 'pass')
        self.assertEqual(result['report_status']['verdict'], 'inconclusive')
        self.assertTrue(all(row['execution_provenance']['build_identity_scope'] == 'creator2_source'
                            for row in result['runs']))
        self.assertIn('已达到目标负载，报告数据有效', render(result, paths, 'zh'))
        word = build_analysis(paths, acceptance_policy='default')
        self.assertEqual(word['report_status'], result['report_status'])
        self.assertEqual(word['assessment'], result['assessment'])
        self.assertEqual({file: file.read_bytes() for file in raw_files}, raw_files)

    def test_different_contracts_and_duration_scopes_form_separate_groups(self):
        a = self.run_fixture('a')
        b = self.run_fixture('b')
        c = self.run_fixture('c', changes=lambda run: run.pop('measurement_contract'))
        for path, scope in ((a, 'adapter_groups'), (b, 'whole_sample')):
            row = json.loads((path / 'stress.jsonl').read_text())
            row.update(measurement_contract_version=1, sdk_api_duration_scope=scope,
                       sdk_api_duration_quantile_method='nearest_rank', sdk_api_duration_p95_ns=1000)
            (path / 'stress.jsonl').write_text(json.dumps(row) + '\n')
        result = summarize([a, b, c])
        self.assertEqual(len(result['groups']), 3)
        self.assertTrue(all(group['valid_repetitions'] == 1 for group in result['groups']))
        self.assertIn('Median/min/max of per-run values', result['statistic_scope'])

    def test_repetitions_are_medians_of_per_run_values(self):
        paths = [self.run_fixture(str(index), cpu=value) for index, value in enumerate((1, 9, 3))]
        result = summarize(paths); group = result['groups'][0]
        self.assertEqual(group['valid_repetitions'], 3)
        self.assertEqual(group['metrics']['cpu_process_pct_total'], {'median': 3, 'min': 1, 'max': 9, 'count': 3})
        self.assertEqual(group['status'], 'functional_only')
        self.assertIsNone(result['recommendation'])
        self.assertEqual(result['report_status']['verdict'], 'inconclusive')
        self.assertIn('No versioned acceptance thresholds configured', result['report_status']['reasons'])
        planned = summarize(paths, planned_excluded=[{'path': 'matrix.json', 'reason': 'No run output'}])
        self.assertEqual(planned['report_status']['planned_count'], 4)
        self.assertEqual(planned['report_status']['excluded_count'], 1)
        self.assertEqual(planned['report_status']['measurement'], 'invalid')

    def test_chinese_matrix_headings_are_present_without_javascript(self):
        path = self.run_fixture('zh-matrix')
        (path / 'sdk_transport_receipts.jsonl').write_text(json.dumps({
            'run_id': 'zh-matrix', 'response_status': 200, 'response_sent': True,
            'performance_events': [{'run_id': 'zh-matrix', 'phase': 'measured',
                                    'measurement': 'log', 'producer': 0, 'index': 1}]}) + '\n')
        summary = summarize([path])
        visible = render(summary, lang='zh').split('<script', 1)[0]
        self.assertIn('<h2>汇总</h2>', visible)
        self.assertIn('<h3>各运行状态维度</h3>', visible)
        self.assertNotIn('sdk_transport', summary['runs'][0])
        self.assertNotIn('SDK 传输回执', visible)
        self.assertIn('<h4>进程 CPU：全核与单核口径</h4>', visible)
        self.assertNotIn('<h3>SDK Transport Receipts</h3>', visible)

    def test_android_matrix_reads_inner_log_and_marks_missing_file(self):
        def android(run):
            run.update(platform='android', native_platform='android')

        present = self.run_fixture('android-log', changes=android)
        missing = self.run_fixture('android-missing', changes=android)
        (present / 'sdk-inner.log').write_text('Sync Poll Ready\nSync Success\n')
        summary = summarize([present, missing])
        html = render(summary, [present, missing], lang='zh').split('<script', 1)[0]
        section = html.split('<h3>SDK 内部日志信号</h3>', 1)[1].split('</section>', 1)[0]
        self.assertIn('android-log', section)
        self.assertIn('>同步轮询就绪</td>', section)
        self.assertIn('>同步上传成功</td>', section)
        self.assertIn('>文件缺失</td>', section)
        self.assertIn('android-missing', section)
        self.assertNotIn('当前适配器未记录 Android 式结构化', section)

    def test_environment_cards_keep_long_identity_readable_and_complete(self):
        digest = 'sha256:' + 'a' * 64
        path = self.run_fixture('environment', changes=lambda run: run.update(
            build_identity=digest,
            device={'model': 'Example <device>', 'release': '12', 'api_level': 31,
                    'abi': 'arm64-v8a', 'simulator': True, 'cpu_core_count': 2}))
        report = render(summarize([path]), lang='zh')
        environment = report.split('id="section-environment"', 1)[1].split('</section>', 1)[0]
        self.assertIn('class="environment-card"', environment)
        self.assertIn('>设备完整信息</summary>', environment)
        self.assertIn('<h4>构建标识</h4><p><code>' + digest + '</code></p>', environment)
        self.assertIn('Example &lt;device&gt;', environment)
        self.assertIn('>模拟器</span>', environment)
        self.assertIn(digest, environment)
        self.assertNotIn('>完整构建标识</summary>', environment)
        self.assertNotIn('sha256:' + 'a' * 16 + '…', environment)
        self.assertNotIn('<th>Device</th>', environment)

    def test_report_omits_unexecuted_and_excluded_manifest_entries(self):
        completed = self.run_fixture('completed')
        summary = summarize([completed], planned_excluded=[
            {'matrix_case_id': 'future-case', 'path': 'future-case', 'case_status': 'pending'},
            {'matrix_case_id': 'failed-case', 'path': 'failed-case', 'case_status': 'failed',
             'reason': 'No run output'},
        ])
        self.assertEqual(len(summary['pending']), 1)
        self.assertEqual(len(summary['excluded']), 1)
        html = render(summary, [completed], lang='zh').split('<script', 1)[0]
        for phrase in ('待执行计划用例', '排除 / 不可用运行', 'future-case', 'failed-case'):
            self.assertNotIn(phrase, html)

    def test_plan_only_cannot_render_comparison_report(self):
        summary = summarize([], planned_excluded=[
            {'matrix_case_id': 'future-case', 'path': 'future-case', 'case_status': 'pending'},
        ])
        with self.assertRaisesRegex(ValueError, 'No completed runs'):
            render(summary)

    def test_completed_throughput_recomputes_raw_count_and_records_source(self):
        path = self.run_fixture('throughput')
        event = json.loads((path / 'stress.jsonl').read_text())
        event.update(sample_completed_count=16, completed_rate_per_second=999)
        (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
        result = summarize([path]); row = result['runs'][0]
        self.assertEqual(row['metrics']['actual_rate_per_second'], 16)
        self.assertEqual(row['metrics']['throughput_ratio'], 0.8)
        self.assertEqual(row['throughput_provenance']['count_source'], 'sample_completed_count')
        self.assertIn('sample_completed_count', render(result))

    def test_pending_delivery_does_not_discard_completed_exploratory_pair(self):
        baseline = self.run_fixture('off', cpu=10)
        current = self.run_fixture('on', cpu=12, baseline='off')
        (current / 'summary.json').write_text(json.dumps({
            'run_id': 'on', 'status': 'upload_pending', 'workload_status': 'completed',
            'delivery_status': 'pending'}))
        result = summarize([baseline, current])
        self.assertEqual(len(result['runs']), 2)
        self.assertEqual(result['excluded'], [])
        measured = next(row for row in result['runs'] if row['run_id'] == 'on')
        self.assertEqual(measured['metrics']['cpu_process_pct_total'], 12)
        self.assertTrue(measured['pair']['eligible'])
        self.assertFalse(measured['pair']['strict_eligible'])
        self.assertEqual(measured['pair']['metrics']['cpu_process_pct_total_delta'], 2)
        self.assertEqual(result['report_status']['delivery'], 'pending')
        self.assertEqual(result['report_status']['verdict'], 'inconclusive')

    def test_versioned_acceptance_uses_raw_repetitions_and_stays_inconclusive_on_simulator(self):
        paths = [self.run_fixture(name, cpu=value) for name, value in
                 [('first', 8), ('second', 9), ('third', 10)]]
        group = summarize(paths)['groups'][0]
        policy = {'schema_version': 1, 'profile_id': 'synthetic-matrix-fixture',
                  'version': 'fixture-v1',
                  'target': {'platform': 'cocos', 'device_tier': 'fixture-tier',
                             'device_models': ['unit-test-only']},
                  'cases': {group['group_id']: {
                      'delivery_policy': 'not_required', 'comparison_required': False,
                      'rules': [{'metric_id': 'cpu_process_pct_total',
                                 'definition': {'version': '1', 'unit': '%',
                                                'scope': 'measured_process_all_active_cores',
                                                'method': 'median_of_duration_weighted_run_means'},
                                 'operator': 'max', 'limit': 11,
                                 'min_valid_count': 3, 'min_coverage_ms_per_run': 1000}]}}}
        result = summarize(paths, acceptance_profile=policy)
        fact = result['acceptance_input']['cases'][group['group_id']]['metrics']['cpu_process_pct_total']
        self.assertEqual(result['acceptance_gate'], 'evaluated')
        self.assertEqual((fact['median'], fact['min'], fact['max'], fact['count']), (9, 8, 10, 3))
        self.assertEqual(fact['minimum_run_coverage_ms'], 1000)
        self.assertEqual(len(set(fact['round_ids'])), 3)
        self.assertNotIn('first', fact['round_ids'])
        self.assertEqual(result['report_status']['verdict'], 'inconclusive')
        self.assertIn('Physical Release non-synthetic target evidence is required',
                      result['report_status']['reasons'])
        rendered = render(result)
        self.assertIn('Evaluated', rendered)
        self.assertIn('synthetic-matrix-fixture · fixture-v1', rendered)
        self.assertNotEqual(result['run_report_status']['verdict'], 'pass')

        mismatched = copy.deepcopy(policy)
        mismatched['cases'][group['group_id']]['rules'][0]['definition']['unit'] = 'bytes'
        result = summarize(paths, acceptance_profile=mismatched)
        self.assertEqual(result['report_status']['acceptance_evaluation']['cases'][group['group_id']]['rules'][0]['verdict'],
                         'inconclusive')

        with self.assertRaisesRegex(ValueError, 'cases must be a JSON object'):
            summarize(paths, acceptance_profile={})

    def test_acceptance_requires_distinct_verified_launches_for_each_round(self):
        # Synthetic raw files model an otherwise complete physical evidence contract.
        paths = []
        for name in ('one', 'two', 'three'):
            def proof(run):
                run['device']['simulator'] = False
                run['synthetic'] = False
                run['isolation_evidence'] = {
                    'launch_id': 'launch-' + name,
                    'process_identity_verified': True,
                    'clean_storage_verified': True,
                    'previous_round_pending': False}
            path = self.run_fixture(name, changes=proof)
            (path / 'summary.json').write_text(json.dumps({
                'run_id': name, 'status': 'completed', 'measurement_status': 'valid',
                'delivery_status': 'not_required'}))
            paths.append(path)
        group_id = summarize(paths)['groups'][0]['group_id']
        profile = {'schema_version': 1, 'profile_id': 'synthetic-isolation-fixture',
                   'version': 'fixture-v1',
                   'target': {'platform': 'cocos', 'device_tier': 'fixture-tier',
                              'device_models': ['unit-test-only']},
                   'cases': {group_id: {
                       'delivery_policy': 'not_required', 'comparison_required': False,
                       'rules': [{'metric_id': 'cpu_process_pct_total',
                                  'definition': {'version': '1', 'unit': '%',
                                                 'scope': 'measured_process_all_active_cores',
                                                 'method': 'median_of_duration_weighted_run_means'},
                                  'operator': 'max', 'limit': 11,
                                  'min_valid_count': 3, 'min_coverage_ms_per_run': 1000}]}}}
        accepted = summarize(paths, acceptance_profile=profile)
        self.assertEqual(accepted['report_status']['verdict'], 'pass')
        second = json.loads((paths[1] / 'run.json').read_text())
        second['isolation_evidence']['launch_id'] = 'launch-one'
        (paths[1] / 'run.json').write_text(json.dumps(second))
        repeated_launch = summarize(paths, acceptance_profile=profile)
        self.assertEqual(repeated_launch['report_status']['verdict'], 'inconclusive')
        self.assertIn('Fresh-process clean-storage isolation is unverified',
                      repeated_launch['report_status']['reasons'])

    def test_ios_three_scenario_charts_use_measured_peaks_and_light_baseline(self):
        paths = []
        for name, scenario, rate, mean, peak in [
                ('medium', 'sdk_medium', 80, 30, 45), ('base-medium', 'baseline', 80, 800, 900),
                ('light', 'sdk_light', 20, 20, 35), ('base-light', 'baseline', 20, 10, 15),
                ('light-repeat', 'sdk_light', 20, 22, 37)]:
            def edit(run):
                run.update(platform='ios', scenario=scenario)
                run['config']['rate_per_second'] = rate
                run['requested_config']['workload'] = {'light_rate_per_second': 20, 'medium_rate_per_second': 80}
            path = self.run_fixture(name, changes=edit)
            rows = [{'run_id': name, 'phase': 'measured', 'sample_interval_ms': 500,
                     'cpu_process_pct_total': value, 'memory_phys_footprint_bytes': value*1048576}
                    for value in (2*mean-peak, peak)]
            rows.append({'run_id': name, 'phase': 'warmup', 'sample_interval_ms': 10000,
                         'cpu_process_pct_total': 9999, 'memory_phys_footprint_bytes': 9999*1048576})
            (path / 'resource_samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
            paths.append(path)
        summary = summarize(paths)
        text = ios_scenario_charts(summary['groups'])
        rows = scenario_rows(ios_scenario_panels(summary['groups'])[0][1])
        self.assertEqual([row['chart_id'] for row in rows], ['baseline', 'sdk_light', 'sdk_medium'])
        self.assertEqual([row['cpu_total_pct'] for row in rows], [10, 21, 30])
        self.assertEqual([row['cpu_total_pct_peak'] for row in rows], [15, 37, 45])
        self.assertEqual([row['footprint_bytes']/1048576 for row in rows], [10, 21, 30])
        self.assertEqual([row['footprint_peak_bytes']/1048576 for row in rows], [15, 37, 45])
        self.assertRegex(text, r'<title>C3 sdk_light · [^<]*: 37\.00%</title>')
        self.assertRegex(text, r'<title>C3 sdk_light · [^<]*: 37\.00 MiB</title>')
        self.assertEqual(large_panels(text).count('<svg'), 4)  # CPU, memory, handles and SDK event cache.
        self.assertIn('SDK event cache occupancy</h4>', text)
        self.assertNotIn('Scenario Workload HTTP Network</h4>', text)
        self.assertEqual(len(summary['groups']), 4)

    def test_ios_light_only_comparison_omits_medium_chart_slot(self):
        paths = []
        for name, scenario in [('base', 'baseline'), ('light', 'sdk_light')]:
            def edit(run):
                run.update(platform='ios', scenario=scenario)
            paths.append(self.run_fixture(name, baseline='base' if name == 'light' else None,
                                          changes=edit))
        summary = summarize(paths)
        panels = ios_scenario_panels(summary['groups'])
        self.assertEqual(len(panels), 1)
        overview, selected = panels[0]
        self.assertEqual([item['scenario'] for item in overview], ['baseline', 'sdk_light'])
        self.assertEqual(len(selected), 2)
        rendered = render(summary, paths)
        self.assertIn('C1 baseline', rendered)
        self.assertIn('C2 sdk_light', rendered)
        self.assertNotIn('>sdk_medium</text>', rendered)
        self.assertNotIn('baseline → sdk_light → sdk_medium', rendered.split('<script', 1)[0])

    def test_ios_replay_compare_keeps_variants_in_resource_workload_and_timeline_charts(self):
        paths = []
        for name, replay, cpu in [('base', False, 10), ('off', False, 15), ('on', True, 20)]:
            def edit(run):
                run.update(platform='ios')
                run['config']['enable_session_replay'] = replay
                run['requested_config']['replay_enabled'] = replay
                run['effective_config'] = {'modules': {'replay': replay}}
                run['matrix_case_id'] = f'light-{name}-r1'
            paths.append(self.run_fixture(name, cpu=cpu, baseline='base' if name != 'base' else None,
                                          changes=edit))
        summary = summarize(paths)
        self.assertEqual(len(summary['groups']), 3)
        self.assertTrue(all(row['pair']['eligible'] for row in summary['runs'][1:]))
        original = copy.deepcopy(summary)
        panels = ios_comparison_panels(summary)
        self.assertEqual(len(panels), 1)
        self.assertEqual(panels[0][0], ['C1 baseline', 'C2 sdk_light', 'C3 sdk_light'])
        rendered = render(summary, paths)
        visible = rendered.split('<script', 1)[0]
        for title in ('Process CPU by denominator', 'Physical footprint',
                      'Stress Throughput: Target vs Actual'):
            chart = re.search(r'<div class="chart-card[^>]*data-bar-groups="(\d+)"[^>]*>\s*<h4>'
                              + re.escape(title) + r'</h4>(.*?)<div class="legend">', visible, re.S)
            self.assertIsNotNone(chart, title)
            self.assertEqual(chart.group(1), '3')
            for label in panels[0][0]:
                self.assertIn(f'data-case="{label}"', large_panels(chart.group(2)))
            self.assertEqual(visible.count(f'<h4>{title}</h4>'), 1)
        timelines = visible.split('id="timelines"', 1)[1].split('id="disk"', 1)[0]
        for name in ('base', 'off', 'on'):
            self.assertIn(f'<td>{name}</td>', timelines)
        self.assertEqual(timelines.count('<h3>C1 baseline / C2 sdk_light / C3 sdk_light</h3>'), 1)
        self.assertEqual(summary, original)

    def test_ios_comparison_panels_keep_unrelated_baselines_and_ineligible_links_separate(self):
        def ios(run):
            run['platform'] = 'ios'
        def other_device(run):
            ios(run)
            run['device']['model'] = 'other-device'
        paths = [self.run_fixture('base-a', changes=ios),
                 self.run_fixture('sdk-a', baseline='base-a', changes=ios),
                 self.run_fixture('base-b', changes=other_device),
                 self.run_fixture('sdk-b', baseline='base-b', changes=other_device),
                 self.run_fixture('wrong-device', baseline='base-a', changes=other_device)]
        summary = summarize(paths)
        self.assertFalse(summary['runs'][-1]['pair']['eligible'])
        panels = ios_comparison_panels(summary)
        self.assertEqual([labels for labels, _ in panels],
                         [['C1 baseline', 'C3 sdk_light'], ['C2 baseline', 'C4 sdk_light']])
        # The invalid link contributes no new grouping or baseline difference;
        # its observation remains in its original configuration's group.
        self.assertIn('wrong-device', panels[1][1][1]['run_ids'])

    def test_ios_scenario_charts_do_not_pool_devices_or_invent_missing_peaks(self):
        paths = []
        for name, device in [('first', 'one'), ('second', 'two')]:
            def edit(run):
                run['platform'] = 'ios'; run['device']['model'] = device
            path = self.run_fixture(name, changes=edit, resource_duration=100)
            paths.append(path)
        summary = summarize(paths)
        panels = ios_scenario_panels(summary['groups'])
        self.assertEqual(len(panels), 2)
        text = ios_scenario_charts(summary['groups'])
        self.assertEqual(large_panels(text).count('<svg'), 8)  # Four resource charts per independent device.
        self.assertNotIn('<title>', text)  # No unavailable measurement became a bar.
        for _, selected in panels:
            self.assertTrue(all(row.get('cpu_total_pct_peak') is None for row in scenario_rows(selected)))

    def test_unpaired_network_observations_preserve_all_three_scenarios(self):
        paths = []
        for scenario, rate, tx in [('baseline', 20, 512), ('sdk_light', 20, 1024), ('sdk_medium', 80, 4096)]:
            def edit(run):
                run.update(platform='ios', scenario=scenario)
                run['config']['rate_per_second'] = rate
            path = self.run_fixture(scenario, changes=edit)
            sample_path = path / 'resource_samples.jsonl'
            sample = json.loads(sample_path.read_text())
            sample.update(network_workload_tx_bytes_per_sec=tx,
                          network_workload_rx_bytes_per_sec=2048,
                          network_total_tx_bytes_per_sec=999999999)
            sample_path.write_text(json.dumps(sample) + '\n')
            paths.append(path)
        summary = summarize(paths)
        self.assertTrue(all(not row['pair']['eligible'] for row in summary['runs']))
        observed = ios_network_observations(summary['groups'])
        for index, scenario, value in [(1, 'baseline', '512.00 B/s'),
                                       (2, 'sdk_light', '1.02 KB/s'),
                                       (3, 'sdk_medium', '4.10 KB/s')]:
            self.assertIn(f'C{index} {scenario} · Workload HTTP TX/s: {value}', observed)
        self.assertNotIn('999999999', observed)
        comparison = ios_network_comparison(summary, {})
        self.assertNotIn('vs matched baseline', comparison)
        self.assertIn('no eligible baseline pairs', comparison)
        self.assertIn('Linked valid baseline not supplied', comparison)
        rendered = render(summary, paths, lang='zh')
        self.assertNotIn('C3 sdk_medium · Workload HTTP TX/s: 4.10 KB/s', rendered)
        self.assertNotIn('<h3>业务 HTTP 网络观测值</h3>', rendered)
        self.assertIn('未提供关联的有效基线', rendered)
        # A link alone must not bypass cache-isolation/fixture prerequisites.
        for row in summary['runs']:
            row['pair']['reasons'] = ['SDK cache isolation is unverified; use fresh installations for paired runs']
        rejected = ios_network_comparison(summary, {})
        self.assertIn('SDK cache isolation is unverified', rejected)
        self.assertNotIn('vs matched baseline', rejected)

    def test_network_observations_distinguish_missing_from_zero(self):
        group = {'conditions': {'platform': 'ios', 'scenario': 'baseline', 'config': {'rate_per_second': 20}},
                 'metrics': {'network_workload_tx_bytes_per_sec': {'median': 0},
                             'network_total_rx_bytes_per_sec': {'median': 999999999}}}
        text = ios_network_observations([group])
        self.assertEqual(large_panels(text).count('<title>'), 1)
        self.assertIn('C1 baseline · Workload HTTP TX/s: 0.00 B/s', text)
        self.assertIn('N/A', text)
        self.assertNotIn('999999999', text)

    def test_unavailable_overhead_explains_missing_pairs_and_keeps_observations(self):
        paths = []
        for scenario, cpu in [('baseline', 1), ('sdk_light', 3), ('sdk_medium', 6)]:
            paths.append(self.run_fixture(scenario, cpu=cpu, changes=lambda r: r.update(platform='ios', scenario=scenario)))
        summary = summarize(paths)
        for _, selected in ios_scenario_panels(summary['groups']):
            text = ios_overhead_charts(selected)
            self.assertNotIn('<svg', text)
            self.assertIn('no eligible paired measurements', text)
        observations = ios_resource_observations(summary['groups'])
        self.assertIn('not baseline deltas', observations)
        for scenario in ('baseline', 'sdk_light', 'sdk_medium'):
            self.assertIn(scenario, observations)
        rendered = render(summary, paths, lang='zh')
        self.assertIn('资源指标实测值（非基线差值）', rendered)
        self.assertNotIn('aria-label="Estimated Overhead vs Baseline"', rendered)

    def test_overhead_keeps_eligible_zero_and_negative_deltas(self):
        baseline = {'conditions': {'config': {'rate_per_second': 20}}, 'metrics': {}, 'paired_deltas': {}}
        sdk = {**baseline, 'paired_deltas': {'cpu_process_pct_total_delta': {'median': 0},
                                          'memory_phys_footprint_bytes_delta': {'median': -1048576}}}
        text = ios_overhead_charts([baseline, sdk, None])
        self.assertEqual(large_panels(text).count('<svg'), 1)
        self.assertIn('data-value="0"', text)
        self.assertIn('data-value="-1"', text)
        self.assertIn('no eligible paired measurements', text)  # Handle deltas remain unavailable.

    def test_network_pairs_use_medium_baseline_and_exclude_device_counters(self):
        rows, groups = [], []
        for scenario, rate, baseline_tx, sdk_tx in [('sdk_light', 20, 1024, 2048), ('sdk_medium', 80, 4096, 8192)]:
            baseline_id, sdk_id = 'base-' + scenario, scenario
            for identifier, tx, group_id in [(baseline_id, baseline_tx, baseline_id), (sdk_id, sdk_tx, sdk_id)]:
                rows.append({'run_id': identifier, 'group_id': group_id, 'metrics': {
                    'network_workload_tx_bytes_per_sec': tx,
                    'network_workload_rx_bytes_per_sec': 512,
                    'network_total_tx_bytes_per_sec': 999999999},
                    'pair': {'eligible': identifier == sdk_id, 'baseline_run_id': baseline_id,
                             'metrics': {'network_workload_tx_bytes_per_sec_delta': sdk_tx-baseline_tx}}})
            groups.append({'group_id': baseline_id, 'conditions': {'platform': 'ios', 'scenario': 'baseline',
                           'config': {'rate_per_second': rate}}, 'run_ids': [baseline_id]})
            groups.append({'group_id': sdk_id, 'conditions': {'platform': 'ios', 'scenario': scenario,
                           'config': {'rate_per_second': rate}}, 'run_ids': [sdk_id]})
        text = ios_network_comparison({'runs': rows, 'groups': groups}, {})
        medium_chart = text.split('<h4>C4 sdk_medium ·', 1)[1].split('<h4>SDK 上传', 1)[0]
        self.assertIn('C3 baseline · Workload HTTP TX/s: 4.10 KB/s', medium_chart)
        self.assertIn('C4 sdk_medium · Workload HTTP TX/s: 8.19 KB/s', medium_chart)
        self.assertNotIn('C1 baseline · Workload HTTP TX/s: 1.02 KB/s', medium_chart)
        self.assertNotIn('999999999', text)
        self.assertIn('N/A 表示无有效观测，不代表零', text)
        self.assertIn('SDK HTTP 正文和总网络流量按原始采集结果展示', text)
        self.assertNotIn('未采集 SDK 请求字节数', text)

    def test_render_quality_capture_fps_and_sampling_interval_split_groups(self):
        def edit_game(run):
            run['requested_config']['engine']['quality'] = 'high'
        def edit_replay(run):
            run['requested_config']['sdk_config']['replay']['captureFps'] = 3
        def edit_interval(run):
            run['requested_config']['measurement']['sample_interval_ms'] = 5000
        paths = [self.run_fixture('original')] + [self.run_fixture(str(index), changes=edit) for index, edit in enumerate((edit_game, edit_replay, edit_interval))]
        self.assertEqual(len(summarize(paths)['groups']), 4)

    def test_versioned_workload_definition_keeps_different_http_policies_apart(self):
        paths = []
        for name, timeout in [('fast', 5000), ('slow', 10000)]:
            def edit(run):
                run['platform'] = 'ios'
                run['workload_definition'] = {'schema_version': 1, 'implementation_id': 'fixture-v1',
                                              'http_fixture_id': 'synthetic-fixed', 'http_timeout_ms': timeout}
            paths.append(self.run_fixture(name, changes=edit))
        self.assertEqual(len(summarize(paths)['groups']), 2)

    def test_android_flat_run_and_sample_count_are_adapted_without_inventing_acceptance(self):
        def android(run):
            run['platform'] = run['native_platform'] = 'android'
            run['config'] = {'scenario': 'baseline', 'baseline_rate_per_second': 20,
                             'light_rate_per_second': 20, 'medium_rate_per_second': 80,
                             'duration_seconds': 1, 'thread_count': 1,
                             'enable_log': True, 'enable_rum': True, 'enable_trace': True}
            run.pop('requested_config')
        path = self.run_fixture('android-flat', changes=android)
        raw_run = json.loads((path / 'run.json').read_text())
        raw_run.pop('scenario')
        (path / 'run.json').write_text(json.dumps(raw_run))
        event = json.loads((path / 'stress.jsonl').read_text())
        event['sample_count'] = event.pop('value')
        (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
        self.assertEqual(len(summarize([path], allowed_platforms=('ios', 'cocos'))['excluded']), 1)
        result = summarize([path])
        self.assertEqual(len(result['groups']), 1)
        self.assertEqual(result['excluded'], [])
        group = result['groups'][0]
        self.assertEqual(group['conditions']['scenario'], 'baseline')
        self.assertEqual(group['conditions']['config']['rate_per_second'], 20)
        self.assertEqual(group['metrics']['sample_count']['median'], 20)
        self.assertEqual(result['acceptance_gate'], 'not_evaluated')

    def test_android_applied_arguments_group_repetitions_without_run_identity(self):
        paths = []
        for identifier in ('android-a', 'android-b'):
            def android(run):
                run['platform'] = run['native_platform'] = 'android'
                run['config'].update(scenario='baseline', baseline_rate_per_second=20)
            path = self.run_fixture(identifier, changes=android)
            (path / 'sdk_applied_config.json').write_text(json.dumps({
                'schema_version': 1, 'run_id': identifier,
                'evidence_level': 'api_calls_returned_no_sdk_internal_readback',
                'FTSDKConfig': {'debug': False}}))
            paths.append(path)
        result = summarize(paths, allowed_platforms=('android', 'ios', 'cocos'))
        self.assertEqual(len(result['groups']), 1)
        self.assertEqual(result['groups'][0]['valid_repetitions'], 2)
        self.assertNotIn('run_id', result['groups'][0]['conditions']['applied_config'])

    def test_duplicate_failed_and_short_coverage_runs_cannot_inflate_confidence(self):
        good = self.run_fixture('good')
        short = self.run_fixture('short', resource_duration=100)
        failed = self.run_fixture('failed')
        (failed / 'summary.json').write_text(json.dumps({'run_id': 'failed', 'status': 'interrupted'}))
        result = summarize([good, good, short, failed])
        self.assertEqual(len(result['runs']), 1)
        group = result['groups'][0]
        self.assertEqual(group['metrics']['cpu_process_pct_total']['count'], 0)
        self.assertEqual(len(result['excluded']), 2)

    def test_pair_deltas_use_independent_baselines_and_flag_review_only(self):
        paths = []
        for index, cpu in enumerate((17, 19, 18)):
            paths += [self.run_fixture(f'base{index}', cpu=10), self.run_fixture(f'sdk{index}', cpu=cpu, baseline=f'base{index}', fps=54)]
        result = summarize(paths, assessment_scope='engineering')
        sdk = next(group for group in result['groups'] if group['conditions']['scenario'] == 'sdk_light')
        self.assertEqual(sdk['paired_repetitions'], 3)
        self.assertEqual(sdk['strict_paired_repetitions'], 0)
        self.assertEqual(sdk['independent_baselines'], 3)
        self.assertEqual(sdk['paired_deltas']['cpu_process_pct_total_delta']['median'], 8)
        self.assertEqual(sdk['paired_deltas']['render_fps_relative_pct']['median'], -10)
        self.assertEqual({row['status'] for row in sdk['review_flags']}, {'review'})
        self.assertEqual(result['acceptance_gate'], 'not_evaluated')

    def test_replay_rate_does_not_substitute_observation_window_for_recording_duration(self):
        rows = [{'phase': 'measured', 'image_saved_count': 2, 'image_payload_bytes': 1000,
                 'recorded_duration_ms': None, 'observation_window_ms': 1000}]
        stats = replay_statistics(rows)
        self.assertEqual(stats['replay_observed_saved_fps'], 2)
        self.assertIsNone(stats['replay_saved_fps']); self.assertIsNone(stats['replay_image_mib_per_min'])
        rows[0]['recorded_duration_ms'] = 500
        self.assertEqual(replay_statistics(rows)['replay_saved_fps'], 4)

    def test_incomplete_pair_coverage_and_conflicting_links_do_not_produce_deltas(self):
        baseline = self.run_fixture('base', resource_duration=100)
        sdk = self.run_fixture('sdk', baseline='base')
        result = summarize([baseline, sdk])
        group = next(group for group in result['groups'] if group['conditions']['scenario'] == 'sdk_light')
        self.assertEqual(group['paired_deltas']['cpu_process_pct_total_delta']['count'], 0)
        other = self.run_fixture('other')
        result = summarize([baseline, sdk, other], links={'sdk': 'other'})
        record = next(row for row in result['runs'] if row['run_id'] == 'sdk')
        self.assertFalse(record['pair']['eligible'])
        self.assertIn('Conflicting', record['pair']['reasons'][0])

    def test_report_escapes_untrusted_configuration(self):
        path = self.run_fixture('escaped', changes=lambda run: run['device'].update(model='<script>alert(1)</script>'))
        document = render(summarize([path]))
        self.assertNotIn('<script>', document)
        self.assertIn('&lt;script&gt;', document)
        self.assertIn('Game target FPS', document)

    def test_legacy_native_simulator_integer_stays_functional_only(self):
        path = self.run_fixture('legacy', changes=lambda run: run['device'].update(simulator=1))
        self.assertEqual(summarize([path])['groups'][0]['status'], 'functional_only')

    def test_charts_use_group_medians_and_preserve_missing_and_negative_deltas(self):
        paths = [self.run_fixture('base', cpu=10), self.run_fixture('sdk', cpu=4, baseline='base'),
                 self.run_fixture('short', cpu=999, baseline='base', resource_duration=100,
                                  changes=lambda run: (run.update(scenario='sdk_medium'), run['config'].update(rate_per_second=80)))]
        result = summarize(paths)
        original = copy.deepcopy(result)
        with patch('report_presentation.build_grouped_bar_chart', return_value='') as chart:
            text = render(result, paths)
        self.assertEqual(result, original)
        calls = {call.args[0]: call for call in chart.call_args_list}
        cpu = calls['Process CPU by denominator']
        self.assertEqual(cpu.args[1], ['C1 baseline', 'C2 sdk_light', 'C3 sdk_medium'])
        self.assertEqual(cpu.args[2][0]['values'], [10, 4, None])
        self.assertEqual(cpu.args[2][0]['annotations'], [None, 'Δ -6.00 pp', None])
        self.assertNotIn('Process CPU by denominator delta vs baseline', calls)
        self.assertIn('metric-grid', text)
        sections = ['id="resources"', 'id="stress"', 'id="timelines"', 'id="compatibility"', 'id="raw"', 'id="json"']
        self.assertEqual([text.index(section) for section in sections], sorted(text.index(section) for section in sections))

    def test_repeated_cpu_bar_deltas_do_not_use_median_of_paired_differences(self):
        # The SDK median and paired-difference median come from different rounds.
        for platform, native in (('android', 'android'), ('ios', 'ios'),
                                  ('cocos', 'android'), ('cocos', 'ios')):
            with self.subTest(platform=platform, native_platform=native):
                def host(run):
                    run.update(platform=platform, native_platform=native)
                prefix = f'{platform}-{native}'
                paths = []
                for index, (baseline, current) in enumerate(((23.877133, 24.424938),
                                                            (19.124427, 28.489126),
                                                            (33.188495, 29.092932))):
                    base_id = f'{prefix}-base-{index}'
                    for name, value, reference in ((base_id, baseline, None),
                                                   (f'{prefix}-sdk-{index}', current, base_id)):
                        path = self.run_fixture(name, cpu=value, baseline=reference, changes=host)
                        sample_path = path / 'resource_samples.jsonl'
                        row = json.loads(sample_path.read_text())
                        row['cpu_process_pct_single_core'] = value * 6
                        sample_path.write_text(json.dumps(row) + '\n')
                        paths.append(path)
                result = summarize(paths)
                sdk = next(group for group in result['groups'] if group['conditions']['scenario'] != 'baseline')
                self.assertAlmostEqual(sdk['paired_deltas']['cpu_process_pct_total_delta']['median'], .547805)
                original = copy.deepcopy(result)
                with patch('report_presentation.build_grouped_bar_chart', return_value='') as chart:
                    rendered = render(result, paths, lang='zh')
                cpu = next(call for call in chart.call_args_list if call.args[0] == 'Process CPU by denominator')
                self.assertEqual(cpu.args[2][0]['annotations'], [None, 'Δ +4.61 pp'])
                self.assertEqual(cpu.args[2][1]['annotations'], [None, 'Δ +27.67 pp'])
                self.assertIn('逐轮配对差值中位数单独列在数据证据中', rendered)
                self.assertIn('可能与核心性能图中的柱值之差不同', rendered)
                self.assertEqual(result, original)

    def test_common_matrix_charts_use_the_same_components_on_all_hosts(self):
        titles = ('Stress Throughput: Target vs Actual', 'Stress Completion Ratio',
                  'SDK Call Group Tail Duration', 'SDK Generated Calls', 'Process CPU by denominator')
        for platform in ('android', 'ios', 'cocos'):
            def host(run):
                run['platform'] = platform
                run['native_platform'] = 'android' if platform == 'android' else 'ios'
            baseline = self.run_fixture(platform + '-base', changes=host)
            sdk = self.run_fixture(platform + '-sdk', baseline=platform + '-base', changes=host)
            html = render(summarize([baseline, sdk]), [baseline, sdk])
            core = html.split('id="section-performance"', 1)[1].split('</section>', 1)[0]
            with self.subTest(platform=platform):
                self.assertTrue(all(f'<h4>{title}</h4>' in core for title in titles))
                self.assertIn('C1 baseline', core)
                self.assertIn('C2 sdk_light', core)
                self.assertIn('class="chart-grid"', core)
                for block_id, next_id in (('resources', 'stress'), ('stress', 'timelines')):
                    block = core.split(f'id="{block_id}"', 1)[1].split(f'id="{next_id}"', 1)[0]
                    self.assertNotIn('<table>', block)
                if platform != 'android':
                    self.assertNotIn('<h4>Android PSS</h4>', core)
                self.assertEqual('<h4>Physical footprint</h4>' in core, platform != 'android')
                evidence = html.split('id="section-evidence"', 1)[1].split('</section>', 1)[0]
                self.assertIn('<details class="evidence-detail" id="evidence-metrics">', evidence)
                self.assertIn('cpu_process_pct_total', evidence)
                self.assertIn('id="evidence-phases"', evidence)
                self.assertIn('id="sdk-traffic-matrix-evidence"', evidence)
                self.assertNotIn('id="sdk-traffic-matrix-evidence"', core)
                environment = html.split('id="section-environment"', 1)[1].split('</section>', 1)[0]
                self.assertEqual(environment.count('class="environment-card"'), 1)
                self.assertIn('C1 baseline / C2 sdk_light', environment)
                self.assertNotIn('Cocos Frame and Scene Timelines', evidence)
                if platform == 'cocos':
                    specialized = html.split('id="section-specialized"', 1)[1].split('</section>', 1)[0]
                    self.assertIn('Cocos Frame and Scene Timelines', specialized)

    def test_android_comparison_uses_one_observation_chart_with_paired_delta_labels(self):
        def android(run):
            run.update(platform='android', native_platform='android')
        paths = [self.run_fixture('base', cpu=10, changes=android),
                 self.run_fixture('sdk', cpu=18, baseline='base', changes=android)]
        summary = summarize(paths)
        self.assertEqual(len(summary['groups']), 2)
        with patch('report_presentation.build_grouped_bar_chart', return_value='') as chart:
            rendered = render(summary, paths, lang='zh')
        cpu = [call for call in chart.call_args_list
               if call.args[0] == 'Process CPU by denominator']
        self.assertEqual(len(cpu), 1)
        self.assertEqual(cpu[0].args[1], ['C1 baseline', 'C2 sdk_light'])
        self.assertEqual(cpu[0].args[2][0]['values'], [10, 18])
        self.assertEqual(cpu[0].args[2][0]['annotations'], [None, 'Δ +8.00 pp'])
        self.assertEqual(cpu[0].args[2][1]['label'], 'One core')
        self.assertFalse(cpu[0].kwargs['wide'])
        delta = [call for call in chart.call_args_list
                 if call.args[0] == 'Process CPU by denominator delta vs baseline']
        self.assertEqual(delta, [])
        self.assertIn('核心性能展示实测值及柱值之差', rendered)
        comparison = rendered.split('id="section-comparisons"', 1)[1].split('id="section-specialized"', 1)[0]
        self.assertNotIn('未提供关联的有效基线', comparison)

        actual = render(summary, paths, lang='zh')
        scenario = actual.split('<h3>场景对比</h3>', 1)[1].split('id="section-comparisons"', 1)[0]
        self.assertLess(scenario.index('<h4>总网络流量与 SDK HTTP 正文流量</h4>'),
                        scenario.index('<h4>进程 CPU：全核与单核口径</h4>'))
        traffic = scenario.split('<h4>总网络流量与 SDK HTTP 正文流量</h4>', 1)[1].split('</svg>', 1)[0]
        self.assertIn('C1 baseline</text>', traffic)
        self.assertIn('C2 sdk_light</text>', traffic)
        self.assertNotIn('sample/s</text>', traffic)
        self.assertIn('chart-card-wide', scenario)
        self.assertNotIn('min-width:', scenario)
        performance = actual.split('id="section-performance"', 1)[1].split('id="section-comparisons"', 1)[0]
        evidence = actual.split('id="section-evidence"', 1)[1].split('<script', 1)[0]
        self.assertNotIn('id="sdk-traffic-matrix-evidence"', performance)
        self.assertIn('id="sdk-traffic-matrix-evidence"', evidence)
        self.assertIn('<h4>总网络流量与 SDK HTTP 正文流量</h4>', performance)

    def test_android_stress_labels_use_replay_initialization(self):
        def android(run):
            run.update(platform='android', native_platform='android')
            run['requested_config'].pop('replay_enabled')
            run['config']['enable_session_replay'] = True
            if run['scenario'] != 'baseline':
                run['applied_config'] = {'modules': {'replay_initialized': True}}

        paths = [self.run_fixture('base', changes=android),
                 self.run_fixture('sdk', baseline='base', changes=android)]
        summary = summarize(paths)
        self.assertEqual([replay_state(group['conditions']) for group in summary['groups']], ['off', 'on'])
        rendered = render(summary, paths, lang='zh')
        cases = rendered.split('id="section-cases"', 1)[1].split('id="section-performance"', 1)[0]
        self.assertRegex(cases, r'(?s)<tr><td>C1 baseline</td>.*?<td>off</td>.*?</tr>')
        self.assertRegex(cases, r'(?s)<tr><td>C2 sdk_light</td>.*?<td>on</td>.*?</tr>')
        stress = rendered.split('id="stress"', 1)[1].split('id="resources"', 1)[0]
        self.assertNotIn('Replay off', stress)
        self.assertNotIn('Replay on', stress)
        self.assertEqual(replay_state({'platform': 'android', 'scenario': 'sdk_light',
                                       'config': {'enable_session_replay': True},
                                       'applied_config': {'modules': {'replay_initialized': False}}}), 'off')

    def test_timelines_keep_run_clocks_separate_and_exclude_failed_runs(self):
        def android(run):
            run.update(platform='android', native_platform='android')

        paths = [self.run_fixture('first', changes=android),
                 self.run_fixture('second', cpu=20, baseline='first', changes=android),
                 self.run_fixture('failed', changes=android)]
        for path in paths:
            file = path / 'resource_samples.jsonl'
            measured = json.loads(file.read_text()); measured['elapsed_ms'] = 2000
            warmup = {**measured, 'phase': 'warmup', 'elapsed_ms': 1000, 'cpu_process_pct_total': 999}
            file.write_text(json.dumps(warmup) + '\n' + json.dumps(measured) + '\n')
        (paths[-1] / 'summary.json').write_text(json.dumps({'run_id': 'failed', 'status': 'interrupted'}))
        with patch('report_presentation.build_time_series_chart', return_value='') as chart:
            render(summarize(paths), paths)
        cpu_calls = [call for call in chart.call_args_list if call.args[0] == 'Process CPU / all active cores']
        self.assertEqual(len(cpu_calls), 1)
        self.assertEqual(cpu_calls[0].args[1], [])
        series = cpu_calls[0].args[2]
        self.assertEqual([item['label'] for item in series],
                         ['C1 baseline · legacy interval samples', 'C2 sdk_light · legacy interval samples'])
        self.assertEqual([{row['run_id'] for row in item['rows']} for item in series],
                         [{'first'}, {'second'}])
        self.assertEqual([item['rows'][0]['elapsed_ms'] for item in series], [0, 0])
        self.assertEqual([item['rows'][0]['cpu_process_pct_total'] for item in series], [10, 20])
        self.assertTrue(all(row['phase'] == 'measured' for item in series for row in item['rows']))
        self.assertTrue(cpu_calls[0].kwargs['show_missing'])

        rendered = render(summarize(paths), paths)
        evidence = rendered.split('id="timelines"', 1)[1].split('id="disk"', 1)[0]
        cpu_chart = evidence.split('<h4>Process CPU / all active cores</h4>', 1)[1].split('</div></div>', 1)[0]
        self.assertEqual(cpu_chart.count('<polyline'), 2)
        self.assertIn('C1 baseline', cpu_chart)
        self.assertIn('C2 sdk_light', cpu_chart)
        self.assertIn('Time since first measured sample (s)', cpu_chart)
        self.assertNotIn('failed', evidence)


if __name__ == '__main__':
    unittest.main()
