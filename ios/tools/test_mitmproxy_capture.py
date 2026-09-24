import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import zlib

from mitmproxy_capture import Capture, observation


RUN_ID = '1790049143812-e270f930-fca0-49c3-9e66-24b961482fdb'
OTHER_ID = '1790049143813-e270f930-fca0-49c3-9e66-24b961482fdb'


def flow(body, path='/v1/write/logging?token=private-query', encoding='identity', status=200):
    request = Mock(path=path, raw_content=body, timestamp_start=12.0,
                   headers={'content-encoding': encoding, 'client-token': 'private-header'},
                   host='rum-openway.guance.com')
    response = Mock(raw_content=b'ok', status_code=status, timestamp_end=12.5)
    return Mock(request=request, response=response, error=None)


class MitmproxyCaptureTests(unittest.TestCase):
    def test_sanitized_deflate_observation(self):
        body = zlib.compress(f'logging,run_id="{RUN_ID}" value=1i 123\n'.encode())
        row = observation(flow(body, encoding='deflate'))
        self.assertEqual(row['run_id'], RUN_ID)
        self.assertEqual(row['attribution'], 'tagged')
        self.assertEqual(row['endpoint_kind'], 'log')
        self.assertEqual(row['tx_http_body_bytes'], len(body))
        self.assertEqual(row['response_status'], 200)
        self.assertEqual(row['acknowledgement_level'], 'http_response')
        self.assertNotIn('private', json.dumps(row))
        self.assertIsNone(observation(flow(body, encoding='deflate'), 'different.example'))

    def test_mixed_and_unparseable_payloads_are_unattributed(self):
        body = (f'logging,run_id="{RUN_ID}" value=1i 123\n'
                f'logging,run_id="{OTHER_ID}" value=1i 124\n').encode()
        row = observation(flow(body))
        self.assertEqual(row['attribution'], 'mixed')
        self.assertIsNone(row['run_id'])
        partly_tagged = (f'logging,run_id="{RUN_ID}" value=1i 123\n'
                         'logging value=1i 124\n').encode()
        self.assertEqual(observation(flow(partly_tagged))['attribution'], 'mixed')
        self.assertEqual(observation(flow(b'private binary payload'))['attribution'], 'unknown')
        self.assertIsNone(observation(flow(body, path='/private/path')))

    def test_capture_retains_only_sanitized_rows_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'capture.jsonl'
            capture = Capture(output)
            capture.response(flow(f'logging,run_id="{RUN_ID}" value=1i 123\n'.encode()))
            capture.response(flow(b'secret', path='/unrelated'))
            capture.done()
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertNotIn('secret', output.read_text())
            self.assertNotIn('private-query', output.read_text())
            with self.assertRaises(FileExistsError):
                Capture(output)


if __name__ == '__main__':
    unittest.main()
