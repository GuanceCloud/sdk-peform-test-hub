"""Shared configuration and adapter checks; never contact a device."""
import argparse
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from profile_contract import (ROOT, WORKLOAD_DEFAULTS, canonical_from_legacy, legacy_default,
                              resolve_profile, validate_capability)
from runner_cli import add_common_arguments, add_cocos_arguments, normalize


def arguments(project, extra=(), platform='ios'):
    parser = argparse.ArgumentParser()
    add_common_arguments(parser)
    if project == 'cocos':
        add_cocos_arguments(parser)
    return normalize(parser, parser.parse_args(['--platform', platform, '--framework',
        'cocos' if project == 'cocos' else 'native', '--target', 'device', *extra]))


class ProfileContractTests(unittest.TestCase):
    def test_shared_defaults_and_single_thread_exception(self):
        for project in ('ios', 'cocos'):
            legacy, evidence = resolve_profile(arguments(project))
            work = evidence['resolved_config']['workload']
            for key, value in WORKLOAD_DEFAULTS.items():
                self.assertEqual(work[key], 1 if project == 'cocos' and key == 'thread_count' else value)
            self.assertIsNone(evidence['applied_config'])
            self.assertEqual(legacy['schema_version'], 1)
            self.assertEqual(evidence['resolved_config']['platform'], 'ios')
            self.assertEqual(evidence['resolved_config']['framework'], 'cocos' if project == 'cocos' else 'native')

    def test_legacy_and_canonical_profiles_translate_to_identical_host_inputs(self):
        for project in ('ios', 'cocos'):
            legacy = legacy_default(project)
            canonical = canonical_from_legacy(legacy, 'ios', 'cocos' if project == 'cocos' else 'native')
            with tempfile.TemporaryDirectory() as temporary:
                resolved = []
                for name, value in [('legacy', legacy), ('canonical', canonical)]:
                    path = Path(temporary) / (name + '.json')
                    path.write_text(json.dumps(value))
                    resolved.append(resolve_profile(arguments(project, ['--profile', str(path)]))[0])
                self.assertEqual(resolved[0], resolved[1])
                self.assertEqual(resolved[0], legacy)

    def test_precedence_sampling_conversion_and_sources(self):
        for project, scale, log_group in [('ios', 1, 'FTLoggerConfig'), ('cocos', .01, 'logger')]:
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'profile.json'
                path.write_text(json.dumps({'schema_version': 2, 'workload': {'duration_seconds': 75},
                                            'sampling': {'log_percent': 50}}))
                host, evidence = resolve_profile(arguments(project, ['--profile', str(path),
                    '--duration-seconds', '90', '--trace-sample-rate', '25']))
                self.assertEqual(host['workload']['duration_seconds'], 90)
                self.assertEqual(host['sdk_config'][log_group]['sampleRate'], 50 * scale)
                trace_group = 'FTTraceConfig' if project == 'ios' else 'trace'
                self.assertEqual(host['sdk_config'][trace_group]['sampleRate'], 25 * scale)
                self.assertEqual(evidence['requested_config']['workload']['duration_seconds'], 75)
                self.assertEqual(evidence['config_sources']['workload.duration_seconds'], 'cli')
                self.assertEqual(evidence['config_sources']['sampling.log_percent'], 'profile')
                self.assertEqual(evidence['config_sources']['workload.warmup_seconds'], 'shared_default')

    def test_profile_baseline_rate_is_not_replaced_by_cli_default(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text('{"schema_version":2,"workload":{"baseline_rate_per_second":75}}')
            args = arguments('cocos', ['--profile', str(path), '--scenario', 'baseline'])
            resolve_profile(args)
            self.assertEqual(args.baseline_rate, 75)

    def test_legacy_fractional_sampling_round_trips_integer_percentages(self):
        profile = legacy_default('cocos')
        profile['sdk_config']['logger']['sampleRate'] = .29
        profile['sdk_config']['trace']['sampleRate'] = .57
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps(profile))
            host, evidence = resolve_profile(arguments('cocos', ['--profile', str(path)]))
            self.assertEqual(evidence['resolved_config']['sampling'], {'log_percent': 29, 'trace_percent': 57})
            self.assertEqual(host, profile)

    def test_unknown_private_unsupported_and_wrong_identity_fields_fail(self):
        cases = [dict(schema_version=1.0), dict(schema_version=2.0),
                 dict(schema_version=2, workload={'duraton_seconds': 60}),
                 dict(schema_version=2, workload={'thread_count': 2}),
                 dict(schema_version=2, platform='android'),
                 dict(schema_version=2, sampling={'log_percent': 1.5}),
                 dict(schema_version=2, extensions={'cocos': {'sdk_config': {'logger': {'sampleRate': .5}}}}),
                 dict(schema_version=2, extensions={'cocos': {'sdk_config': {'sdk': {'datakitUrl': 'private'}}}}),
                 dict(schema_version=2, extensions={'cocos': {'engine': {'scene': 'battle_3d'}}}),
                 dict(schema_version=2, extensions={'ios': {}})]
        for value in cases:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'profile.json'
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    resolve_profile(arguments('cocos', ['--profile', str(path)]))

    def test_partial_legacy_profile_records_only_supplied_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text('{"schema_version":1,"workload":{"duration_seconds":70}}')
            _, evidence = resolve_profile(arguments('ios', ['--profile', str(path)]))
            self.assertEqual(evidence['config_sources']['workload.duration_seconds'], 'profile')
            self.assertEqual(evidence['config_sources']['workload.warmup_seconds'], 'shared_default')

    def test_ios_native_only_rejections_are_checked_before_launch(self):
        for extension in ({'sdk_reference_version': 'unsupported'},
                          {'sdk_config': {'FTSDKConfig': {'remoteConfiguration': True}}},
                          {'sdk_config': {'FTSDKConfig': {'syncPageSize': 10001}}},
                          {'sdk_config': {'FTSessionReplayConfig': {'externalRecorderMode': True}}}):
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'profile.json'
                path.write_text(json.dumps({'schema_version': 2, 'extensions': {'ios': extension}}))
                with self.assertRaises(ValueError):
                    resolve_profile(arguments('ios', ['--profile', str(path)]))

    def test_documented_mappings_match_actual_resolved_defaults(self):
        for project in ('ios', 'cocos'):
            host, evidence = resolve_profile(arguments(project))
            mapping = json.loads((ROOT / project / 'configs/parameter-mappings.json').read_text())
            for row in mapping['parameters']:
                value = evidence['resolved_config']
                for part in row['profile'].split('.'):
                    value = value[part]
                self.assertEqual(value, row['default'])
                if row['host'].startswith('--'):
                    continue
                applied = host
                for part in row['host'].split('.'):
                    applied = applied[part]
                self.assertEqual(applied, value / 100 if row['conversion'] == 'percent_divided_by_100' else value)

    def test_capability_rejection_happens_without_device_access(self):
        for options in (['--mode', 'network'], ['--mode', 'matrix'], ['--fresh-install'],
                        ['--target', 'simulator']):
            with self.assertRaises(ValueError):
                validate_capability(arguments('cocos', options))

    def test_cocos_shared_matrix_plans_both_platforms_without_a_gate_or_device(self):
        with tempfile.TemporaryDirectory() as temporary:
            for platform in ('ios', 'android'):
                result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/run.py'),
                    '--platform', platform, '--framework', 'cocos', '--target', 'device',
                    '--mode', 'matrix', '--suite', 'core', '--plan-only', '--repetitions', '1',
                    '--duration-seconds', '75', '--log-sample-rate', '25', '--threads', '1',
                    '--output', str(Path(temporary) / platform)], text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                manifest = Path(result.stdout.strip())
                matrix = json.loads(manifest.read_text())
                self.assertEqual(matrix['native_platforms'], [platform])
                self.assertEqual(len(matrix['cases']), 3)
                profile = json.loads((manifest.parent / matrix['cases'][0]['profile']).read_text())
                self.assertEqual(profile['workload']['duration_seconds'], 75)
                self.assertEqual(profile['sdk_config']['logger']['sampleRate'], .25)
                evidence = json.loads((manifest.parent / 'resolved-config.json').read_text())
                self.assertEqual(evidence['resolved_config']['platform'], platform)
                self.assertIsNone(evidence['applied_config'])

    def test_cocos_invalid_config_never_reaches_prepare(self):
        spec = importlib.util.spec_from_file_location('contract_cocos_runner', ROOT / 'cocos/tools/run.py')
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        for options in (['--threads', '2'], ['--mode', 'compatibility'], ['--fresh-install'],
                        ['--mode', 'compare', '--replay', 'off']):
            with patch.object(runner.AndroidAdapter, 'prepare') as prepare, patch('sys.stderr', new_callable=io.StringIO):
                self.assertNotEqual(runner.main(['--platform', 'android', '--device', 'test', *options]), 0)
                prepare.assert_not_called()

    def test_ios_compare_uses_identical_isolated_core_matrix_for_both_targets(self):
        spec = importlib.util.spec_from_file_location('contract_ios_runner', ROOT / 'ios/tools/run.py')
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        for target in ('device', 'simulator'):
            args = arguments('ios', ['--mode', 'compare', '--target', target])
            command = runner.command(args, Path('/profile.json'))
            self.assertTrue(command[1].endswith('run_' + target + '_matrix.py'))
            self.assertEqual(command[command.index('--suite') + 1], 'core')


if __name__ == '__main__':
    unittest.main()
