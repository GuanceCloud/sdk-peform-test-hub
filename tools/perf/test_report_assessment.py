"""Verify presentation preserves the shared acceptance decision and evidence."""
import copy
import json
from pathlib import Path
import unittest

from portable_report_core import report_assessment, report_status
from report_presentation import assessment_card, assessment_details, document


class ReportAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.source = json.loads((Path(__file__).parent / 'fixtures/acceptance_rules.json').read_text())['input']

    def status(self, source=None, **options):
        source = source or self.source
        status = report_status({key: value['status'] for key, value in source['cases'].items()},
                               acceptance=source, **options)
        status['assessment_scope'] = 'acceptance'
        return status

    def test_engineering_pass_is_explicit_while_formal_acceptance_remains_inconclusive(self):
        source = copy.deepcopy(self.source)
        source['target'].update(simulator=True, isolation='settled_preserved_process_v1')
        source['cases']['sdk_light']['status']['measurement'] = 'exploratory'
        source['cases']['sdk_light'].update(comparison_eligible=False, analytical_comparison_eligible=True)
        status = self.status(source, comparison_eligible=False)
        status['assessment_scope'] = 'engineering'
        original = copy.deepcopy(status)
        view = report_assessment(status)
        self.assertEqual(view['engineering_verdict'], 'pass')
        self.assertEqual(view['tone'], 'success')
        self.assertEqual(view['headline'], 'Engineering threshold assessment passed')
        self.assertEqual(status['verdict'], 'inconclusive')
        self.assertIn('Cannot determine', view['formal_conclusion'])
        self.assertEqual(status, original)
        visible = assessment_card(status, 'zh')
        self.assertIn('工程阈值评估：通过', visible)
        self.assertIn('正式真机验收', visible)

    def test_engineering_scope_preserves_missing_crossing_failed_and_unmatched_evidence(self):
        for mutation, expected in (
                (lambda value: value['cases']['sdk_light']['metrics']['throughput_ratio'].update(count=1), 'inconclusive'),
                (lambda value: value['cases']['sdk_light']['metrics']['throughput_ratio'].update(min=.94), 'inconclusive'),
                (lambda value: value['cases']['sdk_light']['metrics']['throughput_ratio'].update(min=.8, median=.85, max=.9), 'fail'),
                (lambda value: value['cases']['sdk_light'].update(comparison_eligible=False), 'inconclusive'),
                (lambda value: value['cases']['sdk_light']['status'].update(delivery='unknown'), 'inconclusive'),
                (lambda value: value['target'].update(synthetic=True), 'inconclusive'),
                (lambda value: value['target'].update(synthetic=None), 'inconclusive'),
                (lambda value: value['target'].update(device_model='wrong-model'), 'inconclusive')):
            source = copy.deepcopy(self.source)
            mutation(source)
            status = self.status(source)
            status['assessment_scope'] = 'engineering'
            self.assertEqual(report_assessment(status)['engineering_verdict'], expected)

    def test_historical_recorded_launch_provenance_does_not_change_formal_synthetic_status(self):
        source = copy.deepcopy(self.source)
        source['target'].update(synthetic=None, recorded_device_execution=True)
        status = self.status(source)
        status['assessment_scope'] = 'engineering'
        self.assertEqual(report_assessment(status)['engineering_verdict'], 'pass')
        self.assertEqual(status['verdict'], 'inconclusive')
        source['target']['synthetic'] = True
        self.assertEqual(report_assessment(self.status(source))['engineering_verdict'], 'inconclusive')

    def test_workload_diagnostics_identify_missing_execution_provenance(self):
        source = copy.deepcopy(self.source)
        source['target'].update(synthetic=None, recorded_device_execution=False)
        source['cases']['sdk_light']['execution_provenance_reasons'] = [
            'run-one: Recorded process ID is missing or invalid']
        status = self.status(source)
        status['assessment_scope'] = 'workload'
        view = report_assessment(status)
        self.assertEqual(view['load_verdict'], 'pass')
        self.assertEqual(view['validity_verdict'], 'inconclusive')
        self.assertIn('sdk_light: run-one: Recorded process ID is missing or invalid', view['reasons'])
        self.assertNotIn('sdk_light: Execution, upload or analytical pairing evidence is incomplete', view['reasons'])
        visible = assessment_card(status, 'zh')
        self.assertIn('运行进程编号缺失或无效', visible)
        self.assertNotIn('执行、上传或分析配对证据不完整', visible)

    def test_workload_diagnostics_keep_delivery_and_pairing_failures_separate(self):
        source = copy.deepcopy(self.source)
        source['cases']['sdk_light']['status']['delivery'] = 'unknown'
        source['cases']['sdk_light'].update(comparison_eligible=False, analytical_comparison_eligible=False)
        status = self.status(source)
        status['assessment_scope'] = 'workload'
        reasons = report_assessment(status)['reasons']
        self.assertIn('sdk_light: SDK upload settlement does not satisfy the case policy', reasons)
        self.assertIn('sdk_light: Analytical baseline pairing evidence is incomplete', reasons)

    def test_known_discard_explains_repair_instead_of_requesting_more_measurements(self):
        source = copy.deepcopy(self.source)
        source['cases']['sdk_light']['status']['delivery'] = 'unknown'
        reason = 'SDK discarded records; queue recovery cannot restore lost data'
        source['cases']['sdk_light']['delivery_evidence_reasons'] = [reason]
        facts = copy.deepcopy(source['cases']['sdk_light']['metrics']['throughput_ratio'])
        facts.update(min=10, median=12, max=14)
        facts['definition'] = {'version': '1', 'unit': '%',
                               'scope': 'measured_process_all_active_cores',
                               'method': 'median_of_duration_weighted_run_means'}
        source['cases']['sdk_light']['data_metrics'] = {'cpu_process_pct_total': facts}
        status = self.status(source)
        status['assessment_scope'] = 'workload'
        view = report_assessment(status)
        self.assertEqual(view['load_verdict'], 'pass')
        self.assertEqual(view['validity_verdict'], 'inconclusive')
        self.assertIn('sdk_light: ' + reason, view['reasons'])
        self.assertEqual(view['headline'], 'SDK discarded data; report validation is blocked')
        self.assertEqual(view['primary_reason'], view['headline'])
        self.assertIn('Resolve SDK cache discard or upload rejection and rerun the affected cases', view['next_steps'])
        self.assertNotIn('Complete the missing execution, collection, upload or pairing evidence', view['next_steps'])
        visible = assessment_card(status, 'zh')
        self.assertIn('SDK 已丢弃数据', visible)
        self.assertIn('解决 SDK 缓存丢弃或上传拒绝问题后', visible)

    def test_no_rules_explains_the_gate_without_claiming_a_failure(self):
        status = report_status({'sdk_light': {**self.source['cases']['sdk_light']['status'], 'verdict': 'inconclusive'}})
        view = report_assessment(status)
        self.assertEqual(view['tone'], 'warning')
        self.assertEqual(view['validity_verdict'], 'inconclusive')
        self.assertEqual(view['primary_reason'], 'Workload evaluation evidence is unavailable')
        self.assertIn('needs more evidence', view['headline'])
        self.assertNotIn('failed', view['conclusion'])
        self.assertIn('Complete the missing execution, collection, upload or pairing evidence', view['next_steps'])

    def test_threshold_results_have_distinct_states_and_the_same_rule_version(self):
        for low, median, high, verdict, tone in (
                (.96, .97, .98, 'pass', 'success'), (.90, .92, .94, 'fail', 'danger'),
                (.94, .96, .98, 'inconclusive', 'warning')):
            source = copy.deepcopy(self.source)
            source['cases']['sdk_light']['metrics']['throughput_ratio'].update(min=low, median=median, max=high)
            status = self.status(source)
            view = report_assessment(status)
            self.assertEqual(status['verdict'], verdict)
            self.assertEqual(view['tone'], tone)
            self.assertEqual(view['rule'], 'synthetic-ios-tier-a · fixture-v1')
            if verdict == 'inconclusive':
                self.assertEqual(view['headline'], 'Results vary across the acceptance threshold')
                self.assertIn('Collect additional matched repetitions to resolve the threshold overlap', view['next_steps'])

    def test_evaluation_pass_cannot_upgrade_a_report_with_unverified_comparison(self):
        status = self.status(comparison_eligible=False)
        self.assertEqual(status['acceptance_evaluation']['verdict'], 'pass')
        self.assertEqual(status['verdict'], 'inconclusive')
        original = copy.deepcopy(status)
        view = report_assessment(status)
        self.assertEqual(view['tone'], 'warning')
        self.assertNotIn('passed', view['conclusion'])
        self.assertEqual(view['primary_reason'], 'Independent comparison eligibility is unverified')
        self.assertEqual(status, original)

    def test_missing_repetitions_preserve_specific_rule_reason(self):
        self.source['cases']['sdk_light']['metrics']['throughput_ratio']['count'] = 1
        status = self.status()
        view = assessment_details(status, 'zh')
        self.assertEqual(status['verdict'], 'inconclusive')
        self.assertIn('sdk_light / throughput_ratio: 独立有效轮次、数值范围或逐轮覆盖时长不足', view['reasons'])
        self.assertIn('补齐规则要求的指标观测、重复轮次与覆盖时长', view['next_steps'])

    def test_observed_exceedance_does_not_promote_insufficient_evidence_to_failure(self):
        self.source['cases']['sdk_light']['metrics']['throughput_ratio'].update(
            count=1, min=.90, median=.90, max=.90)
        status = self.status()
        self.assertEqual(status['verdict'], 'inconclusive')
        view = report_assessment(status)
        self.assertEqual(view['headline'], 'Repeat testing required: observed limits were exceeded')
        self.assertEqual(view['rule_rows'][0]['observed_relation'], 'outside_limit')
        visible = assessment_card(status)
        self.assertIn('Observed metric findings', visible)
        self.assertNotIn('Performance acceptance failed', visible)

    def test_missing_target_and_isolation_produce_actionable_conditions(self):
        self.source['target'].update(simulator=True, isolation='unverified')
        view = report_assessment(self.status())
        self.assertEqual(view['tone'], 'warning')
        self.assertIn('Use the physical Release device required by the acceptance profile', view['next_steps'])
        self.assertIn('Complete the comparison eligibility and isolation evidence listed below', view['next_steps'])

    def test_missing_status_never_displays_a_pass_in_the_details(self):
        card = assessment_card({})
        self.assertIn('Report validity needs more evidence', card)
        self.assertNotIn('passed', card)

    def test_crossing_throughput_range_cannot_hide_insufficient_repetitions(self):
        source = copy.deepcopy(self.source)
        source['cases']['sdk_light']['metrics']['throughput_ratio'].update(min=.9, count=1)
        status = self.status(source)
        status['assessment_scope'] = 'workload'
        view = report_assessment(status)
        self.assertEqual(view['load_verdict'], 'inconclusive')
        self.assertEqual(view['validity_verdict'], 'inconclusive')
        self.assertTrue(any('Completed throughput repetitions or coverage are insufficient' in reason
                            for reason in view['reasons']))
        self.assertEqual({row['metric_id'] for row in view['rule_rows']}, {'throughput_ratio'})

    def test_html_localizes_the_entire_card_and_retains_protected_rule_ids(self):
        status = self.status(comparison_eligible=False)
        card = assessment_card(status)
        visible = document('SDK Performance Report', [card], lang='zh').split('<script', 1)[0]
        self.assertIn('<dt>验收状态</dt><dd>已按版本化规则评估</dd>', visible)
        self.assertIn('<dd>暂无法判定是否达标</dd>', visible)
        self.assertIn('<span>原因</span>', visible)
        self.assertIn('<h4>下一步</h4>', visible)
        self.assertIn('补齐下方列出的对比资格与隔离证据', visible)
        self.assertIn('synthetic-ios-tier-a · fixture-v1', visible)
        self.assertIn('href="#assessment-details"', visible)
        self.assertIn('href="#section-evidence"', visible)
        self.assertNotIn('All applicable acceptance rules passed', visible)


if __name__ == '__main__':
    unittest.main()
