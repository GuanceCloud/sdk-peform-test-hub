"""Cocos Android/iOS runner contract tests; no device operations."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from contextlib import ExitStack, nullcontext, redirect_stdout
import io
import shutil

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('cocos_run', ROOT / 'cocos/tools/run.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class CocosRunTests(unittest.TestCase):
    def test_explicit_compare_output_matches_report_path_on_both_entry_points_and_platforms(self):
        for shared in (False, True):
            for platform, target in (('android', 'device'), ('ios', 'device'),
                                     ('android', 'simulator'), ('ios', 'simulator')):
                with self.subTest(shared=shared, platform=platform, target=target), \
                        tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    app = root / ('host.apk' if platform == 'android' else 'host.app')
                    if platform == 'ios':
                        app.mkdir(); (app / 'Info.plist').write_text('test app')
                    else:
                        app.touch()
                    output = root / f'{target}-medium-replay-20261013-120000/compare'
                    if shared:
                        output.mkdir(parents=True)  # A caller may prepare an empty destination.
                    def finish(args, profile, callback, **kwargs):
                        self.assertEqual(args.output, output.resolve())
                        (args.output / 'matrix.json').write_text('{"cases":[]}')
                        (args.output / 'matrix_report.html').write_text('test report')
                        return 0
                    with ExitStack() as stack:
                        android = stack.enter_context(patch.object(runner, 'AndroidAdapter'))
                        ios = stack.enter_context(patch.object(runner, 'IOSAdapter'))
                        simulator = stack.enter_context(patch.object(runner, 'IOSSimulatorAdapter'))
                        stack.enter_context(patch.object(runner, 'runtime_environment', return_value={}))
                        stack.enter_context(patch.object(runner, 'require_single_virtual_device'))
                        stack.enter_context(patch('android_runner.device_lock', return_value=nullcontext()))
                        stack.enter_context(patch('device_runner.device_lock', return_value=nullcontext()))
                        stack.enter_context(patch('simulator_runner.device_lock', return_value=nullcontext()))
                        stack.enter_context(patch('simulator_runner.resolve_device', return_value='existing-device'))
                        stack.enter_context(patch('rvi_network.network_authorization', return_value=nullcontext()))
                        compare = stack.enter_context(patch('preserved_compare.execute_compare', side_effect=finish))
                        status = runner.main([
                            '--platform', platform, '--target', target, '--device', 'existing-device',
                            '--profile', str(ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json'),
                            '--app', str(app), '--mode', 'compare', '--tiers', 'medium',
                            '--output', str(output)], shared=shared)
                    self.assertEqual(status, 0)
                    compare.assert_called_once()
                    adapter = android if platform == 'android' else ios if target == 'device' else simulator
                    self.assertEqual(adapter.return_value.prepare.call_args.args[3], output.resolve())
                    self.assertTrue((output / 'matrix_report.html').is_file())
                    self.assertTrue((output / 'resolved-config.json').is_file())
                    self.assertFalse(any(path.is_dir() for path in output.iterdir()))

    def test_compare_rejects_existing_evidence_before_device_operations_without_changing_it(self):
        for shared in (False, True):
            for platform in ('android', 'ios'):
                for existing in ('matrix.json', 'runs/original/summary.json', 'output-file'):
                    with self.subTest(shared=shared, platform=platform, existing=existing), \
                            tempfile.TemporaryDirectory() as temporary:
                        root = Path(temporary)
                        app = root / ('host.apk' if platform == 'android' else 'host.app')
                        if platform == 'ios':
                            app.mkdir(); (app / 'Info.plist').write_text('test app')
                        else:
                            app.touch()
                        output = root / 'compare'
                        evidence = output if existing == 'output-file' else output / existing
                        evidence.parent.mkdir(parents=True, exist_ok=True)
                        evidence.write_bytes(b'original evidence')
                        with ExitStack() as stack:
                            android = stack.enter_context(patch.object(runner, 'AndroidAdapter'))
                            ios = stack.enter_context(patch.object(runner, 'IOSAdapter'))
                            stack.enter_context(patch.object(runner, 'runtime_environment', return_value={}))
                            compare = stack.enter_context(patch('preserved_compare.execute_compare'))
                            error = stack.enter_context(patch('sys.stderr', new_callable=io.StringIO))
                            status = runner.main([
                                '--platform', platform, '--target', 'device', '--device', 'existing-device',
                                '--profile', str(ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json'),
                                '--app', str(app), '--mode', 'compare', '--output', str(output)], shared=shared)
                        self.assertEqual(status, 1)
                        self.assertIn('choose a new --output', error.getvalue())
                        android.assert_not_called(); ios.assert_not_called(); compare.assert_not_called()
                        self.assertEqual(evidence.read_bytes(), b'original evidence')
                        if output.is_dir():
                            self.assertEqual([p for p in output.rglob('*') if p.is_file()], [evidence])

    def test_single_and_automatic_compare_outputs_keep_execution_subdirectories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(runner, 'ROOT', root), patch.object(runner, 'DEFAULT_OUTPUT', root / 'legacy'):
                for shared in (False, True):
                    for platform in ('android', 'ios'):
                        for mode, output in (('single', root / 'single'), ('compare', None)):
                            with self.subTest(shared=shared, platform=platform, mode=mode):
                                args = SimpleNamespace(mode=mode, platform=platform, output=output)
                                directory = runner.create_execution_directory(args, shared=shared)
                                expected = output or (root / 'perf-results/cocos' if shared else root / 'legacy')
                                self.assertEqual(directory.parent, expected.resolve())
                                self.assertRegex(directory.name, rf'^\d{{8}}-\d{{6}}-{platform}-[a-f0-9]{{6}}$')
                                self.assertTrue(directory.is_dir())

    def test_direct_upload_recovery_keeps_legacy_default_destination(self):
        with patch.object(runner, 'recover_cocos_uploads', return_value=0) as recover:
            self.assertEqual(runner.main([
                '--platform', 'android', '--mode', 'recover-uploads',
                '--device', 'existing-device', '--run-id', 'original-run']), 0)
        self.assertEqual(recover.call_args.args[0].output, runner.DEFAULT_OUTPUT)

    def test_ios_recovery_resolves_process_from_installed_bundle_without_local_app(self):
        adapter = runner.IOSAdapter('device')
        app_url = 'file:///private/var/containers/Bundle/Application/id/FTPerfCocos249-mobile.app/'
        def inventory(*arguments, **kwargs):
            if arguments[:3] == ('device', 'info', 'apps'):
                return {'apps': [{'bundleIdentifier': runner.BUNDLE, 'url': app_url}]}
            self.assertEqual(arguments, ('device', 'info', 'processes', '--device', 'device'))
            return {'runningProcesses': [
                {'executable': app_url + 'FTPerfCocos249-mobile', 'processIdentifier': 123},
                {'executable': app_url.replace('/id/', '/other/') + 'FTPerfCocos249-mobile', 'processIdentifier': 456},
                {'executable': app_url + 'PlugIns/helper.appex/helper', 'processIdentifier': 789}]}
        with patch.object(adapter, 'json_call', side_effect=inventory) as calls:
            self.assertEqual(adapter.current_process(), '123')
            self.assertEqual(adapter.current_process(), '123')
            self.assertEqual(sum(call.args[:3] == ('device', 'info', 'apps') for call in calls.call_args_list), 1)
        self.assertFalse(adapter.prepared)
        self.assertIsNone(adapter.owned_process)

    def test_ios_recovery_rejects_ambiguous_bundle_and_invalid_matched_pid(self):
        for apps in ([], [{'bundleIdentifier': runner.BUNDLE}] * 2,
                     [{'bundleIdentifier': 'other.app', 'url': 'file:///test.app/'}],
                     [{'bundleIdentifier': runner.BUNDLE, 'url': 'https://example.com/test.app/'}]):
            with self.subTest(apps=apps):
                adapter = runner.IOSAdapter('device')
                with patch.object(adapter, 'json_call', return_value={'apps': apps}):
                    with self.assertRaises(runner.RunError): adapter.current_process()
        adapter = runner.IOSAdapter('device')
        adapter.installed_app_path = Path('/test.app')
        with patch.object(adapter, 'json_call', return_value={'runningProcesses': [
                {'executable': 'file:///test.app/test', 'processIdentifier': True}]}):
            with self.assertRaisesRegex(runner.RunError, 'process identity'): adapter.current_process()

    def test_physical_ios_capture_starts_before_launch_binds_pid_and_exports_before_report(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'device/1234567890123-abcd'; source.mkdir(parents=True)
            run = {'run_id': source.name, 'package': runner.BUNDLE,
                   'device': {'simulator': False},
                   'isolation_evidence': {'launch_id': 'launch', 'process_id': 123}}
            (source / 'run.json').write_text(json.dumps(run))
            (source / 'summary.json').write_text('{"status":"completed"}')
            adapter = runner.IOSAdapter('device')
            adapter.executable = 'FTPerfCocos249-mobile'
            adapter.collection_output = root / 'capture'
            order = []
            device = {'hardwareProperties': {'udid': '00000000-0000000000000001'},
                      'connectionProperties': {'transportType': 'wired'}}
            def launched(*arguments, **kwargs):
                order.append('launch'); return {'process': {'processIdentifier': 123}}
            with patch.object(adapter, 'require_idle'), \
                 patch.object(adapter, 'json_call', side_effect=launched), \
                 patch('device_runner.require_device', return_value=device), \
                 patch('rvi_network.RviNetworkCollector') as factory, \
                 patch.object(adapter, 'snapshot', return_value=(Mock(), root / 'device')):
                observer = factory.return_value
                observer.start.side_effect = lambda: order.append('capture')
                observer.stop.side_effect = lambda: order.append('stop')
                observer.export.side_effect = lambda *_: order.append('export')
                adapter.launch({'launch_id': 'launch', 'scenario': 'baseline', 'mode': 'single',
                                'replay_enabled': False, 'baseline_rate': 20}, {})
                factory.assert_called_once_with(root / 'capture', '00000000-0000000000000001',
                    'launch', runner.BUNDLE, executable=adapter.executable)
                observer.bind.assert_called_once_with(123)
                paths = adapter.pull([source.name], root / 'results')
                observer.export.assert_called_once_with(paths[0], run)
                self.assertEqual(order, ['capture', 'launch', 'stop', 'export'])
                adapter.close_observers()
                self.assertIsNone(adapter.network_collector)
                self.assertEqual(adapter.owned_process, '123')

    def test_failed_physical_launch_closes_capture_and_keeps_process_storage(self):
        adapter = runner.IOSAdapter('device')
        adapter.executable = 'FTPerfCocos249-mobile'
        adapter.collection_output = Path('/unused/capture')
        with patch.object(adapter, 'require_idle'), \
             patch.object(adapter, 'stage'), \
             patch.object(adapter, 'summaries', return_value={}), \
             patch('device_runner.require_device', return_value={}), \
             patch('rvi_network.device_identity', return_value='udid'), \
             patch('rvi_network.RviNetworkCollector') as factory, \
             patch.object(adapter, 'json_call', side_effect=runner.RunError('Locked')), \
             patch.object(adapter, 'finish_owned') as stop_app:
            with self.assertRaisesRegex(runner.RunError, 'Locked'):
                runner.run_workflow(adapter, {'launch_id': 'launch', 'scenario': 'baseline',
                    'mode': 'single', 'replay_enabled': False, 'baseline_rate': 20}, {}, None,
                    None, tempfile.gettempdir(), {}, None, prepared=True)
            factory.return_value.stop.assert_called_once()
            stop_app.assert_not_called()

    def test_invalid_ios_app_path_fails_before_adapter_or_output_creation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            incomplete = root / 'incomplete.app'
            incomplete.mkdir()
            for app, reason in ((root, 'must point to a built iOS .app bundle'),
                                (incomplete, 'missing Info.plist')):
                for target in ('device', 'simulator'):
                    with self.subTest(app=app, target=target), \
                            patch.object(runner, 'IOSAdapter') as physical, \
                            patch.object(runner, 'IOSSimulatorAdapter') as simulator, \
                            patch('sys.stderr', new_callable=io.StringIO) as error:
                        output = root / 'results'
                        self.assertEqual(runner.main([
                            '--platform', 'ios', '--target', target, '--device', 'existing-device',
                            '--app', str(app), '--output', str(output)]), 1)
                        self.assertIn(reason, error.getvalue())
                        physical.assert_not_called()
                        simulator.assert_not_called()
                        self.assertFalse(output.exists())

    def test_simulator_pid_collection_covers_drain_and_exports_before_process_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            adapter = runner.IOSSimulatorAdapter('existing-udid')
            adapter.run_root = root / 'device'; adapter.run_root.mkdir()
            adapter.collection_output = root / 'observer'
            source = adapter.run_root / 'owned-run'; source.mkdir()
            for name, value in [('run.json', {'run_id': 'owned-run'}),
                                ('summary.json', {'status': 'completed'})]:
                (source / name).write_text(json.dumps(value))
            (source / 'stress.jsonl').write_text(json.dumps({'run_id': 'owned-run',
                'phase': 'drain_complete', 'time_ms': 3000}) + '\n')
            with patch.object(adapter, 'require_idle'), \
                 patch.object(adapter, 'command', return_value=runner.BUNDLE + ': 123'), \
                 patch('process_network.ProcessNetworkCollector') as factory:
                observer = factory.return_value.start.return_value
                adapter.launch({'launch_id': 'launch', 'scenario': 'sdk_light',
                                'replay_enabled': False, 'baseline_rate': 20}, {})
                factory.assert_called_once_with(root / 'observer/launch', 123, 'launch', runner.BUNDLE)
                paths = adapter.pull(['owned-run'], root / 'export')
                observer.stop.assert_called_once_with(through_ms=3000)
                observer.export.assert_called_once_with(paths[0])
                adapter.close_observers()
                observer.stop.assert_called_once()
                self.assertIsNone(adapter.network_collector)
                self.assertEqual(adapter.owned_process, '123')

    def test_failed_workflow_closes_observer_without_stopping_uploader(self):
        adapter = SimpleNamespace(close_observers=lambda: calls.append('observer closed'))
        calls = []
        with patch.object(runner, '_run_workflow', side_effect=runner.RunError('timeout')):
            with self.assertRaisesRegex(runner.RunError, 'timeout'):
                runner.run_workflow(adapter, {}, {}, None, None, Path('/unused'), {}, None)
        self.assertEqual(calls, ['observer closed'])

    def setUp(self):
        self.profile = runner.read_json(ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json')

    def test_shared_core_matrix_plans_both_native_style_workload_tiers(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'plan'
            command = [sys.executable, str(ROOT / 'tools/perf/run.py'),
                       '--platform', 'android', '--framework', 'cocos', '--target', 'simulator',
                       '--profile', str(ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json'),
                       '--mode', 'matrix', '--suite', 'core', '--tiers', 'light', 'medium',
                       '--plan-only', '--output', str(output)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            manifest = Path(result.stdout.strip())
            matrix = json.loads(manifest.read_text())
            resolution = json.loads((manifest.parent / 'resolved-config.json').read_text())
            self.assertEqual(matrix['workload_tiers'], ['light', 'medium'])
            self.assertEqual(len(matrix['cases']), 18)
            self.assertEqual(resolution['invocation']['tiers'], ['light', 'medium'])
            self.assertEqual({case['rate'] for case in matrix['cases']}, {20, 80})
            self.assertTrue(all(case['status'] == 'pending' for case in matrix['cases']))

            wrong_mode = subprocess.run(command[:command.index('--mode')] +
                                        ['--mode', 'single', '--tiers', 'light'],
                                        capture_output=True, text=True)
            self.assertNotEqual(wrong_mode.returncode, 0)
            self.assertIn('--tiers requires --mode compare or Cocos matrix', wrong_mode.stderr)

    def test_full_comparison_is_a_mode_flag_on_the_generic_runner(self):
        args = runner.parser().parse_args(['--platform', 'android', '--full-comparison'])
        run = runner.build_run_spec(self.profile, args)
        self.assertEqual(run['mode'], 'full')
        self.assertEqual(run['expected_cases'], 18)
        self.assertEqual(run['wait_seconds'], 7515)
        self.assertEqual(run['native_platform'], 'android')

    def test_default_mode_runs_one_scenario_through_the_same_entry_point(self):
        args = runner.parser().parse_args([
            '--platform', 'ios', '--scenario', 'baseline', '--replay', 'off', '--baseline-rate', '75'
        ])
        run = runner.build_run_spec(self.profile, args)
        self.assertEqual(run['mode'], 'single')
        self.assertEqual(run['expected_cases'], 1)
        self.assertEqual(run['scenario'], 'baseline')
        self.assertEqual(run['replay_enabled'], False)
        self.assertEqual(run['baseline_rate'], 75)

    def test_profile_identity_survives_javascript_json_number_serialization(self):
        expected = json.loads(json.dumps(self.profile))
        collected = json.loads(json.dumps(self.profile))
        expected['sdk_config']['logger']['sampleRate'] = 1.0
        collected['sdk_config']['logger']['sampleRate'] = 1
        self.assertEqual(runner.profile_identity(expected), runner.profile_identity(collected))
        collected['sdk_config']['logger']['sampleRate'] = .25
        self.assertNotEqual(runner.profile_identity(expected), runner.profile_identity(collected))

    def test_default_wait_budget_accepts_the_largest_valid_full_profile(self):
        profile = json.loads(json.dumps(self.profile))
        profile['workload'].update(duration_seconds=1800, warmup_seconds=60,
                                   cooldown_seconds=120, repetitions=20)
        args = runner.parser().parse_args(['--platform', 'ios', '--full-comparison'])
        run = runner.build_run_spec(profile, args)
        self.assertGreater(run['wait_seconds'], 172800)
        self.assertLessEqual(run['wait_seconds'], 604800)

    def test_workflow_stops_polling_when_owned_process_exits_or_changes(self):
        for current in ('', '456'):
            with self.subTest(current=current), tempfile.TemporaryDirectory() as temporary:
                device = SimpleNamespace(
                    owned_process='123', summaries=lambda: {},
                    launch=lambda *_: None, current_process=lambda: current)
                spec = {'launch_id': 'owned', 'wait_seconds': 240, 'expected_cases': 1}
                with self.assertRaisesRegex(runner.RunError, 'before terminal export'):
                    runner.run_workflow(device, spec, {}, None, None, Path(temporary), {},
                        reporter=lambda *_: self.fail('No completed run exists to report'),
                        sleeper=lambda _: self.fail('Do not wait out the upload deadline after process exit'),
                        prepared=True)

    def test_legacy_ios_baseline_boolean_boxing_recovery_is_narrow_and_read_only(self):
        from upload_settlement import require_settled_upload
        run = {'run_id': 'baseline', 'scenario': 'baseline', 'platform': 'cocos', 'native_platform': 'ios'}
        summary = {'run_id': 'baseline', 'status': 'upload_pending', 'workload_status': 'completed',
            'upload_completion': {'run_id': 'baseline', 'version': 3,
                'policy': 'preserved_storage_queue_drain_v1', 'status': 'not_required',
                'next_round_blocked': 0, 'queue_snapshot': {},
                'reason': 'SDK was not initialized for this baseline',
                'http_400_count': 0, 'upload_rejected_count': 0, 'upload_failure_count': 0}}
        before = json.dumps(summary, sort_keys=True)
        require_settled_upload(run, summary)
        self.assertEqual(json.dumps(summary, sort_keys=True), before)
        for field, value in (('scenario', 'sdk_light'), ('native_platform', 'android'), ('run_id', 'another')):
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                require_settled_upload({**run, field: value}, summary)
        for field, value in (('next_round_blocked', 1), ('next_round_blocked', False),
                             ('status', 'queue_empty'), ('upload_rejected_count', 1), ('queue_snapshot', {'empty': True})):
            changed = json.loads(before)
            changed['upload_completion'][field] = value
            with self.subTest(boundary=field, value=value), self.assertRaises(RuntimeError):
                require_settled_upload(run, changed)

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

    def test_workflow_exports_and_reports_unsuccessful_runs_without_stopping_uploader(self):
        base_profile = self.profile
        class FailedDevice:
            stopped = False
            def prepare(self, **kwargs): pass
            def summaries(self):
                if not hasattr(self, 'launched'):
                    return {}
                return {'1789700000000-deadbeef': {'run_id': '1789700000000-deadbeef', 'status': 'failed',
                                                    'host_launch_id': self.launched['launch_id']}}
            def launch(self, run_spec, runtime): self.launched = run_spec
            def pull(self, identifiers, output):
                path = output / identifiers[0]; path.mkdir()
                (path / 'run.json').write_text(json.dumps({
                    'run_id': identifiers[0], 'platform': 'cocos', 'native_platform': 'android',
                    'host_launch_id': self.launched['launch_id'], 'scenario': 'sdk_light',
                    'config': {'rate_per_second': self.launched['light_rate']},
                    'requested_config': {**base_profile, 'replay_enabled': True}}))
                (path / 'summary.json').write_text(json.dumps({
                    'run_id': identifiers[0], 'status': 'failed', 'host_launch_id': self.launched['launch_id']}))
                return [path]
            def finish_owned(self): self.stopped = True

        args = runner.parser().parse_args(['--platform', 'android'])
        with tempfile.TemporaryDirectory() as tmp:
            adapter = FailedDevice(); reports = []
            result = runner.run_workflow(
                adapter, runner.build_run_spec(self.profile, args), self.profile,
                Path('gate.json'), Path('app'), Path(tmp),
                {'FT_PERF_HTTP_URL': 'https://fixture.test'}, lambda *args: reports.append(args),
                clock=lambda: 0, sleeper=lambda _: None,
            )
            self.assertEqual(result['status'], 'failed')
            self.assertFalse(result['upload_settled'])
            self.assertFalse(adapter.stopped)
            self.assertEqual(len(reports), 1)
            self.assertTrue((Path(result['run_dir']) / 'summary.json').exists())

    def test_android_adapter_uses_the_same_launcher_for_single_and_full_modes(self):
        calls = []
        def invoke(arguments, **kwargs):
            calls.append(arguments)
            return 'absent' if any('then echo present' in value for value in arguments) else ''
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

    def test_private_dataway_connection_is_validated_and_staged_without_command_leaks(self):
        args = runner.parser().parse_args(['--platform', 'android', '--scenario', 'sdk_light'])
        run_spec = runner.build_run_spec(self.profile, args)
        private = {'FT_PERF_DATAWAY_URL': 'https://sentinel-dataway.invalid',
                   'FT_PERF_CLIENT_TOKEN': 'sentinel-client-token',
                   'FT_PERF_RUM_APP_ID': 'sentinel-rum-id',
                   'FT_PERF_HTTP_URL': 'https://fixture.test',
                   'FT_PERF_HTTP_WORKLOAD_ID': 'fixture-v1'}
        self.assertEqual(runner.runtime_environment(run_spec, private), private)
        calls, staged = [], []
        def invoke(arguments, **kwargs):
            calls.append(arguments)
            if 'push' in arguments:
                staged.append(json.loads(Path(arguments[arguments.index('push') + 1]).read_text()))
            return 'absent' if any('then echo present' in value for value in arguments) else ''
        runner.AndroidAdapter('device-1', invoke=invoke).launch(run_spec, private)
        self.assertEqual(staged[0]['dataway_url'], private['FT_PERF_DATAWAY_URL'])
        self.assertEqual(staged[0]['client_token'], private['FT_PERF_CLIENT_TOKEN'])
        self.assertNotIn('datakit_url', staged[0])
        commands = repr(calls)
        for value in private.values():
            self.assertNotIn(value, commands)
        for rejected in ({'FT_PERF_DATAKIT_URL': 'https://datakit.invalid'},
                         {'FT_PERF_CLIENT_TOKEN': ''}, {'FT_PERF_CLIENT_TOKEN': ' '},
                         {'FT_PERF_DATAWAY_URL': ''}):
            with self.assertRaises(runner.RunError) as error:
                runner.runtime_environment(run_spec, {**private, **rejected})
            for value in private.values():
                self.assertNotIn(value, str(error.exception))

    def test_private_dataway_connection_reaches_ios_child_environment(self):
        class FakeIOS(runner.IOSAdapter):
            def current_process(self): return ''
            def json_call(self, *arguments, **kwargs):
                self.launch_call = arguments, kwargs
                return {'process': {'processIdentifier': 1234}}
        adapter = FakeIOS('ios-device')
        run_spec = runner.build_run_spec(self.profile, runner.parser().parse_args(['--platform', 'ios']))
        runtime = {'FT_PERF_DATAWAY_URL': 'https://sentinel-dataway.invalid',
                   'FT_PERF_CLIENT_TOKEN': 'sentinel-client-token'}
        with patch.dict('os.environ', {'FT_PERF_IOS_NETWORK_CAPTURE': 'off'}):
            adapter.launch(run_spec, runtime)
        command, options = adapter.launch_call
        self.assertEqual(options['env']['DEVICECTL_CHILD_FT_PERF_DATAWAY_URL'], runtime['FT_PERF_DATAWAY_URL'])
        self.assertEqual(options['env']['DEVICECTL_CHILD_FT_PERF_CLIENT_TOKEN'], runtime['FT_PERF_CLIENT_TOKEN'])
        self.assertNotIn(runtime['FT_PERF_CLIENT_TOKEN'], repr(command))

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

    def test_ios_adapter_forwards_single_case_and_private_environment_without_replacing_process(self):
        calls = []
        class FakeIOS(runner.IOSAdapter):
            def current_process(self): return ''
            def json_call(self, *arguments, **kwargs):
                calls.append((arguments, kwargs))
                return {'process': {'processIdentifier': 1234}}
        adapter = FakeIOS('ios-device')
        args = runner.parser().parse_args(['--platform', 'ios'])
        run_spec = runner.build_run_spec(self.profile, args)
        with patch.dict('os.environ', {'FT_PERF_IOS_NETWORK_CAPTURE': 'off'}):
            adapter.launch(run_spec, {
                'FT_PERF_DATAKIT_URL': 'https://datakit.test', 'FT_PERF_RUM_APP_ID': 'rum-id',
            })
        command, options = calls[0]
        self.assertIn('--scenario', command)
        self.assertNotIn('--terminate-existing', command)
        self.assertIn('--autostart', command)
        self.assertEqual(options['env']['DEVICECTL_CHILD_FT_PERF_RUM_APP_ID'], 'rum-id')
        self.assertEqual(options['env']['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID'], run_spec['launch_id'])
        self.assertNotIn('rum-id', command)
        self.assertEqual(adapter.owned_process, '1234')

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

    def test_cocos_transports_reuse_native_commands(self):
        with patch('android_runner.adb', return_value=SimpleNamespace(stdout='device\n')) as adb:
            self.assertEqual(runner.AndroidAdapter('serial').command('get-state'), 'device')
            adb.assert_called_once_with('serial', 'get-state', allow_failure=False)
        with patch('simulator_runner.command', return_value='mock-app: 123') as command:
            self.assertEqual(runner.IOSSimulatorAdapter('udid').command('listapps', 'udid'), 'mock-app: 123')
            command.assert_called_once_with('xcrun', 'simctl', 'listapps', 'udid', env=None)

    def test_android_prepare_installs_once_and_never_replaces_an_active_process(self):
        calls = []
        def invoke(arguments, **kwargs):
            calls.append(arguments)
            if 'get-state' in arguments: return 'device'
            if 'getprop' in arguments: return '1'
            if any('then echo present' in value for value in arguments): return 'present'
            return ''
        with tempfile.TemporaryDirectory() as temporary:
            app = Path(temporary) / 'test.apk'; app.write_bytes(b'fixture')
            adapter = runner.AndroidAdapter('emulator-1', invoke=invoke, target='simulator')
            with patch.object(runner, 'android_package_id', return_value=runner.BUNDLE), \
                 patch.object(runner, 'android_sdk_tool', return_value='apksigner'):
                adapter.prepare(self.profile, None, app, Path(temporary))
                adapter.prepare(self.profile, None, app, Path(temporary))
            self.assertEqual(sum('install' in call for call in calls), 1)
            self.assertFalse(any('uninstall' in call or 'force-stop' in call or '-S' in call for call in calls))
            calls.clear()
            with patch.object(adapter, 'current_process', return_value='123'):
                with self.assertRaisesRegex(runner.RunError, 'already running'):
                    adapter.launch(runner.build_run_spec(self.profile, runner.parser().parse_args(['--platform', 'android'])), {})
            self.assertFalse(calls)

    def test_owned_process_cannot_stop_another_process(self):
        adapter = runner.AndroidAdapter('serial', invoke=lambda *_args, **_kwargs: '999')
        adapter.owned_process = '888'
        with self.assertRaisesRegex(runner.RunError, 'ownership changed'):
            adapter.finish_owned()

    def test_android_bootstrap_requires_app_owned_root_before_stopping(self):
        for owner, should_stop in (('10155', True), ('2000', False)):
            calls = []
            process = [False]
            def invoke(arguments, **kwargs):
                calls.append(arguments)
                if 'pidof' in arguments: return '123' if process[0] else ''
                if 'start' in arguments: process[0] = True; return 'Status: ok'
                if any('then echo present' in value for value in arguments): return 'present'
                if 'packages' in arguments: return 'package:' + runner.BUNDLE + ' uid:10155'
                if 'stat' in arguments: return owner
                return ''
            with tempfile.TemporaryDirectory() as temporary:
                adapter = runner.AndroidAdapter('emulator-1', invoke=invoke, target='simulator')
                if should_stop:
                    adapter.bootstrap_root(temporary)
                    evidence = json.loads((Path(temporary) / 'bootstrap.json').read_text())
                    self.assertEqual(evidence['root_owner_uid'], '10155')
                    self.assertFalse(evidence['auto_run'])
                else:
                    with self.assertRaisesRegex(runner.RunError, 'not app-owned'):
                        adapter.bootstrap_root(temporary)
                self.assertEqual(any('force-stop' in call for call in calls), should_stop)
                self.assertFalse(any('mkdir' in call or 'chmod' in call or 'uninstall' in call for call in calls))

    def test_android_remote_exists_preserves_single_remote_shell_script(self):
        calls = []
        adapter = runner.AndroidAdapter('serial', invoke=lambda command, **kw: calls.append(command) or 'present')
        self.assertTrue(adapter.remote_exists('/sdcard/test with spaces.json'))
        self.assertEqual(calls[0][3:], ['shell', "if [ -e '/sdcard/test with spaces.json' ]; then echo present; else echo absent; fi"])

    def test_virtual_guard_only_reads_inventory_and_rejects_two_active_vms(self):
        calls = []
        def inventory(arguments):
            calls.append(arguments)
            if arguments[0] == 'adb':
                return 'List of devices attached\nemulator-5554\tdevice\n'
            return json.dumps({'devices': {'runtime': [{'state': 'Booted', 'udid': 'ios-existing'}]}})
        with patch.object(runner.shutil, 'which', return_value='/usr/bin/adb'), patch.object(runner.sys, 'platform', 'darwin'):
            with self.assertRaisesRegex(runner.RunError, 'More than one virtual device'):
                runner.require_single_virtual_device('android', 'emulator-5554', invoke=inventory)
        self.assertEqual(calls, [['adb', 'devices'], ['xcrun', 'simctl', 'list', 'devices', 'booted', '--json']])

    def test_scheduler_callback_stages_native_boundaries_and_retains_pending_export(self):
        profile = self.profile
        class FakeDevice:
            def __init__(self, root):
                self.root = root
                self.spec = None
                self.staged = []
                self.stopped = 0
            def summaries(self):
                return {path.name: runner.read_json(path / 'summary.json') for path in self.root.iterdir()}
            def read_run(self, identifier): return runner.read_json(self.root / identifier / 'run.json')
            def stage(self, selected, gate, spec, output):
                self.staged.append(runner.read_json(runner.write_staged_profile(selected, output, spec)))
            def launch(self, spec, runtime):
                self.spec = spec
                identifier = '1789700000000-' + str(len(self.staged))
                path = self.root / identifier; path.mkdir()
                boundary = {'run_id': identifier, 'status': 'not_required'}
                baseline = spec['scenario'] == 'baseline'
                requested = {**profile, 'replay_enabled': False}
                (path / 'run.json').write_text(json.dumps({
                    'run_id': identifier, 'platform': 'cocos', 'native_platform': 'android',
                    'host_launch_id': spec['launch_id'], 'scenario': spec['scenario'],
                    'matrix_case_id': spec['matrix_case_id'], 'baseline_run_id': spec.get('baseline_run_id'),
                    'requested_config': requested, 'config': {'rate_per_second': spec['baseline_rate']}}))
                (path / 'summary.json').write_text(json.dumps({
                    'run_id': identifier, 'host_launch_id': spec['launch_id'],
                    'status': 'completed' if baseline else 'upload_pending', 'workload_status': 'completed',
                    'upload_completion': boundary if baseline else {'run_id': identifier, 'status': 'timeout'}}))
            def pull(self, identifiers, output):
                paths = []
                for identifier in identifiers:
                    target = output / identifier
                    shutil.copytree(self.root / identifier, target)
                    paths.append(target)
                return paths
            def finish_owned(self): self.stopped += 1
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); remote = root / 'remote'; remote.mkdir()
            adapter = FakeDevice(remote)
            args = runner.normalize(runner.parser(), runner.parser().parse_args([
                '--platform', 'android', '--scenario', 'baseline', '--replay', 'off']))
            args.output = root / 'output'; args.app = root / 'app.apk'; args.resolution = {}
            args.device = 'serial'
            environment = {'FT_PERF_HTTP_URL': 'http://127.0.0.1:12345/workload',
                           'FT_PERF_HTTP_WORKLOAD_ID': 'fixture-v1', 'FT_PERF_MATRIX_CASE_ID': 'light-baseline-r1'}
            results = []
            for scenario in ('baseline', 'sdk_light'):
                args.scenario = scenario
                if scenario != 'baseline':
                    environment.update(FT_PERF_DATAKIT_URL='http://private.example', FT_PERF_RUM_APP_ID='private-id',
                                       FT_PERF_MATRIX_CASE_ID='light-sdk-r1', FT_PERF_BASELINE_RUN_ID='1789700000000-1')
                output = io.StringIO()
                with patch.object(runner, 'generate_reports', return_value=None), redirect_stdout(output):
                    self.assertEqual(runner.collect_case(adapter, args, profile, None, environment), 0)
                results.append(json.loads(output.getvalue()))
            self.assertEqual(adapter.stopped, 1)
            self.assertTrue(results[0]['upload_settled'])
            self.assertFalse(results[1]['upload_settled'])
            self.assertEqual(results[1]['status'], 'upload_pending')
            self.assertTrue((Path(results[1]['run_dir']) / 'summary.json').exists())
            execution = adapter.staged[1]['execution']
            self.assertEqual(execution['baseline_run_id'], '1789700000000-1')
            self.assertEqual(execution['process_boundary']['previous_run_id'], '1789700000000-1')
            self.assertEqual(execution['process_boundary']['launch_id'], results[1]['launch_id'])
            self.assertEqual(execution['replay_enabled'], False)
            self.assertNotIn('private-id', json.dumps(adapter.staged))
            with self.assertRaisesRegex(RuntimeError, 'not settled'):
                runner.require_settled_history(adapter)


if __name__ == '__main__':
    unittest.main()
