import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'ios/tools'))
import device_runner as device
import device_matrix as scheduler


class FakeRuns:
    """Only temporary fixture outputs; never invokes CoreDevice or a native app."""
    def __init__(self):
        self.starts=[];self.collections=[];self.timeout_once=False;self.prelaunch_failure=False
        self.profiles={};self.environments={};self.mutate=None

    def start(self,core,args,launch,path,profile,runtime_environment=None,network=None):
        self.starts.append(launch['launch_id'])
        self.profiles[launch['launch_id']]=copy.deepcopy(profile)
        self.environments[launch['launch_id']]=dict(runtime_environment)
        if self.prelaunch_failure:
            launch['phase']='installed';device.save(path,launch)
            raise device.DeviceError('Synthetic uncertain prelaunch response')
        launch['phase']='launch_requested';device.save(path,launch)

    def collect(self,core,launch,path,wait_seconds,network=None):
        self.collections.append(launch['launch_id'])
        if self.timeout_once:
            self.timeout_once=False;launch['phase']='awaiting_resume';device.save(path,launch)
            raise device.DeviceError('Synthetic observation timeout')
        profile=copy.deepcopy(self.profiles[launch['launch_id']]);env=self.environments[launch['launch_id']]
        profile['configuration_only']=False;profile['connection']={'mode':'offline'}
        run_id='1789422446757-'+launch['launch_id'];directory=path.parent/'runs'/run_id
        directory.mkdir(parents=True,exist_ok=True)
        case_id=env['FT_PERF_MATRIX_CASE_ID'];tier='medium' if 'medium' in case_id else 'light'
        run={'run_id':run_id,'platform':'ios','native_platform':'ios','device':{'simulator':False},
             'evidence_kind':'synthetic_report_fixture','build_type':'release','cache_isolation':'fresh_install',
             'isolation_evidence':{'version':1,'launch_id':launch['launch_id'],'sdk_initialized_before_run':False,
                                   'sdk_database_bytes_before_init':0,'replay_cache_present_before_init':False,'performance_runs_in_process':1},
             'matrix_case_id':case_id,'baseline_run_id':env.get('FT_PERF_BASELINE_RUN_ID'),
             'scenario':launch['scenario'],'sdk_version':profile['sdk_reference_version'],'requested_config':profile,
             'config':{'rate_per_second':profile['workload'][tier+'_rate_per_second']}}
        summary={'run_id':run_id,'status':'completed'}
        if self.mutate:self.mutate(run,summary)
        device.save(directory/'run.json',run);device.save(directory/'summary.json',summary)
        device.save(directory/'launch.json',{'launch_id':launch['launch_id'],'run_id':run_id})
        launch.update(phase='finished',run_id=run_id,run_dir=str(directory),native_status=summary['status'])
        device.save(path,launch)


class DeviceMatrixTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.profile=scheduler.read(ROOT/'ios/configs/native-default.json')
        self.profile['workload'].update(repetitions=1,cooldown_seconds=0)
        self.path=scheduler.plan(self.profile,'core',self.root/'matrix')
        self.app=self.root/'Host.app';self.app.mkdir();(self.app/'binary').write_bytes(b'signed-build-fixture')
        self.fake=FakeRuns();self.core=object();self.identifier=str(uuid.uuid4())
        # Scheduler recovery fixtures model an external delivery gate. The real
        # fail-closed gate is tested separately; no fixture claims SDK delivery.
        self.enterContext(patch.object(device,'require_disposable_storage'))
        self.start=self.enterContext(patch.object(device,'start',side_effect=self.fake.start))
        self.collect=self.enterContext(patch.object(device,'collect',side_effect=self.fake.collect))
        self.enterContext(patch.object(device,'require_device'))
        self.enterContext(patch.object(device,'check_app'))
        self.enterContext(patch.object(device,'prepare_network',return_value=None))
        self.report=self.enterContext(patch.object(scheduler,'report_run'))
        real_run=scheduler.subprocess.run
        def run_report(command,*args,**kwargs):
            # Mock only the aggregate CLI; normalization must still run the real Node core.
            if len(command)>1 and command[1]==str(ROOT/'tools/perf/generate_matrix_report.py'):
                return scheduler.subprocess.CompletedProcess(command,0)
            return real_run(command,*args,**kwargs)
        self.aggregate=self.enterContext(patch.object(scheduler.subprocess,'run',side_effect=run_report))
        self.enterContext(patch('builtins.print'))
        self.core=unittest.mock.Mock()

    def execute(self,app=True):
        matrix,profiles=scheduler.load_plan(self.path)
        # Exercise scheduler recovery mechanics as if a future whole-round
        # delivery adapter were present. Production leaves this switch off.
        return scheduler.execute(self.core,self.path,matrix,profiles,self.app if app else None,
                                 self.identifier,1,allow_new_launch=True)

    def test_unconfirmed_delivery_blocks_new_case_before_device_operation(self):
        matrix,profiles=scheduler.load_plan(self.path)
        with self.assertRaisesRegex(device.DeviceError,'Whole-round SDK delivery confirmation'):
            scheduler.execute(self.core,self.path,matrix,profiles,self.app,self.identifier,1)
        self.start.assert_not_called()
        self.collect.assert_not_called()
        self.assertFalse(self.core.call.called)
        self.assertFalse((self.path.parent/'attempts').exists())

    def test_all_suites_pin_pairs_profiles_and_no_acceptance(self):
        for suite,count in [('core',12),('modules',48),('sampling',48),('storage',168),('privacy',36)]:
            profile=copy.deepcopy(self.profile);profile['workload']['repetitions']=3
            path=scheduler.plan(profile,suite,self.root/suite)
            matrix,profiles=scheduler.load_plan(path)
            self.assertEqual(len(matrix['cases']),count);self.assertFalse(matrix['performance_eligible'])
            self.assertEqual(matrix['acceptance_status'],'pending')
            for base,sdk in zip(matrix['cases'][::2],matrix['cases'][1::2]):
                self.assertEqual(sdk['baseline_case_id'],base['matrix_case_id'])
                self.assertNotEqual(base['launch_id'],sdk['launch_id'])
                self.assertEqual(profiles[base['matrix_case_id']],profiles[sdk['matrix_case_id']])

    def test_profile_or_plan_mutation_rejected_before_any_device_access(self):
        profile_path=self.path.parent/'profiles/core.json';value=scheduler.read(profile_path)
        value['workload']['light_rate_per_second']=21;device.save(profile_path,value)
        with self.assertRaisesRegex(device.DeviceError,'hash'):self.execute()
        self.assertFalse(self.start.called);self.assertFalse(self.core.call.called)
        device.save(profile_path,self.profile);matrix=scheduler.read(self.path);matrix['cases'][0]['rate']=21;device.save(self.path,matrix)
        with self.assertRaisesRegex(device.DeviceError,'changed'):self.execute()

    def test_dirty_start_stops_before_next_case(self):
        self.fake.mutate=lambda run, summary: run['isolation_evidence'].update(sdk_database_bytes_before_init=8757248)
        with self.assertRaisesRegex(device.DeviceError,'isolation'):self.execute()
        self.assertEqual(len(self.fake.starts),1)
        self.assertFalse(self.report.called)

    def test_timeout_resume_collects_original_before_launching_next_pair(self):
        self.fake.timeout_once=True
        with patch.dict(device.os.environ,{'FT_PERF_CLIENT_TOKEN':'fixture-secret','FT_PERF_BASELINE_RUN_ID':'stale'}):
            with self.assertRaisesRegex(device.DeviceError,'timeout'):self.execute()
            first=self.fake.starts[0]
            result=self.execute()
        self.assertEqual(self.fake.starts.count(first),1)
        self.assertEqual(self.fake.collections[:2],[first,first]);self.assertEqual(len(self.fake.starts),4)
        self.assertEqual(result['status'],'collected');self.assertEqual(result['acceptance_status'],'pending')
        self.assertFalse(result['performance_eligible'])
        for base,sdk in zip(result['cases'][::2],result['cases'][1::2]):
            self.assertIsNone(base['baseline_run_id']);self.assertEqual(sdk['baseline_run_id'],base['run_id'])
            self.assertNotIn('FT_PERF_BASELINE_RUN_ID',self.fake.environments[base['launch_id']])
            self.assertEqual(self.fake.environments[sdk['launch_id']]['FT_PERF_BASELINE_RUN_ID'],base['run_id'])
        for path in self.path.parent.rglob('*.json'):self.assertNotIn('fixture-secret',path.read_text())

    def test_finished_resume_verifies_local_evidence_without_device_or_app(self):
        result=self.execute();self.core.reset_mock();self.start.reset_mock();self.collect.reset_mock()
        again=self.execute(app=False)
        self.assertEqual([c['run_id'] for c in result['cases']],[c['run_id'] for c in again['cases']])
        self.assertFalse(self.start.called);self.assertFalse(self.collect.called);self.assertFalse(self.core.call.called)

    def test_resume_without_app_collects_attempt_but_leaves_next_case_pending(self):
        self.fake.timeout_once=True
        with self.assertRaises(device.DeviceError):self.execute()
        with self.assertRaisesRegex(device.DeviceError,'--app'):self.execute(app=False)
        matrix=scheduler.read(self.path)
        self.assertEqual(matrix['cases'][0]['status'],'completed');self.assertEqual(matrix['cases'][1]['status'],'pending')
        self.assertEqual(len(self.fake.starts),1)

    def test_prelaunch_uncertainty_never_authorizes_another_install(self):
        self.fake.prelaunch_failure=True
        with self.assertRaises(device.DeviceError):self.execute()
        with self.assertRaisesRegex(device.DeviceError,'attempted app launch'):self.execute()
        self.assertEqual(len(self.fake.starts),1);self.assertFalse(self.collect.called)

    def test_preflight_failure_without_attempt_can_be_retried(self):
        with patch.object(device,'check_app',side_effect=device.DeviceError('Synthetic signing failure')):
            with self.assertRaises(device.DeviceError):self.execute()
        self.assertFalse((self.path.parent/'attempts').exists())
        self.assertEqual(scheduler.read(self.path)['cases'][0]['status'],'pending')
        self.assertNotIn('app_sha256',scheduler.read(self.path))
        (self.app/'binary').write_bytes(b'corrected-signed-build')
        self.assertEqual(self.execute()['status'],'collected')

    def test_failed_native_run_stops_matrix_and_is_never_relaunched(self):
        self.fake.mutate=lambda run,summary:summary.update(status='stopped')
        with self.assertRaisesRegex(device.DeviceError,'successfully'):self.execute()
        with self.assertRaisesRegex(device.DeviceError,'successfully'):self.execute()
        self.assertEqual(len(self.fake.starts),1)

    def test_pending_upload_blocks_next_case_and_resume_never_relaunches(self):
        def pending(run,summary):
            if run['scenario']!='baseline':summary.update(status='upload_pending',workload_status='completed')
        self.fake.mutate=pending
        with self.assertRaisesRegex(device.DeviceError,'successfully'):self.execute()
        with self.assertRaisesRegex(device.DeviceError,'successfully'):self.execute()
        self.assertEqual(len(self.fake.starts),2)
        self.assertEqual(scheduler.read(self.path)['cases'][2]['status'],'pending')

    def test_wrong_baseline_metadata_stops_before_following_pair(self):
        def mutate(run,summary):
            if run['scenario']!='baseline':run['baseline_run_id']='wrong-reference'
        self.fake.mutate=mutate
        with self.assertRaisesRegex(device.DeviceError,'metadata'):self.execute()
        self.assertEqual(len(self.fake.starts),2)

    def test_changed_native_configuration_rejected(self):
        self.fake.mutate=lambda run,summary:run['requested_config']['modules'].update(log=False)
        with self.assertRaisesRegex(device.DeviceError,'configuration'):self.execute()
        self.assertEqual(len(self.fake.starts),1)

    def test_simulator_evidence_rejected(self):
        self.fake.mutate=lambda run,summary:run['device'].update(simulator=True)
        with self.assertRaisesRegex(device.DeviceError,'metadata'):self.execute()
        self.assertEqual(len(self.fake.starts),1)

    def test_resume_preserves_cooldown_deadline_from_collected_case(self):
        matrix=scheduler.read(self.path);matrix['cooldown_seconds']=15
        matrix['plan_sha256']=scheduler.digest(scheduler.contract(matrix));device.save(self.path,matrix)
        self.report.side_effect=device.DeviceError('Synthetic report failure')
        with patch.object(scheduler.time,'time',return_value=100):
            with self.assertRaises(device.DeviceError):self.execute()
        self.report.side_effect=None
        with patch.object(scheduler.time,'time',return_value=110),patch.object(scheduler.time,'sleep') as sleep:
            self.execute()
        self.assertEqual(sleep.call_args_list[0].args,(5,))
        self.assertEqual(scheduler.read(self.path)['cases'][0]['collected_at'],100)

    def test_raw_tampering_is_detected_before_another_launch(self):
        result=self.execute();case=result['cases'][0]
        path=self.path.parent/case['run_dir']/'summary.json';value=scheduler.read(path);value['extra']='changed';device.save(path,value)
        self.start.reset_mock()
        with self.assertRaisesRegex(device.DeviceError,'evidence changed'):self.execute()
        self.assertFalse(self.start.called)

    def test_report_failure_retries_only_report_and_pending_cases(self):
        self.report.side_effect=device.DeviceError('Synthetic report failure')
        with self.assertRaises(device.DeviceError):self.execute()
        first=self.fake.starts[0];self.report.side_effect=None
        self.assertEqual(self.execute()['status'],'collected');self.assertEqual(self.fake.starts.count(first),1)

    def test_resume_rejects_changed_app_or_device(self):
        self.execute();(self.app/'binary').write_bytes(b'other-build')
        with self.assertRaisesRegex(device.DeviceError,'original signed'):self.execute()
        matrix,profiles=scheduler.load_plan(self.path)
        with self.assertRaisesRegex(device.DeviceError,'original device'):
            scheduler.execute(self.core,self.path,matrix,profiles,None,'another-device')

    def test_lock_excludes_another_scheduler(self):
        path=self.root/'matrix.lock'
        with scheduler.lock(path):
            with self.assertRaisesRegex(device.DeviceError,'Another scheduler'):
                with scheduler.lock(path):pass


if __name__=='__main__':unittest.main()
