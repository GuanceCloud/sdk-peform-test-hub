import http.client
import io
from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import zlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit
from unittest.mock import Mock

from http_fixture import BrowsingHTTPServer, Fixture, workload_fixture, monitor_capacity


class BrowsingFixtureTest(unittest.TestCase):
    def test_configured_workers_serve_request_while_more_than_default_limit_are_held(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'requests.jsonl'
            held = []
            with workload_fixture(output, 'browsing_v4', workers=256) as environment:
                url = urlsplit(environment['FT_PERF_HTTP_URL'])
                try:
                    for _ in range(20):
                        held.append(socket.create_connection((url.hostname, url.port), timeout=2))
                    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=1)
                    try:
                        connection.request('GET', '/workload', headers={'x-ft-perf-request-id': 'measured-4067'})
                        response = connection.getresponse()
                        self.assertEqual((response.status, len(response.read())), (200, 4096))
                    finally:
                        connection.close()
                finally:
                    for connection in held:
                        connection.close()
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            receipt = next(row for row in rows if row['kind'] == 'workload')
            complete = next(row for row in rows if row['kind'] == 'fixture_response_complete')
            self.assertEqual(receipt['server_worker_limit'], 256)
            self.assertGreater(receipt['server_worker_active_count'], 16)
            self.assertEqual(receipt['connection_admission_wait_ms'], 0)
            self.assertEqual(receipt['request_id'], complete['request_id'])
            self.assertGreaterEqual(complete['server_response_write_duration_ms'], 0)
            self.assertIn('client receipt unconfirmed', complete['scope'])
            self.assertFalse(any(row.get('event') == 'worker_limit_reached' for row in rows))
            self.assertEqual(rows[-1]['server_worker_active_count'], 0)

    def test_worker_bounds_and_request_identity_privacy(self):
        for workers in (0, 257, -1, 1.5, True, '256'):
            with self.subTest(workers=workers), self.assertRaisesRegex(ValueError, '1 to 256'):
                BrowsingHTTPServer(('127.0.0.1', 0), Fixture, worker_limit=workers)
        handler = object.__new__(Fixture)
        for value in ('private-token', 'https://private.example/path', 'measured-0', 'measured-1\nsecret'):
            handler.headers = {'x-ft-perf-request-id': value}
            self.assertIsNone(handler.request_identity())
        handler.headers = {'x-ft-perf-request-id': 'warmup-1'}
        self.assertEqual(handler.request_identity(), 'warmup-1')

    def test_independent_monitor_observes_saturation_while_accept_is_blocked(self):
        original_threads = set(threading.enumerate())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'requests.jsonl'
            with workload_fixture(output, 'browsing_v4') as environment:
                url = urlsplit(environment['FT_PERF_HTTP_URL'])
                connections = []
                try:
                    for _ in range(17):
                        connections.append(socket.create_connection((url.hostname, url.port), timeout=2))
                    deadline = time.monotonic() + 2.5
                    while True:
                        rows = [json.loads(line) for line in output.read_text().splitlines()
                                if line.endswith('}')]
                        saturated = [row for row in rows if row.get('event') == 'sample'
                                     and row.get('server_accept_waiting_for_worker')]
                        if saturated:
                            self.assertEqual(saturated[-1]['server_worker_active_count'], 16)
                            self.assertGreater(saturated[-1]['server_accept_wait_ms'], 0)
                            break
                        self.assertLess(time.monotonic(), deadline, 'Independent monitor did not record saturation')
                        time.sleep(.02)
                finally:
                    for connection in connections:
                        connection.close()
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual(rows[-1]['event'], 'closed')
            self.assertEqual(rows[-1]['server_worker_active_count'], 0)
            self.assertFalse(rows[-1]['server_accept_waiting_for_worker'])
        self.assertFalse(any(thread.name == 'fixture-capacity-monitor' and thread not in original_threads
                             for thread in threading.enumerate()))

    def test_log_follower_counts_live_samples_separately_from_retained_history(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'requests.jsonl'
            historic = {'kind': 'fixture_capacity', 'event': 'sample', 'server_worker_active_count': 16,
                        'server_worker_limit': 16, 'server_accept_wait_ms': 1000}
            output.write_text(json.dumps(historic) + '\n')
            def append():
                with output.open('a') as stream:
                    stream.write(json.dumps({**historic, 'event': 'worker_limit_reached'}) + '\n')
                    stream.write(json.dumps({**historic, 'server_worker_active_count': 2,
                                             'server_accept_wait_ms': 0}) + '\n')
            timer = threading.Timer(.05, append)
            timer.start()
            capture = io.StringIO()
            try:
                with redirect_stdout(capture):
                    monitor_capacity(output, .35)
            finally:
                timer.join()
            rows = [json.loads(line) for line in capture.getvalue().splitlines()]
            self.assertEqual(rows[0]['status'], 'last_recorded_sample')
            result = rows[-1]
            self.assertEqual(result['live_sample_count'], 1)
            self.assertEqual(result['worker_limit_samples'], 0)
            self.assertEqual(result['worker_limit_events'], 1)
            self.assertEqual(result['sampled_active_workers_peak'], 2)

    def test_burst_waits_without_exceeding_workers_or_losing_queued_connections(self):
        with tempfile.TemporaryDirectory() as directory:
            class Handler(Fixture):
                output = Path(directory) / 'requests.jsonl'
                browsing = close_after_response = True
                body = b'x' * 4096
            server = BrowsingHTTPServer(('127.0.0.1', 0), Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            held, queued = [], []
            try:
                # Sixteen incomplete headers occupy the existing workers.
                # Eight additional connections exceed the old default backlog.
                for _ in range(server.worker_limit):
                    held.append(socket.create_connection(server.server_address, timeout=2))
                deadline = time.monotonic() + 2
                while server.capacity_evidence()['server_worker_active_count'] != 16:
                    self.assertLess(time.monotonic(), deadline, 'Workers did not become occupied')
                    time.sleep(.005)
                for _ in range(8):
                    connection = socket.create_connection(server.server_address, timeout=2)
                    queued.append(connection)
                    connection.sendall(b'GET /workload HTTP/1.1\r\nHost: fixture\r\n\r\n')
                for connection in held:
                    connection.close()
                held.clear()
                for connection in queued:
                    response = http.client.HTTPResponse(connection)
                    response.begin()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(len(response.read()), 4096)
                    response.close()
                self.assertEqual(server.capacity_evidence()['server_worker_peak_count'], 16)
            finally:
                for connection in held + queued:
                    connection.close()
                server.shutdown()
                server.server_close()
                worker.join()
            rows = [json.loads(line) for line in Handler.output.read_text().splitlines()]
            workload = [row for row in rows if row['kind'] == 'workload']
            self.assertEqual(len(workload), 8)
            self.assertTrue(all(row['server_listen_backlog'] == 256 for row in workload))
            self.assertTrue(all(row['server_worker_active_count'] <= 16 for row in workload))
            self.assertTrue(any(row['connection_admission_wait_ms'] > 0 for row in workload))
            self.assertTrue(any(row.get('event') == 'worker_limit_reached' for row in rows))
            self.assertTrue(any(row.get('event') == 'worker_admitted_after_wait' for row in rows))
            self.assertEqual(server.capacity_evidence()['server_worker_active_count'], 0)
            self.assertEqual(server.admissions, {})

    def test_disconnected_response_records_sanitized_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            for error in (BrokenPipeError, ConnectionResetError, TimeoutError):
                with self.subTest(error=error.__name__):
                    handler = object.__new__(Fixture)
                    handler.browsing = handler.close_after_response = True
                    handler.request_version = 'HTTP/1.1'
                    handler.requestline = 'GET /workload HTTP/1.1'
                    handler.command = 'GET'
                    handler.output = Path(directory) / 'failures.jsonl'
                    handler.wfile = Mock()
                    handler.wfile.write.side_effect = error('private request URL or payload')
                    handler.reply(200, b'private body')
                    self.assertTrue(handler.close_connection)
            text = handler.output.read_text()
            rows = [json.loads(line) for line in text.splitlines()]
            self.assertEqual([row['error_type'] for row in rows],
                             ['BrokenPipeError', 'ConnectionResetError', 'TimeoutError'])
            self.assertTrue(all(row['kind'] == 'fixture_response_failure' for row in rows))
            self.assertNotIn('private', text)

    def test_idle_clients_do_not_starve_another_workload_request(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'requests.jsonl'
            with workload_fixture(output, 'browsing_v4') as environment:
                url = urlsplit(environment['FT_PERF_HTTP_URL'])
                connections = []
                try:
                    # Keep the first 16 client objects open. Idle connections
                    # must not occupy all workers and stall the next request.
                    for _ in range(17):
                        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=1)
                        connections.append(connection)
                        connection.request('GET', '/workload')
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(len(response.read()), 4096)
                finally:
                    for connection in connections:
                        connection.close()
            rows = [json.loads(line) for line in output.read_text().splitlines()
                    if json.loads(line)['kind'] == 'workload']
            self.assertEqual(len(rows), 17)
            self.assertTrue(all(row['connection_policy'] == 'http11_close_after_response_v1'
                                for row in rows))

    def test_medium_rate_serves_fixed_bodies_and_images_without_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'requests.jsonl'
            with workload_fixture(output, 'browsing_v4') as environment:
                url = urlsplit(environment['FT_PERF_HTTP_URL'])
                def request(index):
                    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=2)
                    try:
                        image = index in (0, 50)
                        path = ('/workload?image=0&identity=medium-probe&phase=measured&cycle='
                                + str(index // 50)) if image else '/workload'
                        connection.request('GET', path)
                        response = connection.getresponse()
                        return response.status, len(response.read()), image
                    finally:
                        connection.close()
                # A bounded, two-second transport probe; no device or SDK run.
                with ThreadPoolExecutor(max_workers=4) as clients:
                    started = time.monotonic()
                    futures = []
                    for index in range(100):
                        remaining = index / 50 - (time.monotonic() - started)
                        if remaining > 0:
                            time.sleep(remaining)
                        futures.append(clients.submit(request, index))
                    for future in futures:
                        status, length, image = future.result()
                        self.assertEqual(status, 200)
                        self.assertEqual(length, 16384 if image else 4096)
            rows = [json.loads(line) for line in output.read_text().splitlines()
                    if json.loads(line)['kind'] == 'workload']
            self.assertEqual(len(rows), 100)
            self.assertEqual(sum(row['network_image'] for row in rows), 2)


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
        self.assertFalse(response.will_close)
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
