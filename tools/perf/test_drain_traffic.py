"""Upload drain totals use original counters once, preserving measured evidence."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

from sdk_traffic import load_sdk_traffic, traffic_groups, matrix_traffic_presentation, LIFECYCLE_PHASE
from process_network_evidence import load_process_network, process_network_window
from test_sdk_traffic import snapshot
import test_process_network as process_fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ios/tools'))
from process_network import collection_end_ms


class DrainTrafficTests(unittest.TestCase):
    def sdk_fixture(self, root, platform='ios'):
        run = {'run_id':'case','platform':platform,'scenario':'sdk_light','device':{'simulator':False}}
        if platform == 'cocos':
            run['native_platform'] = 'android'
        before = snapshot(50,5,1,1)
        after = snapshot(250,35,4,4)
        for item, count in ((before,1),(after,4)):
            item['counters']['log.upload_start.observations'] = count
        def event(phase, start, end, first, last):
            return {'run_id':'case','scenario':'sdk_light','measurement_phase':phase,
                    'phase':'complete' if phase == 'measured' else 'drain_complete',
                    'time_ms':end,'sdk_traffic_window':{'start':{'elapsed_realtime_ms':start,'summary':first},
                                                      'end':{'elapsed_realtime_ms':end,'summary':last}}}
        events = [event('measured',1000,4000,before,before), event('drain',4002,6000,before,after)]
        (root/'run.json').write_text(json.dumps(run))
        (root/'sdk_diagnostics.json').write_text(json.dumps({'schema_version':1,'run_id':'case',
                                                           'duration_ms':6000,'summary':after}))
        (root/'resource_samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in [
            {'run_id':'case','scenario':'sdk_light','phase':'measured','sample_interval_ms':3000,
             'network_uid_rx_bytes_delta':100,'network_uid_tx_bytes_delta':200},
            {'run_id':'case','scenario':'sdk_light','phase':'drain','sample_interval_ms':2000,
             'network_uid_rx_bytes_delta':300,'network_uid_tx_bytes_delta':400}]))
        return run, events

    def test_deferred_upload_is_counted_once_without_warmup_or_measured_rewrite(self):
        for platform in ('ios','android','cocos'):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as directory:
                root=Path(directory); _, events=self.sdk_fixture(root,platform)
                original=copy.deepcopy(events)
                model=load_sdk_traffic(root,events)
                measured=next(g for g in model['scenario_totals'] if g['case_id'])
                settled=next(g for g in traffic_groups(model) if g['case_id'])
                self.assertIsNone(measured['metrics']['log']['value'])
                self.assertEqual(settled['metrics']['log']['value'],230)  # (250-50) + (35-5)
                self.assertEqual(settled['metrics']['log']['status'],'complete')
                self.assertEqual(settled['metrics']['log']['phase'],LIFECYCLE_PHASE)
                self.assertEqual(model['lifecycle_windows'][0]['duration_ms'],5000)
                self.assertEqual(events,original)
                if platform != 'ios':
                    self.assertEqual(settled['metrics']['network_total']['value'],1000)
                    self.assertEqual(measured['metrics']['network_total']['value'],300)
                record={'run_id':'case','scenario':'sdk_light','model':model}
                view=matrix_traffic_presentation([record],'en')
                self.assertEqual(view['display_chart']['series'][3]['values'],[230])
                self.assertIn('upload-drain end',view['display_chart']['note'])

    def test_foreign_duplicate_reversed_and_reset_windows_do_not_manufacture_complete_totals(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); _, events=self.sdk_fixture(root)
            for mutate in (
                lambda rows: rows[1].update(run_id='other'),
                lambda rows: rows.append(copy.deepcopy(rows[1])),
                lambda rows: rows[1]['sdk_traffic_window']['start'].update(elapsed_realtime_ms=3000),
                lambda rows: rows[1]['sdk_traffic_window']['end']['summary']['counters'].update({'log.upload_end.request_body_bytes':1})):
                changed=copy.deepcopy(events);mutate(changed)
                model=load_sdk_traffic(root,changed)
                # A foreign drain is not a boundary of this run. Legacy measured
                # scope is retained when no owned drain was recorded.
                metric=next(g for g in traffic_groups(model) if g['case_id'])['metrics']['log']
                self.assertNotEqual(metric['status'],'complete')

    def test_process_totals_extend_through_drain_and_partial_tail_stays_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            run, metadata, samples, events=process_fixture.ProcessNetworkTests().fixture(root)
            events.append({'run_id':'case','scenario':'sdk_light','phase':'drain_complete',
                           'measurement_phase':'drain','time_ms':6000})
            evidence=load_process_network(root,run)
            partial,_=process_network_window(evidence,events,'sdk_light','case',traffic_phase=LIFECYCLE_PHASE)
            self.assertEqual(partial['status'],'partial')
            self.assertEqual(partial['value'],600)
            self.assertEqual(partial['missing_tail_ms'],900)
            samples.append({'time_ms':6100,'monotonic_ms':6000,'pid':42,'rx_bytes':600,'tx_bytes':300})
            (root/'process-network/samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in samples))
            evidence=load_process_network(root,run)
            measured,_=process_network_window(evidence,events,'sdk_light','case')
            total,_=process_network_window(evidence,events,'sdk_light','case',traffic_phase=LIFECYCLE_PHASE)
            self.assertEqual((measured['value'],total['value']),(450,750))
            self.assertEqual(total['status'],'complete')
            evidence['samples'][-1]['tx_bytes']=0
            reset,_=process_network_window(evidence,events,'sdk_light','case',traffic_phase=LIFECYCLE_PHASE)
            self.assertIsNone(reset['value'])

    def test_collector_waits_for_owned_drain_complete_not_measured_complete(self):
        events=[{'run_id':'case','phase':'complete','time_ms':4000},
                {'run_id':'case','phase':'drain_complete','time_ms':6000},
                {'run_id':'other','phase':'drain_complete','time_ms':9000},
                {'run_id':'case','phase':'progress','time_ms':10000}]
        self.assertEqual(collection_end_ms(events,'case'),6000)
        self.assertEqual(collection_end_ms(events[:1],'case'),4000)
