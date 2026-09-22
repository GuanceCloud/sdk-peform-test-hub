#!/usr/bin/env python3
"""Run isolated, synthetic iOS Log transport probes against a loopback collector.

Exercises automatic/manual sync, compression and a connection-reset/relaunch
recovery. Never uses inherited FT_PERF credentials or claims backend ingestion.
"""
import argparse
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from transport_collector import TransportCollector, reconcile

CASES = (
    ('manual_identity', False, False, 10, 0, 'accept', True),
    ('manual_deflate', False, True, 5, 200, 'accept', True),
    ('automatic', True, True, 10, 0, 'accept', True),
    ('connection_reset', False, True, 5, 200, 'drop', True),
    ('recovery_after_relaunch', False, True, 5, 200, 'accept', False),
)


def assess(run, summary, events, rows, mode, case_started):
    run_id = run['run_id']; result = reconcile(rows, run_id, run['probe_count'])
    reasons = []
    if summary.get('status') != 'completed':
        reasons.append('Native observation did not complete')
    if any(row['status'] == 'failed' for row in events):
        reasons.append('Native compatibility failure')
    if any(row.get('parse_status') != 'parsed' for row in rows if row['time_ms'] >= case_started):
        reasons.append('Collector could not parse a request')
    automatic = run['network_probe_mode'] == 'automatic'
    flushes = [row['time_ms'] for row in events if row['case_id'] == 'network.manual_flush_invoked']
    generated = [row for row in events if row['case_id'] == 'network.probes_generated']
    if len(generated) != 1 or generated[0]['details'].get('probe_count') != run['probe_count']:
        reasons.append('Synthetic generation evidence missing')
    if automatic:
        if flushes:
            reasons.append('Automatic case unexpectedly invoked manual flush')
    else:
        if len(flushes) != 1:
            reasons.append('Expected one explicit flush boundary')
        elif generated and flushes[0] - generated[0]['time_ms'] < 2900:
            reasons.append('Insufficient pre-flush observation window')
        elif any(case_started <= row['time_ms'] < flushes[0] and row['markers'] for row in rows):
            reasons.append('Probe uploaded before manual flush despite autoSync=false')
    if mode == 'drop':
        if result['received_unique_count'] or not result['dropped_unique_count']:
            reasons.append('Connection-reset case lacked a dropped request or unexpectedly sent success')
    elif result['missing_indices'] or result['unexpected_indices'] or result['duplicate_indices']:
        reasons.append('Missing, unexpected or duplicate acknowledged probe markers')
    accepted = [row for row in result['receipts'] if row['response_sent']]
    if any(row['time_ms'] > summary.get('end_time_ms', 0) for row in accepted):
        reasons.append('Receipt occurred outside the native observation window')
    base = run['effective_config']['FTSDKConfig']
    if any(row['count'] > base['syncPageSize'] for row in result['receipts']):
        reasons.append('Observed marker batch exceeded configured syncPageSize')
    if not base['compressIntakeRequests'] and any(row['encoding'] != 'identity' for row in result['receipts']):
        reasons.append('Compressed request observed while compression disabled')
    # Compression may legitimately fall back for tiny inputs; this fixture is large enough to exercise it.
    if base['compressIntakeRequests'] and not any(row['encoding'] == 'deflate' for row in result['receipts']):
        reasons.append('Configured compression was not exercised by this probe')
    timestamps = sorted(row['time_ms'] for row in accepted)
    gaps = [b-a for a, b in zip(timestamps, timestamps[1:])]
    observations = []
    if base['syncSleepTime'] > 0 and gaps and min(gaps) < base['syncSleepTime']:
        observations.append('Observed Log request spacing is below configured syncSleepTime; getter mapping does not verify timing behavior. Review the pinned SDK upload-pass behavior.')
    return {**result, 'status': 'failed' if reasons else 'passed', 'reasons': reasons,
            'native_status': summary.get('status'), 'manual_flush_times_ms': flushes,
            'effective_sync': {key: base[key] for key in ('autoSync', 'syncPageSize', 'syncSleepTime', 'compressIntakeRequests')},
            'observed_inter_request_gaps_ms': gaps, 'observations': observations,
            'sync_sleep_timing_validation': 'review_required' if observations else 'not_established_by_this_probe',
            'snapshot_scope': 'Receipts available when this case finished; later recovery is reported separately'}


