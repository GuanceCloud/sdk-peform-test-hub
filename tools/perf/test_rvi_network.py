"""Sanitized packet fixtures and native identity/phase/report integration checks."""
import copy
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'ios/tools'))
from rvi_network import (parse_packet, export_capture, device_identity, RviNetworkCollector,
                         SudoAuthorization, network_authorization, process_names)
from rvi_network_evidence import load_rvi_network,rvi_network_window
from sdk_traffic import load_sdk_traffic,matrix_traffic_presentation


class RviTests(unittest.TestCase):
    def test_cocos_executable_prefixes_preserve_pid_and_reject_unrelated_packets(self):
        executable = 'FTPerfCocos249-mobile'
        for name in process_names(executable):
            line = f'1.250000 (en0, proc {name}:42, out) IP (ttl 64, proto TCP (6), length 64)\n'
            self.assertEqual(parse_packet(line, executable)['pid'], 42)
            with self.assertRaises(ValueError):
                parse_packet(line)
        for executable in ('', 'app or pid=123', 'app/name', None):
            with self.assertRaises(ValueError):
                RviNetworkCollector('/unused', 'udid', 'launch', 'bundle', executable=executable)

    def test_cocos_capture_enters_shared_report_with_native_identity_and_phase_digests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); run, events = self.fixture(root)
            run.update(platform='cocos', native_platform='ios', package='com.ft.perftest.cocos')
            (root / 'run.json').write_text(json.dumps(run))
            source = root / 'capture'; path = source / 'metadata.json'
            meta = json.loads(path.read_text())
            meta.update(bundle_id=run['package'], executable='FTPerfCocos249-mobile')
            path.write_text(json.dumps(meta))
            packet_path = source / 'packets.jsonl'
            packet_path.write_text(packet_path.read_text().replace('FTPerfTestApp', 'FTPerfCocos249-m'))
            import shutil
            shutil.rmtree(root / 'rvi-network')
            export_capture(source, root, run)
            self.assertNotIn('error', load_rvi_network(root, run))
            model = load_sdk_traffic(root, events)
            group = next(g for g in model['scenario_totals'] if g['case_id'])
            metric = group['metrics']['network_total']
            self.assertEqual((metric['value'], metric['status'], metric['collector']),
                             (1064, 'complete', 'ios_rvi_pktap_v1'))
            meta_path = root / 'rvi-network/metadata.json'
            meta = json.loads(meta_path.read_text()); meta['executable'] = 'OtherApp'
            meta_path.write_text(json.dumps(meta))
            self.assertIn('error', load_rvi_network(root, run))

    def test_refresh_keeps_cached_authorization_across_ten_simulated_minutes_and_stops(self):
        # A new capture would fail after five minutes without refresh. Advance
        # logical time per refresh so this regression needs no real long run.
        clock = {'now': -60, 'expires': 300}
        refreshed = threading.Event()
        def sudo(command, **kwargs):
            self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
            self.assertEqual(kwargs['timeout'], 5)
            self.assertIn('-n', command)
            if command == ['sudo', '-n', '-v']:
                clock['now'] += 60
                valid = clock['now'] < clock['expires']
                if valid:
                    clock['expires'] = clock['now'] + 300
                if clock['now'] >= 600:
                    refreshed.set()
                return SimpleNamespace(returncode=0 if valid else 1)
            return SimpleNamespace(returncode=0 if clock['now'] < clock['expires'] else 1)
        with patch('rvi_network.os.geteuid', return_value=501), patch('rvi_network.subprocess.run', side_effect=sudo) as call:
            authorization = SudoAuthorization(interval_seconds=.01)
            with authorization:
                self.assertTrue(refreshed.wait(2), 'Authorization did not survive ten simulated minutes')
                authorization.check()
                self.assertEqual(sudo(['sudo', '-n', 'true'], stdin=subprocess.DEVNULL, timeout=5).returncode, 0)
            self.assertFalse(authorization.thread.is_alive())
            self.assertTrue(authorization.stopped.is_set())
            self.assertGreaterEqual(call.call_count, 11)

    def test_missing_initial_authorization_does_not_start_refresh_thread(self):
        with patch('rvi_network.os.geteuid', return_value=501), patch('rvi_network.subprocess.run', return_value=SimpleNamespace(returncode=1)) as call, patch('rvi_network.threading.Thread') as thread:
            with self.assertRaisesRegex(RuntimeError, 'sudo -v'):
                with SudoAuthorization():
                    self.fail('Workflow must not start without cached authorization')
            thread.assert_not_called()
            self.assertEqual(call.call_args.args[0], ['sudo', '-n', '-v'])

    def test_refresh_failure_is_reported_and_helper_exits_on_exception(self):
        import io
        with patch('rvi_network.os.geteuid', return_value=501), patch('rvi_network.subprocess.run', side_effect=[SimpleNamespace(returncode=0), SimpleNamespace(returncode=1)]), patch('sys.stderr', new_callable=io.StringIO) as stderr:
            authorization = SudoAuthorization(interval_seconds=.01)
            with self.assertRaisesRegex(RuntimeError, 'could not be refreshed'):
                with authorization:
                    authorization.thread.join(timeout=1)
                    authorization.check()
            self.assertFalse(authorization.thread.is_alive())
            self.assertIn('never prompts for a password', stderr.getvalue())

    def test_non_capture_workflows_and_root_do_not_refresh_authorization(self):
        with patch('rvi_network.subprocess.run') as call:
            for field in ('plan_only', 'resume', 'preflight', 'compatibility', 'network_probe'):
                with network_authorization(SimpleNamespace(**{field: True})) as authorization:
                    self.assertIsNone(authorization)
            with patch.dict('rvi_network.os.environ', {'FT_PERF_IOS_NETWORK_CAPTURE': 'off'}):
                with network_authorization(SimpleNamespace()) as authorization:
                    self.assertIsNone(authorization)
            with patch('rvi_network.os.geteuid', return_value=0):
                with SudoAuthorization() as authorization:
                    authorization.check()
                    self.assertIsNone(authorization.thread)
            call.assert_not_called()

    def test_interruption_stops_live_refresh_helper(self):
        with patch('rvi_network.os.geteuid', return_value=501), patch('rvi_network.subprocess.run', return_value=SimpleNamespace(returncode=0)):
            authorization = SudoAuthorization()
            with self.assertRaises(KeyboardInterrupt):
                with authorization:
                    self.assertTrue(authorization.thread.is_alive())
                    raise KeyboardInterrupt()
            self.assertFalse(authorization.thread.is_alive())

    def fixture(self,root):
        run={'run_id':'case','package':'app.test','platform':'ios','scenario':'sdk_light',
             'device':{'simulator':False},'isolation_evidence':{'launch_id':'launch','process_id':42}}
        events=[{'run_id':'case','scenario':'sdk_light','phase':phase,'measurement_phase':scope,'time_ms':when}
                for phase,scope,when in [('start','measured',1000),('complete','measured',4000),('drain_complete','drain',5000)]]
        (root/'run.json').write_text(json.dumps(run));(root/'stress.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events))
        packets=[{'time_ms':t,'pid':pid,'process_name':'FTPerfTestApp','direction':d,'interface':'en0',
                  'ip_version':4,'ip_bytes':b,'protocol':'tcp'} for t,pid,d,b in
                 [(500,42,'tx',100),(1100,42,'tx',64),(1500,42,'rx',1000),(2100,99,'rx',90000),(4500,42,'tx',200)]]
        meta={'schema_version':1,'collector':'ios_rvi_pktap_v1','scope':'process','byte_layer':'ip_packet',
              'interfaces':'physical_en_pdp_ip','payload_saved':False,'udid':'00000000-0000000000000001',
              'launch_id':'launch','bundle_id':'app.test','pid':42,'started_ms':100,'ended_ms':6000,
              'start_request_ms':0,'monotonic_duration_ms':6000,'kernel_dropped_packets':0,
              'invalid_packet_lines':0,'rate_window_ms':1000,'error':None}
        source=root/'capture';source.mkdir()
        (source/'metadata.json').write_text(json.dumps(meta));(source/'packets.jsonl').write_text(''.join(json.dumps(p)+'\n' for p in packets));(source/'capture.log').write_text('0 packets dropped by kernel\n')
        export_capture(source,root,run)
        return run,events

    def test_ipv4_total_length_ipv6_header_ack_and_missing_attribution(self):
        v4='1.250000 (en0, proc FTPerfTestApp:42, out) IP (tos 0x0, ttl 64, proto TCP (6), length 64)\n'
        row=parse_packet(v4);self.assertEqual((row['ip_bytes'],row['direction'],row['pid']),(64,'tx',42))
        v6='1.500000 (pdp_ip0, proc FTPerfTestApp:42, in) IP6 (hlim 64, next-header TCP (6) payload length: 20)\n'
        self.assertEqual(parse_packet(v6)['ip_bytes'],60)
        self.assertIsNone(parse_packet('    192.0.2.1 > 192.0.2.2: tcp 0\n'))
        self.assertIsNone(parse_packet(v4.replace('en0','utun0')))
        for line in [v4.replace('proc FTPerfTestApp:42, ',''),v4.replace(', out',''),v4.replace('length 64','size unknown'),v4.replace('length 64','length 2')]:
            with self.assertRaises(ValueError):parse_packet(line)

    def test_pid_filtered_export_phase_boundaries_and_fixed_peak_zero_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run,events=self.fixture(root);e=load_rvi_network(root,run)
            self.assertNotIn('error',e);self.assertEqual(e['metadata']['excluded_other_pid_packets'],1)
            m,r=rvi_network_window(e,events,'sdk_light','case')
            self.assertEqual((m['value'],m['tx_bytes'],m['rx_bytes'],m['status']),(1064,64,1000,'complete'))
            self.assertEqual(r['avg'],1064/3);self.assertEqual(r['max'],1064);self.assertEqual(r['sample_count'],3)
            m,r=rvi_network_window(e,events,'sdk_light','case',traffic_phase='measured_and_drain')
            self.assertEqual(m['value'],1264);self.assertEqual(m['coverage_ms'],4000)
            e['packets']=[];m,r=rvi_network_window(e,events,'sdk_light','case')
            self.assertEqual((m['value'],m['status'],r['avg'],r['max']),(0,'complete',0,0))

    def test_cocos_drain_diagnostic_boundary_requires_one_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run,events=self.fixture(root)
            evidence=load_rvi_network(root,run)
            events[-1].update(phase='diagnostics_window',sdk_traffic_window={
                'start':{'elapsed_realtime_ms':4000},'end':{'elapsed_realtime_ms':5000}})
            metric,_=rvi_network_window(evidence,events,'sdk_light','case',traffic_phase='measured_and_drain')
            self.assertEqual((metric['value'],metric['status'],metric['coverage_ms']),(1264,'complete',4000))
            for invalid in ({}, {'start':{'elapsed_realtime_ms':5000},'end':{'elapsed_realtime_ms':4000}}):
                wrong=copy.deepcopy(events);wrong[-1]['sdk_traffic_window']=invalid
                metric,_=rvi_network_window(evidence,wrong,'sdk_light','case',traffic_phase='measured_and_drain')
                self.assertIsNone(metric['value'])
            metric,_=rvi_network_window(evidence,events+[events[-1]],'sdk_light','case',traffic_phase='measured_and_drain')
            self.assertIsNone(metric['value'])

    def test_identity_digest_and_clock_tampering_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run,_=self.fixture(root);path=root/'rvi-network/metadata.json';original=json.loads(path.read_text())
            for field,value in [('pid',7),('launch_id','foreign'),('byte_layer','body'),('monotonic_duration_ms',7000),('packets_sha256','wrong')]:
                path.write_text(json.dumps({**original,field:value}));self.assertIn('error',load_rvi_network(root,run))
            path.write_text(json.dumps(original));(root/'stress.jsonl').write_text('{}\n')
            self.assertIn('error',load_rvi_network(root,run))

    def test_drops_bad_headers_and_incomplete_coverage_remain_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run,events=self.fixture(root);original=load_rvi_network(root,run)
            for field,value in [('kernel_dropped_packets',1),('invalid_packet_lines',1),('error','capture failed'),('ended_ms',3000),('started_ms',1200)]:
                e=copy.deepcopy(original);e['metadata'][field]=value
                m,_=rvi_network_window(e,events,'sdk_light','case');self.assertEqual(m['status'],'partial');self.assertTrue(m['reason'])
            m,_=rvi_network_window(original,events[:1],'sdk_light','case');self.assertIsNone(m['value'])

    def test_shared_adapter_and_repeated_paired_deltas_preserve_collector(self):
        from test_sdk_traffic import SdkTrafficTests
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,events=self.fixture(root);model=load_sdk_traffic(root,events)
            group=next(g for g in model['scenario_totals'] if g['case_id']);self.assertEqual(group['metrics']['network_total']['value'],1064)
        records,pairs,groups=SdkTrafficTests().repeated_traffic_fixture()
        for rec in records:
            metrics=rec['model']['scenario_totals'][0]['metrics'];metrics['network_total']=dict(metrics['uid'],scope='process',collector='ios_rvi_pktap_v1',byte_layer='ip_packet')
        for lang in ('en','zh'):
            view=matrix_traffic_presentation(records,lang,baseline_pairs=pairs,repetition_groups=groups)
            self.assertTrue(any(v is not None for v in view['network_chart']['series'][1]['values']))
            self.assertIn('RVI',view['network_chart']['note']);self.assertIn('RVI',view['bandwidth_chart']['note'])
            self.assertEqual(view['cases'][0]['metrics']['uid']['collector'],'ios_rvi_pktap_v1')
        records[1]['model']['scenario_totals'][0]['metrics']['network_total']['status']='partial'
        view=matrix_traffic_presentation(records,'en',baseline_pairs=pairs)
        self.assertIsNone(view['network_chart']['series'][1]['values'][1])

    def test_usb_identity_and_auth_failure_do_not_attach_interface(self):
        dev={'hardwareProperties':{'udid':'00000000-0000000000000001'},'connectionProperties':{'transportType':'wired'}}
        self.assertEqual(device_identity(dev),dev['hardwareProperties']['udid'])
        dev['connectionProperties']['transportType']='wireless'
        with self.assertRaises(RuntimeError):device_identity(dev)
        with tempfile.TemporaryDirectory() as tmp,patch('rvi_network.tools',return_value=('/rvi','/tcpdump')),patch('rvi_network.os.geteuid',return_value=501),patch('rvi_network.subprocess.run') as call:
            call.return_value.returncode=1;c=RviNetworkCollector(Path(tmp)/'capture','udid','launch','app')
            with self.assertRaisesRegex(RuntimeError,'sudo -v'):c.start()
            c.stop();self.assertEqual(call.call_count,1);self.assertFalse(c.directory.exists())

    def test_stop_removes_only_owned_interface_and_records_stop_before_flush(self):
        import time
        from unittest.mock import Mock
        for owns in (False,True):
            with tempfile.TemporaryDirectory() as tmp,patch('rvi_network.tools',return_value=('/rvi','/tcpdump')),patch('rvi_network.subprocess.run') as call:
                c=RviNetworkCollector(tmp,'udid','launch','app');c.interface='rvi0';c.owns_interface=owns
                c.started_ms=time.time_ns()/1e6-100;c.capture_started_ms=c.started_ms;c.started_mono=time.monotonic_ns()/1e6-100;c.command=['tcpdump']
                c.process=Mock();c.process.poll.return_value=None;c.process.returncode=0;c.stderr_lines=['0 packets dropped by kernel\n']
                call.return_value.returncode=0;call.return_value.stdout='[SUCCEEDED]'
                c.stop();c.stop()
                c.process.send_signal.assert_called_once();self.assertEqual(call.call_count,int(owns))
                self.assertLessEqual(c.metadata['ended_ms'],c.metadata['finalized_ms']);self.assertIsNone(c.metadata['error'])

if __name__=='__main__':unittest.main()
