#!/usr/bin/env python3
"""Deterministic localhost workload and test-only HTTP transport collector.

The collector records counts/byte sizes and trace-header presence, never payloads,
tokens, URLs with query strings, or backend ingestion claims.
"""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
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

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            self.reply(400, b'{}')
            return
        if length < 0 or length > 16*1024*1024:
            self.close_connection = True
            self.reply(413, b'{}')
            return
        data = self.rfile.read(length)
        replay_check = urlsplit(self.path).path == '/v1/check/rum/replay_assets'
        response = b'{"code":200}'
        if replay_check:
            try:
                payload = json.loads(data)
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
