"""Heat accumulation regressions using sanitized artifacts, without devices."""
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from portable_report_core import invoke, pair_context_reasons
from generate_matrix_report import summarize
from generate_report import comparison, load_run
import test_cocos_compare as cocos_tests
import test_matrix_report as matrix_tests


class ThermalPairingTests(unittest.TestCase):
    def test_python_and_bundled_core_agree_on_thermal_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_context.json').read_text())
        raw = invoke({'operation': 'pair_context_reasons', 'pairs': fixture['pairs']}, fixture['pairs'])
        self.assertEqual(pair_context_reasons(fixture['pairs']), raw)
        for case, reasons in fixture['expected'].items():
            self.assertEqual(raw[case]['reasons'], reasons, case)

    def test_observed_limits_on_either_side_reject_both_comparison_kinds(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_context.json').read_text())
        for platform in ('ios', 'cocos'):
            for kind in ('sdk_total', 'replay_increment'):
                for side in ('current', 'reference'):
                    for state in (0, 1, 2, 3, None, True, -1, 4, float('nan')):
                        with self.subTest(platform=platform, kind=kind, side=side, state=state):
                            pair = copy.deepcopy(fixture['pairs']['matching'])
                            pair['kind'] = kind
                            for item in ('current', 'reference'):
                                pair[item]['run']['platform'] = platform
                            pair[side]['resource_samples'] = [{'phase': 'measured', 'thermal_state': state}]
                            result = pair_context_reasons({'pair': pair})['pair']
                            self.assertEqual(bool(result['thermal_reasons']), type(state) is not int or state not in (0, 1))

    def test_android_keeps_initial_state_matching_and_private_samples_stay_private(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_context.json').read_text())
        pair = copy.deepcopy(fixture['pairs']['matching'])
        for side in ('current', 'reference'):
            pair[side]['run'].update(platform='android', native_platform='android')
        pair['current']['run']['environment']['thermal_state'] = 1
        self.assertIn('Initial thermal state differs', pair_context_reasons({'pair': pair})['pair']['reasons'])
        pair = copy.deepcopy(fixture['pairs']['matching'])
        pair['current']['resource_samples'] = [{'phase': 'measured', 'thermal_state': 1, 'token': 'private-marker'},
                                              {'phase': 'private-marker', 'thermal_state': 3}]
        with patch('portable_report_core.invoke', wraps=invoke) as call:
            self.assertEqual(pair_context_reasons({'pair': pair})['pair']['reasons'], [])
        self.assertNotIn('private-marker', json.dumps(call.call_args.args[0]))

    def test_allowed_heat_keeps_repetitions_together_and_hot_samples_reject_pair(self):
        fixture = matrix_tests.MatrixReportTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        paths = []
        for index, state in enumerate((0, 1, 0)):
            path = fixture.run_fixture(f'heat-{index}', changes=lambda run, state=state:
                                       run['environment'].update(thermal_state=state))
            paths.append(path)
        result = summarize(paths)
        self.assertEqual(len(result['groups']), 1)
        self.assertEqual(result['groups'][0]['conditions']['initial_thermal_state'], 'nominal_or_fair')
        self.assertEqual([row['initial_thermal_state'] for row in result['runs']], [0, 1, 0])
        current = fixture.run_fixture('heat-sdk', baseline='heat-0', changes=lambda run:
                                      run['environment'].update(thermal_state=1))
        original = (current / 'run.json').read_bytes()
        self.assertTrue(comparison(load_run(current), load_run(paths[0]))['eligible'])
        samples = current / 'resource_samples.jsonl'
        row = json.loads(samples.read_text()); row['thermal_state'] = 2
        samples.write_text(json.dumps(row)+'\n')
        rejected = comparison(load_run(current), load_run(paths[0]))
        self.assertFalse(rejected['eligible'])
        self.assertIn('iOS thermal performance limitation observed', rejected['reasons'])
        self.assertEqual(rejected['deltas'], {})
        self.assertEqual((current / 'run.json').read_bytes(), original)

    def test_cocos_scheduler_continues_across_nominal_fair_launches(self):
        fixture = cocos_tests.CocosCompareTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)

        def case(args, profile, source_environment):
            output = io.StringIO()
            with redirect_stdout(output):
                code = fixture.case(args, profile, source_environment)
            result = json.loads(output.getvalue())
            path = Path(result['run_dir']) / 'run.json'
            run = json.loads(path.read_text())
            run['environment']['thermal_state'] = 0 if args.scenario == 'baseline' else 1
            path.write_text(json.dumps(run))
            print(json.dumps(result))
            return code

        code = fixture.execute(['medium'], run_case=case)
        matrix = json.loads((fixture.output / 'matrix.json').read_text())
        self.assertEqual(code, 0, [case.get('reason') for case in matrix['cases']])
        self.assertEqual(matrix['status'], 'completed')
        self.assertEqual(len(fixture.calls), 3)


if __name__ == '__main__':
    unittest.main()
