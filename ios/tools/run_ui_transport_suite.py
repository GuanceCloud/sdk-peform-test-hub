#!/usr/bin/env python3
"""Reconcile automatic UIKit tracking and synthetic WKWebView bridge uploads.

This loopback suite is functional evidence only, with Replay disabled. It does
not run the browser SDK or prove backend ingestion, Replay privacy or iOS G1.
"""
from collections import Counter
import argparse
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from transport_collector import TransportCollector, UI_NATIVE_NAMES, UI_WEB_NAMES

LIFECYCLE = ('uikit.root_appeared', 'uikit.push', 'uikit.pop', 'uikit.tab_switch',
             'webview.first_document', 'webview.first_document.bridge',
             'webview.second_document', 'webview.second_document.bridge', 'uikit.dismiss', 'sdk.flush')


def assess(run, summary, native_events, receipts, automatic, replay_enabled=False):
    run_id = run['run_id']; reasons = []
    if summary.get('status') != 'completed' or any(e['status'] == 'failed' for e in native_events):
        reasons.append('Native UI probe did not complete successfully')
    effective = run.get('effective_config', {})
    if effective.get('FTRumConfig', {}).get('enableTraceUserView') is not automatic:
        reasons.append('Effective automatic view tracking differs from the case')
    if effective.get('FTSDKConfig', {}).get('autoSync') is not False:
        reasons.append('Expected explicit flush configuration')
    if effective.get('module_enabled') != {'rum':True, 'log':False, 'trace':False, 'replay':replay_enabled}:
        reasons.append('Effective module configuration differs from this case')
    lifecycle = [e for e in native_events if e['case_id'] in LIFECYCLE]
    if [e['case_id'] for e in lifecycle] != list(LIFECYCLE) or any(e['status'] != 'passed' for e in lifecycle):
        reasons.append('Lifecycle, document loads, dismissal and flush sequence incomplete')
    rows = [r for r in receipts if run['start_time_ms'] <= r['time_ms'] <= summary['end_time_ms']]
    uploads = [r for r in rows if r['kind'] == 'synthetic_rum_receipt']
    if not uploads or any(r.get('parse_status') != 'parsed' or r['response_status'] != 200 or not r['response_sent'] for r in uploads):
        reasons.append('Missing or rejected RUM upload')
    flush = [e['start_time_ms'] for e in native_events if e['case_id'] == 'sdk.flush']
    if len(flush) != 1 or any(r['time_ms'] < flush[0] for r in uploads):
        reasons.append('Uploads lack the explicit flush boundary')
    events = [e for r in uploads if r['response_status'] == 200 and r['response_sent']
              for e in r.get('ui_events', []) if e['run_id'] == run_id]
    sessions = {e.get('session_id') for e in events}
    if len(sessions) != 1 or None in sessions:
        reasons.append('Expected one valid RUM session shared by all native and web views')
    if any(not e.get('view_id') for e in events):
        reasons.append('Missing valid view identity')
    # Native view updates legitimately repeat an identity. Collapse updates by ID
    # while retaining the earliest timestamp for ordering and all terminal states.
    groups = {}
    for event in events:
        if event['view_name'] in UI_NATIVE_NAMES:
            groups.setdefault(event.get('view_id'), []).append(event)
    ordered = sorted(groups.values(), key=lambda group:min(e['timestamp_ns'] for e in group))
    names = [group[0]['view_name'] for group in ordered]
    expected = ['PerfCompatibilityHome', 'PerfCompatibilityDetail', 'PerfCompatibilityHome', 'PerfCompatibilityWeb'] if automatic else ['compatibility_ui']
    if names != expected:
        reasons.append('Uploaded native view sequence differs from the UI tracking control')
    linked = []
    for group in ordered:
        first = min(group, key=lambda e:e['timestamp_ns'])
        if len({e['view_name'] for e in group}) != 1 or not any(e.get('is_active') is False for e in group):
            reasons.append('Native view identity changed name or lacks an inactive final update')
        if any(e.get('is_web_view') is True for e in group):
            reasons.append('Native view incorrectly marked as web')
        linked.append({'view_name':first['view_name'], 'view_id':first.get('view_id'),
                       'session_id':first.get('session_id'), 'timestamp_ns':first['timestamp_ns'], 'update_count':len(group), 'scope':'native'})
    if automatic and len(ordered) == 4 and len(lifecycle) == len(LIFECYCLE):
        # SDK starts views in viewDidAppear swizzling; allow animation scheduling
        # while requiring every distinct view start near its matching callback.
        for group, callback in zip(ordered, lifecycle[:4]):
            start_ms = min(e['timestamp_ns'] for e in group) / 1_000_000
            if abs(start_ms - callback['start_time_ms']) > 1000:
                reasons.append('Automatic view start does not align with its lifecycle callback')
    for name in UI_WEB_NAMES:
        web = [e for e in events if e['view_name'] == name]
        bridge = [e for e in native_events if e['case_id'] == name + '.bridge']
        if len(web) != 1 or len(bridge) != 1:
            reasons.append(f'{name}: expected one uploaded event and one bridge invocation'); continue
        event = web[0]
        if event.get('view_id') != bridge[0].get('details', {}).get('web_view_id'):
            reasons.append(f'{name}: uploaded web ID differs from the bridge fixture')
        if event.get('is_web_view') is not True or event.get('is_active') is not False:
            reasons.append(f'{name}: native bridge web/inactive flags missing')
        referrer = 'PerfCompatibilityWeb' if automatic else 'compatibility_ui'
        if event.get('view_referrer') != referrer:
            reasons.append(f'{name}: web referrer differs from the native container page')
        if replay_enabled:
            containers = [e['view_id'] for e in linked if e['scope'] == 'native' and e['view_name'] == referrer]
            if len(containers) != 1 or event.get('container_view_id') != containers[0]:
                reasons.append(f'{name}: Replay container view ID differs from the native page')
        linked.append({**event, 'scope':'web', 'update_count':1})
    if len({e.get('view_id') for e in linked}) != len(linked):
        reasons.append('Native and web views must have distinct identities')
    return {'run_id':run_id, 'automatic_view_tracking':automatic, 'status':'failed' if reasons else 'passed',
            'reasons':reasons, 'linked_views':linked, 'received_views':dict(Counter(e['view_name'] for e in events)),
            'backend_ingestion':'unverified', 'replay_container_link':'checked' if replay_enabled else 'not_exercised_replay_disabled'}


