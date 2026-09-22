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
        self.assertEqual(value('allow_destructive'), 'false')

    def test_ios_and_android_receive_identical_workload_overrides(self):
        sys.path.insert(0, str(ROOT / 'ios/tools'))
        spec = importlib.util.spec_from_file_location('ios_parity_adapter', ROOT / 'ios/tools/run.py')
        ios = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ios)
        options = ['--mode', 'compare', '--repetitions', '1', '--duration-seconds', '65',
                   '--warmup-seconds', '2', '--cooldown-seconds', '0', '--light-rate', '30',
                   '--medium-rate', '100', '--threads', '4', '--log-sample-rate', '25', '--trace-sample-rate', '50']
        android = android_runner.profile_for(arguments(options))
        def execute(command):
            profile = json.loads(Path(command[command.index('--profile') + 1]).read_text())
            for key, value in android['workload'].items():
                self.assertEqual(value, profile['workload'][key], key)
            self.assertEqual(profile['sdk_config']['FTLoggerConfig']['sampleRate'], 25)
            self.assertEqual(profile['sdk_config']['FTTraceConfig']['sampleRate'], 50)
            return argparse.Namespace(returncode=0)
        with tempfile.TemporaryDirectory() as temporary, patch.object(ios.subprocess, 'run', side_effect=execute):
            self.assertEqual(ios.main(['--target', 'simulator', '--output', temporary, *options]), 0)

    def test_invalid_profile_and_cli_fail_before_adb(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = json.loads(android_runner.DEFAULT.read_text())
            profile['workload']['warmup_seconds'] = 61
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps(profile))
            for extra in (['--profile', str(path)], ['--warmup-seconds', '61'],
                          ['--mode', 'matrix'], ['--mode', 'network'], ['--fresh-install']):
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
            (directory / 'summary.json').write_text(json.dumps({'status': 'completed'}))
            (directory / 'stress.jsonl').write_text('\n'.join(json.dumps(row) for row in rows))
            with patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(report.main([str(directory)]), 0)
            rendered = (directory / 'report.html').read_text()
            for row in rows:
                self.assertIn(row['case_id'], rendered)

    def test_connection_validation_matches_ios_requirements(self):
        profile = android_runner.profile_for(arguments([]))
        for environment in ({'FT_PERF_HTTP_URL': ''}, {'FT_PERF_DATAWAY_URL': 'https://collector.test'},
                            {'FT_PERF_RUM_APP_ID': ''}, {'FT_PERF_HTTP_URL': 'file:///tmp/data'},
                            {'FT_PERF_DATAWAY_URL': 'https://one.test', 'FT_PERF_DATAKIT_URL': 'https://two.test'}):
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

    def test_android_launch_uses_stdin_and_pulls_exact_launch(self):
        with tempfile.TemporaryDirectory() as temporary:
            launch = '11111111-2222-3333-4444-555555555555'
            def reply(serial, *command, **kwargs):
                text = ''
                if 'getprop' in command:
                    text = '1'
                if 'input_text' in kwargs:
                    self.assertIn('--es mode compare', kwargs['input_text'])
                    self.assertIn(launch, kwargs['input_text'])
                    self.assertIn('secret value', kwargs['input_text'])
                    self.assertNotIn('secret value', str(command))
                if 'cat' in command:
                    self.assertIn(launch, command[-1])
                    text = json.dumps({'run_id': launch, 'status': 'completed'})
                if 'pull' in command:
                    self.assertTrue(command[1].endswith('/' + launch))
                return argparse.Namespace(returncode=0, stdout=text, stderr='')
            with patch.object(android_runner, 'adb', side_effect=reply), patch.object(android_runner.uuid, 'uuid4', return_value=launch), \
                 patch.object(android_runner.subprocess, 'run', return_value=argparse.Namespace(returncode=0)), \
                 patch.dict(android_runner.os.environ, {'FT_PERF_CLIENT_TOKEN': 'secret value'}, clear=True), \
                 patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(android_runner.main(['--target', 'simulator', '--device', 'selected',
                    '--mode', 'compare', '--repetitions', '1', '--output', temporary]), 0)
            manifest = (Path(temporary) / launch / 'launch.json').read_text()
            self.assertNotIn('secret value', manifest)
            self.assertEqual(json.loads(manifest)['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
