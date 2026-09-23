#!/usr/bin/env python3
"""Verify native Replay privacy with actual loopback segments and image uploads.

Synthetic fixtures only. No full web recorder, backend or physical G1 assertion.
"""
import argparse
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from run_ui_transport_suite import ROOT, assess as assess_ui
sys.path.insert(0,str(ROOT/'tools/perf'))
from transport_collector import TransportCollector

CASES=(
    ('replay_off',False,'FTTextAndInputPrivacyLevelMaskAll','FTImagePrivacyLevelMaskAll'),
    ('mask_all',True,'FTTextAndInputPrivacyLevelMaskAll','FTImagePrivacyLevelMaskAll'),
    ('mask_inputs',True,'FTTextAndInputPrivacyLevelMaskAllInputs','FTImagePrivacyLevelMaskNonBundledOnly'),
    ('mask_sensitive',True,'FTTextAndInputPrivacyLevelMaskSensitiveInputs','FTImagePrivacyLevelMaskNone'),
)


def inside(frame, rect):
    if not all(k in frame for k in ('x','y','width','height')):return False
    x=frame['x']+frame['width']/2;y=frame['y']+frame['height']/2
    return frame['width']>0 and frame['height']>0 and rect['x']<=x<=rect['x']+rect['width'] and rect['y']<=y<=rect['y']+rect['height']


def snapshots(segments):
    records=sorted((r for segment in segments for r in segment['records']),key=lambda r:r['timestamp_ms'])
    state={};initialized=False
    for record in records:
        if record['type']==10:
            state={f['id']:dict(f) for f in record['wireframes']};initialized=True
        elif record['type']==11 and record.get('source')==0 and initialized:
            for key in record.get('removes',[]):state.pop(key,None)
            for frame in record.get('adds',[]):state[frame['id']]=dict(frame)
            for frame in record.get('updates',[]):
                if frame['id'] not in state:raise ValueError('Incremental update has no preceding wireframe')
                state[frame['id']].update(frame)
        else:continue
        yield record['timestamp_ms'],[dict(frame) for frame in state.values()]


