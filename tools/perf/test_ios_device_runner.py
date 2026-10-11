import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'ios/tools'))
import device_runner as runner
LAUNCH=str(uuid.uuid4());DEVICE=str(uuid.uuid4())
RUN='1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


class FakeDevice:
    def __init__(self,status=None,fail_backup=False):
        self.calls=[];self.status=status or {'launch_id':LAUNCH,'run_id':RUN,'status':'running'};self.fail_backup=fail_backup
    def call(self,*arguments,env=None):
        self.calls.append((arguments,env))
        if arguments==('list','devices'):
            return {'devices':[{'identifier':DEVICE,'hardwareProperties':{'platform':'iOS'},'connectionProperties':{'tunnelState':'connected'}}]}
        if arguments[:3]==('device','info','apps'):return {'apps':[{'bundleIdentifier':runner.BUNDLE}]}
        return {}
    def transfer(self,direction,device,source,destination):
        self.calls.append(((direction,device,str(source),str(destination)),None))
        if direction=='from' and str(source).endswith(LAUNCH+'.json'):Path(destination).write_text(json.dumps(self.status));return {}
        if str(source)=='Library/Application Support/ft-perf':
            if self.fail_backup:raise runner.DeviceError('Synthetic backup failure')
            Path(destination).mkdir(exist_ok=True);return {}
        if str(source).endswith(RUN):
            destination=Path(destination);destination.mkdir(exist_ok=True)
            (destination/'run.json').write_text(json.dumps({'run_id':RUN,'platform':'ios','device':{'simulator':False},'build_type':'release'}))
            (destination/'summary.json').write_text(json.dumps({'run_id':RUN,'status':'completed'}))
            (destination/'launch.json').write_text(json.dumps({'launch_id':LAUNCH,'run_id':RUN}))
        return {}


