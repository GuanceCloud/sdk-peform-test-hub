"""Import sanitized mitmproxy observations as partial iOS SDK traffic evidence."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path


def summarize(rows, run_id, capture_digest):
    matched = []
    unknown = mixed = other_run = 0
    for row in rows:
        if row.get('schema_version') != 1 or row.get('source') != 'mitmproxy_external_forwarding_proxy':
            raise ValueError('Capture contains an unsupported observation')
        if row.get('attribution') == 'mixed':
            mixed += 1
        elif row.get('attribution') == 'unknown':
            unknown += 1
        elif row.get('attribution') == 'tagged' and row.get('run_id') == run_id:
            matched.append(row)
        elif row.get('attribution') == 'tagged':
            other_run += 1
    channels = defaultdict(lambda: {'flows': 0, 'tx_http_body_bytes': 0, 'rx_http_body_bytes': 0,
                                    'tx_coverage_complete': True, 'rx_coverage_complete': True})
    successful_responses = 0
    failed_responses = 0
    for row in matched:
        channel = channels[row['endpoint_kind']]
        channel['flows'] += 1
        for key, prefix in (('tx_http_body_bytes', 'tx'), ('rx_http_body_bytes', 'rx')):
            value = row.get(key)
            if type(value) is int and value >= 0:
                channel[key] += value
            else:
                channel[prefix + '_coverage_complete'] = False
        status = row.get('response_status')
        if type(status) is int and 200 <= status < 300:
            successful_responses += 1
        elif type(status) is int or row.get('transport_error') is True:
            failed_responses += 1
    for channel in channels.values():
        for direction in ('tx', 'rx'):
            if not channel[direction + '_coverage_complete']:
                channel[direction + '_http_body_bytes'] = None
    return {
        'schema_version': 1, 'source': 'mitmproxy_external_forwarding_proxy',
        'run_id': run_id, 'capture_sha256': capture_digest,
        'status': 'observed_partial' if matched else 'unavailable',
        'acknowledgement_level': 'http_response_only',
        'tagged_flow_count': len(matched), 'successful_http_response_count': successful_responses,
        'failed_or_missing_response_count': failed_responses,
        'unattributed_flow_count': unknown, 'mixed_run_flow_count': mixed,
        'other_run_flow_count': other_run,
        'by_channel': dict(sorted(channels.items())),
        'whole_round_delivery_confirmed': False,
        'scope': ('HTTP body bytes seen by the external forwarding proxy for flows with one validated run_id. '
                  'Headers, TLS/TCP overhead, untagged Replay and automatic records, and traffic bypassing the proxy are unavailable. '
                  'Other-run and mixed-run flows are excluded from this run. '
                  'An HTTP response is not an ingest receipt; no all-record completion condition is established.'),
    }


def import_capture(capture, run_dir):
    run = json.loads((run_dir / 'run.json').read_text())
    if run.get('platform') != 'ios' or not isinstance(run.get('run_id'), str):
        raise ValueError('Expected an exported iOS run')
    digest = hashlib.sha256()
    rows = []
    with capture.open('rb') as source:
        for number, line in enumerate(source, 1):
            digest.update(line)
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except (UnicodeError, json.JSONDecodeError) as error:
                    raise ValueError(f'Capture line {number} is invalid JSON') from error
    evidence = summarize(rows, run['run_id'], digest.hexdigest())
    target = run_dir / 'sdk_proxy_traffic.json'
    target.write_text(json.dumps(evidence, sort_keys=True, indent=2) + '\n')
    return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', required=True, type=Path)
    parser.add_argument('--run-dir', required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.capture.is_file():
        parser.error('Capture file does not exist')
    try:
        evidence = import_capture(args.capture, args.run_dir)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(evidence, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
