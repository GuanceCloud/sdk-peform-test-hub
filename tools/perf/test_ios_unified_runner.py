import argparse
import json
import io
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import run as unified
import device_runner
from test_ios_device_runner import FakeDevice, LAUNCH, DEVICE, RUN


class UnifiedRunnerTests(unittest.TestCase):
    def test_canonical_modes_match_legacy_routing(self):
        for canonical, legacy in [('compare', '--full-comparison'), ('compatibility', '--compatibility'),
                                  ('network', '--network-probe')]:
            p = unified.parser()
            new = unified.normalize(p, p.parse_args(['--target', 'simulator', '--mode', canonical]))
            old = unified.normalize(p, p.parse_args(['--target', 'simulator', legacy]))
            self.assertIs(unified.executor(new), unified.executor(old))

    def test_shared_entry_generates_equivalent_plans_for_both_targets(self):
        with tempfile.TemporaryDirectory() as temporary:
            plans = []
            for target in ('device', 'simulator'):
                result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/run.py'),
                    '--platform', 'ios', '--framework', 'native', '--target', target,
                    '--mode', 'matrix', '--suite', 'core', '--plan-only', '--repetitions', '1',
                    '--duration-seconds', '65', '--warmup-seconds', '2', '--cooldown-seconds', '0',
                    '--output', str(Path(temporary) / target)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                path = Path(result.stdout.strip())
                plan = json.loads(path.read_text())
                self.assertEqual(len(plan['cases']), 4)
                profile = json.loads((path.parent / plan['cases'][0]['profile']).read_text())
                self.assertEqual(profile['workload']['duration_seconds'], 65)
                self.assertEqual(profile['workload']['warmup_seconds'], 2)
                plans.append([(row['scenario'], row['rate'], row['repetition']) for row in plan['cases']])
            self.assertEqual(plans[0], plans[1])

    def test_cocos_framework_routes_to_its_adapter_and_requires_an_app(self):
        result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/run.py'), '--platform', 'ios',
            '--framework', 'cocos', '--target', 'simulator', '--mode', 'compare'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('device and app are required', result.stderr)

    def test_overrides_preserve_warmup_on_both_targets(self):
        for target in ('device', 'simulator'):
            def execute(args, profile):
                self.assertEqual(args.suite, "core")
                self.assertEqual(profile['workload']['duration_seconds'], 65)
                self.assertEqual(profile['workload']['repetitions'], 1)
                self.assertEqual(profile['workload']['cooldown_seconds'], 0)
                self.assertEqual(profile['workload']['warmup_seconds'], 10)
                return 0
            with tempfile.TemporaryDirectory() as temporary, patch.object(unified, 'executor', return_value=execute):
                self.assertEqual(unified.main(['--target', target, '--device', DEVICE, '--app', '/test.app',
                    '--mode', 'matrix', '--suite', 'core', '--plan-only', '--seconds', '65', '--repetitions', '1', '--cooldown', '0',
                    '--output', temporary]), 0)

    def test_unverified_delivery_blocks_new_repeated_execution_before_device_access(self):
        for target in ('device', 'simulator'):
            for mode in ('compare', 'matrix'):
                if mode == 'compare':
                    continue
                with self.subTest(target=target, mode=mode), patch.object(unified, 'executor') as execute, \
                        patch('sys.stderr', new_callable=io.StringIO) as errors, self.assertRaises(SystemExit):
                    unified.main(['--target', target, '--device', DEVICE, '--app', '/test.app',
                                  '--mode', mode])
                execute.assert_not_called()
                self.assertIn('whole-round SDK delivery confirmation', errors.getvalue())

    def test_simulator_preserved_compare_is_enabled_but_fresh_install_stays_blocked(self):
        with tempfile.TemporaryDirectory() as temporary, patch('simulator_matrix.execute_compare', return_value=0) as execute:
            self.assertEqual(unified.main(['--target', 'simulator', '--mode', 'compare',
                                          '--repetitions', '1', '--output', temporary]), 0)
            self.assertFalse(execute.call_args.args[0].fresh_install)
        with patch('simulator_matrix.execute_compare') as execute, patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
            unified.main(['--target', 'simulator', '--mode', 'compare', '--fresh-install'])
        execute.assert_not_called()

    def test_physical_preserved_replay_compare_routes_to_shared_adapter(self):
        environment={'FT_PERF_HTTP_URL':'http://192.0.2.10:8767/workload',
                     'FT_PERF_HTTP_WORKLOAD_ID':'local-browsing-4k-16k-images-v4'}
        with tempfile.TemporaryDirectory() as temporary, patch.dict(unified.os.environ,environment), \
                patch('device_matrix.execute_compare',return_value=0) as execute:
            self.assertEqual(unified.main(['--target','device','--device',DEVICE,'--app','/test.app',
                '--mode','compare','--compare-replay','--tiers','light','--repetitions','3',
                '--profile',str(ROOT/'ios/configs/native-browsing.json'),'--output',temporary]),0)
            args,profile=execute.call_args.args
            self.assertTrue(args.compare_replay)
            self.assertFalse(args.fresh_install)
            self.assertEqual(profile['workload']['repetitions'],3)
        with patch('device_matrix.execute_compare') as execute, patch('sys.stderr',new_callable=io.StringIO), self.assertRaises(SystemExit):
            unified.main(['--target','device','--device',DEVICE,'--app','/test.app','--mode','compare','--fresh-install'])
        execute.assert_not_called()

    def test_physical_compare_requires_external_fixture_before_device_operations(self):
        for environment in ({'FT_PERF_HTTP_URL':'','FT_PERF_HTTP_WORKLOAD_ID':''},
                            {'FT_PERF_HTTP_URL':'http://127.0.0.1:8767/workload',
                             'FT_PERF_HTTP_WORKLOAD_ID':'local-fixed-512-v1'}):
            with patch.dict(unified.os.environ,environment), patch('device_matrix.execute_compare') as execute, \
                    patch('sys.stderr',new_callable=io.StringIO) as errors, self.assertRaises(SystemExit):
                unified.main(['--target','device','--device',DEVICE,'--app','/test.app','--mode','compare'])
            execute.assert_not_called()
            self.assertIn('device-reachable controlled HTTP fixture',errors.getvalue())

    def test_invalid_modes_fail_before_device_access(self):
        for arguments in (['--suite', 'core', '--full-comparison'], ['--plan-only'],
                          ['--scenario', 'baseline', '--repetitions', '1'],
                          ['--full-comparison', '--seconds', '0']):
            with patch.object(unified, 'executor') as execute, patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                unified.main(['--target', 'simulator', *arguments])
            execute.assert_not_called()

    def test_short_duration_preserves_default_or_explicit_warmup(self):
        for duration_flag in ('--seconds', '--duration-seconds'):
            for extra, expected in (([], 10), (['--warmup-seconds', '1'], 1)):
                with tempfile.TemporaryDirectory() as temporary, patch('simulator_runner.execute', return_value=0) as execute:
                    self.assertEqual(unified.main(['--target', 'simulator', duration_flag, '3',
                        '--output', temporary, *extra]), 0)
                    args, profile = execute.call_args.args
                    self.assertEqual(args.scenario, 'sdk_light')
                    self.assertEqual(profile['workload']['duration_seconds'], 3)
                    self.assertEqual(profile['workload']['warmup_seconds'], expected)

    def test_preflight_is_read_only_and_does_not_resolve_profile(self):
        core = FakeDevice()
        with patch.object(device_runner, 'CoreDevice', return_value=core), \
                patch.object(unified, 'resolve_profile') as resolve, patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(unified.main(['--target', 'device', '--device', DEVICE, '--preflight']), 0)
        self.assertEqual(core.calls, [(('list', 'devices'), None)])
        resolve.assert_not_called()

    def test_resume_collects_original_launch_without_new_profile_or_start(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'launch.json'
            original = {'launch_id': LAUNCH, 'device_id': DEVICE, 'bundle_id': device_runner.BUNDLE,
                        'phase': 'launched'}
            path.write_text(json.dumps(original))
            result = dict(original, native_status='completed', run_dir='/original/run', report='/original/report')
            with patch.object(device_runner, 'collect', return_value=result) as collect, \
                    patch.object(device_runner, 'start') as start, \
                    patch.object(unified, 'resolve_profile') as resolve, patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(unified.main(['--target', 'device', '--resume', str(path), '--wait-seconds', '180']), 0)
            self.assertEqual(collect.call_args.args[1:], (original, path.resolve(), 180))
            start.assert_not_called()
            resolve.assert_not_called()
            self.assertEqual(json.loads(path.read_text()), original)

    def test_matrix_resume_dispatches_without_resolving_replacement_profile(self):
        with patch('device_matrix.execute_request', return_value=0) as execute, \
                patch.object(unified, 'resolve_profile') as resolve:
            self.assertEqual(unified.main(['--target', 'device', '--mode', 'matrix',
                '--resume', '/saved/matrix.json', '--app', '/original.app']), 0)
        args, profile = execute.call_args.args
        self.assertEqual(args.resume, Path('/saved/matrix.json'))
        self.assertIsNone(profile)
        resolve.assert_not_called()

    def test_recovery_and_target_conflicts_fail_before_device_operations(self):
        for options in (
            ['--target', 'simulator', '--resume', '/saved/launch.json'],
            ['--target', 'device', '--resume', '/saved/launch.json', '--profile', '/replacement.json'],
            ['--target', 'device', '--resume', '/saved/launch.json', '--app', '/replacement.app'],
            ['--target', 'device', '--mode', 'matrix', '--resume', '/saved/matrix.json', '--suite', 'sampling'],
            ['--target', 'device', '--resume', '/saved/launch.json', '--fresh-install'],
            ['--target', 'device', '--preflight', '--device', DEVICE, '--duration-seconds', '30'],
            ['--target', 'device', '--stop-after', '4'],
            ['--target', 'simulator', '--mode', 'compare', '--stop-after', '4'],
            ['--target', 'simulator', '--stop-after', 'nan'],
            ['--target', 'simulator', '--wait-seconds', '60'],
        ):
            with self.subTest(options=options), patch.object(unified, 'executor') as execute, \
                    patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                unified.main(options)
            execute.assert_not_called()

    def test_device_single_case_is_launched_with_original_identity(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(device_runner, 'check_app'):
            core = FakeDevice()
            manifest = {'launch_id': LAUNCH, 'device_id': DEVICE}
            args = argparse.Namespace(device=DEVICE, app=Path('/test.app'), fresh_install=False,
                compatibility=False, network_probe=False, full_comparison=False, scenario='sdk_light', baseline_rate=20)
            device_runner.start(core, args, manifest, Path(temporary) / 'launch.json', {})
            launches = [(command, env) for command, env in core.calls if command[:3] == ('device', 'process', 'launch')]
            self.assertEqual(len(launches), 1)
            self.assertNotIn('--full-comparison', launches[0][0])
            self.assertEqual(launches[0][1]['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID'], LAUNCH)

    def test_comparison_status_and_active_history_guard(self):
        identifier = RUN.replace('-', '-comparison-', 1)
        device_runner.check_status({'launch_id': LAUNCH, 'run_id': identifier, 'status': 'completed'}, LAUNCH)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / identifier
            directory.mkdir()
            (directory / 'summary.json').write_text('{"status":"running"}')
            with self.assertRaises(device_runner.DeviceError):
                device_runner.verify_history_backup(Path(temporary))

    def test_collect_comparison_preserves_resume_identity_and_uses_matrix_report(self):
        identifier = RUN.replace('-', '-comparison-', 1)
        class ComparisonDevice(FakeDevice):
            def transfer(self, direction, device, source, destination):
                self.calls.append(((direction, device, str(source)), None))
                destination = Path(destination)
                if source.startswith('Documents/'):
                    destination.write_text(json.dumps({'launch_id': LAUNCH, 'run_id': identifier, 'status': 'completed'}))
                else:
                    # The transport copies into the collector's existing directory.
                    destination.mkdir(exist_ok=True)
                    for name, value in {
                        'run.json': {'run_id': identifier, 'kind': 'comparison', 'platform': 'ios',
                                     'device': {'simulator': False}, 'build_type': 'release'},
                        'summary.json': {'run_id': identifier, 'status': 'completed'},
                        'comparison.json': {'run_id': identifier, 'cases': []},
                        'launch.json': {'launch_id': LAUNCH, 'run_id': identifier},
                    }.items():
                        (destination / name).write_text(json.dumps(value))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'launch.json'
            manifest = {'launch_id': LAUNCH, 'device_id': DEVICE, 'bundle_id': device_runner.BUNDLE,
                        'phase': 'awaiting_resume', 'mode': 'comparison'}
            core = ComparisonDevice()
            with patch('export_latest.generate', return_value=(Path(temporary) / 'reports/matrix_report.html', {})) as generate:
                result = device_runner.collect(core, manifest, path, 1, poll_seconds=0)
            self.assertEqual(result['phase'], 'finished')
            self.assertTrue(result['report'].endswith('matrix_report.html'))
            generate.assert_called_once()
            self.assertTrue(all(call[0][0] == 'from' for call in core.calls))


if __name__ == '__main__':
    unittest.main()