class DeviceRunnerTests(unittest.TestCase):
    def manifest(self):return {'launch_id':LAUNCH,'device_id':DEVICE,'bundle_id':runner.BUNDLE,'phase':'launched'}

    def test_locked_launch_reports_action_without_private_error_or_environment(self):
        for reason,expected in [('Locked','iOS device is locked'),('Other','Device command failed')]:
            def fail(command, **kwargs):
                path=Path(command[command.index('--json-output')+1])
                path.write_text(json.dumps({'info':{'environment':{'TOKEN':'SECRET'}},
                    'error':{'userInfo':{'NSUnderlyingError':{'error':{'userInfo':{
                        'BSErrorCodeDescription':{'string':reason},
                        'NSLocalizedFailureReason':{'string':'private endpoint SECRET'}}}}}}}))
                return argparse.Namespace(returncode=1)
            with self.subTest(reason=reason),patch.object(runner.subprocess,'run',side_effect=fail):
                with self.assertRaisesRegex(runner.DeviceError,expected) as failure:
                    runner.CoreDevice().call('device','process','launch')
                self.assertNotIn('SECRET',str(failure.exception))
                self.assertNotIn('private endpoint',str(failure.exception))

    def test_secrets_only_enter_child_environment_without_inherited_injection(self):
        source={'PATH':'/usr/bin','FT_PERF_CLIENT_TOKEN':'SECRET','DEVICECTL_CHILD_BAD':'NO','SIMCTL_CHILD_FT_PERF_HTTP_URL':'NO','FT_PERF_LAUNCH_ID':'stale','FT_PERF_UNKNOWN':'NO'}
        env=runner.launch_environment(source,LAUNCH,True)
        self.assertEqual(env['DEVICECTL_CHILD_FT_PERF_CLIENT_TOKEN'],'SECRET')
        self.assertEqual(env['DEVICECTL_CHILD_FT_PERF_LAUNCH_ID'],LAUNCH)
        self.assertNotIn('DEVICECTL_CHILD_BAD',env);self.assertNotIn('FT_PERF_CLIENT_TOKEN',env);self.assertNotIn('FT_PERF_UNKNOWN',env)

    def test_inventory_rejects_unavailable_wrong_platform_and_unknown_device(self):
        result=FakeDevice().call('list','devices')
        self.assertEqual(runner.select_device(result,DEVICE)['identifier'],DEVICE)
        for field,value in [('state','unavailable'),('state','connecting'),('platform','tvOS'),('id','other')]:
            data=json.loads(json.dumps(result));device=data['devices'][0]
            if field=='state':device['connectionProperties']['tunnelState']=value
            if field=='platform':device['hardwareProperties']['platform']=value
            if field=='id':device['identifier']=value
            with self.assertRaises(runner.DeviceError):runner.select_device(data,DEVICE)

    def test_current_properties_work_without_deprecated_fields_for_usb_capture(self):
        from rvi_network import device_identity
        udid='00000000-0000000000000000'
        device={'identifier':DEVICE,'properties':{
            'hardware':{'platform':'iOS','udid':udid},
            'connection':{'state':'connected','pairingState':'paired','transportType':'wired'}}}
        result=runner.select_device({'devices':[device]},DEVICE)
        self.assertEqual(device_identity(result),udid)
        self.assertEqual(runner.select_device({'devices':[device]},udid)['identifier'],DEVICE)
        legacy={'identifier':DEVICE,'hardwareProperties':{'platform':'iOS','udid':udid},
                'connectionProperties':{'tunnelState':'connected','transportType':'wired'}}
        self.assertEqual(runner.select_device({'devices':[legacy]},udid)['identifier'],DEVICE)
        with self.assertRaises(runner.DeviceError):
            runner.select_device({'devices':[device,legacy]},udid)
        self.assertNotIn('hardwareProperties',device)

    def test_current_properties_override_stale_deprecated_connection(self):
        device=FakeDevice().call('list','devices')['devices'][0]
        device['properties']={'connection':{'state':'disconnected','pairingState':'paired'}}
        with self.assertRaises(runner.DeviceError):runner.select_device({'devices':[device]},DEVICE)

    def test_connected_inventory_does_not_need_another_device_command(self):
        core=FakeDevice()
        self.assertEqual(runner.require_device(core,DEVICE)['identifier'],DEVICE)
        self.assertEqual([call[0] for call in core.calls],[('list','devices')])

    def test_paired_inactive_device_connects_through_read_only_details(self):
        for state in ('disconnected','connecting','unavailable'):
            with self.subTest(state=state):
                inventory=FakeDevice().call('list','devices')
                inventory['devices'][0]['connectionProperties'].update(tunnelState=state,pairingState='paired')
                details={'identifier':DEVICE,'properties':{'hardware':{'platform':'iOS'},
                    'connection':{'state':'connected','pairingState':'paired','transportType':'wired'}}}
                core=Mock();core.call.side_effect=[inventory,details]
                self.assertEqual(runner.require_device(core,DEVICE)['connectionProperties']['tunnelState'],'connected')
                self.assertEqual([call.args for call in core.call.call_args_list],
                    [('list','devices'),('device','info','details','--device',DEVICE)])

    def test_details_never_accept_an_offline_or_different_device(self):
        inventory=FakeDevice().call('list','devices')
        inventory['devices'][0]['connectionProperties'].update(tunnelState='disconnected',pairingState='paired')
        for change in ('offline','identity','platform'):
            with self.subTest(change=change):
                details=json.loads(json.dumps(inventory['devices'][0]))
                if change!='offline':details['connectionProperties']['tunnelState']='connected'
                if change=='identity':details['identifier']='another-device'
                if change=='platform':details['hardwareProperties']['platform']='tvOS'
                core=Mock();core.call.side_effect=[inventory,details]
                with self.assertRaises(runner.DeviceError):runner.require_device(core,DEVICE)
                self.assertEqual(core.call.call_count,2)

    def test_unpaired_unknown_and_non_ios_devices_are_not_probed(self):
        for change in ('unpaired','identity','platform'):
            with self.subTest(change=change):
                inventory=FakeDevice().call('list','devices');device=inventory['devices'][0]
                device['connectionProperties'].update(tunnelState='disconnected',pairingState='paired')
                if change=='unpaired':device['connectionProperties']['pairingState']='unpaired'
                if change=='identity':device['identifier']='another-device'
                if change=='platform':device['hardwareProperties']['platform']='tvOS'
                core=Mock();core.call.return_value=inventory
                with self.assertRaises(runner.DeviceError):runner.require_device(core,DEVICE)
                core.call.assert_called_once_with('list','devices')

    def test_connection_attempt_failure_is_bounded_and_actionable(self):
        inventory=FakeDevice().call('list','devices')
        inventory['devices'][0]['connectionProperties'].update(tunnelState='disconnected',pairingState='paired')
        core=Mock();core.call.side_effect=[inventory,runner.DeviceError('Device command timed out')]
        with self.assertRaisesRegex(runner.DeviceError,'CoreDevice connection'):
            runner.require_device(core,DEVICE)
        self.assertEqual(core.call.call_count,2)

    def test_backup_failure_never_uninstalls_or_launches(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(runner,'check_app'):
            path=Path(temporary)/'launch.json';manifest=self.manifest();core=FakeDevice(fail_backup=True)
            args=argparse.Namespace(device=DEVICE,app=Path('/test.app'),fresh_install=True,compatibility=False,network_probe=False,scenario='baseline',baseline_rate=20)
            with self.assertRaises(runner.DeviceError):runner.start(core,args,manifest,path,{})
            self.assertFalse(any('uninstall' in c[0] or 'launch' in c[0] for c in core.calls))

    def test_empty_history_copy_prepares_destination_without_clearing_storage(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(runner, 'check_app'):
            path = Path(temporary) / 'launch.json'
            core = FakeDevice()
            transfer = core.transfer
            def require_directory(direction, device, source, destination):
                if source == 'Library/Application Support/ft-perf':
                    self.assertTrue(Path(destination).is_dir())
                return transfer(direction, device, source, destination)
            core.transfer = require_directory
            args = argparse.Namespace(device=DEVICE, app=Path('/test.app'), fresh_install=False,
                compatibility=False, network_probe=False, scenario='baseline', baseline_rate=3)
            runner.start(core, args, self.manifest(), path, {})
            self.assertTrue(any(c[0][:3] == ('device', 'process', 'launch') for c in core.calls))
            self.assertFalse(any('uninstall' in c[0] for c in core.calls))

    def test_active_history_is_not_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)/RUN;directory.mkdir();(directory/'summary.json').write_text('{"status":"running"}')
            with self.assertRaises(runner.DeviceError):runner.verify_history_backup(Path(temporary))

    def test_preserved_install_never_replaces_process_with_unsettled_uploads(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(runner, 'check_app'):
            path = Path(temporary) / 'launch.json'
            manifest = self.manifest()
            core = FakeDevice()
            original = core.transfer
            def transfer(direction, device, source, destination):
                if source == 'Library/Application Support/ft-perf':
                    directory = Path(destination) / RUN
                    directory.mkdir(parents=True)
                    (directory / 'run.json').write_text(json.dumps({'run_id': RUN, 'scenario': 'sdk_light'}))
                    (directory / 'summary.json').write_text(json.dumps({'run_id': RUN, 'status': 'upload_pending'}))
                    return {}
                return original(direction, device, source, destination)
            core.transfer = transfer
            args = argparse.Namespace(device=DEVICE, app=Path('/test.app'), fresh_install=False,
                compatibility=False, network_probe=False, scenario='sdk_medium', baseline_rate=20)
            with self.assertRaises(runner.DeviceError):
                runner.start(core, args, manifest, path, {})
            self.assertFalse(any('install' in c[0] or 'launch' in c[0] or 'uninstall' in c[0] for c in core.calls))

    def test_launch_is_checkpointed_before_uncertain_response(self):
        with tempfile.TemporaryDirectory() as temporary,patch.object(runner,'check_app'):
            path=Path(temporary)/'launch.json';manifest=self.manifest();core=FakeDevice()
            original=core.call
            def call(*args,env=None):
                if args[:3]==('device','process','launch'):
                    self.assertEqual(json.loads(path.read_text())['phase'],'launch_requested')
                    self.assertNotIn('SECRET',str(args));raise runner.DeviceError('Unknown launch outcome')
                return original(*args,env=env)
            core.call=call
            args=argparse.Namespace(device=DEVICE,app=Path('/test.app'),fresh_install=False,compatibility=False,network_probe=False,scenario='baseline',baseline_rate=20)
            with patch.dict(runner.os.environ,{'FT_PERF_CLIENT_TOKEN':'SECRET'}),self.assertRaises(runner.DeviceError):runner.start(core,args,manifest,path,{})
            self.assertEqual(manifest['phase'],'launch_requested');runner.validate_resume(manifest)

    def test_timeout_then_resume_only_transfers_the_same_launch(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'launch.json';manifest=self.manifest();core=FakeDevice()
            with self.assertRaises(runner.DeviceError):runner.collect(core,manifest,path,0)
            self.assertEqual(manifest['phase'],'awaiting_resume');self.assertEqual(core.calls,[])
            core.status['status']='completed'
            with patch.object(runner.subprocess,'run',return_value=argparse.Namespace(returncode=0)):
                result=runner.collect(core,manifest,path,1,poll_seconds=0)
            self.assertEqual(result['phase'],'finished');self.assertTrue(all(c[0][0]=='from' for c in core.calls))
            self.assertEqual(result['native_status'],'completed')

    def test_foreign_status_and_local_evidence_collision_fail_closed(self):
        with self.assertRaises(runner.DeviceError):runner.check_status({'launch_id':'other','run_id':RUN,'status':'completed'},LAUNCH)
        with self.assertRaises(runner.DeviceError):runner.check_status({'launch_id':LAUNCH,'run_id':'../escape','status':'completed'},LAUNCH)
        with tempfile.TemporaryDirectory() as temporary:
            source=Path(temporary)/'source';core=FakeDevice();core.transfer('from',DEVICE,'Library/Application Support/ft-perf/'+RUN,source)
            destination=Path(temporary)/'runs'/RUN;runner.import_run(source,destination,RUN,LAUNCH)
            (destination/'summary.json').write_text('{"modified":true}')
            with self.assertRaises(runner.DeviceError):runner.import_run(source,destination,RUN,LAUNCH)
            with self.assertRaises(runner.DeviceError):runner.import_run(source,Path(temporary)/'foreign',RUN,str(uuid.uuid4()))

    def test_rejects_resume_before_launch_and_unknown_profile_fields(self):
        value=self.manifest();value['phase']='installed'
        with self.assertRaises(runner.DeviceError):runner.validate_resume(value)
        with self.assertRaises(runner.DeviceError):runner.reject_unknown_fields({'connection':{'token':'SECRET'}},{'connection':{'mode':'offline'}})

    def test_rvi_binds_launched_pid_and_exports_before_report(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temporary,patch.object(runner,'check_app'):
            path=Path(temporary)/'launch.json';manifest=self.manifest();core=FakeDevice();network=Mock();network.pid=42
            original=core.call
            def call(*args,env=None):
                if args[:3]==('device','process','launch'):return {'process':{'processIdentifier':42}}
                return original(*args,env=env)
            core.call=call
            args=argparse.Namespace(device=DEVICE,app=Path('/test.app'),fresh_install=False,
                compatibility=False,network_probe=False,scenario='baseline',baseline_rate=3)
            runner.start(core,args,manifest,path,{},network=network)
            network.bind.assert_called_once_with(42)
            core.status['status']='completed'
            def report(*args,**kwargs):
                network.export.assert_called_once()
                return argparse.Namespace(returncode=0)
            with patch.object(runner.subprocess,'run',side_effect=report):
                runner.collect(core,manifest,path,1,poll_seconds=0,network=network)

    def test_resume_exports_saved_capture_without_starting_new_capture(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'launch.json';manifest=self.manifest();manifest['network_capture_directory']=str(Path(temporary)/'capture')
            core=FakeDevice(status={'launch_id':LAUNCH,'run_id':RUN,'status':'completed'})
            with patch('rvi_network.export_capture') as export,patch('rvi_network.RviNetworkCollector') as constructor,patch.object(runner.subprocess,'run',return_value=argparse.Namespace(returncode=0)):
                runner.collect(core,manifest,path,1,poll_seconds=0)
                export.assert_called_once();constructor.assert_not_called()

    def test_recollect_ignores_only_host_reports_and_rejects_symlink_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            source=Path(temporary)/'source';FakeDevice().transfer('from',DEVICE,'Library/Application Support/ft-perf/'+RUN,source)
            destination=Path(temporary)/'runs'/RUN;runner.import_run(source,destination,RUN,LAUNCH)
            (destination/'report.html').write_text('generated report')
            (destination/'report_summary.json').write_text('{"generated":true}')
            sidecar=destination/'rvi-network';sidecar.mkdir();(sidecar/'metadata.json').write_text('{"host":true}')
            runner.import_run(source,destination,RUN,LAUNCH)
            self.assertTrue((sidecar/'metadata.json').exists())
            nested=destination/'native';nested.mkdir();(nested/'report.html').write_text('native artifact')
            with self.assertRaises(runner.DeviceError):runner.import_run(source,destination,RUN,LAUNCH)
            (source/'foreign.json').symlink_to(destination/'summary.json')
            with self.assertRaisesRegex(runner.DeviceError,'symbolic'):
                runner.import_run(source,Path(temporary)/'new',RUN,LAUNCH)


if __name__=='__main__':unittest.main()
