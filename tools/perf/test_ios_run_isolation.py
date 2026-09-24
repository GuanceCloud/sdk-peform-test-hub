import json
from pathlib import Path
import sys
import shutil
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ios/tools'))
import simulator_runner as runner
import simulator_matrix as matrix


class IOSIsolationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('plutil'), 'macOS plist conversion')
    def test_simctl_openstep_inventory_is_parsed_before_reinstall(self):
        with patch.object(runner, 'command', return_value='{ "com.ft.perftest.ios" = { ApplicationType = User; }; }'):
            self.assertIn(runner.BUNDLE, runner.installed_apps('fixture-device'))
        with patch.object(runner, 'command', return_value='unexpected command failure'):
            with self.assertRaisesRegex(RuntimeError, 'inventory'):
                runner.installed_apps('fixture-device')

    def test_backup_preserves_terminal_runs_but_rejects_active_and_symlinked_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'history'
            run = root / 'old-run'
            run.mkdir(parents=True)
            (run / 'run.json').write_text(json.dumps({'run_id': 'old-run', 'scenario': 'baseline'}))
            (run / 'summary.json').write_text('{"status":"running"}')
            destination = Path(temporary) / 'backup'
            with self.assertRaisesRegex(RuntimeError, 'active'):
                runner.backup_history(root, destination)
            self.assertFalse(destination.exists())
            (run / 'summary.json').write_text(json.dumps({'status': 'completed',
                'upload_completion': {'run_id': 'old-run', 'status': 'not_required',
                                      'safe_to_clear_sdk_storage': True}}))
            runner.backup_history(root, destination)
            self.assertEqual((destination / 'old-run/summary.json').read_bytes(), (run / 'summary.json').read_bytes())
            (run / 'run.json').write_text(json.dumps({'run_id': 'old-run', 'scenario': 'sdk_light'}))
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                runner.backup_history(root, Path(temporary) / 'blocked-backup')
            (run / 'run.json').write_text(json.dumps({'run_id': 'old-run', 'scenario': 'baseline'}))
            (run / 'foreign').symlink_to(destination)
            with self.assertRaisesRegex(RuntimeError, 'symbolic'):
                runner.backup_history(root, Path(temporary) / 'other-backup')

    def test_child_environment_cannot_inherit_previous_launch_identity(self):
        env = runner.launch_environment({'PATH':'/usr/bin', 'FT_PERF_LAUNCH_ID':'old',
            'SIMCTL_CHILD_FT_PERF_LAUNCH_ID':'stale', 'FT_PERF_CACHE_ISOLATION':'preserved',
            'FT_PERF_HTTP_URL':'http://fixture.invalid/'}, 'new', True)
        self.assertEqual(env['SIMCTL_CHILD_FT_PERF_LAUNCH_ID'], 'new')
        self.assertEqual(env['SIMCTL_CHILD_FT_PERF_CACHE_ISOLATION'], 'fresh_install')
        self.assertEqual(env['SIMCTL_CHILD_FT_PERF_HTTP_URL'], 'http://fixture.invalid/')
        self.assertNotIn('FT_PERF_LAUNCH_ID', env)

    def test_multiple_booted_devices_require_explicit_selection(self):
        inventory = {'devices':{'runtime':[{'udid':'one', 'state':'Booted'}, {'udid':'two', 'state':'Booted'}]}}
        with patch.object(runner, 'command', return_value=json.dumps(inventory)):
            with self.assertRaisesRegex(RuntimeError, 'exactly one'):
                runner.resolve_device('booted')
            self.assertEqual(runner.resolve_device('two'), 'two')

    def test_matrix_rejects_dirty_foreign_and_reused_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            directory = output / 'runs' / 'fixture-run'
            directory.mkdir(parents=True)
            case = {'matrix_case_id':'light-baseline-r1', 'scenario':'baseline', 'rate':20}
            run = {'run_id':directory.name, 'platform':'ios', 'device':{'simulator':True},
                   'cache_isolation':'fresh_install', 'matrix_case_id':case['matrix_case_id'],
                   'scenario':'baseline', 'config':{'rate_per_second':20}, 'baseline_run_id':None,
                   'isolation_evidence':{'version':1, 'launch_id':'launch-one', 'sdk_initialized_before_run':False,
                     'sdk_database_bytes_before_init':0, 'replay_cache_present_before_init':False, 'performance_runs_in_process':1}}
            (directory / 'summary.json').write_text(json.dumps({'run_id':directory.name,'status':'completed',
                'upload_completion': {'run_id': directory.name, 'status': 'not_required',
                                      'safe_to_clear_sdk_storage': True}}))
            (directory / 'launch.json').write_text(json.dumps({'run_id':directory.name,'launch_id':'launch-one'}))
            result = {'run_dir':str(directory)}
            def verify(seen=None):
                (directory / 'run.json').write_text(json.dumps(run))
                matrix.verify_result(case, result, output, None, seen if seen is not None else set())
            seen=set()
            verify(seen)
            with self.assertRaises(RuntimeError):verify(seen)
            run['isolation_evidence']['sdk_database_bytes_before_init']=8757248
            with self.assertRaisesRegex(RuntimeError,'isolation'):verify()
            run['isolation_evidence']['sdk_database_bytes_before_init']=0
            run['isolation_evidence']['replay_cache_present_before_init']=True
            with self.assertRaisesRegex(RuntimeError,'isolation'):verify()
            run['isolation_evidence']['replay_cache_present_before_init']=False
            (directory / 'resource_samples.jsonl').write_text('{"run_id":"previous-run"}\n')
            with self.assertRaisesRegex(ValueError,'another run'):verify()



if __name__ == '__main__':
    unittest.main()
