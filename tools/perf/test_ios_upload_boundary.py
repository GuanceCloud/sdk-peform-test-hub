import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import sqlite3
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import device_runner as device
import simulator_runner as simulator
from upload_boundary import require_disposable_storage, require_settled_upload, require_settled_history, collection_budget

RUN = '1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


class UploadBoundaryTests(unittest.TestCase):
    def settled_sdk(self):
        return {'run_id': RUN, 'status': 'completed', 'workload_status': 'completed',
                'delivery_status': 'unknown', 'upload_completion': {
                    'version': 3, 'run_id': RUN, 'status': 'queue_empty',
                    'policy': 'preserved_storage_queue_drain_v1',
                    'next_round_blocked': False, 'consecutive_empty_samples': 3,
                    'safe_to_clear_sdk_storage': False, 'sdk_storage_retained': True,
                    'queue_snapshot': {'readable': True, 'empty': True,
                        'database_record_count': 0, 'replay_pending_file_count': 0,
                        'inflight_request_count': 0, 'upload_failure_count': 0, 'upload_rejected_count': 0, 'http_400_count': 0}}}

    def test_settled_upload_allows_new_process_but_never_uninstall(self):
        run = {'run_id': RUN, 'scenario': 'sdk_light'}
        summary = self.settled_sdk()
        require_settled_upload(run, summary)
        with self.assertRaises(RuntimeError):
            require_disposable_storage(run, summary)
        with tempfile.TemporaryDirectory() as temporary:
            history = Path(temporary)
            directory = history / RUN
            directory.mkdir()
            (directory / 'run.json').write_text(json.dumps(run))
            (directory / 'summary.json').write_text(json.dumps(summary))
            require_settled_history(history)
            summary['upload_completion']['queue_snapshot']['inflight_request_count'] = 1
            (directory / 'summary.json').write_text(json.dumps(summary))
            with self.assertRaises(RuntimeError):
                require_settled_history(history)

    def test_completed_drain_report_keeps_delivery_unknown(self):
        from generate_report import generate
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / 'run.json').write_text(json.dumps({'run_id': RUN, 'platform': 'ios', 'scenario': 'sdk_light'}))
            (directory / 'summary.json').write_text(json.dumps(self.settled_sdk()))
            generate(directory)
            model = json.loads((directory / 'report_summary.json').read_text())
            self.assertEqual(model['status_dimensions']['execution'], 'completed')
            self.assertEqual(model['status_dimensions']['delivery'], 'unknown')
            self.assertNotEqual(model['report_status']['verdict'], 'pass')

    def test_settlement_rejects_errors_timeout_incomplete_and_legacy_evidence(self):
        run = {'run_id': RUN, 'scenario': 'sdk_light'}
        changes = [('version', 2), ('run_id', 'other'), ('status', 'timeout'),
                   ('status', 'failed'), ('next_round_blocked', True),
                   ('consecutive_empty_samples', 2), ('consecutive_empty_samples', '3')]
        for key, value in changes:
            summary = self.settled_sdk()
            summary['upload_completion'][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(RuntimeError):
                require_settled_upload(run, summary)
        for key in self.settled_sdk()['upload_completion']['queue_snapshot']:
            summary = self.settled_sdk()
            summary['upload_completion']['queue_snapshot'].pop(key)
            with self.subTest(missing=key), self.assertRaises(RuntimeError):
                require_settled_upload(run, summary)
        summary = self.settled_sdk()
        summary['run_id'] = 'another-run'
        with self.assertRaises(RuntimeError):
            require_settled_upload(run, summary)
        for status in ('running', 'failed', 'upload_pending', 'interrupted'):
            summary = self.settled_sdk()
            summary['status'] = status
            with self.subTest(status=status), self.assertRaises(RuntimeError):
                require_settled_upload(run, summary)

    def test_recovered_retries_settle_but_discarded_batches_do_not(self):
        run = {'run_id': RUN, 'scenario': 'sdk_light'}
        summary = self.settled_sdk()
        summary['upload_completion']['queue_snapshot']['upload_failure_count'] = 3
        require_settled_upload(run, summary)
        summary['upload_completion']['queue_snapshot']['upload_rejected_count'] = 1
        with self.assertRaises(RuntimeError):
            require_settled_upload(run, summary)

    def test_settled_run_exports_and_terminates_without_deleting_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            container = root / 'app'
            directory = container / 'Library/Application Support/ft-perf' / RUN
            directory.mkdir(parents=True)
            (directory / 'run.json').write_text(json.dumps({'run_id': RUN, 'scenario': 'sdk_light'}))
            (directory / 'summary.json').write_text(json.dumps(self.settled_sdk()))
            def command(*args, **kwargs):
                if 'get_app_container' in args:
                    return str(container)
                if 'launch' in args:
                    launch = kwargs['env']['SIMCTL_CHILD_FT_PERF_LAUNCH_ID']
                    (container / 'Documents' / ('ft-perf-launch-' + launch + '.json')).write_text(
                        json.dumps({'launch_id': launch, 'run_id': RUN, 'status': 'completed'}))
                    return simulator.BUNDLE + ': 12345'
                return ''
            args = argparse.Namespace(fresh_install=False, device='fixture', app=root / 'Host.app',
                compatibility=False, network_probe=False, scenario='sdk_light', baseline_rate=20,
                stop_after=None, output=root / 'results')
            with patch.object(simulator, 'installed_apps', return_value={simulator.BUNDLE: {}}), patch.object(simulator, 'command', side_effect=command) as calls, patch('process_network.ProcessNetworkCollector'), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(simulator.run_case(args, {'workload': {'duration_seconds': 1, 'warmup_seconds': 0}}), 0)
            self.assertTrue(any('terminate' in call.args for call in calls.call_args_list))
            self.assertFalse(any('uninstall' in call.args for call in calls.call_args_list))
            self.assertTrue((directory / 'summary.json').exists())

    def test_collection_budget_preserves_full_drain_for_every_case(self):
        work = {'duration_seconds': 60, 'warmup_seconds': 10, 'cooldown_seconds': 15}
        self.assertEqual(collection_budget(work), 400)
        self.assertEqual(collection_budget(work, 4), 1645)

    def test_native_numeric_boolean_allows_only_sdk_off_baseline(self):
        for value in (True, 1, False, 0, None, '1', 'true', 2, 1.0, [], {}):
            for scenario in ('baseline', 'sdk_light', 'sdk_medium'):
                with self.subTest(value=value, scenario=scenario):
                    run = {'run_id': RUN, 'scenario': scenario}
                    summary = {'status': 'completed', 'upload_completion': {
                        'run_id': RUN, 'status': 'not_required', 'safe_to_clear_sdk_storage': value}}
                    if scenario == 'baseline' and (value is True or type(value) is int and value == 1):
                        require_disposable_storage(run, summary)
                    else:
                        with self.assertRaises(RuntimeError):
                            require_disposable_storage(run, summary)

    def test_queue_drain_and_recorded_400_do_not_allow_continuation(self):
        run = {'run_id': RUN, 'scenario': 'sdk_light'}
        boundary = {'version': 2, 'run_id': RUN, 'status': 'queue_empty',
                    'safe_to_clear_sdk_storage': True, 'http_400_count': 1,
                    'queue_snapshot': {'readable': True, 'database_record_count': 0,
                                       'replay_pending_file_count': 0, 'inflight_request_count': 0}}
        summary = {'status': 'completed', 'upload_completion': boundary}
        # Historical v2 reports may have marked this safe. Do not inherit that
        # claim when a 400/discard or deferred serialization could have lost data.
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            require_disposable_storage(run, summary)
        for key in ('database_record_count', 'replay_pending_file_count', 'inflight_request_count'):
            boundary['queue_snapshot'][key] = 1
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                require_disposable_storage(run, summary)
            boundary['queue_snapshot'][key] = 0
        run['scenario'] = 'baseline'
        summary['upload_completion'] = {'run_id': RUN, 'status': 'not_required', 'safe_to_clear_sdk_storage': True}
        with tempfile.TemporaryDirectory() as temporary:
            container = Path(temporary)
            directory = container / 'Library/Application Support/ft-perf' / RUN
            directory.mkdir(parents=True)
            (directory / 'run.json').write_text(json.dumps(run))
            (directory / 'summary.json').write_text(json.dumps(summary))
            (container / 'Documents').mkdir()
            with contextlib.closing(sqlite3.connect(container / 'Documents/ZYFMDB.sqlite')) as db:
                db.execute('CREATE TABLE trace_event (id INTEGER)')
            cache = container / 'Library/Caches/com.ft/session-replay'
            cache.mkdir(parents=True)
            simulator.require_empty_sdk_storage(container)
            (cache / 'pending').write_text('pending replay')
            with self.assertRaises(RuntimeError):
                simulator.require_empty_sdk_storage(container)
            (cache / 'pending').unlink()
            with contextlib.closing(sqlite3.connect(container / 'Documents/ZYFMDB.sqlite')) as db:
                db.execute('INSERT INTO trace_event VALUES (1)')
                db.commit()
            with self.assertRaises(RuntimeError):
                simulator.require_empty_sdk_storage(container)

    def test_http_400_response_body_is_visible_and_escaped_in_report(self):
        from generate_report import generate
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': RUN, 'platform': 'ios', 'scenario': 'sdk_light'}))
            (root / 'summary.json').write_text(json.dumps({'status': 'completed'}))
            (root / 'sdk-upload-errors.jsonl').write_text(json.dumps({
                'time_ms': 1, 'endpoint_path': '/v1/write/rum', 'status_code': 400,
                'response_body': '<invalid payload>', 'body_encoding': 'utf-8'}) + '\n')
            generate(root)
            html = (root / 'report.html').read_text()
            self.assertIn('SDK HTTP 400 responses', html)
            self.assertIn('&lt;invalid payload&gt;', html)
            self.assertNotIn('<invalid payload>', html)

    def test_missing_history_does_not_authorize_deleting_sdk_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            container = Path(temporary)
            simulator.require_empty_sdk_storage(container)
            database = container / 'Documents/ZYFMDB.sqlite'
            database.parent.mkdir()
            database.write_bytes(b'')
            with self.assertRaisesRegex(RuntimeError, 'storage'):
                simulator.require_empty_sdk_storage(container)

    def test_report_separates_workload_end_from_unverified_upload(self):
        from generate_report import generate
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'run.json').write_text(json.dumps({'run_id': RUN, 'platform':'ios','scenario':'sdk_light'}))
            (root / 'summary.json').write_text(json.dumps({'run_id': RUN, 'status':'upload_pending', 'workload_status':'completed',
                'upload_completion':{'run_id':RUN,'status':'unverified','pending_event_count':None,
                    'acknowledged_event_count':None,'safe_to_clear_sdk_storage':False,'reason':'No completion callback'}}))
            generate(root)
            html = (root / 'report.html').read_text()
            self.assertIn('Upload boundary',html)
            self.assertIn('unverified',html)
            self.assertIn('Workload end is not upload completion',html)
            evidence=json.loads((root / 'report_summary.json').read_text())
            self.assertEqual(evidence['workload_status'],'completed')
            self.assertIsNone(evidence['upload_completion']['pending_event_count'])

    def test_workload_completion_empty_database_and_export_do_not_prove_delivery(self):
        run = {'run_id': RUN, 'scenario': 'sdk_light'}
        for summary in ({'status': 'completed'}, {'status': 'upload_pending'},
                        {'status': 'completed', 'database_bytes': 0, 'report_exported': True},
                        {'status': 'completed', 'upload_completion': {'run_id': RUN, 'status': 'confirmed', 'safe_to_clear_sdk_storage': True}}):
            with self.subTest(summary=summary), self.assertRaises(RuntimeError):
                require_disposable_storage(run, summary)
        require_disposable_storage({'run_id': RUN, 'scenario': 'baseline'},
            {'status': 'completed', 'upload_completion': {'run_id': RUN, 'status': 'not_required', 'safe_to_clear_sdk_storage': True}})

    def test_both_host_runners_refuse_to_uninstall_unverified_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'history'
            directory = root / RUN
            directory.mkdir(parents=True)
            (directory / 'run.json').write_text(json.dumps({'run_id': RUN, 'scenario': 'sdk_light'}))
            # Also protect legacy reports that prematurely claimed completed.
            for status in ('completed', 'upload_pending'):
                (directory / 'summary.json').write_text(json.dumps({'run_id': RUN, 'status': status}))
                with self.assertRaises(RuntimeError):
                    simulator.backup_history(root, Path(temporary) / 'backup')
                with self.assertRaises(device.DeviceError):
                    device.verify_history_backup(root)
                self.assertTrue((directory / 'summary.json').exists())

    def test_pending_run_exports_evidence_without_terminating_uploader(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            container = root / 'app'
            directory = container / 'Library/Application Support/ft-perf' / RUN
            directory.mkdir(parents=True)
            (directory / 'run.json').write_text(json.dumps({'run_id': RUN, 'scenario': 'sdk_light'}))
            (directory / 'summary.json').write_text(json.dumps({'run_id': RUN, 'status': 'upload_pending', 'workload_status': 'completed'}))
            def command(*args, **kwargs):
                if 'get_app_container' in args:
                    return str(container)
                if 'launch' in args:
                    launch = kwargs['env']['SIMCTL_CHILD_FT_PERF_LAUNCH_ID']
                    (container / 'Documents' / ('ft-perf-launch-' + launch + '.json')).write_text(
                        json.dumps({'launch_id': launch, 'run_id': RUN, 'status': 'upload_pending'}))
                    return simulator.BUNDLE + ': 12345'
                return ''
            args = argparse.Namespace(fresh_install=False, device='fixture', app=root / 'Host.app',
                compatibility=False, network_probe=False, scenario='sdk_light', baseline_rate=20,
                stop_after=None, output=root / 'results')
            output = io.StringIO()
            with patch.object(simulator, 'installed_apps', return_value={}), patch.object(simulator, 'command', side_effect=command) as calls, patch('process_network.ProcessNetworkCollector'), contextlib.redirect_stdout(output):
                self.assertEqual(simulator.run_case(args, {'workload': {'duration_seconds': 1, 'warmup_seconds': 0}}), 1)
            self.assertFalse(any('terminate' in call.args or 'uninstall' in call.args for call in calls.call_args_list))
            self.assertTrue(json.loads(output.getvalue())['sdk_storage_retained'])
            self.assertEqual(json.loads(output.getvalue())['reason'],
                             'Missing upload settlement evidence; retain SDK storage')
            self.assertTrue((root / 'results' / RUN / 'summary.json').exists())


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'),
                     'Requires macOS Foundation')
