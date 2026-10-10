#!/usr/bin/env python3
"""Deterministic localhost workload and test-only HTTP transport collector.

The collector records counts/byte sizes and trace-header presence, never payloads,
tokens, URLs with query strings, or backend ingestion claims.
"""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import zlib
import struct
import hashlib
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit, parse_qs


class BrowsingHTTPServer(ThreadingHTTPServer):
    """Bound fixture connection workers and join them when the campaign ends."""
    daemon_threads = False
    # Queued sockets are bounded separately from running connection workers.
    # A five-socket platform default cannot absorb a short browsing stall.
    request_queue_size = 256
    worker_limit = 16
    max_worker_limit = 256

    def __init__(self, *args, worker_limit=None, **kwargs):
        if worker_limit is not None:
            self.worker_limit = worker_limit
        if type(self.worker_limit) is not int or not 1 <= self.worker_limit <= self.max_worker_limit:
            raise ValueError(f'Browsing fixture workers must be an integer from 1 to {self.max_worker_limit}')
        self.slots = threading.BoundedSemaphore(self.worker_limit)
        self.capacity_lock = threading.Lock()
        self.active_workers = self.peak_workers = 0
        self.admission_wait_started = None
        self.admissions = {}
        super().__init__(*args, **kwargs)

    def capacity_evidence(self, request=None):
        with self.capacity_lock:
            return {'server_worker_limit': self.worker_limit,
                    'server_listen_backlog': self.request_queue_size,
                    'server_worker_active_count': self.active_workers,
                    'server_worker_peak_count': self.peak_workers,
                    'server_accept_waiting_for_worker': self.admission_wait_started is not None,
                    'server_accept_wait_ms': ((time.monotonic() - self.admission_wait_started) * 1000
                                              if self.admission_wait_started is not None else 0),
                    'connection_admission_wait_ms': self.admissions.get(request)}

    def record_capacity(self, event, **details):
        handler = self.RequestHandlerClass
        row = {'kind': 'fixture_capacity', 'schema_version': 1,
               'event': event, 'time_ms': int(time.time() * 1000),
               **self.capacity_evidence(), **details}
        with handler.lock:
            with handler.output.open('a') as stream:
                stream.write(json.dumps(row, sort_keys=True) + '\n')

    def release_worker(self, request):
        with self.capacity_lock:
            self.active_workers -= 1
            self.admissions.pop(request, None)
        self.slots.release()

    def get_request(self):
        request, address = super().get_request()
        request.settimeout(5)
        return request, address

    def process_request(self, request, address):
        started = time.monotonic()
        waited = not self.slots.acquire(blocking=False)
        if waited:
            with self.capacity_lock:
                self.admission_wait_started = started
            self.record_capacity('worker_limit_reached')
            self.slots.acquire()
        wait_ms = (time.monotonic() - started) * 1000 if waited else 0
        with self.capacity_lock:
            self.admission_wait_started = None
            self.active_workers += 1
            self.peak_workers = max(self.peak_workers, self.active_workers)
            self.admissions[request] = wait_ms
        try: super().process_request(request, address)
        except BaseException:
            self.release_worker(request)
            raise
        if waited:
            self.record_capacity('worker_admitted_after_wait', connection_admission_wait_ms=wait_ms)

    def process_request_thread(self, request, address):
        try: super().process_request_thread(request, address)
        finally: self.release_worker(request)


def browsing_image(identity='fixture', phase='measured', cycle=0, variant=0, revision=2):
    """Paired unique 128x64 pixels; v2 is an exact 16 KiB indexed PNG."""
    if revision not in (1, 2):
        raise ValueError('Unsupported browsing image revision')
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    seed = f'{identity}:{phase}:{cycle}:{variant}'.encode()
    pixels = bytearray()
    channels = 3 if revision == 1 else 1
    for block in range(128 * 64 * channels // 32):
        pixels.extend(hashlib.sha256(seed + struct.pack('>I', block)).digest())
    rows = bytearray()
    for y in range(64):
        rows.append(0)
        rows.extend(pixels[y * 128 * channels:(y + 1) * 128 * channels])
    prefix = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 128, 64, 8, 2 if revision == 1 else 3, 0, 0, 0))
    if revision == 2:
        palette = bytes(channel for index in range(256)
                        for channel in (index, index * 73 % 256, index * 151 % 256))
        prefix += chunk(b'PLTE', palette)
    prefix += chunk(b'IDAT', zlib.compress(bytes(rows)))
    tail = chunk(b'IEND', b'')
    padding = (32768 if revision == 1 else 16384) - len(prefix) - len(tail) - 12
    if padding < 0:
        raise ValueError('Browsing image exceeds its fixed body budget')
    return prefix + chunk(b'npAD', b'x' * padding) + tail


