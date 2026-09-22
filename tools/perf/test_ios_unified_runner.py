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
import run_device
from test_ios_device_runner import FakeDevice, LAUNCH, DEVICE, RUN


class UnifiedRunnerTests(unittest.TestCase):
    def test_canonical_modes_match_legacy_routing(self):
        for canonical, legacy in [('compare', '--full-comparison'), ('compatibility', '--compatibility'),
                                  ('network', '--network-probe')]:
            p = unified.parser()
            new = unified.normalize(p, p.parse_args(['--target', 'simulator', '--mode', canonical]))
            old = unified.normalize(p, p.parse_args(['--target', 'simulator', legacy]))
            self.assertEqual(unified.command(new, Path('/profile')), unified.command(old, Path('/profile')))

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

    def test_unsupported_framework_fails_without_running_an_adapter(self):
        result = subprocess.run([sys.executable, str(ROOT / 'tools/perf/run.py'), '--platform', 'ios',
            '--framework', 'cocos', '--target', 'simulator', '--mode', 'compare'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Adapter not implemented', result.stderr)

    def test_all_modes_have_identical_arguments_on_both_targets(self):
        for mode in (['--full-comparison'], ['--compatibility'], ['--network-probe'],
                     ['--scenario', 'baseline'], *[['--suite', suite] for suite in unified.SUITES]):
            commands = []
            for target in ('device', 'simulator'):
                args = unified.parser().parse_args(['--target', target, '--device', 'selected',
                                                   '--app', '/test.app', *mode])
                commands.append(unified.command(args, Path('/profile.json')))
            self.assertEqual(commands[0][2:], commands[1][2:])
            self.assertIn('run_device', commands[0][1])
            self.assertIn('run_simulator', commands[1][1])

    def test_overrides_preserve_warmup_on_both_targets(self):
        for target in ('device', 'simulator'):
            def execute(command):
                profile = json.loads(Path(command[command.index('--profile') + 1]).read_text())
                self.assertEqual(profile['workload']['duration_seconds'], 65)
                self.assertEqual(profile['workload']['repetitions'], 1)
                self.assertEqual(profile['workload']['cooldown_seconds'], 0)
                self.assertEqual(profile['workload']['warmup_seconds'], 10)
                return argparse.Namespace(returncode=0)
            with tempfile.TemporaryDirectory() as temporary, patch.object(unified.subprocess, 'run', side_effect=execute):
                self.assertEqual(unified.main(['--target', target, '--device', DEVICE, '--app', '/test.app',
                    '--full-comparison', '--seconds', '65', '--repetitions', '1', '--cooldown', '0',
                    '--output', temporary]), 0)

    def test_invalid_modes_fail_before_device_access(self):
        for arguments in (['--suite', 'core', '--full-comparison'], ['--plan-only'],
                          ['--scenario', 'baseline', '--repetitions', '1'],
                          ['--full-comparison', '--seconds', '0']):
            with patch.object(unified.subprocess, 'run') as execute, patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit):
                unified.main(['--target', 'simulator', *arguments])
            execute.assert_not_called()

    def test_device_comparison_is_launched_with_original_identity(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(run_device, 'check_app'):
            core = FakeDevice()
            manifest = {'launch_id': LAUNCH, 'device_id': DEVICE}
            args = argparse.Namespace(device=DEVICE, app=Path('/test.app'), fresh_install=False,
                compatibility=False, network_probe=False, full_comparison=True, scenario='sdk_light', baseline_rate=20)
            run_device.start(core, args, manifest, Path(temporary) / 'launch.json', {})
            launches = [(command, env) for command, env in core.calls if command[:3] == ('device', 'process', 'launch')]
            self.assertEqual(len(launches), 1)
            self.assertIn('--full-comparison', launches[0][0])
            self.assertEqual(launches[0][1]['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID'], LAUNCH)

    def test_comparison_status_and_active_history_guard(self):
        identifier = RUN.replace('-', '-comparison-', 1)
        run_device.check_status({'launch_id': LAUNCH, 'run_id': identifier, 'status': 'completed'}, LAUNCH)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / identifier
            directory.mkdir()
            (directory / 'summary.json').write_text('{"status":"running"}')
            with self.assertRaises(run_device.DeviceError):
                run_device.verify_history_backup(Path(temporary))

    def test_collect_comparison_preserves_resume_identity_and_uses_matrix_report(self):
        identifier = RUN.replace('-', '-comparison-', 1)
        class ComparisonDevice(FakeDevice):
            def transfer(self, direction, device, source, destination):
                self.calls.append(((direction, device, str(source)), None))
                destination = Path(destination)
                if source.startswith('Documents/'):
                    destination.write_text(json.dumps({'launch_id': LAUNCH, 'run_id': identifier, 'status': 'completed'}))
                else:
                    destination.mkdir()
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
            manifest = {'launch_id': LAUNCH, 'device_id': DEVICE, 'bundle_id': run_device.BUNDLE,
                        'phase': 'awaiting_resume', 'mode': 'comparison'}
            core = ComparisonDevice()
            with patch('export_latest.generate', return_value=(Path(temporary) / 'reports/matrix_report.html', {})) as generate:
                result = run_device.collect(core, manifest, path, 1, poll_seconds=0)
            self.assertEqual(result['phase'], 'finished')
            self.assertTrue(result['report'].endswith('matrix_report.html'))
            generate.assert_called_once()
            self.assertTrue(all(call[0][0] == 'from' for call in core.calls))


if __name__ == '__main__':
    unittest.main()
