"""Collect local iOS performance upload receipts or attach them to an exported run.

This measures receipt at a controlled local endpoint, not production ingestion.
Only synthetic run/phase/producer/index identities are retained.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import time

from transport_collector import RUN_ID, decode_body, selected_records


def performance_events(data, encoding):
    events = []
    for measurement, fields in selected_records(decode_body(data, encoding), ('run_id', 'perf_phase', 'producer', 'index')):
        run = fields.get('run_id', '').strip('"')
        phase = fields.get('perf_phase', '').strip('"')
        producer = fields.get('producer', '').removesuffix('i')
        index = fields.get('index', '').removesuffix('i')
        if (measurement not in ('logging', 'log', 'action', 'error') or not RUN_ID.fullmatch(run)
                or phase not in ('warmup', 'measured') or not re.fullmatch(r'\d{1,10}', producer)
                or not re.fullmatch(r'[1-9]\d{0,14}', index)):
            continue
        events.append(dict(run_id=run, phase=phase, measurement='log' if measurement == 'logging' else measurement,
                           producer=int(producer), index=int(index)))
    return events


def sanitize_receipts(rows, run_id):
    result = []
    for row in rows:
        events = []
        for event in row.get('performance_events', []):
            if (event.get('run_id') == run_id and event.get('phase') == 'measured'
                    and event.get('measurement') in ('log', 'action', 'error')
                    and type(event.get('producer')) is int and 0 <= event['producer'] < 10**10
                    and type(event.get('index')) is int and 0 < event['index'] < 10**15):
                events.append({key: event[key] for key in ('run_id', 'phase', 'measurement', 'producer', 'index')})
        if events:
            result.append({'run_id': run_id, 'time_ms': row.get('time_ms') if type(row.get('time_ms')) is int else None,
                           'response_status': row.get('response_status') if type(row.get('response_status')) is int else None,
                           'response_sent': row.get('response_sent') is True, 'performance_events': events})
    return result


def summarize(rows, run_id):
    accepted, rejected = Counter(), Counter()
    receipts = sanitize_receipts(rows, run_id)
    for row in receipts:
        counts = accepted if row['response_status'] == 200 and row['response_sent'] else rejected
        for event in row['performance_events']:
            counts[(event['measurement'], event['producer'], event['index'])] += 1
    return {'status': 'observed' if receipts else 'unavailable', 'source': 'controlled_local_receiver',
            'scope': 'Measured-phase tagged Log/Action/Error only; excludes Resource, Replay and untagged automatic events. HTTP 200 sent is not SDK acknowledgement or backend ingestion.',
            'received_unique_count': len(accepted) if receipts else None,
            'duplicate_count': sum(n-1 for n in accepted.values()) if receipts else None,
            'failed_response_event_count': sum(rejected.values()) if receipts else None,
            'by_measurement': {kind: sum(key[0] == kind for key in accepted) for kind in ('log', 'action', 'error')} if receipts else {},
            'accepted_count': None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Start a loopback receiver and write sanitized receipt JSONL')
    parser.add_argument('--port', type=int, default=9529)
    parser.add_argument('--import-receipts', type=Path)
    parser.add_argument('--run-dir', type=Path)
    args = parser.parse_args()
    if args.import_receipts:
        if not args.run_dir or args.output:
            parser.error('--import-receipts requires --run-dir and excludes --output')
        run_id = json.loads((args.run_dir / 'run.json').read_text())['run_id']
        rows = [json.loads(line) for line in args.import_receipts.read_text().splitlines() if line.strip()]
        receipts = sanitize_receipts(rows, run_id)
        if not receipts:
            parser.error('No measured-phase receipts match this run; no evidence file was written')
        (args.run_dir / 'sdk_transport_receipts.jsonl').write_text(''.join(json.dumps(row, sort_keys=True)+'\n' for row in receipts))
        print(json.dumps(summarize(receipts, run_id), indent=2))
        return
    if not args.output or args.run_dir:
        parser.error('Provide --output to collect, or --import-receipts with --run-dir')
    if args.output.exists():
        parser.error('Receipt output already exists; choose a fresh path for this collection')
    from transport_collector import TransportCollector
    collector = TransportCollector(args.output, port=args.port, allow_perf=True).start()
    print(f'Local test intake: {collector.url}; Ctrl-C stops collection. This is not a forwarding proxy.', flush=True)
    try:
        while True:
            time.sleep(.5)
    except KeyboardInterrupt:
        pass
    finally:
        collector.close()


if __name__ == '__main__':
    main()
