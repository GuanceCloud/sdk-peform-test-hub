"""Project defaults resolve from raw evidence; fixtures never execute a device."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from default_acceptance import resolve_default_acceptance, select_acceptance_policy
from generate_matrix_report import render, summarize
from generate_word_report import build_analysis, render_docx
from portable_report_core import report_assessment
import generate_matrix_report as matrix_reports
import test_matrix_report as raw_fixtures


class DefaultAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = raw_fixtures.MatrixReportTests()
        self.fixtures.setUp()
        self.addCleanup(self.fixtures.tearDown)

    def complete_pairs(self, cpu_deltas=(2, 2, 2), *, completed_counts=True):
        paths = []
        transport = json.loads((Path(__file__).parent / 'fixtures/status_dimensions.json').read_text())['cases']['transport_confirmed']['summary']['upload_completion']
        for index, delta in enumerate(cpu_deltas):
            baseline = 'baseline-' + str(index)
            for name, reference, cpu in ((baseline, None, 3), ('light-' + str(index), baseline, 3 + delta)):
                def configure(run):
                    run.update(platform='ios', native_platform='ios', synthetic=False,
                               workload_definition={'schema_version': 1, 'http_fixture_id': 'synthetic-fixed',
                                                    'implementation_id': 'synthetic-test-only'})
                    run['device']['simulator'] = False
                    run['config']['duration_seconds'] = 60
                    run['isolation_evidence'] = {'launch_id': 'launch-' + name, 'process_identity_verified': True,
                                                'clean_storage_verified': True, 'previous_round_pending': False}
                path = self.fixtures.run_fixture(name, cpu=cpu, baseline=reference,
                                                resource_duration=60000, changes=configure)
                summary = {'run_id': name, 'status': 'completed', 'measurement_status': 'valid',
                           'delivery_status': 'not_required' if reference is None else 'confirmed'}
                if reference:
                    boundary = copy.deepcopy(transport)
                    boundary['run_id'] = name
                    queues = boundary['queue_snapshot']
                    queues['database_record_count'] = queues.pop('storage_record_count')
                    queues['http_400_count'] = 0
                    summary['upload_completion'] = boundary
                (path / 'summary.json').write_text(json.dumps(summary))
                event = json.loads((path / 'stress.jsonl').read_text())
                event.update(duration_ms=60000, value=1200)
                if completed_counts:
                    event['sample_completed_count'] = 1200
                (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
                paths.append(path)
        return paths

    def test_default_rules_produce_pass_from_complete_matched_raw_fixtures(self):
        paths = self.complete_pairs()
        analysis = summarize(paths, acceptance_policy='default')
        self.assertEqual(analysis['acceptance_policy_source']['kind'], 'project_default')
        self.assertEqual(analysis['report_status']['verdict'], 'pass', analysis['report_status']['reasons'])
        self.assertEqual(analysis['report_status']['threshold_version'], '2.0.0')
        self.assertEqual([group['strict_paired_repetitions'] for group in analysis['groups']], [0, 3])
        sdk = next(group for group in analysis['groups'] if group['conditions']['scenario'] == 'sdk_light')
        facts = analysis['acceptance_input']['cases'][sdk['group_id']]['metrics']
        self.assertEqual(set(facts), {'throughput_ratio'})
        self.assertEqual(sdk['paired_deltas']['cpu_process_pct_total_delta']['median'], 2)
        self.assertEqual(analysis['assessment']['load_verdict'], 'pass')
        self.assertEqual(analysis['assessment']['validity_verdict'], 'pass')
        self.assertEqual(build_analysis(paths, acceptance_policy='default')['report_status'], analysis['report_status'])
        visible = render(analysis, paths, lang='zh').split('<script', 1)[0]
        for value in ('≥ 95 %', '3 / 3', '60 s / 54 s', 'C2 sdk_light', '负载达成', '报告数据有效'):
            self.assertIn(value, visible)
        for value in ('≤ 5 pp', '≤ 20 MiB', '正式真机验收', '性能验收失败'):
            self.assertNotIn(value, visible)

    def test_ios_browsing_defaults_evaluate_script_budgets_in_html_and_word(self):
        from test_browsing_workload import event as budget_event
        paths = self.complete_pairs()
        for revision in (4, 5):
            with self.subTest(revision=revision):
                for path in paths:
                    run = json.loads((path / 'run.json').read_text())
                    run['workload_definition'].update(implementation_id=f'ios-native-browsing-v{revision}',
                        planned_sample_count=30, planned_duration_ms=60000)
                    (path / 'run.json').write_text(json.dumps(run))
                    event = json.loads((path / 'stress.jsonl').read_text())
                    event.update(budget_event(), value=30, workload_revision=f'ios-native-browsing-v{revision}')
                    if revision == 5:
                        errors = 1 if run['scenario'] != 'baseline' else 0
                        event['workload_budgets']['errors'] = {'planned': errors, 'completed': errors}
                    (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
                analysis = summarize(paths, acceptance_policy='default')
                self.assertEqual(analysis['assessment']['load_verdict'], 'pass')
                rules = [rule for case in analysis['acceptance_input']['profile']['cases'].values()
                         for rule in case['rules']]
                self.assertTrue(all(rule['definition']['version'] == 'scripted-budget-1' for rule in rules))
                word = build_analysis(paths, acceptance_policy='default')
                self.assertEqual(word['assessment'], analysis['assessment'])
                self.assertEqual(word['acceptance_input'], analysis['acceptance_input'])
                self.assertIn('负载达成', render(analysis, paths, lang='zh').split('<script', 1)[0])
        event['workload_budgets'].pop('images')
        (paths[-1] / 'stress.jsonl').write_text(json.dumps(event) + '\n')
        missing = summarize(paths, acceptance_policy='default')
        self.assertEqual(missing['assessment']['load_verdict'], 'inconclusive')

    def test_large_resource_overhead_is_descriptive_and_does_not_fail_assessment(self):
        paths = self.complete_pairs((6, 7, 8))
        for path in paths[1::2]:
            row = json.loads((path / 'resource_samples.jsonl').read_text())
            row['memory_phys_footprint_bytes'] = 2 * 1024 ** 3
            (path / 'resource_samples.jsonl').write_text(json.dumps(row) + '\n')
        analysis = summarize(paths, acceptance_policy='default')
        self.assertEqual(analysis['assessment']['load_verdict'], 'pass')
        self.assertEqual(analysis['assessment']['validity_verdict'], 'pass')
        self.assertEqual(analysis['assessment']['report_verdict'], 'pass')
        sdk = next(group for group in analysis['groups'] if group['conditions']['scenario'] == 'sdk_light')
        self.assertEqual(sdk['paired_deltas']['cpu_process_pct_total_delta']['median'], 7)
        self.assertGreater(sdk['paired_deltas']['memory_phys_footprint_bytes_delta']['median'], 20 * 1024 ** 2)
        self.assertEqual(sdk['review_flags'], [])
        if importlib.util.find_spec('docx'):
            from docx import Document
            output = self.fixtures.root / 'workload-only.docx'
            render_docx(analysis, output, 'zh')
            doc = Document(output)
            content = '\n'.join([*(p.text for p in doc.paragraphs),
                                 *(cell.text for table in doc.tables for row in table.rows for cell in row.cells)])
            for label in ('负载达成：已达到目标负载', '报告有效性：报告数据有效', '核心指标数据有效性'):
                self.assertIn(label, content)
            for label in ('性能验收失败', '≤ 5 pp', '≤ 20 MiB', '正式真机验收：'):
                self.assertNotIn(label, content)

    def test_load_failure_and_overlap_do_not_invalidate_usable_report_data(self):
        paths = self.complete_pairs()
        for counts, expected in (((1000, 1010, 1020), 'fail'), ((1120, 1160, 1200), 'inconclusive')):
            for path, count in zip(paths[1::2], counts):
                event = json.loads((path / 'stress.jsonl').read_text())
                event['sample_completed_count'] = count
                (path / 'stress.jsonl').write_text(json.dumps(event) + '\n')
            analysis = summarize(paths, acceptance_policy='default')
            self.assertEqual(analysis['assessment']['load_verdict'], expected)
            self.assertEqual(analysis['assessment']['validity_verdict'], 'pass')

    def test_missing_core_measurement_never_produces_a_valid_report(self):
        paths = self.complete_pairs()
        row = json.loads((paths[-1] / 'resource_samples.jsonl').read_text())
        row.pop('cpu_process_pct_total')
        (paths[-1] / 'resource_samples.jsonl').write_text(json.dumps(row) + '\n')
        analysis = summarize(paths, acceptance_policy='default')
        self.assertEqual(analysis['assessment']['load_verdict'], 'pass')
        self.assertEqual(analysis['assessment']['validity_verdict'], 'inconclusive')
        self.assertTrue(any('cpu_process_pct_total' in reason for reason in analysis['assessment']['reasons']))

    def test_legacy_attempt_counts_do_not_pass_completion_acceptance(self):
        analysis = summarize(self.complete_pairs(completed_counts=False), acceptance_policy='default')
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')
        rules = [rule for case in analysis['report_status']['acceptance_evaluation']['cases'].values()
                 for rule in case['rules'] if rule['metric_id'] == 'throughput_ratio']
        self.assertTrue(all(rule['observed_relation'] == 'unavailable' for rule in rules))

    def test_reusing_one_baseline_does_not_establish_three_strict_comparisons(self):
        paths = self.complete_pairs()
        for path in paths[1::2]:
            run = json.loads((path / 'run.json').read_text())
            run['baseline_run_id'] = 'baseline-0'
            (path / 'run.json').write_text(json.dumps(run))
        analysis = summarize([paths[0], *paths[1::2]], acceptance_policy='default')
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')
        self.assertIn('Independent comparison eligibility is unverified', analysis['report_status']['reasons'])
        self.assertEqual(analysis['assessment']['validity_verdict'], 'inconclusive')

    def test_exploratory_baselines_cannot_complete_three_distinct_strict_baselines(self):
        paths = self.complete_pairs((2, 2, 2, 2, 2))
        for path in (paths[3], paths[5]):
            run = json.loads((path / 'run.json').read_text())
            run['baseline_run_id'] = 'baseline-0'
            (path / 'run.json').write_text(json.dumps(run))
        original = matrix_reports.linked_pair
        def exploratory_references(data, baseline, *args, **kwargs):
            pair = original(data, baseline, *args, **kwargs)
            if baseline['run']['run_id'] in ('baseline-3', 'baseline-4'):
                pair['strict_eligible'] = False
            return pair
        with patch.object(matrix_reports, 'linked_pair', side_effect=exploratory_references):
            analysis = summarize(paths, acceptance_policy='default')
        sdk = next(group for group in analysis['groups'] if group['conditions']['scenario'] == 'sdk_light')
        self.assertEqual((sdk['strict_paired_repetitions'], sdk['independent_baselines']), (3, 3))
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')
        self.assertFalse(analysis['acceptance_input']['cases'][sdk['group_id']]['comparison_eligible'])

    def test_cli_automatically_evaluates_and_saves_the_resolved_profile(self):
        path = self.fixtures.run_fixture('one')
        output = self.fixtures.root / 'auto-report'
        command = Path(__file__).with_name('generate_matrix_report.py')
        result = subprocess.run([sys.executable, str(command), str(path), '--output', str(output)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        analysis = json.loads((output / 'matrix_summary.json').read_text())
        self.assertEqual(analysis['acceptance_gate'], 'evaluated')
        self.assertEqual(analysis['acceptance_policy_source']['kind'], 'project_default')
        self.assertTrue((output / 'resolved_acceptance_profile.json').is_file())
        self.assertEqual(analysis['report_status']['verdict'], 'inconclusive')

    def test_explicit_profiles_override_defaults_and_no_evaluation_stays_available(self):
        self.assertEqual(select_acceptance_policy({}, None), 'custom')
        self.assertEqual(select_acceptance_policy(None, None), 'default')
        self.assertEqual(select_acceptance_policy(None, 'none'), 'none')
        with self.assertRaises(ValueError):
            select_acceptance_policy({}, 'none')
        path = self.fixtures.run_fixture('none')
        self.assertEqual(summarize([path], acceptance_policy='none')['acceptance_gate'], 'not_evaluated')

    def test_default_device_and_framework_matching_do_not_guess_missing_targets(self):
        groups = [{'group_id': 'baseline', 'conditions': {'platform': 'cocos', 'native_platform': 'android',
                                                        'device': {'model': 'Fixture'}, 'scenario': 'baseline'}},
                  {'group_id': 'sdk', 'conditions': {'platform': 'cocos', 'native_platform': 'android',
                                                   'device': {'model': 'Fixture'}, 'scenario': 'sdk_light'}}]
        profile, _ = resolve_default_acceptance(groups)
        rules = profile['cases']['sdk']['rules']
        self.assertEqual([rule['metric_id'] for rule in rules], ['throughput_ratio'])
        groups[1]['conditions']['device']['model'] = 'Other'
        with self.assertRaises(ValueError):
            resolve_default_acceptance(groups)


if __name__ == '__main__':
    unittest.main()
