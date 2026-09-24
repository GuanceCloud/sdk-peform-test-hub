import json
from pathlib import Path
import tempfile
import unittest

from ios_mitmproxy_evidence import import_capture, summarize


RUN_ID = '1790049143812-e270f930-fca0-49c3-9e66-24b961482fdb'


class IOSMitmproxyEvidenceTests(unittest.TestCase):
    def test_tagged_http_flows_remain_partial_and_unknown_flows_are_excluded(self):
        shared = {'schema_version': 1, 'source': 'mitmproxy_external_forwarding_proxy'}
        rows = [
            {**shared, 'run_id': RUN_ID, 'attribution': 'tagged', 'endpoint_kind': 'log',
             'tx_http_body_bytes': 120, 'rx_http_body_bytes': 20, 'response_status': 200},
            {**shared, 'run_id': RUN_ID, 'attribution': 'tagged', 'endpoint_kind': 'log',
             'tx_http_body_bytes': 80, 'rx_http_body_bytes': None, 'response_status': 503},
            {**shared, 'run_id': None, 'attribution': 'unknown', 'endpoint_kind': 'replay',
             'tx_http_body_bytes': 1000, 'rx_http_body_bytes': 5, 'response_status': 200},
            {**shared, 'run_id': '1790049143813-e270f930-fca0-49c3-9e66-24b961482fdb',
             'attribution': 'tagged', 'endpoint_kind': 'rum',
             'tx_http_body_bytes': 500, 'rx_http_body_bytes': 5, 'response_status': 200},
        ]
        result = summarize(rows, RUN_ID, 'digest')
        self.assertEqual(result['tagged_flow_count'], 2)
        self.assertEqual(result['unattributed_flow_count'], 1)
        self.assertEqual(result['other_run_flow_count'], 1)
        self.assertEqual(result['by_channel']['log']['tx_http_body_bytes'], 200)
        self.assertIsNone(result['by_channel']['log']['rx_http_body_bytes'])
        self.assertEqual(result['successful_http_response_count'], 1)
        self.assertFalse(result['whole_round_delivery_confirmed'])

    def test_import_preserves_capture_and_writes_run_scoped_summary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / 'run'; run.mkdir()
            (run / 'run.json').write_text(json.dumps({'platform': 'ios', 'run_id': RUN_ID}))
            capture = root / 'capture.jsonl'
            row = {'schema_version': 1, 'source': 'mitmproxy_external_forwarding_proxy',
                   'run_id': RUN_ID, 'attribution': 'tagged', 'endpoint_kind': 'rum',
                   'tx_http_body_bytes': 10, 'rx_http_body_bytes': 0, 'response_status': 202}
            capture.write_text(json.dumps(row) + '\n')
            original = capture.read_bytes()
            result = import_capture(capture, run)
            self.assertEqual(result['by_channel']['rum']['tx_http_body_bytes'], 10)
            self.assertEqual(capture.read_bytes(), original)
            self.assertEqual(json.loads((run / 'sdk_proxy_traffic.json').read_text())['run_id'], RUN_ID)


if __name__ == '__main__':
    unittest.main()
