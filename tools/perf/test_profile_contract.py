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

from profile_contract import (ROOT, REGISTRY, WORKLOAD_DEFAULTS, SAMPLING_DEFAULTS,
                              canonical_from_legacy, legacy_default,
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
    def test_maintained_performance_profiles_resolve_to_20000_log_records(self):
        cases = [('android', 'android', name) for name in
                 ('native-default.json', 'native-browsing.json',
                  'native-usage-stress-sqlite.json', 'native-uncompressed.json')]
        cases += [('ios', 'ios', name) for name in
                  ('native-default.json', 'native-browsing.json', 'runner-default.json',
                   'native-compatibility.json', 'native-network.json', 'native-rum-network.json')]
        cases += [('cocos', platform, f'gameplay-scripted-creator{version}.json')
                  for platform in ('android', 'ios') for version in (2, 3)]
        for project, platform, name in cases:
            with self.subTest(project=project, platform=platform, profile=name):
                host, _ = resolve_profile(arguments(project, ['--profile',
                    str(ROOT / project / 'configs' / name)], platform=platform))
                sdk = host['sdk_config']
                count = (sdk['log_cache_limit_count'] if project == 'android' else
                         sdk['FTLoggerConfig' if project == 'ios' else 'logger']['logCacheLimitCount'])
                self.assertEqual(count, 20000)
        for version in (2, 3):
            bundled = json.loads((ROOT / f'cocos/creator{version}/assets/resources/perf-profile.json').read_text())
            maintained = json.loads((ROOT / f'cocos/configs/gameplay-scripted-creator{version}.json').read_text())
            self.assertEqual(bundled, maintained)

    def test_android_log_cache_override_is_validated_before_device_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            for count in (1000, 20000, 2147483647, 999, 2147483648, 1000.5, None, '20000', True):
                path.write_text(json.dumps({'schema_version': 2, 'extensions': {'android': {
                    'sdk_config': {'log_cache_limit_count': count}}}}))
                args = arguments('android', ['--profile', str(path)], platform='android')
                with self.subTest(count=count):
                    if type(count) is not int or count not in (1000, 20000, 2147483647):
                        with self.assertRaises(ValueError): resolve_profile(args)
                    else:
                        host, evidence = resolve_profile(args)
                        self.assertEqual(host['sdk_config']['log_cache_limit_count'], count)
                        self.assertEqual(evidence['config_sources']['extensions.android.sdk_config.log_cache_limit_count'], 'profile')

    def test_cocos_explicit_log_cache_capacity_overrides_default_and_rejects_invalid_values(self):
        default, _ = resolve_profile(arguments('cocos', platform='android'))
        self.assertEqual(default['sdk_config']['logger']['logCacheLimitCount'], 20000)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            for version in (1, 2):
                for count in (1000, 20000, 2147483647, 999, 2147483648, 1000.5, None, '20000', True):
                    if version == 1:
                        source = legacy_default('cocos')
                        source['sdk_config']['logger']['logCacheLimitCount'] = count
                    else:
                        source = {'schema_version': 2, 'extensions': {'cocos': {
                            'sdk_config': {'logger': {'logCacheLimitCount': count}}}}}
                    path.write_text(json.dumps(source))
                    args = arguments('cocos', ['--profile', str(path)], platform='android')
                    with self.subTest(version=version, count=count):
                        if type(count) is not int or count not in (1000, 20000, 2147483647):
                            with self.assertRaises(ValueError): resolve_profile(args)
                        else:
                            host, evidence = resolve_profile(args)
                            self.assertEqual(host['sdk_config']['logger']['logCacheLimitCount'], count)
                            key = 'extensions.cocos.sdk_config.logger.logCacheLimitCount'
                            self.assertEqual(evidence['resolved_config']['extensions']['cocos']['sdk_config']['logger']['logCacheLimitCount'], count)
                            self.assertEqual(evidence['config_sources'][key], 'profile')

    def test_each_common_field_obeys_profile_cli_precedence_and_host_mapping(self):
        cli_names = {
            'duration_seconds': '--duration-seconds', 'warmup_seconds': '--warmup-seconds',
            'cooldown_seconds': '--cooldown-seconds', 'repetitions': '--repetitions',
            'baseline_rate_per_second': '--baseline-rate', 'light_rate_per_second': '--light-rate',
            'medium_rate_per_second': '--medium-rate', 'thread_count': '--threads',
            'log_percent': '--log-sample-rate', 'trace_percent': '--trace-sample-rate',
        }
        for project in ('android', 'ios'):
            for group in ('workload', 'sampling'):
                for field, spec in REGISTRY[group].items():
                    with self.subTest(project=project, field=field), tempfile.TemporaryDirectory() as temporary:
                        profile_value = spec['minimum'] if spec['minimum'] != spec['default'] else spec['maximum']
                        cli_value = spec['maximum'] if spec['maximum'] != profile_value else spec['default']
                        path = Path(temporary) / 'profile.json'
                        path.write_text(json.dumps({'schema_version': 2, group: {field: profile_value}}))
                        extra = ['--profile', str(path)]
                        if field == 'baseline_rate_per_second':
                            extra += ['--scenario', 'baseline']
                        if field in ('cooldown_seconds', 'repetitions'):
                            extra += ['--mode', 'compare']
                        option = cli_names[field]
                        profile_host, profile_evidence = resolve_profile(arguments(project, extra,
                            platform=project))
                        cli_host, cli_evidence = resolve_profile(arguments(project,
                            [*extra, option, str(cli_value)], platform=project))
                        key = f'{group}.{field}'
                        self.assertEqual(profile_evidence['resolved_config'][group][field], profile_value)
                        self.assertEqual(profile_evidence['config_sources'][key], 'profile')
                        self.assertEqual(cli_evidence['resolved_config'][group][field], cli_value)
                        self.assertEqual(cli_evidence['config_sources'][key], 'cli')
                        if group == 'sampling':
                            host_key = ('log_sample_rate' if field == 'log_percent' else 'trace_sample_rate')
                            if project == 'ios':
                                host_key = 'FTLoggerConfig' if field == 'log_percent' else 'FTTraceConfig'
                                self.assertEqual(profile_host['sdk_config'][host_key]['sampleRate'], profile_value)
                                self.assertEqual(cli_host['sdk_config'][host_key]['sampleRate'], cli_value)
                            else:
                                self.assertEqual(profile_host['sdk_config'][host_key], profile_value)
                                self.assertEqual(cli_host['sdk_config'][host_key], cli_value)
                        elif field != 'baseline_rate_per_second':
                            self.assertEqual(profile_host['workload'][field], profile_value)
                            self.assertEqual(cli_host['workload'][field], cli_value)

    def test_sampling_zero_25_and_100_percent_reaches_host_units(self):
        for project in ('android', 'ios'):
            for percent in (0, 25, 100):
                with self.subTest(project=project, percent=percent):
                    host, evidence = resolve_profile(arguments(project,
                        ['--log-sample-rate', str(percent), '--trace-sample-rate', str(percent)],
                        platform=project))
                    self.assertEqual(evidence['resolved_config']['sampling'],
                                     {'log_percent': percent, 'trace_percent': percent})
                    if project == 'android':
                        self.assertEqual(host['sdk_config']['log_sample_rate'], percent)
                        self.assertEqual(host['sdk_config']['trace_sample_rate'], percent)
                    else:
                        self.assertEqual(host['sdk_config']['FTLoggerConfig']['sampleRate'], percent)
                        self.assertEqual(host['sdk_config']['FTTraceConfig']['sampleRate'], percent)

    def test_every_common_field_rejects_out_of_range_cli_and_profile_values(self):
        options = {
            'duration_seconds': '--duration-seconds', 'warmup_seconds': '--warmup-seconds',
            'cooldown_seconds': '--cooldown-seconds', 'repetitions': '--repetitions',
            'baseline_rate_per_second': '--baseline-rate', 'light_rate_per_second': '--light-rate',
            'medium_rate_per_second': '--medium-rate', 'thread_count': '--threads',
            'log_percent': '--log-sample-rate', 'trace_percent': '--trace-sample-rate',
        }
        for project in ('android', 'ios'):
            for group in ('workload', 'sampling'):
                for field, spec in REGISTRY[group].items():
                    mode = (['--mode', 'compare'] if field in ('cooldown_seconds', 'repetitions')
                            else ['--scenario', 'baseline'] if field == 'baseline_rate_per_second' else [])
                    for value in (spec['minimum'] - 1, spec['maximum'] + 1):
                        with self.subTest(project=project, field=field, value=value):
                            with patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                                arguments(project, [*mode, options[field], str(value)], platform=project)
                            with tempfile.TemporaryDirectory() as temporary:
                                path = Path(temporary) / 'profile.json'
                                path.write_text(json.dumps({'schema_version': 2, group: {field: value}}))
                                with self.assertRaises(ValueError):
                                    resolve_profile(arguments(project,
                                        ['--profile', str(path), *mode], platform=project))

    def test_legacy_cli_aliases_and_nondefault_profiles_match_canonical_inputs(self):
        for project in ('android', 'ios'):
            legacy = legacy_default(project)
            legacy['workload'].update(duration_seconds=7, warmup_seconds=1,
                                      cooldown_seconds=2, repetitions=4,
                                      light_rate_per_second=11, medium_rate_per_second=31,
                                      thread_count=3)
            if project == 'android':
                legacy['sdk_config']['log_sample_rate'] = 25
                legacy['sdk_config']['trace_sample_rate'] = 0
            else:
                legacy['sdk_config']['FTLoggerConfig']['sampleRate'] = 25
                legacy['sdk_config']['FTTraceConfig']['sampleRate'] = 0
            canonical = canonical_from_legacy(legacy, project, 'native')
            with tempfile.TemporaryDirectory() as temporary:
                host_inputs = []
                for name, value in (('legacy', legacy), ('canonical', canonical)):
                    path = Path(temporary) / (name + '.json')
                    path.write_text(json.dumps(value))
                    for duration_flag, cooldown_flag in (('--duration-seconds', '--cooldown-seconds'),
                                                         ('--seconds', '--cooldown')):
                        host, evidence = resolve_profile(arguments(project,
                            ['--mode', 'compare', '--profile', str(path),
                             duration_flag, '9', cooldown_flag, '5'], platform=project))
                        self.assertEqual(evidence['resolved_config']['sampling'],
                                         {'log_percent': 25, 'trace_percent': 0})
                        self.assertEqual(evidence['config_sources']['workload.duration_seconds'], 'cli')
                        self.assertEqual(evidence['config_sources']['workload.cooldown_seconds'], 'cli')
                        host_inputs.append(host)
                self.assertTrue(all(host == host_inputs[0] for host in host_inputs))

    def test_registry_defaults_match_host_inputs_and_android_ui_initial_values(self):
        self.assertEqual(REGISTRY['source_precedence'],
                         ['explicit_cli', 'explicit_profile', 'shared_default'])
        for project in ('android', 'ios'):
            host, evidence = resolve_profile(arguments(project,
                platform='android' if project == 'android' else 'ios'))
            self.assertEqual(evidence['resolved_config']['workload'], WORKLOAD_DEFAULTS)
            self.assertEqual(evidence['resolved_config']['sampling'], SAMPLING_DEFAULTS)
            self.assertEqual(host['workload']['thread_count'], WORKLOAD_DEFAULTS['thread_count'])
        java = (ROOT / 'android/ft-perf-test-app/perf-test-app/src/main/java/com/ft/perftest/PerfConfig.java').read_text()
        for field, key in (('durationSeconds', 'duration_seconds'), ('warmupSeconds', 'warmup_seconds'),
                           ('cooldownSeconds', 'cooldown_seconds'), ('repetitions', 'repetitions'),
                           ('lightRatePerSecond', 'light_rate_per_second'),
                           ('mediumRatePerSecond', 'medium_rate_per_second'), ('threadCount', 'thread_count')):
            self.assertIn(f'int {field} = {WORKLOAD_DEFAULTS[key]};', java)

    def test_android_legacy_and_canonical_profiles_use_one_resolution_path(self):
        legacy = legacy_default('android')
        canonical = canonical_from_legacy(legacy, 'android', 'native')
        with tempfile.TemporaryDirectory() as temporary:
            host_profiles = []
            for name, value in (('legacy', legacy), ('canonical', canonical)):
                path = Path(temporary) / (name + '.json')
                path.write_text(json.dumps(value))
                host, evidence = resolve_profile(arguments('android', ['--profile', str(path)], platform='android'))
                host_profiles.append(host)
                self.assertEqual(evidence['resolved_config']['sampling'],
                                 {'log_percent': 100, 'trace_percent': 100})
                self.assertEqual(evidence['applied_evidence'], 'unknown_until_host_observation')
            self.assertEqual(host_profiles, [legacy, legacy])

    def test_android_precedence_sources_and_sampling_conversion(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps({'schema_version': 2, 'workload': {
                'duration_seconds': 75, 'baseline_rate_per_second': 45},
                'sampling': {'log_percent': 50}}))
            args = arguments('android', ['--profile', str(path), '--scenario', 'baseline',
                '--duration-seconds', '90', '--trace-sample-rate', '25'], platform='android')
            host, evidence = resolve_profile(args)
            self.assertEqual(host['workload']['duration_seconds'], 90)
            self.assertEqual(host['sdk_config']['log_sample_rate'], 50)
            self.assertEqual(host['sdk_config']['trace_sample_rate'], 25)
            self.assertEqual(args.baseline_rate, 45)
            self.assertEqual(evidence['config_sources']['workload.duration_seconds'], 'cli')
            self.assertEqual(evidence['config_sources']['workload.baseline_rate_per_second'], 'profile')
            self.assertEqual(evidence['config_sources']['sampling.log_percent'], 'profile')
            self.assertEqual(evidence['config_sources']['sampling.trace_percent'], 'cli')

    def test_android_invalid_profiles_fail_during_resolution(self):
        cases = [
            {'workload': {'thread_count': 9}},
            {'workload': {'thread_count': True}},
            {'sdk_config': {'log_sample_rate': 101}},
            {'sdk_config': {'enable_sdk_debug_log': 1}},
            {'modules': {'rum': False}},
            {'sdk_config': {'client_token': 'private'}},
            {'schema_version': 2, 'sampling': {'trace_percent': .5}},
            {'schema_version': 2, 'extensions': {'android': {'workload': {'unknown': 1}}}},
        ]
        for value in cases:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'profile.json'
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    resolve_profile(arguments('android', ['--profile', str(path)], platform='android'))

    def test_shared_defaults_and_single_thread_exception(self):
        for project in ('ios', 'cocos'):
            legacy, evidence = resolve_profile(arguments(project))
            work = evidence['resolved_config']['workload']
            for key, value in WORKLOAD_DEFAULTS.items():
                expected = legacy_default(project)['workload'].get(key, value)
                self.assertEqual(work[key], expected)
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
                expected = {**legacy, 'workload': dict(legacy['workload'])}
                expected['workload'].pop('baseline_rate_per_second', None)
                self.assertEqual(resolved[0], expected)

    def test_precedence_sampling_conversion_and_sources(self):
        for project, scale, log_group in [('ios', 1, 'FTLoggerConfig'), ('cocos', .01, 'logger')]:
            with tempfile.TemporaryDirectory() as temporary:
                profile_duration, cli_duration = (120, 240) if project == 'cocos' else (75, 90)
                path = Path(temporary) / 'profile.json'
                path.write_text(json.dumps({'schema_version': 2, 'workload': {'duration_seconds': profile_duration},
                                            'sampling': {'log_percent': 50}}))
                host, evidence = resolve_profile(arguments(project, ['--profile', str(path),
                    '--duration-seconds', str(cli_duration), '--trace-sample-rate', '25']))
                self.assertEqual(host['workload']['duration_seconds'], cli_duration)
                self.assertEqual(host['sdk_config'][log_group]['sampleRate'], 50 * scale)
                trace_group = 'FTTraceConfig' if project == 'ios' else 'trace'
                self.assertEqual(host['sdk_config'][trace_group]['sampleRate'], 25 * scale)
                self.assertEqual(evidence['requested_config']['workload']['duration_seconds'], profile_duration)
                self.assertEqual(evidence['config_sources']['workload.duration_seconds'], 'cli')
                self.assertEqual(evidence['config_sources']['sampling.log_percent'], 'profile')
                self.assertEqual(evidence['config_sources']['workload.warmup_seconds'],
                                 'project_default' if project == 'cocos' else 'shared_default')

    def test_profile_baseline_rate_is_not_replaced_by_cli_default(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text('{"schema_version":2,"workload":{"baseline_rate_per_second":50}}')
            args = arguments('cocos', ['--profile', str(path), '--scenario', 'baseline'])
            resolve_profile(args)
            self.assertEqual(args.baseline_rate, 50)

    def test_legacy_fractional_sampling_round_trips_integer_percentages(self):
        profile = legacy_default('cocos')
        profile['sdk_config']['logger']['sampleRate'] = .29
        profile['sdk_config']['trace']['sampleRate'] = .57
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps(profile))
            host, evidence = resolve_profile(arguments('cocos', ['--profile', str(path)]))
            self.assertEqual(evidence['resolved_config']['sampling'], {'log_percent': 29, 'trace_percent': 57})
            expected = {**profile, 'workload': dict(profile['workload'])}
            expected['workload'].pop('baseline_rate_per_second', None)
            self.assertEqual(host, expected)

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
        for project in ('android', 'ios', 'cocos'):
            host, evidence = resolve_profile(arguments(project, platform='android' if project == 'android' else 'ios'))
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
        for options in (['--mode', 'network'], ['--mode', 'matrix'], ['--fresh-install']):
            with self.assertRaises(ValueError):
                validate_capability(arguments('cocos', options))
        self.assertIn('simulator', validate_capability(arguments('cocos', ['--target', 'simulator']))['targets'])

    def test_cocos_shared_matrix_plans_both_platforms_without_a_gate_or_device(self):
        with tempfile.TemporaryDirectory() as temporary:
            for platform in ('ios', 'android'):
                result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/run.py'),
                    '--platform', platform, '--framework', 'cocos', '--target', 'device',
                    '--mode', 'matrix', '--suite', 'core', '--plan-only', '--repetitions', '1',
                    '--profile', str(ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json'),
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
            sys.path.insert(0, str(ROOT / 'ios/tools'))
            self.assertEqual(runner.executor(args).__module__, target + '_matrix')


if __name__ == '__main__':
    unittest.main()