def assess(run, summary, native, receipts, case):
    name,enabled,text_privacy,image_privacy=case
    association=assess_ui(run,summary,native,receipts,True,replay_enabled=enabled)
    reasons=list(association['reasons']);views=[]
    if run.get('transport_observation_seconds') != 20:
        reasons.append('Expected the same 20-second observation window in every control')
    flushes=[e for e in native if e['case_id']=='sdk.flush']
    if len(flushes)!=1 or flushes[0].get('details',{}).get('observation_seconds')!=20 or summary['end_time_ms']-flushes[0]['start_time_ms']<19900:
        reasons.append('Native timestamps do not prove the complete 20-second observation')
    effective=run.get('effective_config',{}).get('FTSessionReplayConfig',{})
    if enabled and any(effective.get(k)!=v for k,v in [('textAndInputPrivacy',text_privacy),('imagePrivacy',image_privacy),('sampleRate',100)]):
        reasons.append('Effective Replay privacy or sampling differs from the case')
    rows=[r for r in receipts if run['start_time_ms']<=r['time_ms']<=summary['end_time_ms']]
    replay=[r for r in rows if r['kind'].startswith('synthetic_replay_')]
    if any(r.get('parse_status')!='parsed' or r['response_status']!=200 or not r['response_sent'] for r in replay):
        reasons.append('Replay receipt rejected or response not sent')
    if not enabled and replay:reasons.append('Replay-disabled control unexpectedly uploaded Replay data')
    segments=[r for r in replay if r['kind']=='synthetic_replay_segment' and r.get('parse_status')=='parsed']
    assets={a['resource_id']:a for r in replay if r['kind']=='synthetic_replay_assets' for a in r['assets']}
    checked={key for r in replay if r['kind']=='synthetic_replay_asset_check' for key in r['resource_ids']}
    if enabled:
        selected=[v for v in association['linked_views'] if v['scope']=='native']
        by_case={e['case_id']:e for e in native}
        expected_text={'static_text':'static_mask' if name=='mask_all' else 'static_text',
                       'plain_input':'plain_input' if name=='mask_sensitive' else 'fixed_mask','secure_input':'fixed_mask'}
        for segment in segments:
            forbidden=['secure_input','web_secure']
            if name!='mask_sensitive':forbidden.append('plain_input')
            if name=='mask_all':forbidden.append('static_text')
            if any(segment['plaintext_marker_counts'].get(key,0) for key in forbidden):
                reasons.append('Plaintext forbidden by the privacy policy appeared in a Replay segment')
        for index,(callback_id,next_id) in enumerate(zip(('uikit.root_appeared','uikit.push','uikit.pop'),('uikit.push','uikit.pop','uikit.tab_switch'))):
            if index>=len(selected):reasons.append('Missing native view association for privacy check');continue
            view=selected[index];callback=by_case.get(callback_id,{});end=by_case.get(next_id,{}).get('start_time_ms',0)
            geometry=callback.get('details',{}).get('fixtures',{})
            view_segments=[s for s in segments if s['view_id']==view['view_id'] and s['session_id']==view['session_id']]
            if not view_segments:reasons.append(f'{callback_id}: no Replay segment associated with native RUM view')
            observation={'view_id':view['view_id'],'view_name':view['view_name'],'lifecycle':callback_id,
                         'segment_count':len(view_segments),'matching_snapshots':0,'fixtures':{},'image_resources':[]}
            for timestamp,frames in snapshots(view_segments):
                if not callback.get('start_time_ms',0)<=timestamp<end:continue
                matches={key:[f for f in frames if f.get('type')=='text' and inside(f,rect)] for key,rect in geometry.items() if key in expected_text}
                if len(matches)!=3 or any(not group for group in matches.values()):continue
                for key,group in matches.items():
                    kinds={f.get('text_kind') for f in group}
                    if kinds!={expected_text[key]}:
                        reasons.append(f'{callback_id}: {key} recorded text differs from the privacy policy')
                    observation['fixtures'][key]=sorted(k or 'missing' for k in kinds)
                image_rect=geometry.get('generated_image')
                images=[f for f in frames if image_rect and inside(f,image_rect) and f.get('type') in ('placeholder','image')]
                expected_type='image' if name=='mask_sensitive' else 'placeholder'
                if not images:continue
                if {f['type'] for f in images}!={expected_type}:
                    reasons.append(f'{callback_id}: generated image representation differs from privacy policy')
                for frame in images:
                    if frame['type']=='image':
                        key=frame.get('resource_id')
                        if not key or key not in assets or key not in checked or assets[key]['bytes']<=0:
                            reasons.append(f'{callback_id}: visible image has no matching checked/uploaded resource')
                        elif key not in observation['image_resources']:observation['image_resources'].append(key)
                observation['fixtures']['generated_image']=expected_type
                observation['matching_snapshots']+=1
            if observation['matching_snapshots']==0:reasons.append(f'{callback_id}: no complete recorded fixture snapshot; absence is not masking evidence')
            views.append(observation)
    return {'name':name,'run_id':run['run_id'],'replay_enabled':enabled,'text_privacy':text_privacy,'image_privacy':image_privacy,
            'status':'failed' if reasons else 'passed','reasons':sorted(set(reasons)), 'association':association,
            'privacy_views':views,'segment_count':len(segments),'uploaded_asset_count':len(assets),
            'backend_ingestion':'unverified','web_replay':'not_exercised'}