class Fixture(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    lock = threading.Lock()
    output = None
    body = b'x' * 512
    browsing = False
    close_after_response = False

    def log_message(self, format, *args):
        pass

    def record(self, row):
        row['time_ms'] = int(time.time()*1000)
        with self.lock:
            with self.output.open('a') as stream:
                stream.write(json.dumps(row, sort_keys=True)+'\n')

    def request_identity(self):
        # The native host already sends this synthetic phase/index header.
        # Never retain arbitrary header values or request URLs.
        value = getattr(self, 'headers', {}).get('x-ft-perf-request-id', '')
        return value if re.fullmatch(r'(warmup|measured)-[1-9][0-9]{0,6}', value) else None

    def reply(self, status, body, content_type=None):
        if self.close_after_response:
            self.close_connection = True
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Content-Type', content_type or ('application/json' if self.command == 'POST' else 'application/octet-stream'))
        self.send_header('Cache-Control', 'no-store')
        if self.close_connection:
            self.send_header('Connection', 'close')
        write_started = time.monotonic()
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError) as error:
            if not self.browsing:
                raise
            self.close_connection = True
            self.record({'kind': 'fixture_response_failure', 'schema_version': 1,
                         'request_id': self.request_identity(),
                         'http_status_attempted': status, 'response_body_bytes_attempted': len(body),
                         'server_response_write_duration_ms': (time.monotonic() - write_started) * 1000,
                         'error_type': type(error).__name__,
                         'scope': 'fixture_response_write; client receipt unconfirmed'})
        else:
            if self.browsing:
                self.record({'kind': 'fixture_response_complete', 'schema_version': 1,
                             'request_id': self.request_identity(), 'http_status_attempted': status,
                             'response_body_bytes_attempted': len(body),
                             'server_response_write_duration_ms': (time.monotonic() - write_started) * 1000,
                             'scope': 'fixture_response_write; client receipt unconfirmed'})

    def do_GET(self):
        if urlsplit(self.path).path != '/workload':
            self.reply(404, b'not found')
            return
        query = parse_qs(urlsplit(self.path).query)
        image = query.get('image', [None])[0]
        if image is not None and (not self.browsing or image not in ('0', '1')):
            self.reply(400, b'unsupported image fixture')
            return
        body = self.body
        if image is not None:
            identity = query.get('identity', [''])[0]
            phase = query.get('phase', [''])[0]
            cycle = query.get('cycle', [''])[0]
            if (not re.fullmatch(r'[A-Za-z0-9._-]{1,160}', identity)
                    or phase not in ('warmup', 'measured') or not re.fullmatch(r'[0-9]{1,4}', cycle)):
                self.reply(400, b'invalid image identity')
                return
            body = browsing_image(identity, phase, int(cycle), int(image), self.image_revision)
        self.record({'kind': 'workload', 'response_bytes': len(body), 'network_image': image is not None,
                     **({'request_id': self.request_identity()} if self.browsing else {}),
                     **(self.server.capacity_evidence(self.request) if isinstance(self.server, BrowsingHTTPServer) else {}),
                     'connection_policy': ('http11_close_after_response_v1' if self.close_after_response
                                           else 'http11_keepalive_v1'),
                     **({'content_sha256': hashlib.sha256(body).hexdigest()} if image is not None else {}),
                     'trace_header_present': any(key.lower() in ('x-datadog-trace-id', 'traceparent', 'x-b3-traceid') for key in self.headers)})
        self.reply(200, body, 'image/png' if image is not None else None)

    max_body_bytes = 16 * 1024 * 1024

    def request_body(self):
        """Read complete bounded HTTP framing before acknowledging a body.

        SDK streaming compression uses chunked transfer rather than a content
        length. Receipt bytes exclude chunk framing and retain compressed size.
        """
        transfer = self.headers.get('Transfer-Encoding', '').strip().lower()
        lengths = self.headers.get_all('Content-Length', [])
        if transfer:
            if transfer != 'chunked' or lengths:
                raise ValueError('unsupported or ambiguous request framing')
            chunks, total = [], 0
            while True:
                line = self.rfile.readline(65537)
                if len(line) > 65536 or not line.endswith(b'\r\n'):
                    raise ValueError('invalid chunk header')
                size_text = line[:-2].split(b';', 1)[0]
                if not re.fullmatch(rb'[0-9a-fA-F]+', size_text):
                    raise ValueError('invalid chunk size')
                size = int(size_text, 16)
                if total + size > self.max_body_bytes:
                    raise OverflowError('request body exceeds collector limit')
                if not size:
                    # Consume bounded trailers, but never retain their contents.
                    trailer_bytes = 0
                    while True:
                        trailer = self.rfile.readline(65537)
                        trailer_bytes += len(trailer)
                        if trailer_bytes > 65536 or not trailer.endswith(b'\r\n'):
                            raise ValueError('invalid chunk trailer')
                        if trailer == b'\r\n':
                            return b''.join(chunks)
                        if b':' not in trailer:
                            raise ValueError('invalid chunk trailer')
                data = self.rfile.read(size)
                if len(data) != size or self.rfile.read(2) != b'\r\n':
                    raise ValueError('incomplete chunk')
                chunks.append(data)
                total += size
        if len(lengths) != 1 or not re.fullmatch(r'[0-9]+', lengths[0]):
            raise ValueError('a single content length or chunked framing is required')
        length = int(lengths[0])
        if length > self.max_body_bytes:
            raise OverflowError('request body exceeds collector limit')
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError('incomplete request body')
        return data

    def resource_check_body(self, data):
        encoding = self.headers.get('Content-Encoding', 'identity').strip().lower()
        if encoding == 'identity':
            return data
        windows = {'gzip': (16 + zlib.MAX_WBITS,),
                   'deflate': (zlib.MAX_WBITS, -zlib.MAX_WBITS)}.get(encoding)
        if windows is None:
            raise ValueError('unsupported resource check encoding')
        for window in windows:
            try:
                decoder = zlib.decompressobj(window)
                decoded = decoder.decompress(data, self.max_body_bytes + 1)
                if len(decoded) > self.max_body_bytes or decoder.unconsumed_tail:
                    raise ValueError('decoded resource check exceeds collector limit')
                if not decoder.eof or decoder.unused_data:
                    raise ValueError('incomplete or trailing compressed resource check')
                return decoded
            except zlib.error:
                continue
        raise ValueError('invalid compressed resource check')

    def do_POST(self):
        try:
            data = self.request_body()
        except (ValueError, OverflowError) as error:
            self.close_connection = True
            self.reply(413 if isinstance(error, OverflowError) else 400, b'{}')
            return
        replay_check = urlsplit(self.path).path == '/v1/check/rum/replay_assets'
        response = b'{"code":200}'
        if replay_check:
            try:
                payload = json.loads(self.resource_check_body(data))
                files = payload.get('files') if isinstance(payload, dict) else None
                if not isinstance(files, list) or not files or any(not isinstance(item, str) or not item for item in files):
                    raise ValueError('expected nonempty resource identifiers')
            except (ValueError, UnicodeDecodeError):
                self.reply(400, b'{"error":"invalid resource check"}')
                return
            # This collector retains no assets. Request every actual image upload;
            # never claim a resource exists merely to make the SDK queue drain.
            response = json.dumps({'code': 200, 'content': {item: False for item in files}}).encode()
        self.record({'kind': 'sdk_upload_transport', 'request_body_bytes': len(data),
                     'content_encoding': self.headers.get('Content-Encoding', 'identity'),
                     'replay_operation': 'check' if replay_check else ('asset_upload' if urlsplit(self.path).path == '/v1/write/rum/replay_assets' else 'other'),
                     'http_status': 200, 'scope': 'local test collector receipt; backend ingestion unverified'})
        self.reply(200, response)


