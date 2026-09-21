import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import run_device as device
import run_simulator as simulator
from upload_boundary import require_disposable_storage

RUN = '1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


class UploadBoundaryTests(unittest.TestCase):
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
                return ''
            args = argparse.Namespace(fresh_install=False, device='fixture', app=root / 'Host.app',
                compatibility=False, network_probe=False, scenario='sdk_light', baseline_rate=20,
                stop_after=None, output=root / 'results')
            output = io.StringIO()
            with patch.object(simulator, 'command', side_effect=command) as calls, contextlib.redirect_stdout(output):
                self.assertEqual(simulator.run_case(args, {'workload': {'duration_seconds': 1, 'warmup_seconds': 0}}), 1)
            self.assertFalse(any('terminate' in call.args or 'uninstall' in call.args for call in calls.call_args_list))
            self.assertTrue(json.loads(output.getvalue())['sdk_storage_retained'])
            self.assertTrue((root / 'results' / RUN / 'summary.json').exists())


if __name__ == '__main__':
    unittest.main()