def write_report(directory, cases, error=None):
    result = {'schema_version':1, 'platform':'ios', 'scope':'UIKit and synthetic WKWebView RUM loopback association',
              'status':'passed' if len(cases)==2 and all(c['status']=='passed' for c in cases) and not error else 'failed',
              'cases':cases, 'error':error, 'acceptance_status':'pending', 'performance_eligible':False,
              'limitations':['WKWebView uses the pinned native SDK sample bridge protocol, not the full browser SDK.',
                             'Replay is disabled. Web session and referrer are checked; Replay container IDs and privacy are not exercised.',
                             'Loopback receipts do not prove backend ingestion or physical-device performance acceptance.']}
    (directory/'ui-transport-summary.json').write_text(json.dumps(result, indent=2)+'\n')
    esc=lambda value:html.escape(str(value))
    content=[]
    for case in cases:
        rows=''.join('<tr>'+''.join('<td>'+esc(value)+'</td>' for value in (r['scope'],r['view_name'],r['view_id'],r['session_id'],r.get('view_referrer') or '—',r['update_count']))+'</tr>' for r in case['linked_views'])
        content.append(f'<h2>Automatic tracking: {case["automatic_view_tracking"]} · {case["status"]}</h2><p>{esc("; ".join(case["reasons"]) or "Native lifecycle sequence, web IDs, session and referrer reconciled.")}</p><div class="scroll"><table><tr><th>Scope</th><th>Page</th><th>View ID</th><th>Session ID</th><th>Referrer</th><th>Updates</th></tr>{rows}</table></div><p><a href="{esc(case["run_dir"])}/report.html">Native lifecycle report</a></p>')
    (directory/'report.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>iOS UIKit / WKWebView association</title><style>body{{font:15px system-ui;max-width:1450px;margin:32px auto;padding:0 20px;color:#1c283c}}table{{width:100%;border-collapse:collapse}}th,td{{border:1px solid #ddd;padding:10px;white-space:nowrap;text-align:left}}td{{font-size:13px}}th{{background:#eaf0fa}}.scroll{{overflow:auto}}.notice{{padding:16px;background:#fff6df}}</style><h1>iOS UIKit / WKWebView association</h1><p>Functional checks: <strong>{result['status']}</strong></p><p class="notice">Physical-device acceptance, backend ingestion and Replay privacy remain pending.</p>{''.join(content)}<h2>Scope</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in result['limitations'])}</ul><p><a href="ui-transport-summary.json">Reconciliation JSON</a> · <a href="receipts.jsonl">Collector evidence</a></p><p>{esc(error or '')}</p></html>''')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', default='booted')
    parser.add_argument('--app', type=Path, default=ROOT/'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app')
    parser.add_argument('--output', type=Path, default=ROOT/'perf-results/ios-ui-transport')
    args=parser.parse_args()
    directory=(args.output/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])).resolve()
    (directory/'profiles').mkdir(parents=True)
    collector=TransportCollector(directory/'receipts.jsonl', allow_ui=True).start()
    cases=[];error=None
    try:
        for automatic in (True, False):
            name='automatic_views' if automatic else 'manual_view_control'
            profile=json.loads((ROOT/'ios/configs/native-compatibility.json').read_text())
            profile['modules']={'rum':True, 'log':False, 'trace':False, 'replay':False}
            profile['sdk_config']['FTSDKConfig']['autoSync']=False
            profile['sdk_config']['FTRumConfig'].update(enableTraceUserView=automatic, enableTraceUserAction=False)
            path=directory/'profiles'/(name+'.json');path.write_text(json.dumps(profile,indent=2)+'\n')
            env={k:v for k,v in os.environ.items() if not k.startswith(('FT_PERF_','SIMCTL_CHILD_FT_PERF_'))}
            env['FT_PERF_DATAKIT_URL']=collector.url
            command=[sys.executable,str(ROOT/'ios/tools/run.py'),'--target','simulator','--compatibility','--fresh-install','--device',args.device,
                     '--app',str(args.app.resolve()),'--profile',str(path),'--output',str(directory/'runs')]
            print(f'{name}: running UIKit navigation and two WebView documents',flush=True)
            with (directory/(name+'.log')).open('w+') as stream:
                completed=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=120);stream.seek(0)
                if completed.returncode:raise RuntimeError('Simulator probe failed; inspect native case log')
                launch=json.load(stream)
            p=Path(launch['run_dir']);run=json.loads((p/'run.json').read_text());summary=json.loads((p/'summary.json').read_text())
            native=[json.loads(s) for s in (p/'compatibility.jsonl').read_text().splitlines()]
            case=assess(run,summary,native,collector.snapshot(),automatic);case.update(name=name,run_dir=str(p.relative_to(directory)))
            cases.append(case);write_report(directory,cases)
            print(f'{name}: {case["status"]} · {len(case["linked_views"])} distinct views',flush=True)
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.TimeoutExpired):
        error='UI transport suite interrupted; inspect native case logs and partial artifacts'
    finally:
        collector.close()
    result=write_report(directory,cases,error)
    print(json.dumps({'status':result['status'],'directory':str(directory),'acceptance_status':'pending'}),flush=True)
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    sys.exit(main())
