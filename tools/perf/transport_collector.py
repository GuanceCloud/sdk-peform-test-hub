"""Loopback-only synthetic Log, RUM and optional Replay evidence collector.

Only allowlisted probe identities, classifications and structural evidence are
retained. Payloads and headers are never persisted. A local 200 response does not
prove Guance ingestion or client acknowledgement.
"""
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import socket
import threading
import time
from urllib.parse import urlsplit
import zlib

MAX_BODY = 2 * 1024 * 1024
MAX_DECODED = 8 * 1024 * 1024
RUN_ID = re.compile(r'^\d{13}-[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')


def split_unquoted(text, delimiter):
    parts, start, quoted, escaped = [], 0, False, False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == '\\':
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == delimiter and not quoted:
            parts.append(text[start:index]); start = index + 1
    if quoted or escaped:
        raise ValueError('Malformed line protocol')
    parts.append(text[start:])
    return parts


def decode_body(data, encoding):
    if len(data) > MAX_BODY:
        raise ValueError('Oversized request')
    if encoding == 'deflate':
        inflater = zlib.decompressobj()
        data = inflater.decompress(data, MAX_DECODED + 1)
        if len(data) > MAX_DECODED or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
            raise ValueError('Invalid or oversized compressed request')
    elif encoding != 'identity':
        raise ValueError('Unsupported encoding')
    return data


def selected_records(data, keys, include_time=False):
    """Parse only selected scalar fields; callers decide what is safe to persist."""
    records = []
    # The pinned iOS SDK preserves literal newlines inside quoted string fields
    # (for example formatted JSON headers). They are not record boundaries.
    for line in split_unquoted(data.decode('utf-8'), '\n'):
        if not line:
            continue
        sections = split_unquoted(line, ' ')
        if len(sections) != 3:
            raise ValueError('Malformed line protocol')
        fields = {}
        tags = split_unquoted(sections[0], ',')
        for part in tags[1:] + split_unquoted(sections[1], ','):
            key, separator, value = part.partition('=')
            if separator and key in keys:
                if key in fields:
                    raise ValueError('Ambiguous marker')
                fields[key] = value
        if include_time:
            if not re.fullmatch(r'[0-9]{1,20}', sections[2]):
                raise ValueError('Malformed line protocol')
            records.append((tags[0], fields, int(sections[2])))
        else:
            records.append((tags[0], fields))
    return records


def probe_markers(data, encoding):
    data = decode_body(data, encoding)
    markers = []
    for _, fields in selected_records(data, ('run_id', 'probe_index')):
        run_id = fields.get('run_id', '').strip('"')
        index = fields.get('probe_index', '').removesuffix('i')
        if RUN_ID.fullmatch(run_id) and re.fullmatch(r'(?:[1-9]|1[0-2])', index):
            markers.append({'run_id': run_id, 'probe_index': int(index)})
    return markers, len(data)


def rum_events(data, encoding):
    data = decode_body(data, encoding)
    events = []
    keys = ('view_name', 'view_id', 'session_id', 'resource_id', 'trace_id', 'span_id', 'resource_status',
            'resource_size', 'is_active', 'view_resource_count', 'view_action_count', 'view_error_count', 'view_update_time')
    for measurement, values in selected_records(data, keys):
        if measurement not in ('view', 'resource', 'action', 'error'):
            continue
        fields = {key: value.strip('"') for key, value in values.items()}
        name = fields.get('view_name', '')
        match = re.fullmatch(r'FTPerfNetwork_(.+)_([1-3])', name)
        if not match or not RUN_ID.fullmatch(match[1]):
            continue
        # All persisted strings must be synthetic names or bounded identifiers.
        row = {'measurement': measurement, 'run_id': match[1], 'probe_index': int(match[2]), 'view_name': name}
        for key in ('view_id', 'session_id'):
            value = fields.get(key, '')
            row[key] = value if re.fullmatch(r'[a-fA-F0-9-]{16,64}', value) else None
        for key in ('trace_id', 'span_id'):
            value = fields.get(key, '')
            row[key + '_present'] = key in values
            row[key] = value if re.fullmatch(r'[0-9]{1,20}', value) else None
        resource = fields.get('resource_id', '')
        row['resource_id'] = resource if resource == f'{match[1]}-r{match[2]}' else None
        for key in ('resource_status', 'resource_size', 'view_resource_count', 'view_action_count', 'view_error_count', 'view_update_time'):
            value = fields.get(key, '').removesuffix('i')
            if re.fullmatch(r'[0-9]{1,20}', value):
                row[key] = int(value)
        if fields.get('is_active') in ('true', 'false'):
            row['is_active'] = fields['is_active'] == 'true'
        events.append(row)
    return events, len(data)


