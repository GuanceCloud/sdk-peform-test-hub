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
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit


class Fixture(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    lock = threading.Lock()
    output = None
    body = b'x' * 512

    def log_message(self, format, *args):
        pass

    def record(self, row):
        row['time_ms'] = int(time.time()*1000)
        with self.lock:
            with self.output.open('a') as stream:
                stream.write(json.dumps(row, sort_keys=True)+'\n')

    def reply(self, status, body):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Content-Type', 'application/json' if self.command == 'POST' else 'application/octet-stream')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlsplit(self.path).path != '/workload':
            self.reply(404, b'not found')
            return
        self.record({'kind': 'workload', 'response_bytes': len(self.body),
                     'trace_header_present': any(key.lower() in ('x-datadog-trace-id', 'traceparent', 'x-b3-traceid') for key in self.headers)})
        self.reply(200, self.body)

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
def workload_fixture(output):
    """Serve fixed workload bytes only; never replace the user's SDK endpoint."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    class WorkloadFixture(Fixture):
        def do_POST(self):
            self.close_connection = True
            self.reply(405, b'workload only')
    WorkloadFixture.output = output
    server = ThreadingHTTPServer(('127.0.0.1', 0), WorkloadFixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {'FT_PERF_HTTP_URL': f'http://127.0.0.1:{server.server_port}/workload',
               'FT_PERF_HTTP_WORKLOAD_ID': 'local-fixed-512-v1'}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    Fixture.output = args.output
    print(f'HTTP fixture listening on 127.0.0.1:{args.port}; 512-byte /workload', flush=True)
    ThreadingHTTPServer(('127.0.0.1', args.port), Fixture).serve_forever()


if __name__ == '__main__':
    main()
