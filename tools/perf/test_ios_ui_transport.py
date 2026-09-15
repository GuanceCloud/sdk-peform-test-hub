import copy
import importlib.util
import json
from pathlib import Path
import unittest
import zlib

from transport_collector import ui_events
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('ui_suite', ROOT/'ios/tools/run_ui_transport_suite.py')
suite = importlib.util.module_from_spec(spec); spec.loader.exec_module(suite)
RUN = '1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


class UITransportTests(unittest.TestCase):
    def fixture(self, automatic=True):
        run={'run_id':RUN, 'start_time_ms':1000, 'effective_config':{'FTRumConfig':{'enableTraceUserView':automatic},
             'FTSDKConfig':{'autoSync':False}, 'module_enabled':{'rum':True,'log':False,'trace':False,'replay':False}}}
        summary={'status':'completed','end_time_ms':20000}
        native=[{'case_id':name,'status':'passed','start_time_ms':2000+index*1000,'details':{}}
                for index,name in enumerate(suite.LIFECYCLE)]
        names=['PerfCompatibilityHome','PerfCompatibilityDetail','PerfCompatibilityHome','PerfCompatibilityWeb'] if automatic else ['compatibility_ui']
        events=[{'measurement':'view','run_id':RUN,'view_name':name,'view_id':f'{index:016x}','session_id':'abcdef0123456789',
                 'timestamp_ns':(2000+index*1000)*1_000_000,'is_active':False} for index,name in enumerate(names)]
        for index,name in enumerate(suite.UI_WEB_NAMES):
            view_id=f'{10+index:016x}'
            for callback in native:
                if callback['case_id']==name+'.bridge':callback['details']['web_view_id']=view_id
            events.append({'measurement':'view','run_id':RUN,'view_name':name,'view_id':view_id,'session_id':'abcdef0123456789',
                           'timestamp_ns':(6000+index*2000)*1_000_000,'is_active':False,'is_web_view':True,
                           'view_referrer':'PerfCompatibilityWeb' if automatic else 'compatibility_ui'})
        receipts=[{'kind':'synthetic_rum_receipt','time_ms':15000,'parse_status':'parsed','response_status':200,'response_sent':True,'ui_events':events}]
        return run,summary,native,receipts

    def test_automatic_and_manual_are_distinct_controls(self):
        for automatic in (True,False):
            result=suite.assess(*self.fixture(automatic),automatic)
            self.assertEqual(result['status'],'passed',result['reasons'])
        self.assertEqual(suite.assess(*self.fixture(False),True)['status'],'failed')

    def test_native_view_updates_are_allowed_but_duplicate_web_events_fail(self):
        values=self.fixture();values[-1][0]['ui_events'].append(copy.deepcopy(values[-1][0]['ui_events'][0]))
        self.assertEqual(suite.assess(*values,True)['status'],'passed')
        values[-1][0]['ui_events'].append(copy.deepcopy(values[-1][0]['ui_events'][-2]))
        self.assertEqual(suite.assess(*values,True)['status'],'failed')

    def test_lifecycle_alone_cannot_pass_and_association_mismatches_fail(self):
        for change in ('missing_upload','session','id','referrer','flag','active','sequence','timestamp','dismiss','early_upload'):
            values=self.fixture();events=values[-1][0]['ui_events']
            if change=='missing_upload':values[-1].clear()
            if change=='session':events[-1]['session_id']='different'
            if change=='id':events[-1]['view_id']='different'
            if change=='referrer':events[-1]['view_referrer']='PerfCompatibilityHome'
            if change=='flag':events[-1]['is_web_view']=False
            if change=='active':events[0]['is_active']=True
            if change=='sequence':events[1]['view_name']='PerfCompatibilityHome'
            if change=='timestamp':events[0]['timestamp_ns']=0
            if change=='dismiss':values[2].pop(-2)
            if change=='early_upload':values[-1][0]['time_ms']=2000
            self.assertEqual(suite.assess(*values,True)['status'],'failed',change)

    def test_extractor_requires_scoped_identity_and_discards_private_fields(self):
        native=f'view,perf_ui_run_id={RUN},view_name=PerfCompatibilityHome,view_id=abcdef0123456789,session_id=0123456789abcdef is_active=false,private="DO-NOT-EXPORT" 123456789'
        for encoding,body in [('identity',native.encode()),('deflate',zlib.compress(native.encode()))]:
            rows,_=ui_events(body,encoding)
            self.assertEqual(len(rows),1);self.assertEqual(rows[0]['timestamp_ns'],123456789)
            self.assertNotIn('DO-NOT-EXPORT',json.dumps(rows))
        self.assertEqual(ui_events(native.replace('perf_ui_run_id','unknown').encode(),'identity')[0],[])
        self.assertEqual(ui_events(native.replace('PerfCompatibilityHome','private-screen').encode(),'identity')[0],[])
        web=f'view,run_id={RUN},view_name=webview.first_document,view_id=abcdef0123456789,session_id=0123456789abcdef,is_web_view=true,view_referrer=PerfCompatibilityWeb is_active=false 123'
        rows,_=ui_events(web.encode(),'identity');self.assertTrue(rows[0]['is_web_view'])
        self.assertEqual(ui_events(web.replace('is_web_view=true',f'is_web_view=true,perf_ui_run_id=conflicting').encode(),'identity')[0],[])


if __name__=='__main__':unittest.main()
