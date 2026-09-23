#!/usr/bin/env python3
"""Reconcile synthetic iOS RUM uploads with actual HTTP trace propagation.

Two isolated cases exercise Trace/RUM linking enabled and disabled. This is
loopback transport evidence, not Guance backend or physical-device acceptance.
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
from transport_collector import TransportCollector


def valid_trace(value):
    return isinstance(value, str) and value.isascii() and value.isdecimal() and 0 < int(value) < 2**64


def assess(run, summary, native_events, receipts, link_enabled):
    run_id = run['run_id']; reasons = []
    rows = [r for r in receipts if run['start_time_ms'] <= r['time_ms'] <= summary['end_time_ms']]
    if summary.get('status') != 'completed' or any(r['status'] == 'failed' for r in native_events):
        reasons.append('Native probe did not complete successfully')
    if run.get('network_probe_mode') != 'rum_trace' or run.get('probe_count') != 3:
        reasons.append('Not the expected three-resource RUM probe')
    effective = run.get('effective_config', {})
    if effective.get('FTTraceConfig', {}).get('enableLinkRumData') is not link_enabled:
        reasons.append('Effective Trace/RUM link configuration differs from the case')
    if effective.get('FTSDKConfig', {}).get('autoSync') is not False:
        reasons.append('Expected manual flush configuration')
    uploads = [r for r in rows if r['kind'] == 'synthetic_rum_receipt']
    if not uploads or any(r.get('parse_status') != 'parsed' or r['response_status'] != 200 or not r['response_sent'] for r in uploads):
        reasons.append('RUM upload receipt missing or invalid')
    flushes = [r['time_ms'] for r in native_events if r['case_id'] == 'rum.manual_flush_invoked']
    if len(flushes) != 1 or any(r['time_ms'] < flushes[0] for r in uploads):
        reasons.append('RUM uploads lack the expected explicit flush boundary')
    events = [e for r in uploads if r.get('response_sent') and r['response_status'] == 200 for e in r.get('events', []) if e['run_id'] == run_id]
    http = [r for r in rows if r['kind'] == 'synthetic_rum_workload' and r['run_id'] == run_id]
    if Counter(r['probe_index'] for r in http) != Counter({1:1, 2:1, 3:1}):
        reasons.append('Expected exactly three distinct workload HTTP receipts')
    native_http = {r['details']['probe_index']: r['details'] for r in native_events if r['case_id'].startswith('rum.http.')}
    linked = []
    for index in (1, 2, 3):
        current = [e for e in events if e['probe_index'] == index]
        resources = [e for e in current if e['measurement'] == 'resource']
        views = [e for e in current if e['measurement'] == 'view']
        actions = [e for e in current if e['measurement'] == 'action']
        errors = [e for e in current if e['measurement'] == 'error']
        workload = [r for r in http if r['probe_index'] == index]
        if len(resources) != 1 or len(workload) != 1 or index not in native_http:
            reasons.append(f'Probe {index}: missing or duplicate Resource/HTTP/native evidence'); continue
        resource, request, native = resources[0], workload[0], native_http[index]
        if resource.get('resource_id') != f'{run_id}-r{index}' or native.get('resource_id') != resource['resource_id']:
            reasons.append(f'Probe {index}: Resource ID mismatch')
        if request.get('response_status') != 200 or not request.get('response_sent') or request.get('response_bytes') != 512:
            reasons.append(f'Probe {index}: workload response failed')
        if resource.get('resource_status') != 200 or resource.get('resource_size') != 512:
            reasons.append(f'Probe {index}: RUM HTTP status/response size mismatch')
        for key in ('trace_id', 'span_id'):
            if not valid_trace(request.get(key)) or request.get(key) != native.get(key):
                reasons.append(f'Probe {index}: native header and received {key} mismatch')
            if link_enabled and resource.get(key) != request.get(key):
                reasons.append(f'Probe {index}: Resource {key} does not match HTTP header')
            if not link_enabled and (resource.get(key + '_present') or resource.get(key) is not None):
                reasons.append(f'Probe {index}: Resource unexpectedly retains {key} with linking disabled')
        if len(actions) != 1 or len(errors) != (1 if index == 3 else 0):
            reasons.append(f'Probe {index}: expected one Action and only probe 3 has a nonfatal Error')
        session, view = resource.get('session_id'), resource.get('view_id')
        if not session or not view or not views or any(e.get('session_id') != session or e.get('view_id') != view for e in current):
            reasons.append(f'Probe {index}: View/Action/Resource/Error session or view association mismatch')
        final_views = [e for e in views if e.get('is_active') is False]
        if not final_views or max(e.get('view_resource_count', 0) for e in final_views) != 1 or max(e.get('view_action_count', 0) for e in final_views) != 1:
            reasons.append(f'Probe {index}: completed View counters do not match generated resources/actions')
        linked.append({'probe_index':index, 'resource_id':resource.get('resource_id'), 'view_id':view, 'session_id':session,
                       'http_trace_id':request.get('trace_id'), 'http_span_id':request.get('span_id'),
                       'rum_trace_id':resource.get('trace_id'), 'rum_span_id':resource.get('span_id'),
                       'action_count':len(actions), 'error_count':len(errors), 'view_update_count':len(views)})
    if len({row['view_id'] for row in linked}) != 3 or len({row['session_id'] for row in linked}) != 1:
        reasons.append('Expected three distinct views in one RUM session')
    return {'run_id':run_id, 'status':'failed' if reasons else 'passed', 'link_enabled':link_enabled,
            'reasons':reasons, 'linked_resources':linked, 'received_measurements':dict(Counter(e['measurement'] for e in events)),
            'native_status':summary.get('status'), 'backend_ingestion':'unverified'}


def write_report(directory, cases, error=None):
    result = {'schema_version':1, 'platform':'ios', 'scope':'Synthetic RUM/Trace loopback association evidence',
              'status':'passed' if len(cases)==2 and all(c['status']=='passed' for c in cases) and not error else 'failed',
              'cases':cases, 'error':error, 'acceptance_status':'pending', 'performance_eligible':False,
              'limitations':['Public manual RUM and trace-header APIs only; automatic instrumentation is not exercised.',
                             'Only synthetic IDs and event counts are retained; no bodies, credentials, user identifiers or complete URLs are stored.',
                             'Local HTTP receipts and uploaded RUM association do not prove Guance ingestion, device performance or Replay correctness.']}
    (directory/'rum-transport-summary.json').write_text(json.dumps(result,indent=2)+'\n')
    escape=lambda value:html.escape(str(value))
    content=[]
    for case in cases:
        rows=''.join('<tr>'+''.join('<td>'+escape(value)+'</td>' for value in (
            r['probe_index'],r['view_id'],r['http_trace_id'],r['rum_trace_id'] or 'absent',r['http_span_id'],r['rum_span_id'] or 'absent',r['action_count'],r['error_count']))+'</tr>' for r in case['linked_resources'])
        content.append(f'<h2>Link enabled: {case["link_enabled"]} · {case["status"]}</h2><p>{escape("; ".join(case["reasons"]) or "Three distinct views share one session; IDs, counters and headers reconciled.")}</p><div class="scroll"><table><tr><th>Probe</th><th>View ID</th><th>HTTP Trace</th><th>RUM Trace</th><th>HTTP Span</th><th>RUM Span</th><th>Actions</th><th>Errors</th></tr>{rows}</table></div><p><a href="{escape(case["run_dir"])}/report.html">Native probe report</a></p>')
    (directory/'report.html').write_text(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>iOS RUM / Trace association</title><style>body{{font:15px system-ui;max-width:1400px;margin:32px auto;padding:0 20px;color:#1c283c}}table{{width:100%;border-collapse:collapse;min-width:1050px}}td,th{{border:1px solid #ddd;padding:10px;vertical-align:top;white-space:nowrap}}td{{font-size:13px;font-variant-numeric:tabular-nums}}td:nth-child(2){{font-family:ui-monospace,monospace}}th{{background:#eaf0fa}}.scroll{{overflow:auto}}.notice{{padding:16px;background:#fff6df}}</style><h1>iOS RUM / Trace association</h1><p>Functional checks: <strong>{result['status']}</strong></p><p class="notice">Physical-device acceptance and backend ingestion remain pending. Trace headers alone are not association evidence.</p>{''.join(content)}<h2>Scope</h2><ul>{''.join('<li>'+escape(s)+'</li>' for s in result['limitations'])}</ul><p><a href="rum-transport-summary.json">Full reconciliation JSON</a> · <a href="receipts.jsonl">Collector evidence</a></p><p>{escape(error or '')}</p></html>''')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device',default='booted')
    parser.add_argument('--app',type=Path,default=ROOT/'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app')
    parser.add_argument('--output',type=Path,default=ROOT/'perf-results/ios-rum-transport')
    args=parser.parse_args()
    directory=(args.output/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])).resolve()
    (directory/'profiles').mkdir(parents=True)
    collector=TransportCollector(directory/'receipts.jsonl',allow_rum=True).start()
    cases=[];error=None
    try:
        for enabled in (True,False):
            name='link_enabled' if enabled else 'link_disabled'
            profile=json.loads((ROOT/'ios/configs/native-rum-network.json').read_text())
            profile['sdk_config']['FTTraceConfig']['enableLinkRumData']=enabled
            path=directory/'profiles'/(name+'.json');path.write_text(json.dumps(profile,indent=2)+'\n')
            env={k:v for k,v in os.environ.items() if not k.startswith(('FT_PERF_','SIMCTL_CHILD_FT_PERF_'))}
            env.update(FT_PERF_DATAKIT_URL=collector.url,FT_PERF_HTTP_URL=collector.url)
            command=[sys.executable,str(ROOT/'ios/tools/run.py'),'--target','simulator','--network-probe','--fresh-install','--device',args.device,
                     '--app',str(args.app.resolve()),'--profile',str(path),'--output',str(directory/'runs')]
            print(f'{name}: running three-view RUM probe',flush=True)
            with (directory/(name+'.log')).open('w+') as stream:
                completed=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=120);stream.seek(0)
                if completed.returncode:raise RuntimeError('Simulator probe failed; inspect native case log')
                launch=json.load(stream)
            p=Path(launch['run_dir']);run=json.loads((p/'run.json').read_text());summary=json.loads((p/'summary.json').read_text())
            native=[json.loads(s) for s in (p/'compatibility.jsonl').read_text().splitlines()]
            case=assess(run,summary,native,collector.snapshot(),enabled);case.update(name=name,run_dir=str(p.relative_to(directory)))
            cases.append(case);write_report(directory,cases)
            print(f'{name}: {case["status"]} · {len(case["linked_resources"])} resources reconciled',flush=True)
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.TimeoutExpired):
        error='RUM transport suite interrupted; inspect native case logs and partial artifacts'
    finally:
        collector.close()
    result=write_report(directory,cases,error)
    print(json.dumps({'status':result['status'],'directory':str(directory),'acceptance_status':'pending'}),flush=True)
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    sys.exit(main())
