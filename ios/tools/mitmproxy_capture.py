"""mitmdump addon for sanitized iOS SDK HTTP traffic observations.

Run with FT_PERF_MITM_OUTPUT=<ignored result path> mitmdump -s this-file.
The proxy forwards requests unchanged. Only allowlisted endpoint classes,
body lengths, response codes, timestamps, and validated run IDs are retained.
"""
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/perf'))
from transport_collector import RUN_ID, decode_body, selected_records

ENDPOINTS = {
    '/v1/write/logging': 'log',
    '/v1/write/rum': 'rum',
    '/v1/write/rum/replay': 'replay',
    '/v1/write/rum/replay_assets': 'replay_assets',
    '/v1/check/rum/replay_assets': 'replay_assets_check',
    '/v1/write/tracing': 'trace',
}


def run_identity(request):
    raw = getattr(request, 'raw_content', None)
    if not isinstance(raw, bytes):
        return 'unknown', None
    encoding = request.headers.get('content-encoding', 'identity').lower()
    try:
        records = selected_records(decode_body(raw, encoding), ('run_id',))
        identities = {fields.get('run_id', '').strip('"') for _, fields in records}
    except (UnicodeError, ValueError, KeyError, TypeError):
        return 'unknown', None
    if len(identities) == 1 and records and RUN_ID.fullmatch(next(iter(identities))):
        return 'tagged', next(iter(identities))
    return ('mixed' if len(identities) > 1 else 'unknown'), None


def observation(flow, allowed_host=None):
    request = flow.request
    if allowed_host and request.host.lower() != allowed_host.lower():
        return None
    endpoint = urlsplit(request.path).path
    kind = ENDPOINTS.get(endpoint)
    if kind is None:
        return None
    attribution, run_id = run_identity(request)
    response = getattr(flow, 'response', None)
    request_body = getattr(request, 'raw_content', None)
    response_body = getattr(response, 'raw_content', None) if response is not None else None
    start = getattr(request, 'timestamp_start', None)
    end = getattr(response, 'timestamp_end', None) if response is not None else None
    return {
        'schema_version': 1,
        'source': 'mitmproxy_external_forwarding_proxy',
        'endpoint_kind': kind,
        'run_id': run_id,
        'attribution': attribution,
        'request_start_time_ms': round(start * 1000) if isinstance(start, (float, int)) else None,
        'response_end_time_ms': round(end * 1000) if isinstance(end, (float, int)) else None,
        'tx_http_body_bytes': len(request_body) if isinstance(request_body, bytes) else None,
        'rx_http_body_bytes': len(response_body) if isinstance(response_body, bytes) else None,
        'response_status': response.status_code if response is not None else None,
        'transport_error': getattr(flow, 'error', None) is not None,
        'acknowledgement_level': 'http_response' if response is not None else 'none',
    }


class Capture:
    def __init__(self, output, allowed_host=None):
        self.output = Path(output)
        self.allowed_host = allowed_host
        self.output.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.writer = os.fdopen(descriptor, 'w', encoding='utf-8')

    def _write(self, flow):
        row = observation(flow, self.allowed_host)
        if row is None:
            return
        self.writer.write(json.dumps(row, sort_keys=True) + '\n')
        self.writer.flush()

    def response(self, flow):
        self._write(flow)

    def error(self, flow):
        self._write(flow)

    def done(self):
        self.writer.flush()
        os.fsync(self.writer.fileno())
        self.writer.close()


def configured_addons():
    output = os.environ.get('FT_PERF_MITM_OUTPUT')
    host = os.environ.get('FT_PERF_MITM_HOST')
    if not output:
        raise RuntimeError('FT_PERF_MITM_OUTPUT must name a new ignored capture file')
    if not host or '/' in host or ':' in host:
        raise RuntimeError('FT_PERF_MITM_HOST must be the exact SDK intake hostname')
    return [Capture(output, host)]


addons = configured_addons() if 'mitmproxy' in sys.modules else []
