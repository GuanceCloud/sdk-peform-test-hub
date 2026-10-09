"""Android suite planning and execution with sanitized artifacts; no device access."""
from contextlib import nullcontext, redirect_stdout
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import android_runner
import test_android_compare
from preserved_compare import matrix_cases, matrix_resolution
from test_runner_parity import arguments

ROOT = Path(__file__).resolve().parents[2]


class AndroidMatrixTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_android_compare.AndroidCompareTests()
        self.fixture.setUp()
        self.output = self.fixture.output
        self.observed = []
        self.mismatch = False

    def tearDown(self):
        self.fixture.tearDown()

    def fake_case(self, args, profile, source_environment):
        self.observed.append((copy.deepcopy(profile), copy.deepcopy(args.resolution)))
        capture = io.StringIO()
        with redirect_stdout(capture):
            code = self.fixture.fake_case(args, profile, source_environment)
        result = json.loads(capture.getvalue())
        path = Path(result['run_dir']) / 'run.json'
        run = json.loads(path.read_text())
        command = android_runner.intent_arguments(args, profile, 'fixture-launch', {})
        for index, token in enumerate(command):
            if token in ('--ez', '--ei', '--ef'):
                key, value = command[index + 1:index + 3]
                if key == 'enable_file_datastore':
                    key = 'use_file_datastore'
                run['config'][key] = (value == 'true' if token == '--ez' else
                                      int(value) if token == '--ei' else float(value))
        run['requested_config'] = copy.deepcopy(profile)
        run['requested_config']['measurement'] = {'sample_interval_ms': 1000}
        if self.mismatch and args.scenario != 'baseline':
            run['config']['log_sampling_rate'] = 0.25
        path.write_text(json.dumps(run))
        print(json.dumps(result))
        return code

    def execute(self, suite='sampling', repetitions=1):
        command = ['--target', 'simulator', '--device', 'emulator-test', '--mode', 'matrix',
                   '--suite', suite, '--repetitions', str(repetitions), '--duration-seconds', '1',
                   '--warmup-seconds', '0', '--cooldown-seconds', '0', '--output', str(self.output)]
        with patch.object(android_runner, 'check_target') as check, \
                patch.object(android_runner, 'device_lock', return_value=nullcontext()), \
                patch.object(android_runner, 'device_fixture', return_value=nullcontext({})), \
                patch.object(android_runner, 'run_case', side_effect=self.fake_case), \
                patch.object(android_runner, 'adb') as adb, redirect_stdout(io.StringIO()), \
                patch('sys.stderr', new_callable=io.StringIO):
            result = android_runner.main(command)
            check.assert_called_once()
            adb.assert_not_called()
        return result

    def test_shared_entry_plans_both_targets_without_device_or_endpoints(self):
        for target in ('device', 'simulator'):
            output = self.output / target
            result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/run.py'),
                '--platform', 'android', '--target', target, '--mode', 'matrix', '--suite', 'sampling',
                '--repetitions', '3', '--plan-only', '--output', str(output)],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            matrix = json.loads(Path(result.stdout.strip()).read_text())
            self.assertEqual(matrix['platform'], 'android')
            self.assertEqual(matrix['framework'], 'native')
            self.assertEqual(matrix['suite'], 'sampling')
            self.assertEqual(matrix['status'], 'planned')
            self.assertFalse(matrix['performance_eligible'])
            self.assertEqual(len(matrix['cases']), 48)
            self.assertEqual(len({case['matrix_case_id'] for case in matrix['cases']}), 48)
            for baseline, sdk in zip(matrix['cases'][::2], matrix['cases'][1::2]):
                self.assertEqual(sdk['baseline_case_id'], baseline['matrix_case_id'])
                self.assertEqual(sdk['profile'], baseline['profile'])
                self.assertEqual(sdk['repetition'], baseline['repetition'])
                self.assertEqual(sdk['rate'], baseline['rate'])
            for percent in (0, 10, 50, 100):
                profile = json.loads((output / f'profiles/sample-{percent}.json').read_text())
                self.assertEqual(profile['sdk_config']['log_sample_rate'], percent)
                self.assertEqual(profile['sdk_config']['trace_sample_rate'], percent)
            self.assertTrue((output / 'resolved-config.json').exists())
            self.assertFalse((output / 'runs').exists())
            self.assertFalse((output / 'matrix_report.html').exists())

    def test_plan_only_never_uses_adb_installation_or_http_fixture(self):
        with patch.object(android_runner, 'adb') as adb, \
                patch.object(android_runner, 'device_fixture') as fixture, \
                patch.object(android_runner, 'run_case') as execute, \
                patch.object(android_runner, 'validate_connection') as connection, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(android_runner.main(['--target', 'device', '--suite', 'modules',
                '--plan-only', '--app', '/missing/test.apk', '--seconds', '65',
                '--warmup-seconds', '2', '--cooldown-seconds', '0', '--repetitions', '1',
                '--light-rate', '30', '--medium-rate', '100', '--threads', '4',
                '--output', str(self.output)]), 0)
        adb.assert_not_called()
        fixture.assert_not_called()
        execute.assert_not_called()
        connection.assert_not_called()
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(len(matrix['cases']), 16)
        self.assertEqual({case['rate'] for case in matrix['cases']}, {30, 100})
        profile = json.loads((self.output / matrix['cases'][0]['profile']).read_text())
        for field, value in (('duration_seconds', 65), ('warmup_seconds', 2),
                             ('cooldown_seconds', 0), ('thread_count', 4)):
            self.assertEqual(profile['workload'][field], value)

    def test_suites_map_to_supported_host_inputs_without_mutating_profile(self):
        for suite, count in (('core', 1), ('modules', 4), ('sampling', 4), ('storage', 10)):
            args = arguments(['--mode', 'matrix', '--suite', suite])
            profile = android_runner.profile_for(args)
            before = copy.deepcopy(profile)
            variants = android_runner.suite_profiles(args, profile)
            self.assertEqual(len(variants), count)
            self.assertEqual(profile, before)
            for variant in variants.values():
                command = android_runner.intent_arguments(args, variant, 'launch', {})
                for field in variant['sdk_config']:
                    self.assertIn(field.replace('_sample_rate', '_sampling_rate'), command)
        args = arguments(['--mode', 'matrix', '--suite', 'modules'])
        variants = android_runner.suite_profiles(args, android_runner.profile_for(args))
        self.assertEqual(variants['log']['modules'], dict(log=True, rum=False, trace=False, replay=False))
        self.assertTrue(variants['full']['modules']['replay'])
        self.assertEqual([value['modules']['replay'] for value in variants.values()], [False, False, False, True])

    def test_suite_sources_record_overrides_even_when_equal_to_parent_values(self):
        for suite, variant, field in (('sampling', 'sample-100', 'sampling.log_percent'),
                                      ('storage', 'page-10', 'extensions.android.sdk_config.page_size')):
            args = arguments(['--mode', 'matrix', '--suite', suite, '--threads', '4'])
            profile, args.resolution = android_runner.resolve_profile(args)
            variants = android_runner.suite_profiles(args, profile)
            case = next(case for case in matrix_cases(variants) if case['variant_id'] == variant)
            evidence = matrix_resolution(args, variants[variant], case)
            self.assertEqual(evidence['config_sources'][field], 'suite_variant')
            self.assertEqual(evidence['config_sources']['workload.thread_count'], 'cli')
            self.assertEqual(evidence['resolved_config']['workload']['thread_count'], 4)
            self.assertEqual(evidence['resolved_config']['upload_drain'], args.upload_drain)
            self.assertEqual(evidence['resolved_config']['pending_upload_policy'], args.pending_upload_policy)
            if suite == 'storage':
                self.assertNotEqual(evidence['config_sources']['extensions.android.sdk_config.compress'],
                                    'suite_variant')

    def test_sampling_execution_keeps_profiles_pairs_and_report_groups_separate(self):
        self.assertEqual(self.execute(repetitions=2), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['status'], 'completed')
        self.assertEqual(len(self.observed), 32)
        self.assertEqual({case['device_id'] for case in matrix['cases']}, {'emulator-test'})
        for baseline, sdk in zip(matrix['cases'][::2], matrix['cases'][1::2]):
            self.assertEqual(sdk['baseline_run_id'], baseline['run_id'])
        for profile, evidence in self.observed:
            self.assertEqual(evidence['resolved_config']['sampling']['log_percent'],
                             profile['sdk_config']['log_sample_rate'])
            self.assertEqual(evidence['invocation']['parent_mode'], 'matrix')
            self.assertEqual(evidence['config_sources']['sampling.log_percent'], 'suite_variant')
            self.assertIsNone(evidence['applied_config'])
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertEqual(len(summary['runs']), 32)
        self.assertEqual(len(summary['groups']), 16)
        self.assertTrue(all(group['valid_repetitions'] == 2 for group in summary['groups']))
        self.assertEqual(sum(row['pair']['eligible'] for row in summary['runs']), 16)
        self.assertTrue((self.output / 'matrix_report.html').exists())

    def test_module_and_storage_variants_reach_child_resolution(self):
        for suite in ('modules', 'storage'):
            self.output = self.fixture.fixture.root / suite
            self.observed = []
            self.assertEqual(self.execute(suite), 0)
            for profile, evidence in self.observed:
                extension = evidence['resolved_config']['extensions']['android']
                self.assertEqual(extension['modules'], profile['modules'])
                for field in ('compress', 'page_size', 'sync_sleep_time_ms', 'enable_file_datastore'):
                    self.assertEqual(extension['sdk_config'][field], profile['sdk_config'][field])

    def test_wrong_host_variant_stops_and_preserves_partial_evidence(self):
        self.mismatch = True
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.observed), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['status'], 'failed')
        self.assertIn('log_sampling_rate', matrix['cases'][1]['reason'])
        self.assertEqual(matrix['cases'][2]['status'], 'pending')
        self.assertTrue(Path(matrix['cases'][1]['run_dir']).exists())
        self.assertTrue((self.output / 'matrix_report.html').exists())
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertEqual(len(summary['runs']), 1)
        self.assertEqual(len(summary['excluded']), 1)
        self.assertFalse(any(row['pair']['eligible'] for row in summary['runs']))

    def test_failed_upload_stops_suite_before_next_configuration(self):
        self.fixture.fail_at = 1
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.observed), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][1]['status'], 'failed')
        self.assertEqual(matrix['cases'][2]['status'], 'pending')

    def test_invalid_requests_and_output_reuse_fail_before_device_access(self):
        cases = (['--suite', 'privacy'], ['--suite', 'unknown'],
                 ['--suite', 'sampling', '--log-sample-rate', '25'],
                 ['--suite', 'sampling', '--trace-sample-rate', '25'],
                 ['--fresh-install'], ['--preflight'], ['--compare-replay'],
                 ['--tiers', 'light'], ['--repetitions', '0'],
                 ['--profile', str(ROOT / 'android/configs/native-browsing.json')])
        for extra in cases:
            with self.subTest(extra=extra), patch.object(android_runner, 'adb') as adb, \
                    patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                android_runner.main(['--target', 'device', '--device', 'selected', '--mode', 'matrix', *extra])
            adb.assert_not_called()
        self.output.mkdir()
        original = '{"retained": true}\n'
        (self.output / 'matrix.json').write_text(original)
        with patch.object(android_runner, 'adb') as adb, patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
            android_runner.main(['--target', 'device', '--device', 'selected', '--mode', 'matrix',
                                 '--app', '/test.apk', '--output', str(self.output)])
        adb.assert_not_called()
        self.assertEqual((self.output / 'matrix.json').read_text(), original)


if __name__ == '__main__':
    unittest.main()
