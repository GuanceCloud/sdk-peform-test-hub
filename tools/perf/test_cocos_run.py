"""Cocos Android/iOS runner contract tests; no device operations."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('cocos_run', ROOT / 'cocos/tools/run.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class CocosRunTests(unittest.TestCase):
    def setUp(self):
        self.profile = runner.read_json(ROOT / 'cocos/configs/standalone-default.json')

    def test_full_comparison_is_a_mode_flag_on_the_generic_runner(self):
        args = runner.parser().parse_args(['--platform', 'android', '--full-comparison'])
        run = runner.build_run_spec(self.profile, args)
        self.assertEqual(run['mode'], 'full')
        self.assertEqual(run['expected_cases'], 18)
        self.assertEqual(run['wait_seconds'], 1809)
        self.assertEqual(run['native_platform'], 'android')

    def test_default_mode_runs_one_scenario_through_the_same_entry_point(self):
        args = runner.parser().parse_args([
            '--platform', 'ios', '--scenario', 'sdk_medium', '--replay', 'off', '--baseline-rate', '75'
        ])
        run = runner.build_run_spec(self.profile, args)
        self.assertEqual(run['mode'], 'single')
        self.assertEqual(run['expected_cases'], 1)
        self.assertEqual(run['scenario'], 'sdk_medium')
        self.assertEqual(run['replay_enabled'], False)
        self.assertEqual(run['baseline_rate'], 75)

    def test_default_wait_budget_accepts_the_largest_valid_full_profile(self):
        profile = json.loads(json.dumps(self.profile))
        profile['workload'].update(duration_seconds=1800, warmup_seconds=60,
                                   cooldown_seconds=120, repetitions=20)
        args = runner.parser().parse_args(['--platform', 'ios', '--full-comparison'])
        run = runner.build_run_spec(profile, args)
        self.assertGreater(run['wait_seconds'], 172800)
        self.assertLessEqual(run['wait_seconds'], 604800)

    def test_workflow_launches_waits_pulls_and_reports_through_one_entry_point(self):
        base_profile = json.loads(json.dumps(self.profile))
        class FakeDevice:
            def __init__(self):
                self.launched = None
                self.prepared = False
                self.polls = 0

            def prepare(self, **kwargs):
                self.prepared = True

            def summaries(self):
                self.polls += 1
                if self.launched is None:
                    return {'old-run': {'status': 'completed'}}
                return {'old-run': {'status': 'completed'}, 'new-run': {
                    'status': 'completed', 'host_launch_id': self.launched[0]['launch_id']
                }}

            def launch(self, run_spec, runtime):
                self.launched = (run_spec, runtime)

            def pull(self, run_ids, output):
                paths = []
                for run_id in run_ids:
                    path = output / run_id; path.mkdir()
                    requested = json.loads(json.dumps(base_profile))
                    requested['configuration_only'] = False
                    requested['replay_enabled'] = True
                    (path / 'run.json').write_text(json.dumps({
                        'run_id': run_id, 'platform': 'cocos', 'native_platform': 'ios',
                        'host_launch_id': self.launched[0]['launch_id'], 'scenario': 'sdk_light',
                        'requested_config': requested,
                        'config': {'rate_per_second': self.launched[0]['light_rate']}
                    }))
                    (path / 'summary.json').write_text(json.dumps({
                        'run_id': run_id, 'host_launch_id': self.launched[0]['launch_id'], 'status': 'completed'
                    }))
                    paths.append(path)
                return paths

        with tempfile.TemporaryDirectory() as tmp:
            args = runner.parser().parse_args(['--platform', 'ios'])
            run_spec = runner.build_run_spec(self.profile, args)
            device = FakeDevice(); reports = []
            result = runner.run_workflow(
                device, run_spec, self.profile, Path('gate.json'), Path('app'), Path(tmp),
                {'FT_PERF_HTTP_URL': 'https://fixture.test'},
                reporter=lambda paths, output, full: reports.append((paths, output, full)),
                clock=lambda: 0, sleeper=lambda _: None,
            )
            self.assertTrue(device.prepared)
            self.assertEqual(device.launched[0]['mode'], 'single')
            self.assertEqual(len(result['run_dirs']), 1)
            self.assertEqual(reports[0][2], False)

    def test_workflow_fails_immediately_when_a_new_run_is_unsuccessful(self):
        class FailedDevice:
            def prepare(self, **kwargs): pass
            def summaries(self):
                if not hasattr(self, 'launched'):
                    return {}
                return {'1789700000000-deadbeef': {'run_id': '1789700000000-deadbeef', 'status': 'failed',
                                                    'host_launch_id': self.launched['launch_id']}}
            def launch(self, run_spec, runtime): self.launched = run_spec

        args = runner.parser().parse_args(['--platform', 'android'])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(runner.RunError, 'ended with status failed'):
                runner.run_workflow(
                    FailedDevice(), runner.build_run_spec(self.profile, args), self.profile,
                    Path('gate.json'), Path('app'), Path(tmp),
                    {'FT_PERF_HTTP_URL': 'https://fixture.test'}, lambda *_: None,
                    clock=lambda: 0, sleeper=lambda _: None,
                )

    def test_android_adapter_uses_the_same_launcher_for_single_and_full_modes(self):
        calls = []
        def invoke(arguments, **kwargs):
            calls.append(arguments)
            return 'absent' if 'sh' in arguments and '-c' in arguments else ''
        adapter = runner.AndroidAdapter('device-1', invoke=invoke)
        args = runner.parser().parse_args(['--platform', 'android', '--full-comparison'])
        run_spec = runner.build_run_spec(self.profile, args)
        adapter.launch(run_spec, {
            'FT_PERF_DATAKIT_URL': 'https://datakit.test', 'FT_PERF_RUM_APP_ID': 'rum-id',
            'FT_PERF_HTTP_URL': 'https://fixture.test', 'FT_PERF_HTTP_WORKLOAD_ID': 'fixture-v1',
        })
        command = next(command for command in calls if 'am' in command and 'start' in command)
        self.assertIn('ft_perf_auto_run', command)
        self.assertIn('ft_perf_mode', command)
        self.assertIn('ft_perf_launch_id', command)
        self.assertIn('full', command)
        self.assertNotIn('ft_perf_scenario', command)
        self.assertNotIn('rum-id', [value for call in calls for value in call])

    def test_android_runtime_file_cleanup_is_attempted_when_upload_fails(self):
        calls = []
        def invoke(arguments, **kwargs):
            calls.append(arguments)
            if 'push' in arguments:
                raise runner.RunError('synthetic upload failure')
            return ''
        adapter = runner.AndroidAdapter('device-1', invoke=invoke)
        run_spec = runner.build_run_spec(
            self.profile, runner.parser().parse_args(['--platform', 'android', '--full-comparison']))
        with self.assertRaisesRegex(runner.RunError, 'upload failure'):
            adapter.launch(run_spec, {'FT_PERF_HTTP_URL': 'https://fixture.test'})
        cleanup = next(call for call in calls if 'rm' in call)
        self.assertTrue(any(value.endswith(f'launch-runtime-{run_spec["launch_id"]}.json.tmp') for value in cleanup))
        self.assertTrue(any(value.endswith(f'launch-runtime-{run_spec["launch_id"]}.json') for value in cleanup))

    def test_ios_adapter_forwards_the_shared_full_comparison_flag_and_private_environment(self):
        calls = []
        adapter = runner.IOSAdapter('ios-device', invoke=lambda arguments, **kwargs: calls.append((arguments, kwargs)) or '')
        args = runner.parser().parse_args(['--platform', 'ios', '--full-comparison'])
        run_spec = runner.build_run_spec(self.profile, args)
        adapter.launch(run_spec, {
            'FT_PERF_DATAKIT_URL': 'https://datakit.test', 'FT_PERF_RUM_APP_ID': 'rum-id',
        })
        command, options = calls[0]
        self.assertIn('--full-comparison', command)
        self.assertIn('--autostart', command)
        self.assertEqual(options['env']['DEVICECTL_CHILD_FT_PERF_RUM_APP_ID'], 'rum-id')
        self.assertEqual(options['env']['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID'], run_spec['launch_id'])
        self.assertNotIn('rum-id', command)

    def test_ios_polling_lists_files_and_copies_only_small_summary_documents(self):
        class FakeIOS(runner.IOSAdapter):
            def __init__(self):
                super().__init__('ios-device', invoke=lambda *_args, **_kwargs: '')
                self.transfers = []
            def json_call(self, *arguments, **kwargs):
                return {'files': [
                    {'path': 'Documents/ft-perf/1789700000000-deadbeef/summary.json'},
                    {'path': 'Documents/ft-perf/not-a-run/report.html'},
                ]}
            def transfer(self, direction, source, destination):
                self.transfers.append((direction, source))
                Path(destination).write_text(json.dumps({
                    'run_id': '1789700000000-deadbeef', 'status': 'completed'
                }))

        adapter = FakeIOS()
        self.assertEqual(set(adapter.summaries()), {'1789700000000-deadbeef'})
        self.assertEqual(adapter.transfers, [
            ('from', 'Documents/ft-perf/1789700000000-deadbeef/summary.json')
        ])
        adapter.summaries()
        self.assertEqual(len(adapter.transfers), 1)

    def test_full_artifacts_must_match_launch_case_graph_and_controls(self):
        profile = json.loads(json.dumps(self.profile)); profile['workload']['repetitions'] = 1
        args = runner.parser().parse_args(['--platform', 'android', '--full-comparison'])
        run_spec = runner.build_run_spec(profile, args)
        with tempfile.TemporaryDirectory() as tmp:
            paths = []; identifiers = {}
            for index, (tier, kind) in enumerate((
                    ('light', 'baseline'), ('medium', 'baseline'),
                    ('light', 'sdk'), ('light', 'replay'),
                    ('medium', 'sdk'), ('medium', 'replay'))):
                identifier = f'178970000000{index}-{index + 1:08x}'
                identifiers[(tier, kind)] = identifier
                path = Path(tmp) / identifier; path.mkdir(); paths.append(path)
                scenario = 'baseline' if kind == 'baseline' else f'sdk_{tier}'
                document = {
                    'run_id': identifier, 'platform': 'cocos', 'native_platform': 'android',
                    'host_launch_id': run_spec['launch_id'], 'scenario': scenario,
                    'matrix_case_id': f'full-1789700000000-deadbeef-r1-{tier}-{kind}',
                    'baseline_run_id': None if kind == 'baseline' else identifiers[(tier, 'baseline')],
                    'replay_control_run_id': identifiers.get((tier, 'sdk')) if kind == 'replay' else None,
                    'config': {'rate_per_second': profile['workload'][f'{tier}_rate_per_second']},
                    'requested_config': {**json.loads(json.dumps(profile)),
                                         'configuration_only': False, 'replay_enabled': kind == 'replay'},
                }
                (path / 'run.json').write_text(json.dumps(document))
                (path / 'summary.json').write_text(json.dumps({
                    'run_id': identifier, 'host_launch_id': run_spec['launch_id'], 'status': 'completed'
                }))
            runner.verify_collected(paths, run_spec)
            summary = json.loads((paths[-1] / 'summary.json').read_text())
            summary['host_launch_id'] = '00000000-0000-0000-0000-000000000000'
            (paths[-1] / 'summary.json').write_text(json.dumps(summary))
            with self.assertRaisesRegex(runner.RunError, 'identity'):
                runner.verify_collected(paths, run_spec)


if __name__ == '__main__':
    unittest.main()
