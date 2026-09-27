import http.client
import json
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


if __name__ == '__main__':
    unittest.main()
