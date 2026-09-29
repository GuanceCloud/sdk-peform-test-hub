import json
from pathlib import Path
import tempfile
import unittest

from generate_report import generate
from verify_ios_gate import CORE_CASES, REVIEW_CHECKS, verify
from test_measurement_contract import CONTRACT


class IOSGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        (self.root / 'review.txt').write_text('Synthetic unit-test evidence; not a device measurement.')
        self.manifest = {'schema_version': 1, 'runs': [], 'review': {
            'reviewer': 'unit-test fixture', 'reviewed_at': '2026-09-15T00:00:00Z',
            'checks': {key: {'status': 'passed', 'notes': 'Synthetic test only', 'artifacts': ['review.txt']}
                       for key in REVIEW_CHECKS}}}
        for scenario, rate in CORE_CASES:
            for repeat in range(3):
                run_id = f'{scenario}-{rate}-{repeat}'
                directory = self.root / run_id; directory.mkdir()
                self.manifest['runs'].append(run_id)
                config = {'duration_seconds': 60, 'rate_per_second': rate, 'thread_count': 2,
                          'enable_log': True, 'enable_rum': True, 'enable_trace': True, 'enable_session_replay': True}
                run = {'run_id': run_id, 'platform': 'ios', 'native_platform': 'ios', 'scenario': scenario,
                       'measurement_contract': CONTRACT, 'build_identity': 'synthetic-build',
                       'environment': {'thermal_state': 0, 'low_power_mode': False},
                       'device': {'model': 'synthetic-device', 'os_version': 'unit-test', 'simulator': False},
                       'build_type': 'release', 'sdk_version': 'test', 'cache_isolation': 'fresh_install',
                       'http_workload_id': 'fixture-512', 'config': config, 'effective_config': {'test': True},
                       'requested_config': {'measurement': {'sample_interval_ms': 1000}}}
                self.write(directory / 'run.json', run)
                self.write(directory / 'summary.json', {'run_id': run_id, 'status': 'completed'})
                for filename, rows in {
                    'stress.jsonl': [{'run_id': run_id, 'phase': 'complete', 'duration_ms': 60000}],
                    'resource_samples.jsonl': [{'run_id': run_id, 'phase': 'measured', 'sample_interval_ms': 1000,
                                               'cpu_process_pct_total': 1, 'memory_phys_footprint_bytes': 1024} for _ in range(60)],
                    'compatibility.jsonl': [{'run_id': run_id, 'case_id': case, 'status': 'passed'}
                                             for case in ('sdk.init', 'replay.rum_context')],
                }.items():
                    (directory / filename).write_text(''.join(json.dumps(row) + '\n' for row in rows))
                generate(directory)

    def tearDown(self):
        self.temporary.cleanup()

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value))

    def result(self):
        path = self.root / 'manifest.json'; self.write(path, self.manifest)
        return verify(path)

    def test_complete_evidence_is_verified_with_hashes(self):
        result = self.result()
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(len(result['run_ids']), 12)
        self.assertEqual(len(result['evidence_digest']), 64)

    def test_backend_ingestion_is_not_a_gate_requirement(self):
        # Historical manifests may still include this unrelated, unfinished check.
        self.manifest['review']['checks']['network_online_ingestion'] = {
            'status': 'pending', 'notes': '', 'artifacts': []}
        self.assertEqual(self.result()['status'], 'verified')
        del self.manifest['review']['checks']['network_online_ingestion']
        self.assertEqual(self.result()['status'], 'verified')

    def test_simulator_cannot_open_gate(self):
        path = self.root / self.manifest['runs'][0] / 'run.json'
        run = json.loads(path.read_text()); run['device']['simulator'] = True; self.write(path, run)
        result = self.result()
        self.assertEqual(result['status'], 'pending')
        self.assertTrue(any('Simulator' in reason for reason in result['reasons']))

    def test_legacy_numeric_device_boolean_is_normalized_without_accepting_simulator(self):
        path = self.root / self.manifest['runs'][0] / 'run.json'
        run = json.loads(path.read_text()); run['device']['simulator'] = 0; self.write(path, run)
        self.assertEqual(self.result()['status'], 'verified')
        run['device']['simulator'] = 1; self.write(path, run)
        self.assertEqual(self.result()['status'], 'pending')

    def test_transport_review_flags_without_artifacts_are_insufficient(self):
        self.manifest['review']['checks']['network_offline_buffer_and_recovery']['artifacts'] = []
        self.assertEqual(self.result()['status'], 'pending')

    def test_duplicate_run_and_modified_report_are_rejected(self):
        self.manifest['runs'][1] = self.manifest['runs'][0]
        path = self.root / self.manifest['runs'][2] / 'report_summary.json'
        report = json.loads(path.read_text()); report['resource_statistics'] = {}; self.write(path, report)
        reasons = self.result()['reasons']
        self.assertTrue(any('Duplicate' in reason for reason in reasons))
        self.assertTrue(any('do not match raw' in reason for reason in reasons))

    def test_evidence_paths_cannot_escape_package(self):
        self.manifest['review']['checks']['network_offline_buffer_and_recovery']['artifacts'] = ['../outside.json']
        self.assertTrue(any('escapes' in reason for reason in self.result()['reasons']))


if __name__ == '__main__':
    unittest.main()