def write_report(directory,cases,error=None):
    result={'schema_version':1,'scope':'Synthetic native Replay transport/privacy and RUM container association',
            'status':'passed' if len(cases)==4 and all(c['status']=='passed' for c in cases) and not error else 'failed',
            'cases':cases,'error':error,'acceptance_status':'pending','performance_eligible':False,
            'limitations':['Simulator fixtures only; no backend ingestion or physical-device performance acceptance.',
                           'Three UIKit appearances use a static label, plain/secure inputs and a generated non-bundled image; touch privacy and bundled images are not exercised.',
                           'Web RUM container/session linkage is checked. Full browser Replay recording and playback are not integrated.',
                           'No raw recording, text values, image bytes, private headers or credentials are retained. Evidence stores synthetic classifications, geometry, IDs and hashes.']}
    (directory/'replay-transport-summary.json').write_text(json.dumps(result,indent=2)+'\n')
    esc=lambda x:html.escape(str(x));content=[]
    for case in cases:
        labels={'static_mask':'Masked','fixed_mask':'Masked (fixed)','static_text':'Synthetic label visible','plain_input':'Synthetic input visible'}
        def classification(value):
            return ', '.join(labels.get(v,v) for v in value) if isinstance(value,list) else value
        rows=''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in (r['lifecycle'],r['view_id'],r['matching_snapshots'],classification(r['fixtures'].get('static_text','missing')),classification(r['fixtures'].get('plain_input','missing')),classification(r['fixtures'].get('secure_input','missing')),r['fixtures'].get('generated_image','missing')))+'</tr>' for r in case['privacy_views'])
        table=f'<div class="scroll"><table><tr><th>Appearance</th><th>View ID</th><th>Snapshots</th><th>Static text</th><th>Plain input</th><th>Secure input</th><th>Image</th></tr>{rows}</table></div>' if case['replay_enabled'] else ''
        success='Recorded fixtures and native/web association match the control.' if case['replay_enabled'] else 'RUM UI flow verified; no Replay segments or assets received during the matched observation window.'
        content.append(f'<h2>{esc(case["name"])} · {case["status"]}</h2><p>{esc(case["text_privacy"])}<br>{esc(case["image_privacy"])}</p><p>{case["segment_count"]} segments · {case["uploaded_asset_count"]} uploaded assets</p><p>{esc("; ".join(case["reasons"]) or success)}</p>{table}<p><a href="{esc(case["run_dir"])}/report.html">Native run report</a></p>')
    (directory/'report.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>iOS Replay privacy evidence</title><style>body{{font:15px system-ui;max-width:1450px;margin:32px auto;padding:0 20px;color:#1c283c}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ddd;padding:10px;white-space:nowrap;text-align:left}}td{{font-size:13px}}th{{background:#eaf0fa}}.scroll{{overflow:auto}}.notice{{background:#fff6df;padding:16px}}</style><h1>iOS Replay privacy evidence</h1><p>Functional checks: <strong>{result['status']}</strong></p><p class="notice">Physical-device G1, backend ingestion and full browser Replay remain pending.</p>{''.join(content)}<h2>Scope</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in result['limitations'])}</ul><p>{esc(error or '')}</p><p><a href="replay-transport-summary.json">Reconciliation JSON</a> · <a href="receipts.jsonl">Sanitized recording evidence</a></p></html>''')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device',default='booted');parser.add_argument('--app',type=Path,default=ROOT/'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app')
    parser.add_argument('--output',type=Path,default=ROOT/'perf-results/ios-replay-transport')
    args=parser.parse_args();directory=(args.output/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])).resolve()
    (directory/'profiles').mkdir(parents=True);collector=TransportCollector(directory/'receipts.jsonl',allow_ui=True,allow_replay=True).start()
    cases=[];error=None
    try:
        for settings in CASES:
            name,enabled,text_privacy,image_privacy=settings
            profile=json.loads((ROOT/'ios/configs/native-compatibility.json').read_text())
            profile['modules']={'rum':True,'log':False,'trace':False,'replay':enabled}
            profile['sdk_config']['FTSDKConfig']['autoSync']=False
            profile['sdk_config']['FTRumConfig']['enableTraceUserAction']=False
            profile['sdk_config']['FTSessionReplayConfig'].update(textAndInputPrivacy=text_privacy,imagePrivacy=image_privacy)
            path=directory/'profiles'/(name+'.json');path.write_text(json.dumps(profile,indent=2)+'\n')
            env={k:v for k,v in os.environ.items() if not k.startswith(('FT_PERF_','SIMCTL_CHILD_FT_PERF_'))};env['FT_PERF_DATAKIT_URL']=collector.url
            command=[sys.executable,str(ROOT/'ios/tools/run.py'),'--target','simulator','--compatibility','--fresh-install','--device',args.device,'--app',str(args.app.resolve()),'--profile',str(path),'--output',str(directory/'runs')]
            print(f'{name}: capturing actual Replay transport',flush=True)
            with (directory/(name+'.log')).open('w+') as stream:
                completed=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=120);stream.seek(0)
                if completed.returncode:raise RuntimeError('Native probe failed')
                launch=json.load(stream)
            p=Path(launch['run_dir']);run=json.loads((p/'run.json').read_text());summary=json.loads((p/'summary.json').read_text());native=[json.loads(s) for s in (p/'compatibility.jsonl').read_text().splitlines()]
            case=assess(run,summary,native,collector.snapshot(),settings);case['run_dir']=str(p.relative_to(directory));cases.append(case);write_report(directory,cases)
            print(f'{name}: {case["status"]} · {case["segment_count"]} segments',flush=True)
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.TimeoutExpired):
        error='Replay suite interrupted; inspect native case logs and partial sanitized artifacts'
    finally:collector.close()
    result=write_report(directory,cases,error);print(json.dumps({'status':result['status'],'directory':str(directory),'acceptance_status':'pending'}),flush=True)
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':sys.exit(main())
