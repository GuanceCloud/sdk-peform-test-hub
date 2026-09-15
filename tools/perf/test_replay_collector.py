import copy
import json
import unittest
import zlib
from replay_collector import MARKERS, segment_evidence, replay_evidence, multipart

VIEW='abcdef0123456789';SESSION='0123456789abcdef'


def payload():
    frames=[{'id':index,'type':'text','x':10,'y':index*30,'width':100,'height':20,'text':text}
            for index,text in enumerate([MARKERS['static_text'],MARKERS['plain_input'],'***'],1)]
    doc={'view':{'id':VIEW},'session':{'id':SESSION},'application':{'id':'PRIVATE-APP'},
         'records':[{'type':10,'timestamp':1000,'data':{'wireframes':frames}}]}
    fields={'view_id':VIEW,'session_id':SESSION,'records_count':'1','start':'1000','end':'1000'}
    return doc,fields


def form(parts):
    body=b''
    for name,filename,data in parts:
        body+=b'--test-boundary\r\nContent-Disposition: form-data; name="'+name.encode()+b'"'
        if filename:body+=b'; filename="'+filename.encode()+b'"'
        body+=b'\r\n\r\n'+data+b'\r\n'
    return body+b'--test-boundary--\r\n','multipart/form-data; boundary=test-boundary'


class ReplayCollectorTests(unittest.TestCase):
    def test_segment_preserves_structural_evidence_without_recorded_text(self):
        doc,fields=payload();result=segment_evidence(zlib.compress(json.dumps(doc).encode()),fields)
        self.assertEqual(result['records'][0]['wireframes'][1]['text_kind'],'plain_input')
        self.assertEqual(result['records'][0]['wireframes'][2]['text_kind'],'fixed_mask')
        self.assertEqual(result['plaintext_marker_counts']['secure_input'],0)
        for secret in (*MARKERS.values(),'PRIVATE-APP'):self.assertNotIn(secret,json.dumps(result))
        self.assertEqual(result['view_id'],VIEW)

    def test_metadata_tampering_missing_snapshot_and_duplicate_keys_rejected(self):
        for key in ('view_id','session_id','records_count','start','end'):
            doc,fields=payload();fields[key]='different'
            with self.assertRaises(ValueError):segment_evidence(zlib.compress(json.dumps(doc).encode()),fields)
        doc,fields=payload();del doc['records'][0]['data']['wireframes']
        with self.assertRaises(ValueError):segment_evidence(zlib.compress(json.dumps(doc).encode()),fields)
        with self.assertRaises(ValueError):segment_evidence(zlib.compress(b'{"records":[],"records":[]}'),fields)

    def test_secure_plaintext_scan_covers_nontext_record_values(self):
        doc,fields=payload();doc['records'][0]['other']=MARKERS['secure_input']
        result=segment_evidence(zlib.compress(json.dumps(doc).encode()),fields)
        self.assertEqual(result['plaintext_marker_counts']['secure_input'],1)
        self.assertNotIn(MARKERS['secure_input'],json.dumps(result))

    def test_multipart_resource_check_and_upload_retain_only_ids_hashes(self):
        resource='a'*32
        row,response=replay_evidence('/v1/check/rum/replay_assets',json.dumps({'files':[resource],'app_id':'PRIVATE'}).encode(),'application/json')
        self.assertFalse(json.loads(response)['content'][resource])
        data,kind=form([('files',resource,b'PRIVATE-IMAGE-BYTES'),('app_id',None,b'PRIVATE')])
        row,_=replay_evidence('/v1/write/rum/replay_assets',data,kind)
        self.assertEqual(row['assets'][0]['bytes'],19);self.assertNotIn('PRIVATE',json.dumps(row))
        with self.assertRaises(ValueError):multipart(data[:-10],kind)

    def test_full_multipart_segment_requires_one_payload(self):
        doc,fields=payload();compressed=zlib.compress(json.dumps(doc).encode())
        parts=[('segment','synthetic',compressed)]+[(k,None,v.encode()) for k,v in fields.items()]
        data,kind=form(parts);row,_=replay_evidence('/v1/write/rum/replay',data,kind)
        self.assertEqual(row['records_count'],1)
        data,kind=form(parts+[parts[0]])
        with self.assertRaises(ValueError):replay_evidence('/v1/write/rum/replay',data,kind)


if __name__=='__main__':unittest.main()
