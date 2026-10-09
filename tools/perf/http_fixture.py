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

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(*args, **kwargs)

    def get_request(self):
        request, address = super().get_request()
        request.settimeout(5)
        return request, address

    def process_request(self, request, address):
        self.slots.acquire()
        try: super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try: super().process_request_thread(request, address)
        finally: self.slots.release()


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

    def log_message(self, format, *args):
        pass

    def record(self, row):
        row['time_ms'] = int(time.time()*1000)
        with self.lock:
            with self.output.open('a') as stream:
                stream.write(json.dumps(row, sort_keys=True)+'\n')

    def reply(self, status, body, content_type=None):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Content-Type', content_type or ('application/json' if self.command == 'POST' else 'application/octet-stream'))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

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
def workload_fixture(output, kind='legacy', *, host='127.0.0.1', port=0):
    """Serve fixed workload bytes only; never replace the user's SDK endpoint."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    class WorkloadFixture(Fixture):
        def do_POST(self):
            self.close_connection = True
            self.reply(405, b'workload only')
    WorkloadFixture.output = output
    if kind not in ('legacy', 'browsing_v1', 'browsing_v2', 'browsing_v3', 'browsing_v4'):
        raise ValueError('Unsupported workload fixture')
    if kind in ('browsing_v1', 'browsing_v2', 'browsing_v3', 'browsing_v4'):
        WorkloadFixture.body = b'x' * (4096 if kind in ('browsing_v3', 'browsing_v4') else 32768)
        WorkloadFixture.browsing = True
        WorkloadFixture.image_revision = 1 if kind == 'browsing_v1' else 2
    server_type = BrowsingHTTPServer if WorkloadFixture.browsing else ThreadingHTTPServer
    server = server_type((host, port), WorkloadFixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {'FT_PERF_HTTP_URL': f'http://{host}:{server.server_port}/workload',
               'FT_PERF_HTTP_WORKLOAD_ID': {'browsing_v1': 'local-browsing-32k-images-v1',
                                            'browsing_v2': 'local-browsing-32k-16k-images-v2',
                                            'browsing_v3': 'local-browsing-4k-16k-images-v3',
                                            'browsing_v4': 'local-browsing-4k-16k-images-v4'}.get(kind, 'local-fixed-512-v1')}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--kind', choices=('legacy', 'browsing_v4'), default='legacy')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.kind == 'browsing_v4':
        try:
            with workload_fixture(args.output, args.kind, host=args.host, port=args.port) as environment:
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
