import importlib.util
import json
from pathlib import Path
import unittest

from validate_configs import validate

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('ios_matrix', ROOT / 'ios/tools/run_simulator_matrix.py')
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)


class IOSMatrixTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads((ROOT / 'ios/configs/native-default.json').read_text())

    def test_all_generated_variants_validate_without_mutating_input(self):
        original = json.dumps(self.profile, sort_keys=True)
        for suite in ('core', 'modules', 'sampling', 'storage', 'privacy'):
            for name, profile in matrix.suite_profiles(self.profile, suite).items():
                with self.subTest(suite=suite, variant=name):
                    validate(profile)
        self.assertEqual(json.dumps(self.profile, sort_keys=True), original)

    def test_every_sdk_case_has_an_adjacent_same_profile_rate_baseline(self):
        for suite in ('core', 'modules', 'sampling', 'storage', 'privacy'):
            cases = matrix.build_cases(self.profile, 3, suite)
            self.assertEqual(len({case['matrix_case_id'] for case in cases}), len(cases))
            for baseline, sdk in zip(cases[::2], cases[1::2]):
                self.assertEqual(baseline['scenario'], 'baseline')
                self.assertIn(sdk['scenario'], ('sdk_light', 'sdk_medium'))
                for key in ('profile', 'rate', 'repetition'):
                    self.assertEqual(baseline[key], sdk[key])

    def test_sampling_uses_fresh_case_ids_and_disables_error_upsampling(self):
        profiles = matrix.suite_profiles(self.profile, 'sampling')
        self.assertEqual(set(profiles), {'sample-0', 'sample-10', 'sample-50', 'sample-100'})
        for profile in profiles.values():
            self.assertEqual(profile['sdk_config']['FTRumConfig']['sessionOnErrorSampleRate'], 0)
            self.assertEqual(profile['sdk_config']['FTSessionReplayConfig']['sessionReplayOnErrorSampleRate'], 0)
        self.assertEqual(len(matrix.build_cases(self.profile, 3, 'modules')), 48)


if __name__ == '__main__':
    unittest.main()