class NativeBoundarySerializationTests(unittest.TestCase):
    def test_performance_boundary_serializes_json_booleans(self):
        # Compile the actual exporter in a Foundation-only state harness. This
        # exercises NSNumber/JSON types without starting UIKit or SDK uploads.
        source = (ROOT / 'ios/FTPerfTestApp/Sources/PerfRunner.m').read_text()
        method = '- (NSDictionary *)uploadBoundary {' + source.split(
            '- (NSDictionary *)uploadBoundary {', 1)[1].split('- (void)finish:', 1)[0]
        harness = '''#import <Foundation/Foundation.h>
static double PerfNow(void) { return 0; }
static NSDictionary *PerfUploadPolicy(void) { return @{}; }
@interface BoundaryState : NSObject
@property NSString *runID;
@property BoundaryState *store;
@property NSDictionary *metadata, *drainSnapshot, *uploadPolicy;
@property NSNumber *workloadEnded;
@property BOOL hasStartedSDK, queueDrained, drainTimedOut;
@property NSUInteger emptySamples;
@property double drainStarted;
@end
@implementation BoundaryState
''' + method + '''
@end
int main(void) { @autoreleasepool {
    BoundaryState *state = [BoundaryState new];
    BoundaryState *store = [BoundaryState new]; store.runID = @"fixture"; state.store = store;
    NSMutableArray *rows = [NSMutableArray new];
    [rows addObject:[state uploadBoundary]];
    state.hasStartedSDK = YES; state.queueDrained = YES;
    [rows addObject:[state uploadBoundary]];
    state.queueDrained = NO; state.drainTimedOut = YES;
    [rows addObject:[state uploadBoundary]];
    state.queueDrained = YES; state.drainSnapshot = @{@"upload_rejected_count":@1};
    [rows addObject:[state uploadBoundary]];
    NSData *data = [NSJSONSerialization dataWithJSONObject:rows options:0 error:nil];
    fwrite(data.bytes, 1, data.length, stdout);
    return 0;
} }
'''
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            main, binary = folder / 'main.m', folder / 'boundary'
            main.write_text(harness)
            compiled = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc',
                                       '-framework', 'Foundation', str(main), '-o', str(binary)],
                                      capture_output=True, text=True, timeout=60)
            self.assertEqual(compiled.returncode, 0, compiled.stderr[-4000:])
            executed = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(executed.returncode, 0, executed.stderr[-4000:])
            rows = json.loads(executed.stdout)
            for row, status, blocked in zip(rows, ('not_required', 'queue_empty', 'timeout', 'failed'),
                                             (False, False, True, True)):
                with self.subTest(status=status):
                    self.assertEqual(row['status'], status)
                    self.assertIs(row['next_round_blocked'], blocked)


if __name__ == '__main__':
    unittest.main()
