import copy
import importlib.util
from pathlib import Path
import sys
import unittest
import test_ios_ui_transport as ui_tests

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'ios/tools'))
import run_replay_transport_suite as suite


class ReplayTransportTests(unittest.TestCase):
    def fixture(self,case_index=1):
        case=suite.CASES[case_index];name,enabled,text,image=case
        run,summary,native,receipts=ui_tests.UITransportTests().fixture()
        run['transport_observation_seconds']=20
        summary['end_time_ms']=40000
        native[-1]['details']['observation_seconds']=20
        run['effective_config']['module_enabled']['replay']=enabled
        run['effective_config']['FTSessionReplayConfig']={'textAndInputPrivacy':text,'imagePrivacy':image,'sampleRate':100}
        for e in receipts[0]['ui_events']:
            if e['view_name'].startswith('webview.') and enabled:e['container_view_id']=receipts[0]['ui_events'][3]['view_id']
        if not enabled:return run,summary,native,receipts,case
        texts=['static_mask' if name=='mask_all' else 'static_text','plain_input' if name=='mask_sensitive' else 'fixed_mask','fixed_mask']
        for i in range(3):
            geometry={k:{'x':0,'y':j*30,'width':100,'height':20} for j,k in enumerate(('static_text','plain_input','secure_input','generated_image'))}
            native[i]['details']['fixtures']=geometry
            frames=[{'id':j,'type':'text','x':5,'y':j*30+5,'width':90,'height':10,'text_kind':v} for j,v in enumerate(texts)]
            frames.append({'id':3,'type':'image' if name=='mask_sensitive' else 'placeholder','resource_id':'a'*32,'x':10,'y':90,'width':20,'height':20})
            receipts.append({'kind':'synthetic_replay_segment','time_ms':15000,'parse_status':'parsed','response_status':200,'response_sent':True,
                             'view_id':receipts[0]['ui_events'][i]['view_id'],'session_id':receipts[0]['ui_events'][i]['session_id'],
                             'plaintext_marker_counts':{},'records':[{'type':10,'timestamp_ms':native[i]['start_time_ms']+100,'wireframes':frames}]})
        if name=='mask_sensitive':
            common={'time_ms':16000,'parse_status':'parsed','response_status':200,'response_sent':True}
            receipts.extend([{**common,'kind':'synthetic_replay_asset_check','resource_ids':['a'*32]},
                             {**common,'kind':'synthetic_replay_assets','assets':[{'resource_id':'a'*32,'bytes':100,'sha256':'b'*64}]}])
        return run,summary,native,receipts,case

    def test_all_four_controls_require_real_evidence(self):
        for index in range(4):
            result=suite.assess(*self.fixture(index));self.assertEqual(result['status'],'passed',result['reasons'])
        values=self.fixture();values[3][1:]=[]
        self.assertEqual(suite.assess(*values)['status'],'failed')

    def test_absent_controls_are_not_masking_and_sensitive_plaintext_never_passes(self):
        for mutation in ('missing_secure','plaintext','outside_leak','missing_image','mismatched_view','mismatched_session','bad_container','timestamp'):
            values=self.fixture();frames=values[3][1]['records'][0]['wireframes']
            if mutation=='missing_secure':frames.pop(2)
            if mutation=='plaintext':frames[2]['text_kind']='secure_input'
            if mutation=='outside_leak':values[3][1]['plaintext_marker_counts']['plain_input']=1
            if mutation=='missing_image':frames.pop()
            if mutation=='mismatched_view':values[3][1]['view_id']='different'
            if mutation=='mismatched_session':values[3][1]['session_id']='different'
            if mutation=='bad_container':values[3][0]['ui_events'][-1]['container_view_id']='different'
            if mutation=='timestamp':values[3][1]['records'][0]['timestamp_ms']=0
            self.assertEqual(suite.assess(*values)['status'],'failed',mutation)

    def test_visible_image_requires_both_check_and_uploaded_bytes(self):
        for missing in ('check','asset','zero_bytes'):
            values=self.fixture(3)
            if missing=='check':values[3].pop(-2)
            if missing=='asset':values[3].pop()
            if missing=='zero_bytes':values[3][-1]['assets'][0]['bytes']=0
            self.assertEqual(suite.assess(*values)['status'],'failed',missing)

    def test_incremental_state_requires_preceding_snapshot(self):
        segments=[{'records':[{'type':10,'timestamp_ms':1,'wireframes':[{'id':1,'type':'text','text_kind':'fixed_mask'}]},
                             {'type':11,'source':0,'timestamp_ms':2,'updates':[{'id':1,'text_kind':'secure_input'}]}]}]
        states=list(suite.snapshots(segments));self.assertEqual(states[0][1][0]['text_kind'],'fixed_mask')
        self.assertEqual(states[1][1][0]['text_kind'],'secure_input')
        segments[0]['records'][1]['updates'][0]['id']=2
        with self.assertRaises(ValueError):list(suite.snapshots(segments))


if __name__=='__main__':unittest.main()
