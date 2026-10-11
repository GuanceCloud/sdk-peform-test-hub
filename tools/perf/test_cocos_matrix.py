"""Offline Cocos matrix checks. No device, SDK initialization or gate creation."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('cocos_plan_matrix', ROOT / 'cocos/tools/plan_matrix.py')
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


class CocosMatrixTests(unittest.TestCase):
    def setUp(self):
        self.fixture_profile = ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json'
        self.profile = planner.bounded_json(self.fixture_profile)

    def test_core_pairs_preserve_workload_and_independent_repetitions(self):
        matrix, files = planner.build_plan(self.profile, tiers=('light', 'medium'))
        self.assertEqual(len(matrix['cases']), 36)
        self.assertEqual(len(files), 36)
        by_id = {case['matrix_case_id']: case for case in matrix['cases']}
        self.assertEqual(len(by_id), 36)
        for case in matrix['cases']:
            self.assertEqual(case['status'], 'pending')
            self.assertNotIn('run_dir', case)
            if case['scenario'] == 'baseline':
                self.assertFalse(case['replay_enabled'])
                self.assertNotIn('baseline_case_id', case)
                continue
            baseline = by_id[case['baseline_case_id']]
            for key in ('rate', 'native_platform', 'repetition', 'variant'):
                self.assertEqual(case[key], baseline[key])
            if case['replay_enabled']:
                control = by_id[case['replay_control_case_id']]
                self.assertFalse(control['replay_enabled'])
                self.assertEqual(control['scenario'], case['scenario'])
        self.assertEqual(matrix['estimated_serial_seconds'], 36 * (10 + 60 + 300) + 35 * 15)
        self.assertEqual(matrix['upload_drain_timeout_seconds'], 300)

    def test_replay_scan_changes_both_image_limits_without_changing_game(self):
        matrix, files = planner.build_plan(self.profile, suite='replay', platforms=('ios',), repetitions=1)
        self.assertEqual(len(matrix['cases']), 36)
        presets = planner.bounded_json(planner.PRESETS)
        variants = set()
        for contents in files.values():
            value = json.loads(contents)
            self.assertEqual(value['engine'], self.profile['engine'])
            replay = value['sdk_config']['replay']
            quality = replay['imagePolicy']['quality']
            self.assertEqual(replay['imagePolicy'], presets[quality]['imagePolicy'])
            self.assertEqual(replay['maxImageDimension'], presets[quality]['maxImageDimension'])
            variants.add((replay['captureFps'], quality))
        self.assertEqual(len(variants), 12)

    def test_engine_scan_keeps_replay_and_core_excludes_high_fps(self):
        matrix, files = planner.build_plan(self.profile, suite='engine', repetitions=1)
        self.assertEqual(len(matrix['cases']), 36)
        values = [json.loads(contents) for contents in files.values()]
        self.assertEqual({p['engine']['target_fps'] for p in values}, {30, 60})
        self.assertTrue(all(p['sdk_config']['replay'] == self.profile['sdk_config']['replay'] for p in values))
        self.assertEqual(self.profile, planner.bounded_json(self.fixture_profile))

    def test_cocos_scene_suite_preserves_controls_and_concurrency(self):
        matrix, files = planner.build_plan(self.profile, suite='cocos', platforms=('ios',), tiers=('light','medium'), repetitions=1)
        self.assertEqual(len(matrix['cases']), 36)
        values = [json.loads(v) for v in files.values()]
        self.assertEqual({p['engine']['scene'] for p in values}, {'static_ui','moving_2d','node_churn'})
        for p in values:
            self.assertEqual(p['workload']['producer_count'], 8)
            self.assertEqual(p['workload']['max_inflight_samples'], 256)
            self.assertEqual(p['workload']['thread_count'], 1)
        for field, value in [('producer_count',0),('max_inflight_samples',4097)]:
            bad = copy.deepcopy(self.profile); bad['workload'][field] = value
            with self.assertRaises(ValueError): planner.build_plan(bad)

    def test_full_suite_combines_every_suite_and_defaults_to_both_tiers(self):
        matrix, files = planner.build_plan(
            self.profile, suite='full', platforms=('android',), repetitions=3)
        self.assertEqual(matrix['suite'], 'full')
        self.assertEqual(matrix['native_platforms'], ['android'])
        self.assertEqual(matrix['workload_tiers'], ['light', 'medium'])
        self.assertEqual(len(matrix['cases']), 666)
        self.assertEqual(len(files), 666)
        identifiers = [case['matrix_case_id'] for case in matrix['cases']]
        self.assertEqual(len(set(identifiers)), 666)
        self.assertEqual(
            {identifier.split('-full-', 1)[1].split('-', 1)[0] for identifier in identifiers},
            {'core', 'replay', 'engine', 'cocos', 'extended'},
        )

    def test_full_cli_defaults_to_both_workload_tiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'android-full'
            subprocess.run([
                sys.executable, str(ROOT / 'cocos/tools/plan_matrix.py'), 'plan',
                '--profile', str(self.fixture_profile),
                '--suite', 'full', '--platforms', 'android', '--output', str(output),
            ], check=True, capture_output=True, text=True)
            matrix = json.loads((output / 'matrix.json').read_text())
            self.assertEqual(matrix['workload_tiers'], ['light', 'medium'])
            self.assertEqual(len(matrix['cases']), 666)

    def test_planner_requires_explicit_legacy_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'plan'
            command = [sys.executable, str(ROOT / 'cocos/tools/plan_matrix.py'),
                       'plan', '--output', str(output)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('--profile', result.stderr)
            self.assertFalse(output.exists())
            result = subprocess.run(command + ['--profile', str(
                ROOT / 'cocos/configs/gameplay-scripted-creator3.json')],
                capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('single and compare only', result.stderr)
            self.assertFalse(output.exists())

    def test_stage_preserves_identity_and_rejects_modified_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            matrix, files = planner.build_plan(self.profile, repetitions=1, platforms=('android',))
            manifest = planner.write_plan(root / 'plan', matrix, files)
            case = matrix['cases'][1]
            target = root / 'next-case.json'
            planner.stage_case(manifest, case['matrix_case_id'], target)
            expected = files[case['profile']]
            self.assertEqual(target.read_bytes(), expected)
            source = manifest.parent / case['profile']
            value = json.loads(source.read_bytes()); value['engine']['target_fps'] = 30
            source.write_bytes(planner.encode(value))
            with self.assertRaisesRegex(ValueError, 'hash'):
                planner.stage_case(manifest, case['matrix_case_id'], target)
            self.assertEqual(target.read_bytes(), expected)

    def test_unsupported_or_invalid_inputs_fail_before_output(self):
        for patch in ({'creator_version': '2.4'}, {'execution': False}):
            value = copy.deepcopy(self.profile); value.update(patch)
            with self.assertRaises(ValueError):
                planner.build_plan(value)
        value = copy.deepcopy(self.profile); value['engine']['scene'] = 'battle_3d'
        with self.assertRaisesRegex(ValueError, '3D scene adapter'):
            planner.build_plan(value)
        with self.assertRaises(ValueError):
            planner.build_plan(self.profile, platforms=('ios', 'ios'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'oversized.json'; path.write_bytes(b' ' * 65537)
            with self.assertRaises(ValueError):
                planner.bounded_json(path)

    def test_pending_plan_cannot_become_a_performance_report(self):
        from generate_matrix_report import collect_inputs, summarize
        with tempfile.TemporaryDirectory() as tmp:
            matrix, files = planner.build_plan(self.profile)
            manifest = planner.write_plan(Path(tmp) / 'plan', matrix, files)
            paths, links, pending = collect_inputs([], [manifest])
            self.assertEqual(paths, [])
            self.assertEqual(links, {})
            self.assertEqual(len(pending), 18)
            report = summarize(paths, links, planned_excluded=pending)
            self.assertEqual(report['groups'], [])
            self.assertEqual(len(report['pending']), 18)
            self.assertEqual(report['excluded'], [])
            self.assertEqual(report['report_status']['planned_count'], 18)
            self.assertEqual(report['report_status']['excluded_count'], 0)


if __name__ == '__main__':
    unittest.main()
