import argparse
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
import android_runner
from runner_cli import add_common_arguments, normalize


def arguments(extra):
    p = argparse.ArgumentParser()
    add_common_arguments(p, default_platform='android')
    return normalize(p, p.parse_args(['--target', 'simulator', '--device', 'emulator-5554', *extra]))


class RunnerParityTests(unittest.TestCase):
    def test_android_log_cache_capacity_reaches_intent_and_host_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps({'schema_version': 2, 'extensions': {'android': {
                'sdk_config': {'log_cache_limit_count': 12345}}}}))
            for extra, capacity in (([], 20000), (['--profile', str(path)], 12345)):
                args = arguments(extra)
                profile = android_runner.profile_for(args)
                command = android_runner.intent_arguments(args, profile, 'launch', {})
                index = command.index('log_cache_limit_count')
                self.assertEqual(command[index - 1:index + 2], ['--ei', 'log_cache_limit_count', str(capacity)])
                observed = {}
                for index, token in enumerate(command[:-2]):
                    if token in ('--ei', '--ef', '--ez'):
                        key, value = command[index + 1:index + 3]
                        observed[key] = (value == 'true' if token == '--ez' else
                                         int(value) if token == '--ei' else float(value))
                observed['use_file_datastore'] = observed.pop('enable_file_datastore')
                android_runner.validate_matrix_case({'config': observed}, profile)
                observed['log_cache_limit_count'] = capacity + 1
                with self.assertRaisesRegex(RuntimeError, 'log_cache_limit_count'):
                    android_runner.validate_matrix_case({'config': observed}, profile)

    def test_empty_application_argument_does_not_become_the_current_directory(self):
        for value in ('', '   '):
            with self.subTest(value=value), patch('sys.stderr', new_callable=io.StringIO) as error, \
                    self.assertRaises(SystemExit):
                arguments(['--app', value])
            self.assertIn('--app requires a non-empty application path', error.getvalue())
        self.assertEqual(arguments(['--app', '/tmp/a path/test.app']).app, Path('/tmp/a path/test.app'))

    def test_native_replay_comparison_rejects_unsupported_modes_and_profiles_before_adb(self):
        self.assertTrue(arguments(['--mode', 'compare', '--compare-replay']).compare_replay)
        self.assertTrue(arguments(['--mode', 'compare', '--compare-replay', '--framework', 'cocos']).compare_replay)
        for extra in (['--compare-replay'], ['--mode', 'matrix', '--compare-replay'],
                      ['--mode', 'compare', '--compare-replay', '--framework', 'unity'],
                      ['--mode', 'compare', '--compare-replay', '--framework', 'cocos', '--fresh-install']):
            with self.subTest(extra=extra), patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                arguments(extra)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'rum-off.json'
            path.write_text(json.dumps({'modules': {'rum': False, 'replay': False}}))
            with patch.object(android_runner, 'adb') as adb, patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                android_runner.main(['--target', 'device', '--device', 'selected', '--mode', 'compare',
                                     '--compare-replay', '--profile', str(path)])
            adb.assert_not_called()

    def test_native_replay_control_identity_reaches_both_transports(self):
        args = arguments([])
        environment = {'FT_PERF_REPLAY_CONTROL_RUN_ID': 'fixture-control'}
        command = android_runner.intent_arguments(args, android_runner.profile_for(args), 'identity', environment)
        self.assertEqual(command[command.index('replay_control_run_id') + 1], 'fixture-control')
        sys.path.insert(0, str(ROOT / 'ios/tools'))
        from simulator_runner import launch_environment
        self.assertEqual(launch_environment(environment, 'launch', False)['SIMCTL_CHILD_FT_PERF_REPLAY_CONTROL_RUN_ID'],
                         'fixture-control')

    def test_android_sample_timing_diagnostic_is_explicit_and_defaults_off(self):
        from runner_cli import add_android_arguments
        parser = argparse.ArgumentParser()
        add_common_arguments(parser, default_platform='android')
        add_android_arguments(parser)
        for extra, enabled in (([], 'false'), (['--sample-timings'], 'true')):
            args = normalize(parser, parser.parse_args([
                '--target', 'simulator', '--device', 'emulator-5554', *extra]))
            command = android_runner.intent_arguments(args, android_runner.profile_for(args), 'identity', {})
            self.assertEqual(command[command.index('diagnostic_sample_timings') + 1], enabled)

    def test_compare_tier_selection_uses_shared_arguments(self):
        self.assertEqual(arguments(['--mode', 'compare', '--tiers', 'light']).tiers, ['light'])
        for extra in (['--tiers', 'light'], ['--mode', 'compare', '--tiers', 'light', 'light'],
                      ['--mode', 'matrix', '--tiers', 'light']):
            with self.subTest(extra=extra), patch('sys.stderr', new_callable=io.StringIO), \
                    self.assertRaises(SystemExit):
                arguments(extra)

    def test_recovery_launch_has_no_performance_mode_and_keeps_device(self):
        args = arguments([])
        args.recover_uploads = True
        command = android_runner.intent_arguments(args, android_runner.profile_for(args), 'identity', {})
        self.assertEqual(command[command.index('mode') + 1], 'recovery')
        self.assertEqual(args.device, 'emulator-5554')

    def test_recovery_without_endpoint_fails_before_touching_device(self):
        with patch.dict(android_runner.os.environ, {}, clear=True), patch.object(android_runner, 'adb') as adb, \
                patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
            android_runner.main(['--target', 'simulator', '--device', 'selected', '--recover-uploads'])
        adb.assert_not_called()

    def test_sampling_boundary_percentages_become_fractional_intent_arguments(self):
        for percent, fraction in ((0, '0.0'), (25, '0.25'), (100, '1.0')):
            with self.subTest(percent=percent):
                args = arguments(['--log-sample-rate', str(percent),
                                  '--trace-sample-rate', str(percent)])
                command = android_runner.intent_arguments(args, android_runner.profile_for(args),
                                                          'identity', {})
                for key in ('log_sampling_rate', 'trace_sampling_rate'):
                    index = command.index(key)
                    self.assertEqual(command[index - 1], '--ef')
                    self.assertEqual(command[index + 1], fraction)

    def test_defaults_match_ios_workload_and_modules(self):
        android = android_runner.profile_for(arguments([]))
        ios = json.loads((ROOT / 'ios/configs/native-default.json').read_text())
        for key, value in android['workload'].items():
            self.assertEqual(value, ios['workload'][key], key)
        self.assertEqual(android['modules'], ios['modules'])
        self.assertEqual(android['sdk_config']['log_sample_rate'], ios['sdk_config']['FTLoggerConfig']['sampleRate'])

    def test_workload_overrides_and_sampling_units(self):
        args = arguments(['--mode', 'compare', '--repetitions', '1', '--duration-seconds', '20',
                          '--warmup-seconds', '2', '--light-rate', '30', '--medium-rate', '100',
                          '--threads', '4', '--log-sample-rate', '25', '--trace-sample-rate', '50'])
        profile = android_runner.profile_for(args)
        command = android_runner.intent_arguments(args, profile, 'identity', {})
        def value(key): return command[command.index(key) + 1]
        self.assertEqual(value('mode'), 'compare')
        self.assertEqual(value('repetitions'), '1')
        self.assertEqual(value('duration_seconds'), '20')
        self.assertEqual(value('warmup_seconds'), '2')
        self.assertEqual(value('light_rate_per_second'), '30')
        self.assertEqual(value('medium_rate_per_second'), '100')
        self.assertEqual(value('thread_count'), '4')
        self.assertEqual(value('log_sampling_rate'), '0.25')
        self.assertEqual(value('trace_sampling_rate'), '0.5')
        self.assertEqual(value('client_token'), '')
        self.assertEqual(value('http_workload_id'), '')
        self.assertEqual(value('allow_destructive'), 'false')
        self.assertEqual(value('enable_sdk_debug_log'), 'true')
        self.assertEqual(value('target_simulator'), 'true')
        args.target = 'device'
        physical = android_runner.intent_arguments(args, profile, 'identity', {})
        self.assertEqual(physical[physical.index('target_simulator') + 1], 'false')

    def test_android_controlled_http_fixture_identity_reaches_the_host(self):
        args = arguments([])
        profile = android_runner.profile_for(args)
        environment = {'FT_PERF_HTTP_WORKLOAD_ID': 'fixture-v1:stable'}
        android_runner.validate_connection(profile, environment)
        command = android_runner.intent_arguments(args, profile, 'identity', environment)
        self.assertEqual(command[command.index('http_workload_id') + 1], 'fixture-v1:stable')

    def test_ios_and_android_receive_identical_workload_overrides(self):
        sys.path.insert(0, str(ROOT / 'ios/tools'))
        spec = importlib.util.spec_from_file_location('ios_parity_adapter', ROOT / 'ios/tools/run.py')
        ios = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ios)
        options = ['--mode', 'matrix', '--suite', 'core', '--plan-only', '--repetitions', '1', '--duration-seconds', '65',
                   '--warmup-seconds', '2', '--cooldown-seconds', '0', '--light-rate', '30',
                   '--medium-rate', '100', '--threads', '4', '--log-sample-rate', '25', '--trace-sample-rate', '50']
        android = android_runner.profile_for(arguments(options))
        def execute(args, profile):
            for key, value in android['workload'].items():
                self.assertEqual(value, profile['workload'][key], key)
            self.assertEqual(profile['sdk_config']['FTLoggerConfig']['sampleRate'], 25)
            self.assertEqual(profile['sdk_config']['FTTraceConfig']['sampleRate'], 50)
            return 0
        with tempfile.TemporaryDirectory() as temporary, patch.object(ios, 'executor', return_value=execute):
            self.assertEqual(ios.main(['--target', 'simulator', '--output', temporary, *options]), 0)

    def test_invalid_profile_and_cli_fail_before_adb(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = json.loads(android_runner.DEFAULT.read_text())
            profile['workload']['warmup_seconds'] = 61
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps(profile))
            for extra in (['--profile', str(path)], ['--warmup-seconds', '61'],
                          ['--mode', 'matrix', '--suite', 'privacy'], ['--mode', 'network'],
                          ['--fresh-install']):
                with patch.object(android_runner, 'adb') as adb, patch('sys.stderr', new_callable=io.StringIO):
                    with self.assertRaises(SystemExit):
                        android_runner.main(['--target', 'simulator', '--device', 'emulator-5554', *extra])
                    adb.assert_not_called()

    def test_wrong_target_and_active_app_do_not_install_or_launch(self):
        for target, qemu, pid in [('device', '1', ''), ('simulator', '1', '321')]:
            def reply(serial, *command, **kwargs):
                return argparse.Namespace(returncode=0, stdout=qemu if 'getprop' in command else pid, stderr='')
            with patch.object(android_runner, 'adb', side_effect=reply) as adb, patch('sys.stderr', new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    android_runner.main(['--target', target, '--device', 'selected'])
                self.assertFalse(any('install' in call.args or 'input_text' in call.kwargs for call in adb.call_args_list))

    def test_android_report_does_not_overwrite_repeated_baselines(self):
        path = ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        spec = importlib.util.spec_from_file_location('android_report_parity', path)
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        rows = [{'scenario': 'baseline', 'case_id': f'baseline-{tier}-r{repeat}',
                 'metric': 'scenario.completed'} for repeat in (1, 2) for tier in ('light', 'medium')]
        self.assertEqual(len(report.completed_stress_rows(rows)), 4)
        self.assertEqual(list(report.completed_stress_rows([{'scenario': 'baseline', 'metric': 'scenario.completed'}])), ['baseline'])
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'run.json').write_text(json.dumps({'run_id': 'fixture', 'platform': 'android', 'config': {}}))
            (directory / 'summary.json').write_text(json.dumps({'status': 'completed', 'delivery_status': 'pending'}))
            (directory / 'stress.jsonl').write_text('\n'.join(json.dumps(row) for row in rows))
            with patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(report.main([str(directory), '--legacy-layout']), 0)
            rendered = (directory / 'report.html').read_text()
            self.assertIn('SDK delivery is unconfirmed', rendered)
            for row in rows:
                self.assertIn(row['case_id'], rendered)

    def test_android_report_labels_sdk_api_arguments_without_claiming_ingestion(self):
        path = ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
        spec = importlib.util.spec_from_file_location('android_applied_report', path)
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'run.json').write_text(json.dumps({'run_id': 'fixture', 'platform': 'android', 'config': {}}))
            (directory / 'summary.json').write_text(json.dumps({'run_id': 'fixture', 'status': 'upload_pending',
                                                                  'delivery_status': 'pending'}))
            applied = {'schema_version': 1, 'run_id': 'fixture',
                       'evidence_level': 'api_calls_returned_no_sdk_internal_readback',
                       'FTSDKConfig': {'debug': False}, 'whole_round_delivery_confirmed': False}
            (directory / 'sdk_applied_config.json').write_text(json.dumps(applied))
            with patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(report.main([str(directory), '--legacy-layout']), 0)
            rendered = (directory / 'report.html').read_text()
            self.assertIn('SDK public API call evidence', rendered)
            self.assertIn('api_calls_returned_no_sdk_internal_readback', rendered)
            self.assertIn('backend ingestion are unverified', rendered)
            applied['run_id'] = 'other'
            (directory / 'sdk_applied_config.json').write_text(json.dumps(applied))
            with patch('sys.stderr', new_callable=io.StringIO):
                self.assertEqual(report.main([str(directory), '--legacy-layout']), 1)

    def test_connection_validation_matches_ios_requirements(self):
        profile = android_runner.profile_for(arguments([]))
        for environment in ({'FT_PERF_HTTP_URL': ''}, {'FT_PERF_DATAWAY_URL': 'https://collector.test'},
                            {'FT_PERF_RUM_APP_ID': ''}, {'FT_PERF_HTTP_URL': 'file:///tmp/data'},
                            {'FT_PERF_DATAWAY_URL': 'https://one.test', 'FT_PERF_DATAKIT_URL': 'https://two.test'},
                            {'FT_PERF_HTTP_WORKLOAD_ID': 'bad fixture/with spaces'}):
            with self.assertRaises(ValueError):
                android_runner.validate_connection(profile, environment)
        android_runner.validate_connection(profile, {})

    def test_word_template_rejects_compare_instead_of_collapsing_baselines(self):
        path = ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_word_report.py'
        spec = importlib.util.spec_from_file_location('android_word_parity', path)
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'run.json').write_text('{"mode":"compare"}')
            with self.assertRaisesRegex(ValueError, 'report.html'):
                report.build_placeholder_values(directory, 'en')

    def test_word_template_rejects_pending_sdk_delivery(self):
        path = ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_word_report.py'
        spec = importlib.util.spec_from_file_location('android_word_pending', path)
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'run.json').write_text('{"mode":"single"}')
            (directory / 'summary.json').write_text('{"status":"completed","delivery_status":"pending"}')
            with self.assertRaisesRegex(ValueError, 'cannot represent partial traffic'):
                report.build_placeholder_values(directory, 'en')

    def test_android_launch_uses_stdin_and_pulls_exact_launch(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = '11111111-2222-3333-4444-555555555555'
            def reply(serial, *command, **kwargs):
                text = ''
                if 'getprop' in command:
                    text = '1'
                if 'input_text' in kwargs:
                    self.assertIn('--es mode single', kwargs['input_text'])
                    self.assertIn(launch, kwargs['input_text'])
                    self.assertIn('secret value', kwargs['input_text'])
                    self.assertNotIn('secret value', str(command))
                if 'cat' in command:
                    self.assertIn(launch, command[-1])
                    text = json.dumps({'run_id': launch, 'status': 'completed', 'delivery_status': 'not_required',
                                      'upload_completion': {'run_id': launch, 'status': 'not_required'}})
                if 'pull' in command:
                    self.assertTrue(command[1].endswith('/' + launch))
                    directory = Path(command[2]); directory.mkdir()
                    (directory / 'run.json').write_text(json.dumps({'run_id': launch, 'platform': 'android', 'scenario': 'baseline'}))
                return argparse.Namespace(returncode=0, stdout=text, stderr='')
            with patch.object(android_runner, 'adb', side_effect=reply), patch.object(android_runner.uuid, 'uuid4', return_value=launch), \
                 patch.object(android_runner.subprocess, 'run', return_value=argparse.Namespace(returncode=0)), \
                 patch.dict(android_runner.os.environ, {'FT_PERF_CLIENT_TOKEN': 'secret value'}, clear=True), \
                 patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(android_runner.main(['--target', 'simulator', '--device', 'selected',
                    '--mode', 'single', '--scenario', 'sdk_light', '--output', temporary]), 0)
            manifest = (Path(temporary) / launch / 'launch.json').read_text()
            self.assertNotIn('secret value', manifest)
            self.assertEqual(json.loads(manifest)['status'], 'completed')
            self.assertEqual(json.loads(manifest)['delivery_status'], 'not_required')
            resolution = json.loads((Path(temporary) / launch / 'resolved-config.json').read_text())
            self.assertNotIn('secret value', json.dumps(resolution))
            self.assertEqual(resolution['resolved_config']['workload']['thread_count'], 2)
            self.assertEqual(resolution['config_sources']['workload.repetitions'], 'shared_default')
            self.assertIsNone(resolution['applied_config'])

    def test_android_launch_reports_unconfirmed_delivery(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = '11111111-2222-3333-4444-555555555555'
            def reply(serial, *command, **kwargs):
                response = ''
                if 'getprop' in command:
                    response = '1'
                if 'cat' in command:
                    response = json.dumps({'run_id': launch, 'status': 'upload_pending',
                                           'workload_status': 'completed', 'delivery_status': 'pending'})
                if 'pull' in command:
                    directory = Path(command[2]); directory.mkdir()
                    (directory / 'run.json').write_text(json.dumps({'run_id': launch, 'platform': 'android', 'scenario': 'sdk_light'}))
                self.assertNotIn('force-stop', command)
                return argparse.Namespace(returncode=0, stdout=response, stderr='')
            with patch.object(android_runner, 'adb', side_effect=reply), \
                 patch.object(android_runner.uuid, 'uuid4', return_value=launch), \
                 patch.object(android_runner.subprocess, 'run', return_value=argparse.Namespace(returncode=0)) as report, \
                 patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(android_runner.main(['--target', 'simulator', '--device', 'selected',
                    '--mode', 'single', '--scenario', 'sdk_light', '--output', temporary]), 1)
                self.assertIn('tools/perf/generate_report.py', report.call_args.args[0][1])
            manifest = json.loads((Path(temporary) / launch / 'launch.json').read_text())
            self.assertEqual(manifest['status'], 'upload_pending')
            self.assertEqual(manifest['workload_status'], 'completed')
            self.assertEqual(manifest['delivery_status'], 'pending')


class AndroidReadinessTests(unittest.TestCase):
    def test_adb_diagnostics_identify_the_step_without_disclosing_credentials(self):
        for diagnostic, reason in [
            ("error: device 'serial' not found", 'Selected device is unavailable'),
            ('error: device offline', 'Device is offline'),
            ('error: device unauthorized', 'Device is unauthorized'),
            ('could not install listener: Operation not permitted', 'ADB access was denied'),
            ('cannot connect to daemon', 'Cannot connect to the ADB server'),
            ('Error type 3: Activity class does not exist', 'Test activity is unavailable'),
            ('unrecognized failure', 'raw ADB output is withheld'),
        ]:
            result = argparse.Namespace(returncode=1, stdout='SECRET_OUTPUT',
                                        stderr=diagnostic + '\nSECRET_STDERR')
            with self.subTest(diagnostic=diagnostic), patch.object(android_runner.subprocess, 'run', return_value=result):
                with self.assertRaises(RuntimeError) as caught:
                    android_runner.adb('serial', 'shell', input_text='--es client_token SECRET_INPUT')
                message = str(caught.exception)
                self.assertIn('app control over shell stdin failed (exit 1)', message)
                self.assertIn(reason, message)
                self.assertNotIn('SECRET', message)
                self.assertIs(android_runner.adb('serial', 'shell', allow_failure=True), result)

    def test_adb_missing_executable_and_timeout_are_actionable(self):
        for exception, expected in [
            (FileNotFoundError('SECRET'), 'ADB executable not found'),
            (android_runner.subprocess.TimeoutExpired(['adb', 'SECRET'], 5),
             'device property query timed out after 5 seconds'),
        ]:
            with patch.object(android_runner.subprocess, 'run', side_effect=exception), self.assertRaises(RuntimeError) as caught:
                android_runner.adb('serial', 'shell', 'getprop', 'ro.kernel.qemu', timeout=5)
            self.assertIn(expected, str(caught.exception))
            self.assertNotIn('SECRET', str(caught.exception))

    def readiness_reply(self, overrides=None):
        responses = {
            ('get-state',): 'device\n',
            ('shell', 'getprop', 'ro.kernel.qemu'): '1\n',
            ('shell', 'getprop', 'sys.boot_completed'): '1\n',
            ('shell', 'pm', 'path', android_runner.PACKAGE): 'package:/data/app/test/base.apk\n',
            ('shell', 'cmd', 'package', 'resolve-activity', '--brief', android_runner.PACKAGE): 'com.ft.perftest/.MainActivity\n',
        }
        responses.update(overrides or {})
        def reply(serial, *command, **kwargs):
            self.assertEqual(serial, 'emulator-5554')
            self.assertEqual(kwargs, {'allow_failure': True} if command[:3] == ('shell', 'pm', 'path') else {})
            self.assertIn(command, responses)
            response = responses[command]
            return response if isinstance(response, argparse.Namespace) else argparse.Namespace(returncode=0, stdout=response, stderr='')
        return reply

    def test_preflight_checks_readiness_without_launching_or_creating_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'unused'
            with patch.object(android_runner, 'adb', side_effect=self.readiness_reply()) as adb, \
                 patch.object(android_runner, 'device_lock') as lock, patch.object(android_runner, 'run_case') as run, \
                 patch.dict(android_runner.os.environ, {'FT_PERF_CLIENT_TOKEN': 'SECRET'}, clear=True), \
                 patch('sys.stdout', new_callable=io.StringIO) as stdout:
                result = android_runner.main(['--target', 'simulator', '--device', 'emulator-5554',
                                              '--mode', 'compare', '--preflight', '--output', str(output)])
            self.assertEqual(result, 0)
            evidence = json.loads(stdout.getvalue())
            self.assertEqual(evidence['status'], 'ready')
            self.assertFalse(evidence['test_started'])
            self.assertNotIn('SECRET', stdout.getvalue())
            self.assertEqual(adb.call_count, 5)
            lock.assert_not_called(); run.assert_not_called()
            self.assertFalse(output.exists())

    def test_preflight_distinguishes_boot_package_and_activity_failures(self):
        cases = [
            ({('get-state',): 'offline'}, 'not online'),
            ({('shell', 'getprop', 'ro.kernel.qemu'): '0'}, '--target does not match'),
            ({('shell', 'getprop', 'sys.boot_completed'): ''}, 'still booting'),
            ({('shell', 'pm', 'path', android_runner.PACKAGE): ''}, 'APK is not installed'),
            ({('shell', 'pm', 'path', android_runner.PACKAGE): argparse.Namespace(returncode=1, stdout='', stderr='')}, 'APK is not installed'),
            ({('shell', 'pm', 'path', android_runner.PACKAGE): argparse.Namespace(returncode=1, stdout='', stderr='error: device offline')}, 'Device is offline'),
            ({('shell', 'pm', 'path', android_runner.PACKAGE): argparse.Namespace(returncode=1, stdout='', stderr='Package service unavailable')}, 'test APK path query failed (exit 1)'),
            ({('shell', 'pm', 'path', android_runner.PACKAGE): 'Package service unavailable'}, 'readiness is unverified'),
            ({('shell', 'cmd', 'package', 'resolve-activity', '--brief', android_runner.PACKAGE): 'No activity found'}, 'MainActivity is unavailable'),
        ]
        for overrides, expected in cases:
            with self.subTest(expected=expected), patch.object(android_runner, 'adb', side_effect=self.readiness_reply(overrides)), \
                 patch.dict(android_runner.os.environ, {}, clear=True), patch('sys.stderr', new_callable=io.StringIO) as stderr, \
                 self.assertRaises(SystemExit):
                android_runner.main(['--target', 'simulator', '--device', 'emulator-5554', '--preflight'])
            self.assertIn(expected, stderr.getvalue())


if __name__ == '__main__':
    unittest.main()
