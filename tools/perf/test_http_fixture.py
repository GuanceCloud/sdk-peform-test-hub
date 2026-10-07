import http.client
import json
import socket
import zlib
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from http_fixture import Fixture


class ReplayCollectorTest(unittest.TestCase):
    def test_resource_check_requests_real_upload_without_logging_identifiers(self):
        with tempfile.TemporaryDirectory() as directory:
            class Collector(Fixture):
                output = Path(directory) / 'receipts.jsonl'
            server = ThreadingHTTPServer(('127.0.0.1', 0), Collector)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
            try:
                connection.request('POST', '/v1/check/rum/replay_assets', json.dumps({'files': ['image-one', 'image-two']}))
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())['content'], {'image-one': False, 'image-two': False})
                connection.request('POST', '/v1/write/rum/replay_assets', b'actual-test-image-body')
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                receipts = Collector.output.read_text()
                rows = [json.loads(line) for line in receipts.splitlines()]
                self.assertEqual([row['replay_operation'] for row in rows], ['check', 'asset_upload'])
                self.assertEqual(rows[1]['request_body_bytes'], len(b'actual-test-image-body'))
                self.assertNotIn('image-one', receipts)
                self.assertNotIn('actual-test-image-body', receipts)
                for payload in ({}, {'files': []}, {'files': [None]}, ['invalid']):
                    connection.request('POST', '/v1/check/rum/replay_assets', json.dumps(payload))
                    response = connection.getresponse()
                    self.assertEqual(response.status, 400)
                    response.read()
            finally:
                connection.close()
                server.shutdown()
                server.server_close()
                worker.join()


class StreamingCollectorTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        class Collector(Fixture):
            output = Path(self.directory.name) / 'receipts.jsonl'
        self.collector = Collector
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Collector)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        def close_server():
            self.server.shutdown()
            self.server.server_close()
            worker.join()
        self.addCleanup(close_server)

    def test_chunked_deflate_retains_wire_bytes_and_next_keepalive_request(self):
        original = b'streaming SDK test data ' * 40
        compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        encoded = compressor.compress(original) + compressor.flush()
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        self.addCleanup(connection.close)
        connection.request('POST', '/v1/write/logging',
                           iter((encoded[:7], encoded[7:])),
                           {'Content-Encoding': 'deflate'}, encode_chunked=True)
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        response.read()
        connection.request('GET', '/workload')
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.read(), b'x' * 512)
        receipts = self.collector.output.read_text()
        rows = [json.loads(line) for line in receipts.splitlines()]
        self.assertEqual(rows[0]['request_body_bytes'], len(encoded))
        self.assertEqual(rows[0]['content_encoding'], 'deflate')
        self.assertEqual(rows[1]['kind'], 'workload')
        self.assertNotIn('streaming SDK test data', receipts)

    def test_chunked_compressed_resource_check_requests_real_assets(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port)
        self.addCleanup(connection.close)
        original = json.dumps({'files': ['private-image-id']}).encode()
        for raw in (False, True):
            compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS if raw else zlib.MAX_WBITS)
            encoded = compressor.compress(original) + compressor.flush()
            connection.request('POST', '/v1/check/rum/replay_assets',
                               iter((encoded[:4], encoded[4:])),
                               {'Content-Encoding': 'deflate'}, encode_chunked=True)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())['content'], {'private-image-id': False})
        receipts = self.collector.output.read_text()
        self.assertNotIn('private-image-id', receipts)
        self.assertTrue(all(row['request_body_bytes'] > 0 for row in map(json.loads, receipts.splitlines())))

    def test_invalid_and_oversized_framing_never_records_success(self):
        for framing, body, status in [
                (b'Transfer-Encoding: chunked\r\nContent-Length: 1\r\n', b'0\r\n\r\n', 400),
                (b'Transfer-Encoding: chunked\r\n', b'-1\r\n', 400),
                (b'Transfer-Encoding: chunked\r\n', b'1000001\r\n', 413)]:
            with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=3) as stream:
                stream.sendall(b'POST /v1/write/logging HTTP/1.1\r\nHost: localhost\r\n' + framing + b'\r\n' + body)
                response = stream.recv(1024)
                self.assertIn((' ' + str(status) + ' ').encode(), response.split(b'\r\n')[0])
        self.assertFalse(self.collector.output.exists())


if __name__ == '__main__':
    unittest.main()