UI_NATIVE_NAMES = ('PerfCompatibilityHome', 'PerfCompatibilityDetail', 'PerfCompatibilityWeb', 'compatibility_ui')
UI_WEB_NAMES = ('webview.first_document', 'webview.second_document')


def ui_events(data, encoding):
    """Retain only synthetic UI view identities, never arbitrary global context."""
    data = decode_body(data, encoding)
    events = []
    keys = ('perf_ui_run_id', 'run_id', 'view_name', 'view_id', 'session_id', 'view_referrer',
            'is_web_view', 'is_active', 'view_update_time', 'container')
    for measurement, values, timestamp in selected_records(data, keys, include_time=True):
        fields = {key: value.strip('"') for key, value in values.items()}
        name = fields.get('view_name')
        if measurement != 'view' or name not in UI_NATIVE_NAMES + UI_WEB_NAMES:
            continue
        # Web fixtures carry a run ID themselves; native events require the public
        # run-scoped global context. Never infer identity from a screen name alone.
        run_id = fields.get('run_id') if name in UI_WEB_NAMES else fields.get('perf_ui_run_id')
        if not RUN_ID.fullmatch(run_id or ''):
            continue
        if 'perf_ui_run_id' in fields and fields['perf_ui_run_id'] != run_id:
            continue
        row = {'measurement': 'view', 'run_id': run_id, 'view_name': name, 'timestamp_ns': timestamp}
        for key in ('view_id', 'session_id'):
            value = fields.get(key, '')
            row[key] = value if re.fullmatch(r'[a-fA-F0-9-]{16,64}', value) else None
        row['view_referrer'] = fields.get('view_referrer') if fields.get('view_referrer') in UI_NATIVE_NAMES + UI_WEB_NAMES else None
        for key in ('is_web_view', 'is_active'):
            if fields.get(key) in ('true', 'false', '1', '0'):
                row[key] = fields[key] in ('true', '1')
        row['container_present'] = 'container' in values
        if 'container' in values:
            try:
                container = json.loads(re.sub(r'\\([ ,=])', r'\1', values['container']))
                if isinstance(container, dict) and container.get('source') == 'ios' and re.fullmatch(r'[a-fA-F0-9-]{16,64}', container.get('view_id', '')):
                    row['container_view_id'] = container['view_id']
            except (ValueError, TypeError):
                pass
        events.append(row)
    return events, len(data)


