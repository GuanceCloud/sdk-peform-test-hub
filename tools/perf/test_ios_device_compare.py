"""Physical compare transport and shared reports with synthetic CoreDevice exports."""
from contextlib import redirect_stdout
import argparse
import copy
import io
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import MagicMock, patch

import test_matrix_report
import test_ios_upload_boundary

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import device_matrix
import device_runner
import run as ios_runner

DEVICE = 'synthetic-physical-device'
FIXTURE = {'FT_PERF_HTTP_URL': 'http://192.0.2.10:8767/workload',
           'FT_PERF_HTTP_WORKLOAD_ID': 'local-fixed-512-v1'}


class SyntheticCapture:
    def __init__(self):
        self.pid = None
        self.stopped = False
        self.exported = False

    def bind(self, pid):
        self.pid = pid

    def export(self, directory, run):
        self.exported = True

    def stop(self):
        self.stopped = True


class SyntheticCoreDevice:
    def __init__(self, fixture, remote):
        self.fixture, self.remote = fixture, remote
        self.calls, self.launches = [], []
        self.installed = False
        self.profile = None
        self.status = None
        self.corrupt_at = self.pending_at = None
        self.http_failures_at = None

    def call(self, *arguments, env=None):
        self.calls.append(arguments)
        if arguments == ('list', 'devices'):
            return {'devices': [{'identifier': DEVICE, 'hardwareProperties': {'platform': 'iOS'},
                                  'connectionProperties': {'tunnelState': 'connected'}}]}
        if arguments[:3] == ('device', 'info', 'apps'):
            return {'apps': [{'bundleIdentifier': device_runner.BUNDLE}] if self.installed else []}
        if arguments[:3] == ('device', 'install', 'app'):
            self.installed = True
        if arguments[:3] == ('device', 'process', 'launch'):
            self.launches.append((arguments, env.copy()))
            environment = {key.removeprefix('DEVICECTL_CHILD_'): value for key, value in env.items()
                           if key.startswith('DEVICECTL_CHILD_')}
            launch = environment['FT_PERF_LAUNCH_ID']
            identifier = '1789422446757-' + launch
            scenario = arguments[arguments.index('--scenario') + 1]
            rate = int(arguments[arguments.index('--baseline-rate') + 1])
            profile = copy.deepcopy(self.profile)
            replay = profile['modules']['replay']

            def edit(run):
                run.update(platform='ios', native_platform='ios', scenario=scenario,
                           start_time_ms=1000 * len(self.launches),
                           evidence_kind='synthetic_report_fixture',
                           device={'model': 'synthetic-physical-only', 'simulator': False},
                           http_workload_id=environment['FT_PERF_HTTP_WORKLOAD_ID'],
                           cache_isolation='preserved',
                           matrix_case_id=environment['FT_PERF_MATRIX_CASE_ID'],
                           baseline_run_id=environment.get('FT_PERF_BASELINE_RUN_ID'),
                           replay_control_run_id=environment.get('FT_PERF_REPLAY_CONTROL_RUN_ID'),
                           process_boundary=json.loads(environment['FT_PERF_PROCESS_BOUNDARY']),
                           isolation_evidence={'version': 1, 'launch_id': launch,
                                               'sdk_initialized_before_run': False,
                                               'performance_runs_in_process': 1},
                           requested_config=profile,
                           effective_config={'FTSDKConfig': profile['sdk_config']['FTSDKConfig'],
                                             'module_enabled': profile['modules']})
                run['config'].update(rate_per_second=rate, enable_session_replay=replay,
                                     light_rate_per_second=20, medium_rate_per_second=80)
                if replay:
                    run['effective_config']['FTSessionReplayConfig'] = profile['sdk_config']['FTSessionReplayConfig']
                if len(self.launches) - 1 == self.corrupt_at:
                    run['device']['simulator'] = True

            self.fixture.root = self.remote
            directory = self.fixture.run_fixture(identifier, cpu=len(self.launches), changes=edit)
            if len(self.launches) - 1 == self.http_failures_at:
                stress = directory / 'stress.jsonl'
                rows = [json.loads(line) for line in stress.read_text().splitlines()]
                for row in rows:
                    if row.get('phase') == 'complete':
                        row.update(http_failure_count=213, error_count=0)
                stress.write_text(''.join(json.dumps(row) + '\n' for row in rows))
                (directory / 'workload-failures.jsonl').write_text(json.dumps({
                    'schema_version': 1, 'run_id': identifier, 'phase': 'measured',
                    'sample_index': 1, 'kind': 'timeout', 'error_code': -1001}) + '\n')
            summary = test_ios_upload_boundary.UploadBoundaryTests().settled_sdk()
            summary['run_id'] = summary['upload_completion']['run_id'] = identifier
            summary['workload_status'] = 'completed'
            if scenario == 'baseline':
                summary['upload_completion']['status'] = 'not_required'
            if len(self.launches) - 1 == self.pending_at:
                summary.update(status='upload_pending')
                summary['upload_completion'].update(status='timeout', next_round_blocked=True, producer_closed=True)
            (directory / 'summary.json').write_text(json.dumps(summary))
            (directory / 'launch.json').write_text(json.dumps({'launch_id': launch, 'run_id': identifier}))
            self.status = {'launch_id': launch, 'run_id': identifier, 'status': summary['status']}
            return {'process': {'processIdentifier': 100 + len(self.launches)}}
        return {}

    def transfer(self, direction, device, source, destination):
        destination = Path(destination)
        if direction == 'to':
            self.profile = json.loads(Path(source).read_text())
        elif source.startswith('Documents/'):
            destination.write_text(json.dumps(self.status))
        elif source == 'Library/Application Support/ft-perf':
            shutil.copytree(self.remote, destination, dirs_exist_ok=True)
        else:
            shutil.copytree(self.remote / source.rsplit('/', 1)[1], destination, dirs_exist_ok=True)


class PhysicalCompareTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_matrix_report.MatrixReportTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root.resolve()
        self.remote = self.root / 'remote'
        self.remote.mkdir()
        self.output = self.root / 'compare'
        self.app = self.root / 'Host.app'
        self.app.mkdir()
        (self.app / 'binary').write_text('signed-app-fixture')
        self.core = SyntheticCoreDevice(self.fixture, self.remote)
        self.captures = []
        self.authorization = MagicMock()
        self.authorization.__enter__.return_value = self.authorization
        self.enterContext(patch.object(device_runner, 'network_authorization', return_value=self.authorization))
        self.enterContext(patch.dict(device_matrix.os.environ, {**FIXTURE, 'FT_PERF_CLIENT_TOKEN': 'synthetic-secret'}))
        self.enterContext(patch.object(device_runner, 'ROOT', self.root))
        self.enterContext(patch.object(device_runner, 'CoreDevice', return_value=self.core))
        self.enterContext(patch.object(device_runner, 'check_app'))
        def capture(*args):
            result = SyntheticCapture()
            self.captures.append(result)
            return result
        self.enterContext(patch.object(device_runner, 'prepare_network', side_effect=capture))
        real_subprocess = device_runner.subprocess.run
        def reports(command, *args, **kwargs):
            if len(command) > 1 and command[1].endswith('/tools/perf/generate_report.py'):
                return argparse.Namespace(returncode=0)
            return real_subprocess(command, *args, **kwargs)
        self.enterContext(patch.object(device_runner.subprocess, 'run', side_effect=reports))

    def arguments(self, repetitions=3, replay=True, policy='wait'):
        parser = ios_runner.parser()
        args = ios_runner.normalize(parser, parser.parse_args([
            '--target', 'device', '--device', DEVICE, '--app', str(self.app),
            '--mode', 'compare', '--tiers', 'light', '--repetitions', str(repetitions),
            '--duration-seconds', '1', '--warmup-seconds', '0', '--cooldown-seconds', '0',
            '--pending-upload-policy', policy, '--output', str(self.output),
            *(['--compare-replay'] if replay else [])]))
        profile, args.resolution = ios_runner.resolve_profile(args)
        return args, profile

    def execute(self, **kwargs):
        args, profile = self.arguments(**kwargs)
        with redirect_stdout(io.StringIO()), patch('sys.stderr', new_callable=io.StringIO):
            return device_matrix.execute_compare(args, profile)

    def test_authorization_refresh_failure_blocks_next_case_and_preserves_completed_baseline(self):
        self.authorization.check.side_effect = [None, RuntimeError('RVI authorization refresh failed')]
        self.assertEqual(self.execute(repetitions=1), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(len(self.core.launches), 1)
        self.assertEqual(matrix['cases'][0]['status'], 'completed')
        self.assertEqual(matrix['cases'][1]['status'], 'failed')
        self.assertIn('authorization refresh failed', matrix['cases'][1]['reason'])
        self.authorization.__exit__.assert_called_once_with(None, None, None)

    def test_nine_physical_launches_keep_storage_pair_links_and_shared_report(self):
        self.assertEqual(self.execute(), 0)
        self.assertEqual(self.authorization.check.call_count, 9)
        self.authorization.__enter__.assert_called_once()
        self.authorization.__exit__.assert_called_once_with(None, None, None)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(len(self.core.launches), 9)
        self.assertFalse(any(command[:3] == ('device', 'uninstall', 'app') for command in self.core.calls))
        self.assertEqual(len(list((self.output / 'launches').glob('*/launch.json'))), 9)
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        self.assertEqual([group['valid_repetitions'] for group in summary['groups']], [3, 3, 3])
        self.assertEqual(sum(run['pair']['eligible'] for run in summary['runs']), 6)
        self.assertEqual(sum(run['replay_pair']['eligible'] for run in summary['runs']), 3)
        self.assertTrue((self.output / 'matrix_report.html').is_file())
        self.assertEqual(summary['report_status']['verdict'], 'inconclusive')
        for baseline, control, replay in zip(matrix['cases'][::3], matrix['cases'][1::3], matrix['cases'][2::3]):
            self.assertEqual(control['baseline_run_id'], baseline['run_id'])
            self.assertEqual(replay['baseline_run_id'], baseline['run_id'])
            self.assertEqual(replay['replay_control_run_id'], control['run_id'])
        for case in matrix['cases']:
            self.assertEqual(Path(case['run_dir']).parent, self.output / 'runs')
            self.assertTrue(Path(case['launch_manifest']).is_file())
        self.assertTrue(all(capture.stopped and capture.exported for capture in self.captures))
        for path in self.output.rglob('*.json'):
            self.assertNotIn('synthetic-secret', path.read_text())

    def test_original_two_case_compare_is_enabled(self):
        self.assertEqual(self.execute(repetitions=1, replay=False), 0)
        self.assertEqual(len(self.core.launches), 2)

    def test_http_failure_stops_with_counts_and_retained_details(self):
        self.core.http_failures_at = 0
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.core.launches), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        case = matrix['cases'][0]
        self.assertEqual(case['status'], 'failed')
        self.assertEqual(case['workload_failures']['http_failure_count'], 213)
        self.assertEqual(case['workload_failures']['error_count'], 0)
        self.assertIn('http_failure_count=213', case['reason'])
        details = Path(case['workload_failures']['details_file'])
        self.assertEqual(details.parent, Path(case['run_dir']))
        self.assertIn(str(details), case['reason'])
        self.assertEqual(json.loads(details.read_text())['error_code'], -1001)
        self.assertTrue(all(row['status'] == 'pending' for row in matrix['cases'][1:]))
        self.assertFalse((self.output / 'matrix_report.html').exists())

    def test_wrong_physical_evidence_stops_and_keeps_partial_report(self):
        self.core.corrupt_at = 1
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.core.launches), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][2]['status'], 'pending')
        self.assertTrue(Path(matrix['cases'][1]['run_dir']).exists())
        self.assertTrue((self.output / 'matrix_report.html').exists())
        self.assertTrue(all(capture.stopped for capture in self.captures))

    def test_pending_upload_fail_policy_stops_without_reinstalling(self):
        self.core.pending_at = 1
        self.assertEqual(self.execute(policy='fail'), 1)
        self.assertEqual(len(self.core.launches), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][1]['workload_status'], 'completed')
        self.assertTrue(Path(matrix['cases'][1]['launch_manifest']).exists())
        self.assertTrue((self.output / 'matrix_report.html').exists())

    def test_timeout_keeps_checkpoint_for_collection_without_relaunch(self):
        def timeout(core, manifest, path, wait_seconds, **kwargs):
            manifest['phase'] = 'awaiting_resume'
            device_runner.save(path, manifest)
            raise device_runner.DeviceError('Synthetic observation timeout')
        with patch.object(device_runner, 'collect', side_effect=timeout):
            self.assertEqual(self.execute(), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        checkpoint = Path(matrix['cases'][0]['launch_manifest'])
        args, _ = self.arguments()
        args.mode, args.resume = 'single', checkpoint
        args.app, args.wait_seconds = None, 1
        with redirect_stdout(io.StringIO()):
            self.assertEqual(device_runner.execute(args), 0)
        self.assertEqual(len(self.core.launches), 1)
        launch = json.loads(checkpoint.read_text())
        self.assertEqual(Path(launch['run_dir']).parent, self.output / 'runs')
        self.assertTrue(self.captures[0].stopped)

    def test_wait_stops_before_next_launch_when_original_uploader_is_unavailable(self):
        self.core.pending_at = 1
        self.assertEqual(self.execute(repetitions=1), 1)
        self.assertEqual(len(self.core.launches), 2)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][1]['delivery_status'], 'pending')
        self.assertIn('Next workload has not started', matrix['cases'][2]['reason'])
        self.assertTrue(all(capture.stopped for capture in self.captures))

    def test_force_records_carryover_and_excludes_replay_difference(self):
        self.core.pending_at = 1
        self.assertEqual(self.execute(repetitions=1, policy='force'), 0)
        self.assertEqual(len(self.core.launches), 3)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        run = json.loads((Path(matrix['cases'][2]['run_dir']) / 'run.json').read_text())
        self.assertEqual(run['process_boundary']['carryover_run_ids'], [matrix['cases'][1]['run_id']])
        summary = json.loads((self.output / 'matrix_summary.json').read_text())
        replay = next(row for row in summary['runs'] if row['run_id'] == run['run_id'])
        self.assertFalse(replay['replay_pair']['eligible'])
        self.assertEqual(summary['report_status']['verdict'], 'inconclusive')

    def test_changed_signed_app_stops_before_next_launch(self):
        call = self.core.call
        def mutate(*arguments, **kwargs):
            result = call(*arguments, **kwargs)
            if arguments[:3] == ('device', 'process', 'launch'):
                (self.app / 'binary').write_text('changed-signed-app-fixture')
            return result
        self.core.call = mutate
        self.assertEqual(self.execute(), 1)
        self.assertEqual(len(self.core.launches), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertIn('Signed app changed', matrix['cases'][1]['reason'])
        self.assertTrue((self.output / 'matrix_report.html').exists())

    def test_device_lock_rejects_another_launcher(self):
        with device_runner.device_lock(DEVICE), self.assertRaisesRegex(device_runner.DeviceError, 'Another test'):
            device_runner.device_lock(DEVICE).__enter__()

    def test_fixture_rejects_all_loopback_and_unspecified_addresses(self):
        _, profile = self.arguments()
        for host in ('127.0.0.2', 'localhost.', '[0:0:0:0:0:0:0:1]', '[::ffff:127.0.0.1]', '[::]', '0.0.0.0'):
            with self.subTest(host=host), self.assertRaises(device_runner.DeviceError):
                device_matrix.validate_comparison_fixture(profile, {**FIXTURE, 'FT_PERF_HTTP_URL': f'http://{host}/workload'})

    def test_interruption_keeps_original_uploader_and_stops_owned_capture(self):
        with patch.object(device_runner, 'collect', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.execute()
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['status'], 'interrupted')
        self.assertEqual(len(self.core.launches), 1)
        checkpoint = next((self.output / 'launches').glob('*/launch.json'))
        self.assertEqual(json.loads(checkpoint.read_text())['matrix_case_id'], matrix['cases'][0]['matrix_case_id'])
        self.assertFalse(any(command[:3] == ('device', 'process', 'terminate') for command in self.core.calls))
        self.assertTrue(self.captures[0].stopped)


if __name__ == '__main__':
    unittest.main()
