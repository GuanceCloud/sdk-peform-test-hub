import copy
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('rum_suite', ROOT / 'ios/tools/run_rum_transport_suite.py')
suite = importlib.util.module_from_spec(spec); spec.loader.exec_module(suite)
RUN = '1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


class RUMTransportTests(unittest.TestCase):
    def fixture(self, enabled=True):
        run = {'run_id':RUN,'start_time_ms':1000,'network_probe_mode':'rum_trace','probe_count':3,
               'effective_config':{'FTTraceConfig':{'enableLinkRumData':enabled},'FTSDKConfig':{'autoSync':False}}}
        summary = {'status':'completed','end_time_ms':9000}
        native = [{'case_id':'rum.manual_flush_invoked','time_ms':5000,'status':'observed'}]
        receipts, events = [], []
        for index in (1,2,3):
            trace, span = str(100+index), str(200+index)
            common = {'run_id':RUN,'probe_index':index,'view_id':f'view-{index}','session_id':'session'}
            resource = {**common,'measurement':'resource','resource_id':f'{RUN}-r{index}',
                        'resource_status':200,'resource_size':512,'trace_id':trace if enabled else None,'span_id':span if enabled else None,
                        'trace_id_present':enabled,'span_id_present':enabled}
            events.extend([resource,{**common,'measurement':'view','is_active':False,'view_resource_count':1,'view_action_count':1},
                           {**common,'measurement':'action'}])
            if index==3:events.append({**common,'measurement':'error'})
            receipts.append({**common,'kind':'synthetic_rum_workload','time_ms':1500+index,'response_status':200,
                             'response_sent':True,'response_bytes':512,'trace_id':trace,'span_id':span})
            native.append({'case_id':f'rum.http.{index}','time_ms':1500+index,'status':'passed',
                           'details':{'probe_index':index,'resource_id':resource['resource_id'],'trace_id':trace,'span_id':span}})
        receipts.append({'kind':'synthetic_rum_receipt','time_ms':6000,'parse_status':'parsed','response_status':200,'response_sent':True,'events':events})
        return run, summary, native, receipts

    def test_enabled_and_disabled_linking_are_distinct_controls(self):
        for enabled in (True, False):
            result=suite.assess(*self.fixture(enabled),enabled)
            self.assertEqual(result['status'],'passed',result['reasons'])
            self.assertEqual(len(result['linked_resources']),3)

    def test_headers_alone_never_prove_linking(self):
        values=self.fixture();values[-1][-1]['events'][0]['trace_id']=None
        self.assertEqual(suite.assess(*values,True)['status'],'failed')
        values=self.fixture(False);values[-1][-1]['events'][0]['trace_id_present']=True
        self.assertEqual(suite.assess(*values,False)['status'],'failed')

    def test_rejects_mismatched_session_duplicates_and_missing_final_views(self):
        for change in ('session','duplicate','active','size','header'):
            values=copy.deepcopy(self.fixture());events=values[-1][-1]['events']
            if change=='session':events[2]['session_id']='different'
            if change=='duplicate':events.append(copy.deepcopy(events[0]))
            if change=='active':events[1]['is_active']=True
            if change=='size':events[0]['resource_size']=0
            if change=='header':values[-1][0]['span_id']='999'
            self.assertEqual(suite.assess(*values,True)['status'],'failed',change)

    def test_trace_id_must_be_unsigned_nonzero_64_bit_decimal(self):
        for value in ('0','-1','not-a-trace',str(2**64),None,'١٢٣'):
            self.assertFalse(suite.valid_trace(value))
        self.assertTrue(suite.valid_trace(str(2**64-1)))


if __name__=='__main__':unittest.main()