def write_report(directory, cases, error=None):
    failed = error or any(case['status'] != 'passed' for case in cases) or len(cases) != len(CASES)
    result = {'schema_version': 1, 'platform': 'ios', 'scope': 'Synthetic Log-only local transport evidence',
              'status': 'failed' if failed else 'passed', 'performance_eligible': False, 'acceptance_status': 'pending',
              'backend_ingestion': 'unverified', 'radio_offline_behavior': 'unverified', 'cases': cases, 'error': error,
              'limitations': ['Local 200 means the collector sent a response, not Guance ingestion or proof of SDK acknowledgement.',
                  'Connection reset affects only this test collector; airplane mode, device network transitions, RUM and Replay uploads are not tested.',
                  'A preserved-installation relaunch tests retention across normal SDK shutdown and process replacement; crash persistence is separate.',
                  'Collector output stores synthetic marker IDs and sizes only; request bodies, URLs and credentials are not persisted.']}
    (directory / 'transport-summary.json').write_text(json.dumps(result, indent=2) + '\n')
    escape = lambda value: html.escape(str(value))
    rows = ''.join('<tr>' + ''.join(f'<td>{escape(value)}</td>' for value in (
        case['name'].replace('_', ' '), case['status'], case['received_unique_count'], case['dropped_unique_count'],
        case.get('recovered_previous_run', {}).get('received_unique_count', 'N/A'),
        ' · '.join(f'{key}: {value}' for key, value in case['effective_sync'].items()), json.dumps(case.get('observed_inter_request_gaps_ms', [])),
        '; '.join(case['reasons'] + case.get('observations', [])) or 'Checks passed within the stated scope')) + '</tr>' for case in cases)
    document = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>iOS Log transport evidence</title><style>body{{font:16px system-ui;max-width:1400px;margin:32px auto;padding:0 20px;color:#1c283c}}table{{border-collapse:collapse;width:100%;min-width:1100px;font-size:14px}}td,th{{border:1px solid #ddd;padding:10px;vertical-align:top}}th{{background:#eaf0fa}}td:first-child{{min-width:125px}}td:nth-child(2){{white-space:nowrap}}td:nth-child(6){{min-width:240px;max-width:270px;line-height:1.5}}td:last-child{{min-width:260px}}.notice{{padding:16px;background:#fff6df}}.scroll{{overflow:auto}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}</style>
<h1>iOS Log transport evidence</h1><p>Functional checks: <strong>{escape(result['status'])}</strong></p>
<p class="notice">Physical-device acceptance remains pending. Local receipt does not prove backend ingestion. No Cocos performance tests were run.</p>
<div class="scroll"><table><tr><th>Case</th><th>Result</th><th>Unique receipt / 12</th><th>Dropped unique</th><th>Previous run recovered / 12</th><th>Effective sync configuration</th><th>Receipt gaps (ms)</th><th>Evidence / limitations</th></tr>{rows}</table></div>
<h2>Scope</h2><ul>{''.join('<li>'+escape(item)+'</li>' for item in result['limitations'])}</ul>
<h2>Raw evidence</h2><p><a href="transport-summary.json">Full reconciliation JSON</a> · <a href="receipts.jsonl">Collector receipts</a></p>
<ul>{''.join('<li><a href="'+escape(case['run_dir'])+'/report.html">'+escape(case['name'])+' native report</a></li>' for case in cases)}</ul>
<p>{escape(error or '')}</p></html>'''
    (directory / 'report.html').write_text(document)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', default='booted')
    parser.add_argument('--app', type=Path, default=ROOT / 'ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app')
    parser.add_argument('--output', type=Path, default=ROOT / 'perf-results/ios-transport')
    args = parser.parse_args()
    directory = (args.output / (datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])).resolve()
    directory.mkdir(parents=True)
    (directory / 'profiles').mkdir()
    collector = TransportCollector(directory / 'receipts.jsonl').start()
    cases, previous, error = [], None, None
    try:
        for name, automatic, compress, page, sleep, mode, fresh in CASES:
            profile = json.loads((ROOT / 'ios/configs/native-network.json').read_text())
            profile['sdk_config']['FTSDKConfig'].update(autoSync=automatic, compressIntakeRequests=compress, syncPageSize=page, syncSleepTime=sleep)
            path = directory / 'profiles' / (name + '.json'); path.write_text(json.dumps(profile, indent=2) + '\n')
            environment = {key: value for key, value in os.environ.items() if not key.startswith(('FT_PERF_', 'SIMCTL_CHILD_FT_PERF_'))}
            environment['FT_PERF_DATAKIT_URL'] = collector.url
            collector.set_mode(mode); started = int(time.time() * 1000)
            command = [sys.executable, str(ROOT / 'ios/tools/run.py'), '--target', 'simulator', '--network-probe', '--device', args.device,
                       '--app', str(args.app.resolve()), '--profile', str(path), '--output', str(directory / 'runs')]
            if fresh:
                command.append('--fresh-install')
            print(f'{name}: running synthetic Log probe', flush=True)
            with (directory / (name + '.log')).open('w+') as stream:
                completed = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, env=environment, timeout=120)
                stream.seek(0)
                if completed.returncode:
                    raise RuntimeError(f'{name}: simulator runner failed; inspect its local log')
                launch = json.load(stream)
            run_dir = Path(launch['run_dir']); run = json.loads((run_dir / 'run.json').read_text())
            summary = json.loads((run_dir / 'summary.json').read_text())
            events = [json.loads(line) for line in (run_dir / 'compatibility.jsonl').read_text().splitlines()]
            rows = collector.snapshot()
            case = assess(run, summary, events, rows, mode, started)
            case.update(name=name, run_dir=str(run_dir.relative_to(directory)), collector_window_start_ms=started,
                        collector_snapshot_time_ms=int(time.time()*1000))
            if name == 'connection_reset':
                previous = run['run_id']
            if name == 'recovery_after_relaunch':
                recovery = reconcile([row for row in rows if row['time_ms'] >= started], previous)
                case['recovered_previous_run'] = recovery
                if recovery['missing_indices'] or recovery['duplicate_indices'] or recovery['unexpected_indices']:
                    case['status'] = 'failed'; case['reasons'].append('Previous run markers were not recovered exactly once')
                if run.get('cache_isolation') != 'preserved':
                    case['status'] = 'failed'; case['reasons'].append('Recovery did not preserve SDK storage')
            cases.append(case)
            print(f'{name}: {case["status"]} · received {case["received_unique_count"]}/12', flush=True)
            write_report(directory, cases)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.TimeoutExpired) as exception:
        error = f'{type(exception).__name__}: transport suite interrupted; inspect case logs and partial artifacts'
    finally:
        collector.close()
    result = write_report(directory, cases, error)
    print(json.dumps({'status': result['status'], 'directory': str(directory), 'acceptance_status': 'pending'}), flush=True)
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
