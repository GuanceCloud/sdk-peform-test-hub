import copy
import importlib.util
import json
from pathlib import Path
import unittest

from validate_configs import validate

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('ios_transport', ROOT / 'ios/tools/run_transport_suite.py')
suite = importlib.util.module_from_spec(spec); spec.loader.exec_module(suite)
RUN = '1789422446757-9c248245-a9f3-4575-aabf-5af8207562c3'


class IOSTransportTests(unittest.TestCase):
    def fixture(self):
        run = {'run_id': RUN, 'probe_count': 12, 'network_probe_mode': 'manual_flush',
               'effective_config': {'FTSDKConfig': {'autoSync': False, 'compressIntakeRequests': True, 'syncPageSize': 5, 'syncSleepTime': 200}}}
        summary = {'status': 'completed', 'end_time_ms': 9000}
        events = [{'case_id': 'network.probes_generated', 'time_ms': 1000, 'status': 'passed', 'details': {'probe_count': 12}},
                  {'case_id': 'network.manual_flush_invoked', 'time_ms': 4000, 'status': 'observed'}]
        rows = [{'markers': [{'run_id': RUN, 'probe_index': i} for i in range(start, min(start+5, 13))],
                 'time_ms': 4000+part*200, 'response_status': 200, 'response_sent': True, 'mode': 'accept', 'encoding': 'deflate', 'parse_status': 'parsed'}
                for part, start in enumerate((1, 6, 11))]
        return run, summary, events, rows

    def test_manual_sync_requires_boundary_and_exact_delivery(self):
        values = self.fixture()
        self.assertEqual(suite.assess(*values, 'accept', 0)['status'], 'passed')
        for change in ('early', 'duplicate', 'missing', 'late'):
            run, summary, events, rows = copy.deepcopy(values)
            if change == 'early': rows[0]['time_ms'] = 3900
            if change == 'duplicate': rows.append(copy.deepcopy(rows[0]))
            if change == 'missing': rows[0]['markers'].pop()
            if change == 'late': rows[0]['time_ms'] = 10000
            self.assertEqual(suite.assess(run, summary, events, rows, 'accept', 0)['status'], 'failed', change)

    def test_automatic_sync_rejects_manual_flush(self):
        run, summary, events, rows = self.fixture()
        run['network_probe_mode'] = 'automatic'; run['effective_config']['FTSDKConfig']['autoSync'] = True
        self.assertEqual(suite.assess(run, summary, events, rows, 'accept', 0)['status'], 'failed')
        self.assertEqual(suite.assess(run, summary, events[:1], rows, 'accept', 0)['status'], 'passed')

    def test_fault_requires_observed_disconnect_without_success(self):
        run, summary, events, rows = self.fixture()
        self.assertEqual(suite.assess(run, summary, events, rows, 'drop', 0)['status'], 'failed')
        for row in rows: row.update(response_status=None, response_sent=False, mode='drop')
        self.assertEqual(suite.assess(run, summary, events, rows, 'drop', 0)['status'], 'passed')
        self.assertEqual(suite.assess(run, summary, events, [], 'drop', 0)['status'], 'failed')

    def test_all_suite_profiles_are_valid(self):
        for name, automatic, compress, page, sleep, mode, fresh in suite.CASES:
            profile = json.loads((ROOT / 'ios/configs/native-network.json').read_text())
            profile['sdk_config']['FTSDKConfig'].update(autoSync=automatic, compressIntakeRequests=compress, syncPageSize=page, syncSleepTime=sleep)
            validate(profile)

    def test_timing_difference_is_visible_without_fabricating_configuration_success(self):
        run, summary, events, rows = self.fixture()
        rows[1]['time_ms'] = 4008; rows[2]['time_ms'] = 4013
        result = suite.assess(run, summary, events, rows, 'accept', 0)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['observed_inter_request_gaps_ms'], [8, 5])
        self.assertEqual(result['sync_sleep_timing_validation'], 'review_required')
        self.assertTrue(result['observations'])


if __name__ == '__main__':
    unittest.main()
