import json
from pathlib import Path
import tempfile
import unittest
import urllib.request
import zlib

from transport_collector import MAX_BODY, MAX_DECODED, TransportCollector, probe_markers, reconcile, rum_events

RUN = '1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


def line(index=1):
    return f'log,service=fixture message="private,token=hidden run_id=fake",run_id="{RUN}",probe_index={index}i 123456789'


class TransportTests(unittest.TestCase):
    def test_rum_extraction_keeps_only_synthetic_association_fields(self):
        line = f'resource,view_name=FTPerfNetwork_{RUN}_1,view_id=abcdef0123456789,session_id=0123456789abcdef,resource_id={RUN}-r1,trace_id=123,span_id=456,resource_status=200 resource_size=512i,private="DO-NOT-EXPORT" 123'
        rows, _ = rum_events(zlib.compress(line.encode()), 'deflate')
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]['resource_id'], RUN + '-r1')
        self.assertEqual(rows[0]['trace_id'], '123'); self.assertEqual(rows[0]['resource_size'], 512)
        self.assertTrue(rows[0]['trace_id_present']); self.assertNotIn('DO-NOT-EXPORT', json.dumps(rows))
        self.assertEqual(rum_events(line.replace('FTPerfNetwork_', 'unrelated_').encode(), 'identity')[0], [])

    def test_invalid_trace_is_distinguished_from_absence_without_exporting_value(self):
        line = f'resource,view_name=FTPerfNetwork_{RUN}_1,trace_id=PRIVATE_VALUE resource_size=512i 123'
        rows, _ = rum_events(line.encode(), 'identity')
        self.assertIsNone(rows[0]['trace_id']); self.assertTrue(rows[0]['trace_id_present'])
        self.assertFalse(rows[0]['span_id_present']); self.assertNotIn('PRIVATE_VALUE', json.dumps(rows))

    def test_quoted_multiline_sdk_fields_are_not_record_boundaries(self):
        raw = f'resource,view_name=FTPerfNetwork_{RUN}_1 resource_size=512i,request_header="{{\n  \\\"private\\\": \\\"DO-NOT-EXPORT\\\"\n}}" 123\n'
        rows, _ = rum_events(raw.encode(), 'identity')
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]['resource_size'], 512)
        self.assertNotIn('DO-NOT-EXPORT', json.dumps(rows))

    def test_only_allowlisted_markers_survive_identity_and_deflate(self):
        raw = line().encode()
        for body, encoding in [(raw, 'identity'), (zlib.compress(raw), 'deflate')]:
            markers, size = probe_markers(body, encoding)
            self.assertEqual(markers, [{'run_id': RUN, 'probe_index': 1}])
            self.assertEqual(size, len(raw))

    def test_rejects_truncated_oversized_and_unsupported_compression(self):
        for data, encoding in [(b'x' * (MAX_BODY + 1), 'identity'), (zlib.compress(b'x' * (MAX_DECODED + 1)), 'deflate'),
                               (zlib.compress(line().encode())[:-2], 'deflate'), (b'{}', 'gzip')]:
            with self.assertRaises(ValueError):
                probe_markers(data, encoding)

    def test_quoted_fake_marker_and_unknown_id_are_not_evidence(self):
        self.assertEqual(probe_markers(b'log,service=fixture message="run_id=fake,probe_index=1i" 123', 'identity')[0], [])
        self.assertEqual(probe_markers(line().replace(RUN, 'private-value').encode(), 'identity')[0], [])
        with self.assertRaises(ValueError):
            probe_markers(line().replace('probe_index=1i', 'probe_index=1i,probe_index=2i').encode(), 'identity')

    def test_reconciliation_preserves_loss_duplicates_and_dropped_receipt(self):
        rows = [{'markers': [{'run_id': RUN, 'probe_index': index}], 'time_ms': 1, 'response_status': status,
                 'response_sent': status == 200, 'mode': 'accept' if status else 'drop', 'encoding': 'identity'}
                for index, status in [(1, None), (1, 200), (1, 200), (2, 200)]]
        result = reconcile(rows, RUN, 3)
        self.assertEqual(result['missing_indices'], [3]); self.assertEqual(result['duplicate_indices'], [1])
        self.assertEqual(result['dropped_unique_count'], 1)

    def test_http_collector_persists_no_payload_query_or_headers(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'receipts.jsonl'
            collector = TransportCollector(path).start()
            try:
                request = urllib.request.Request(collector.url + '/v1/write/logging?token=private-query', data=line().encode(),
                                                 headers={'Authorization': 'private-header'})
                with urllib.request.urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 200)
            finally:
                collector.close()
            output = path.read_text()
            self.assertNotIn('private', output); self.assertNotIn('hidden', output)
            row = json.loads(output); self.assertTrue(row['response_sent']); self.assertEqual(row['markers'][0]['run_id'], RUN)


if __name__ == '__main__':
    unittest.main()
