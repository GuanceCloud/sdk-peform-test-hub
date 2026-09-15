"""Bounded decoding of synthetic iOS Replay evidence, without retaining raw data.

Replay wireframes retain IDs, geometry and synthetic text classifications only.
Resources retain hashes and byte counts, never image bytes or arbitrary strings.
"""
from collections import Counter
from email import policy
from email.parser import BytesParser
import hashlib
import json
import math
import re
from transport_collector import MAX_BODY, decode_body

MARKERS={'static_text':'SYNTHETIC-STATIC-LABEL','plain_input':'SYNTHETIC-PUBLIC-INPUT',
         'secure_input':'SYNTHETIC-SECURE-INPUT','web_input':'SYNTHETIC-WEB-INPUT','web_secure':'SYNTHETIC-WEB-SECRET'}
ID=re.compile(r'[a-fA-F0-9-]{16,64}')
RESOURCE_ID=re.compile(r'[a-fA-F0-9]{16,128}(?:\.svg)?')


def unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate JSON key')
        result[key]=value
    return result


def parse_json(data):
    return json.loads(data, object_pairs_hook=unique_object,
                      parse_constant=lambda value:(_ for _ in ()).throw(ValueError('Nonfinite JSON number')))


def multipart(data, content_type):
    if len(data)>MAX_BODY or len(content_type)>256 or '\r' in content_type or '\n' in content_type:
        raise ValueError('Invalid multipart body')
    message=BytesParser(policy=policy.default).parsebytes(('Content-Type: '+content_type+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+data)
    if message.get_content_type()!='multipart/form-data' or not message.is_multipart() or message.defects:
        raise ValueError('Invalid multipart body')
    result=[]
    for part in message.iter_parts():
        if len(result)>=128 or part.is_multipart() or part.defects:raise ValueError('Invalid multipart parts')
        name=part.get_param('name',header='content-disposition')
        payload=part.get_payload(decode=True)
        if not isinstance(payload,bytes):raise ValueError('Invalid multipart payload')
        result.append((name,part.get_filename(),payload))
    return result


def text_kind(text):
    for key,marker in MARKERS.items():
        if text==marker:return key
    if text=='***':return 'fixed_mask'
    if text=='x'*len(MARKERS['static_text']):return 'static_mask'
    return 'other'


def safe_wireframe(frame):
    if not isinstance(frame,dict) or type(frame.get('id')) is not int or abs(frame['id'])>=2**63:
        raise ValueError('Invalid wireframe identity')
    result={'id':frame['id']}
    kind=frame.get('type')
    if kind in ('shape','text','image','placeholder','webview'):result['type']=kind
    for key in ('x','y','width','height'):
        if key in frame:
            value=frame[key]
            if type(value) not in (int,float) or not math.isfinite(value) or abs(value)>100000:
                raise ValueError('Invalid wireframe geometry')
            result[key]=value
    if 'text' in frame:
        if not isinstance(frame['text'],str):raise ValueError('Invalid text wireframe')
        result['text_kind']=text_kind(frame['text'])
    if 'resourceId' in frame:
        value=frame['resourceId']
        result['resource_id']=value if isinstance(value,str) and RESOURCE_ID.fullmatch(value) else None
    return result


def segment_evidence(data, fields):
    decoded=decode_body(data,'deflate');segment=parse_json(decoded)
    if not isinstance(segment,dict):raise ValueError('Invalid segment')
    view=segment.get('view',{}).get('id');session=segment.get('session',{}).get('id')
    if not isinstance(view,str) or not ID.fullmatch(view) or not isinstance(session,str) or not ID.fullmatch(session):
        raise ValueError('Invalid segment identity')
    records=segment.get('records')
    if not isinstance(records,list) or not 1<=len(records)<=20000:raise ValueError('Invalid segment records')
    safe=[];types=Counter();marker_counts=Counter();wireframe_count=0
    # Scan all values for known plaintext markers, but persist no unknown content.
    stack=[segment];visited=0
    while stack:
        value=stack.pop();visited+=1
        if visited>300000:raise ValueError('Oversized segment structure')
        if isinstance(value,dict):stack.extend(value.values())
        elif isinstance(value,list):stack.extend(value)
        elif isinstance(value,str):
            for key,marker in MARKERS.items():marker_counts[key]+=value.count(marker)
    for record in records:
        if not isinstance(record,dict) or type(record.get('type')) is not int or type(record.get('timestamp')) is not int:
            raise ValueError('Invalid record')
        kind=record['type'];types[kind]+=1
        item={'type':kind,'timestamp_ms':record['timestamp']}
        if kind==10:
            frames=record.get('data',{}).get('wireframes', record.get('wireframes'))
            if not isinstance(frames,list):raise ValueError('Missing full snapshot wireframes')
            item['wireframes']=[safe_wireframe(f) for f in frames];wireframe_count+=len(frames)
        elif kind==11:
            changes=record.get('data',{})
            if not isinstance(changes,dict):raise ValueError('Invalid incremental record')
            item['source']=changes.get('source') if type(changes.get('source')) is int else None
            if item['source']==0:
                item['adds']=[safe_wireframe(f['wireframe']) for f in changes.get('adds',[]) if isinstance(f,dict) and isinstance(f.get('wireframe'),dict)]
                item['updates']=[safe_wireframe(f) for f in changes.get('updates',[])]
                item['removes']=[f['id'] for f in changes.get('removes',[]) if isinstance(f,dict) and type(f.get('id')) is int]
                wireframe_count+=len(item['adds'])+len(item['updates'])
        if wireframe_count>50000:raise ValueError('Oversized wireframes')
        safe.append(item)
    times=[r['timestamp_ms'] for r in safe]
    expected={'view_id':view,'session_id':session,'records_count':str(len(records)),
              'start':str(min(times)),'end':str(max(times))}
    if any(fields.get(key)!=value for key,value in expected.items()):raise ValueError('Segment metadata mismatch')
    return {'kind':'synthetic_replay_segment','view_id':view,'session_id':session,'records_count':len(records),
            'start_ms':min(times),'end_ms':max(times),'record_types':dict(types),'records':safe,
            'plaintext_marker_counts':dict(marker_counts),'decoded_bytes':len(decoded),
            'segment_sha256':hashlib.sha256(decoded).hexdigest()}


def replay_evidence(endpoint, body, content_type):
    if endpoint=='/v1/check/rum/replay_assets':
        document=parse_json(body);files=document.get('files') if isinstance(document,dict) else None
        if not isinstance(files,list) or not 1<=len(files)<=128 or any(not isinstance(f,str) or not RESOURCE_ID.fullmatch(f) for f in files):
            raise ValueError('Invalid resource check')
        return {'kind':'synthetic_replay_asset_check','resource_ids':files},json.dumps({'content':{f:False for f in files}}).encode()
    parts=multipart(body,content_type)
    if endpoint=='/v1/write/rum/replay':
        segments=[p[2] for p in parts if p[0]=='segment']
        if len(segments)!=1:raise ValueError('Expected one segment')
        fields={}
        for key,filename,data in parts:
            if key in ('view_id','session_id','records_count','start','end'):
                if key in fields:raise ValueError('Duplicate segment metadata')
                fields[key]=data.decode('utf-8')
        return segment_evidence(segments[0],fields),b'{"code":200}'
    assets=[]
    for name,filename,data in parts:
        if name=='files':
            if not isinstance(filename,str) or not RESOURCE_ID.fullmatch(filename):raise ValueError('Invalid resource identifier')
            assets.append({'resource_id':filename,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
    if not assets:raise ValueError('Missing resource files')
    return {'kind':'synthetic_replay_assets','assets':assets},b'{"code":200}'