class TransportCollector:
    def __init__(self, output, port=0, allow_rum=False, allow_ui=False, allow_replay=False, allow_perf=False):
        self.output = output
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.rows = []
        self.mode = 'accept'
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def setup(self):
                super().setup(); self.connection.settimeout(5)

            def log_message(self, *args):
                pass

            def do_POST(self):
                received_at = int(time.time() * 1000)
                with owner.lock:
                    mode = owner.mode
                encoding = self.headers.get('Content-Encoding', 'identity')
                endpoint = urlsplit(self.path).path
                is_rum = (allow_rum or allow_ui or allow_perf) and endpoint == '/v1/write/rum'
                is_replay = allow_replay and endpoint in ('/v1/write/rum/replay', '/v1/check/rum/replay_assets', '/v1/write/rum/replay_assets')
                row = {'kind': 'synthetic_rum_receipt' if is_rum else 'synthetic_log_receipt', 'time_ms': received_at, 'mode': mode,
                       'encoding': encoding if encoding in ('identity', 'deflate') else 'unsupported',
                       'response_status': None, 'response_sent': False, 'markers': []}
                if is_replay:
                    row['kind'] = 'synthetic_replay_rejected'
                status = 200
                response_body = b'{"code":200}'
                try:
                    if (endpoint != '/v1/write/logging' and not is_rum and not is_replay) or self.headers.get('Transfer-Encoding'):
                        raise ValueError('Unsupported endpoint or transfer encoding')
                    length = int(self.headers.get('Content-Length', '-1'))
                    if not 0 <= length <= MAX_BODY:
                        raise ValueError('Invalid request length')
                    body = self.rfile.read(length)
                    if len(body) != length:
                        raise ValueError('Incomplete request')
                    row['request_body_bytes'] = length
                    if allow_perf and not is_replay:
                        from ios_perf_transport import performance_events
                        row['performance_events'] = performance_events(body, encoding)
                    if is_replay:
                        from replay_collector import replay_evidence
                        evidence, response_body = replay_evidence(endpoint, decode_body(body, encoding), self.headers.get('Content-Type', ''))
                        row.update(evidence)
                    elif is_rum:
                        row['events'], row['decoded_body_bytes'] = rum_events(body, encoding)
                        if allow_ui:
                            row['ui_events'], _ = ui_events(body, encoding)
                    else:
                        row['markers'], row['decoded_body_bytes'] = probe_markers(body, encoding)
                    row['parse_status'] = 'parsed'
                except (ValueError, UnicodeError, zlib.error, OSError, RecursionError, TypeError, KeyError, AttributeError) as error:
                    # Do not include exception messages: they can contain input data.
                    row['parse_status'] = 'rejected'; status = 400
                    known = {'Malformed line protocol', 'Ambiguous marker', 'Invalid or oversized compressed request',
                             'Unsupported encoding', 'Oversized request', 'Invalid request length', 'Incomplete request',
                             'Unsupported endpoint or transfer encoding'}
                    row['parse_error'] = str(error) if str(error) in known else type(error).__name__
                if mode == 'drop':
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                else:
                    row['response_status'] = status
                    try:
                        body = response_body if status == 200 else b'{}'
                        self.send_response(status); self.send_header('Content-Length', str(len(body)))
                        self.send_header('Content-Type', 'application/json'); self.end_headers()
                        self.wfile.write(body); self.wfile.flush(); row['response_sent'] = True
                    except OSError:
                        self.close_connection = True
                owner.record(row)

            def do_GET(self):
                match = re.fullmatch(r'/rum-probe/(.+)/([1-3])', urlsplit(self.path).path)
                if not allow_rum or not match or not RUN_ID.fullmatch(match[1]):
                    self.send_error(404); return
                row = {'kind': 'synthetic_rum_workload', 'time_ms': int(time.time()*1000),
                       'run_id': match[1], 'probe_index': int(match[2]), 'response_status': 200, 'response_sent': False,
                       'response_bytes': 512, 'markers': []}
                for header, key in [('x-datadog-trace-id', 'trace_id'), ('x-datadog-parent-id', 'span_id')]:
                    value = self.headers.get(header, '')
                    row[key] = value if re.fullmatch(r'[0-9]{1,20}', value) else None
                try:
                    self.send_response(200); self.send_header('Content-Length', '512')
                    self.send_header('Content-Type', 'application/octet-stream'); self.end_headers()
                    self.wfile.write(b'x'*512); self.wfile.flush(); row['response_sent'] = True
                except OSError:
                    self.close_connection = True
                owner.record(row)

        self.server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server.server_port}'

    def start(self):
        self.thread.start()
        return self

    def record(self, row):
        with self.lock:
            self.rows.append(row)
            with self.output.open('a') as stream:
                stream.write(json.dumps(row, sort_keys=True) + '\n')

    def set_mode(self, mode):
        if mode not in ('accept', 'drop'):
            raise ValueError('Unknown collector mode')
        with self.lock:
            self.mode = mode

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.rows))

    def close(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=5)


def reconcile(rows, run_id, expected=12):
    accepted, dropped = Counter(), Counter()
    receipts = []
    for row in rows:
        markers = [m for m in row['markers'] if m['run_id'] == run_id]
        if not markers:
            continue
        ok = row['response_status'] == 200 and row['response_sent']
        for marker in markers:
            (accepted if ok else dropped)[marker['probe_index']] += 1
        receipts.append({'time_ms': row['time_ms'], 'count': len(markers), 'response_sent': ok,
                         'mode': row['mode'], 'encoding': row['encoding'],
                         'request_body_bytes': row.get('request_body_bytes'), 'decoded_body_bytes': row.get('decoded_body_bytes')})
    wanted = set(range(1, expected + 1))
    return {'run_id': run_id, 'expected_count': expected, 'received_unique_count': len(accepted),
            'missing_indices': sorted(wanted - set(accepted)), 'unexpected_indices': sorted(set(accepted) - wanted),
            'duplicate_indices': sorted(i for i, count in accepted.items() if count > 1),
            'dropped_unique_count': len(dropped), 'receipts': receipts}