@contextmanager
def workload_fixture(output, kind='legacy', *, host='127.0.0.1', port=0, workers=None):
    """Serve fixed workload bytes only; never replace the user's SDK endpoint."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    class WorkloadFixture(Fixture):
        def do_POST(self):
            self.close_connection = True
            self.reply(405, b'workload only')
    WorkloadFixture.output = output
    if kind not in ('legacy', 'gameplay_scripted_v1', 'browsing_v1', 'browsing_v2', 'browsing_v3', 'browsing_v4'):
        raise ValueError('Unsupported workload fixture')
    if kind == 'legacy' and workers is not None:
        raise ValueError('Worker configuration is supported only for browsing fixtures')
    # The bounded server's workers live for a connection, not just one GET.
    # Retaining idle keepalives can exhaust all 16 workers and block accept
    # until the client's equally long request timeout has already expired.
    # Close current browsing responses explicitly; retain historical policies.
    WorkloadFixture.close_after_response = kind == 'browsing_v4'
    if kind == 'gameplay_scripted_v1':
        WorkloadFixture.body = b'x' * 4096
    if kind in ('browsing_v1', 'browsing_v2', 'browsing_v3', 'browsing_v4'):
        WorkloadFixture.body = b'x' * (4096 if kind in ('browsing_v3', 'browsing_v4') else 32768)
        WorkloadFixture.browsing = True
        WorkloadFixture.image_revision = 1 if kind == 'browsing_v1' else 2
    server_type = BrowsingHTTPServer if WorkloadFixture.browsing or kind == 'gameplay_scripted_v1' else ThreadingHTTPServer
    server = server_type((host, port), WorkloadFixture,
                         **({'worker_limit': workers} if server_type is BrowsingHTTPServer else {}))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monitor_stop = threading.Event()
    monitor = None
    if isinstance(server, BrowsingHTTPServer):
        def capacity_samples():
            # Independent of the HTTP accept loop and its occupied workers.
            while not monitor_stop.is_set():
                server.record_capacity('sample')
                monitor_stop.wait(1)
        monitor = threading.Thread(target=capacity_samples, name='fixture-capacity-monitor')
        monitor.start()
    try:
        yield {'FT_PERF_HTTP_URL': f'http://{host}:{server.server_port}/workload',
               'FT_PERF_HTTP_WORKLOAD_ID': {'gameplay_scripted_v1': 'local-cocos-state-4k-v1',
                                            'browsing_v1': 'local-browsing-32k-images-v1',
                                            'browsing_v2': 'local-browsing-32k-16k-images-v2',
                                            'browsing_v3': 'local-browsing-4k-16k-images-v3',
                                            'browsing_v4': 'local-browsing-4k-16k-images-v4'}.get(kind, 'local-fixed-512-v1')}
    finally:
        monitor_stop.set()
        if monitor:
            monitor.join()
        server.shutdown()
        server.server_close()
        thread.join()
        if monitor:
            server.record_capacity('closed')


def monitor_capacity(output, seconds):
    """Read an existing fixture log; never open a second workload server."""
    if not output.is_file():
        raise ValueError('Fixture log does not exist; start the browsing fixture first')
    deadline = time.monotonic() + seconds
    saturated_samples = samples = limit_events = 0
    peak = max_wait_ms = 0
    with output.open() as stream:
        # Show the last retained sample, then follow new records from EOF.
        last = None
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('kind') == 'fixture_capacity' and row.get('event') == 'sample':
                last = row
        if last is not None:
            print(json.dumps({'status': 'last_recorded_sample', **last}), flush=True)
        else:
            print('No capacity samples in this log. Restart the fixture with the current code.', flush=True)
        while time.monotonic() < deadline:
            position = stream.tell()
            line = stream.readline()
            if not line or not line.endswith('\n'):
                stream.seek(position)
                time.sleep(.2)
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('kind') != 'fixture_capacity':
                continue
            if row.get('event') == 'worker_limit_reached':
                limit_events += 1
            active, limit = row.get('server_worker_active_count'), row.get('server_worker_limit')
            wait = row.get('server_accept_wait_ms', 0)
            if row.get('event') == 'sample':
                samples += 1
                saturated_samples += int(active == limit)
                peak = max(peak, active)
                max_wait_ms = max(max_wait_ms, wait)
            print(json.dumps(row, sort_keys=True), flush=True)
    print(json.dumps({'status': 'monitor_completed', 'live_sample_count': samples,
                      'worker_limit_samples': saturated_samples,
                      'worker_limit_events': limit_events,
                      'sampled_active_workers_peak': peak if samples else None,
                      'observed_accept_wait_max_ms': max_wait_ms if samples else None,
                      'scope': 'new one-second samples observed by this monitor; shorter stalls may require capacity events'}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--kind', choices=('legacy', 'browsing_v4', 'gameplay_scripted_v1'), default='legacy')
    parser.add_argument('--workers', type=int, default=16,
                        help=f'Browsing connection workers, 1-{BrowsingHTTPServer.max_worker_limit} (default: 16); unrelated to workload producer threads')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--monitor', action='store_true', help='Follow capacity records in --output without starting a server')
    parser.add_argument('--monitor-seconds', type=float, default=300)
    args = parser.parse_args()
    if not 1 <= args.workers <= BrowsingHTTPServer.max_worker_limit:
        parser.error(f'--workers must be from 1 to {BrowsingHTTPServer.max_worker_limit}')
    if args.workers != 16 and (args.monitor or args.kind != 'browsing_v4'):
        parser.error('--workers configures a browsing_v4 server, not a log monitor or SDK collector')
    if args.monitor:
        if not 0 < args.monitor_seconds <= 86400:
            parser.error('--monitor-seconds must be greater than zero and at most 86400')
        try:
            monitor_capacity(args.output, args.monitor_seconds)
        except ValueError as error:
            parser.error(str(error))
        except KeyboardInterrupt:
            pass
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.kind in ('browsing_v4', 'gameplay_scripted_v1'):
        try:
            with workload_fixture(args.output, args.kind, host=args.host, port=args.port, workers=args.workers) as environment:
                print(json.dumps(environment), flush=True)
                threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return
    Fixture.output = args.output
    print(f'HTTP fixture listening on {args.host}:{args.port}; 512-byte /workload', flush=True)
    server = ThreadingHTTPServer((args.host, args.port), Fixture)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
