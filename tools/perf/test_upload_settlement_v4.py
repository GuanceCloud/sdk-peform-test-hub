"""Shared v4 policy and append-only recovery contract fixtures."""
import json
import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drain_policy import DEFAULT, resolve, collection_budget
from upload_settlement import (require_settled_upload, settled_v4, read_recovery_attempts,
                               attach_recovery_evidence)


RUN = '1234567890000-a1b2c3d4'


def boundary():
    return {'version': 4, 'run_id': RUN, 'policy': 'progress_aware_queue_drain_v1',
            'drain_policy': dict(DEFAULT), 'status': 'queue_empty',
            'next_round_blocked': False, 'producer_closed': True,
            'consecutive_empty_samples': 3,
            'queue_coverage': ['aggregate_sdk_database', 'replay_resource_files',
                               'inflight_sdk_requests', 'producer_workers'],
            'queue_snapshot': {'readable': True, 'empty': True,
                               'storage_record_count': 0, 'replay_pending_file_count': 0,
                               'inflight_request_count': 0, 'pending_worker_count': 0,
                               'discard_count': 0, 'upload_rejected_count': 0}}


class UploadSettlementV4Tests(unittest.TestCase):
    def test_recovery_export_matches_identity_and_only_appends_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original, recovery = root / 'original', root / 'recovery'
            original.mkdir(); recovery.mkdir()
            identity = json.dumps({'run_id': RUN, 'build_identity': 'same-build'})
            for path in (original, recovery):
                (path / 'run.json').write_text(identity)
            (original / 'summary.json').write_text('retained-original-summary')
            first = json.dumps({'run_id': RUN, 'attempt_id': 'first'}) + '\n'
            second = json.dumps({'run_id': RUN, 'attempt_id': 'second'}) + '\n'
            (original / 'upload-recovery.jsonl').write_text(first)
            (recovery / 'upload-recovery.jsonl').write_text(first + second)
            detail = recovery / 'upload-recovery' / 'second'
            detail.mkdir(parents=True)
            (detail / 'sdk_diagnostics.json').write_text('{"records":1}')
            attempts = attach_recovery_evidence(original, recovery)
            self.assertEqual([row['attempt_id'] for row in attempts], ['first', 'second'])
            self.assertEqual((original / 'upload-recovery.jsonl').read_text(), first + second)
            self.assertEqual((original / 'summary.json').read_text(), 'retained-original-summary')
            self.assertEqual((original / 'run.json').read_text(), identity)
            self.assertEqual((original / 'upload-recovery' / 'second' / 'sdk_diagnostics.json').read_text(), '{"records":1}')
            # Re-exporting the same attempt is safe; conflicting history is not.
            attach_recovery_evidence(original, recovery)
            (recovery / 'upload-recovery.jsonl').write_text(second)
            with self.assertRaisesRegex(RuntimeError, 'replace retained evidence'):
                attach_recovery_evidence(original, recovery)
            (recovery / 'run.json').write_text(json.dumps({'run_id': RUN, 'build_identity': 'other-build'}))
            with self.assertRaisesRegex(RuntimeError, 'does not match'):
                attach_recovery_evidence(original, recovery)

    def test_native_ios_legacy_numeric_false_keeps_all_queue_checks(self):
        run = {'run_id': RUN, 'platform': 'ios', 'scenario': 'sdk_light'}
        summary = {'run_id': RUN, 'status': 'completed', 'workload_status': 'completed',
                   'upload_completion': boundary()}
        summary['upload_completion']['next_round_blocked'] = 0
        original = copy.deepcopy(summary)
        require_settled_upload(run, summary)
        self.assertEqual(summary, original)
        self.assertIs(type(summary['upload_completion']['next_round_blocked']), int)
        # Only the native iOS writer's boxed C false is supported, not general
        # truthiness coercion or relaxation of the strict v4 contract.
        self.assertFalse(settled_v4(RUN, summary['upload_completion']))
        for platform in ('android', 'cocos', None):
            with self.subTest(platform=platform), self.assertRaises(RuntimeError):
                require_settled_upload({**run, 'platform': platform, 'native_platform': 'ios'}, summary)
        for value in (1, -1, 'false', '0', 0.0, None):
            changed = copy.deepcopy(summary)
            changed['upload_completion']['next_round_blocked'] = value
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                require_settled_upload(run, changed)
        for scope, field, value in (
                ('boundary', 'run_id', 'other'), ('boundary', 'producer_closed', False),
                ('boundary', 'status', 'timeout'), ('boundary', 'version', 99),
                ('boundary', 'policy', 'unknown'), ('boundary', 'consecutive_empty_samples', 2),
                ('boundary', 'queue_coverage', ['aggregate_sdk_database']),
                ('queues', 'readable', False), ('queues', 'empty', False),
                ('queues', 'storage_record_count', 1), ('queues', 'replay_pending_file_count', 1),
                ('queues', 'inflight_request_count', 1), ('queues', 'pending_worker_count', 1),
                ('queues', 'discard_count', 1), ('queues', 'upload_rejected_count', 1)):
            changed = copy.deepcopy(summary)
            target = changed['upload_completion']
            if scope == 'queues':
                target = target['queue_snapshot']
            target[field] = value
            with self.subTest(scope=scope, field=field), self.assertRaises(RuntimeError):
                require_settled_upload(run, changed)

    def test_policy_precedence_bounds_and_outer_budget(self):
        policy = resolve({'hard_seconds': 240}, {'hard_seconds': 300, 'step_seconds': 15})
        self.assertEqual(policy['hard_seconds'], 300)
        self.assertEqual(policy['step_seconds'], 15)
        self.assertEqual(collection_budget({'duration_seconds': 60, 'warmup_seconds': 10,
                                            'cooldown_seconds': 15}, 2, policy), 815)
        for change in ({'soft_seconds': 0}, {'hard_seconds': 119}, {'sample_seconds': 0},
                       {'empty_samples': 1}, {'version': 2}, {'unknown': 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve(overrides=change)

    def test_readable_whole_run_queue_is_required(self):
        self.assertTrue(settled_v4(RUN, boundary()))
        mutations = [
            ('status', 'timeout'), ('producer_closed', False),
            ('consecutive_empty_samples', 2), ('queue_coverage', ['aggregate_sdk_database']),
        ]
        for field, value in mutations:
            with self.subTest(field=field):
                changed = boundary(); changed[field] = value
                self.assertFalse(settled_v4(RUN, changed))
        for field, value in [('readable', False), ('empty', False),
                             ('storage_record_count', 1), ('replay_pending_file_count', 1),
                             ('inflight_request_count', 1), ('pending_worker_count', 1),
                             ('discard_count', 1), ('upload_rejected_count', 1),
                             ('storage_record_count', None)]:
            with self.subTest(field=field):
                changed = boundary(); changed['queue_snapshot'][field] = value
                self.assertFalse(settled_v4(RUN, changed))

    def test_recovery_preserves_original_timeout_and_can_retry(self):
        run = {'run_id': RUN, 'platform': 'android', 'scenario': 'sdk_light'}
        original = {'run_id': RUN, 'status': 'upload_pending', 'workload_status': 'completed',
                    'upload_completion': {'version': 3, 'run_id': RUN, 'status': 'timeout'}}
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            raw = json.dumps(original)
            (path / 'summary.json').write_text(raw)
            failed = {'version': 1, 'run_id': RUN, 'attempt_id': 'first', 'status': 'pending',
                      'upload_completion': {'status': 'timeout'}}
            success = {'version': 1, 'run_id': RUN, 'attempt_id': 'second', 'status': 'completed',
                       'identity_verified': True, 'config_verified': True,
                       'storage_owner_verified': True, 'upload_completion': boundary()}
            log = path / 'upload-recovery.jsonl'
            log.write_text(json.dumps(failed) + '\n')
            with self.assertRaises(RuntimeError):
                require_settled_upload(run, original, read_recovery_attempts(path))
            with log.open('a') as stream:
                stream.write(json.dumps(success) + '\n')
            require_settled_upload(run, original, read_recovery_attempts(path))
            self.assertEqual((path / 'summary.json').read_text(), raw)
            for field in ('identity_verified', 'config_verified', 'storage_owner_verified'):
                changed = dict(success, **{field: False})
                with self.assertRaises(RuntimeError):
                    require_settled_upload(run, original, [failed, changed])
            with self.assertRaises(RuntimeError):
                require_settled_upload(run, {**original, 'workload_status': 'interrupted'}, [success])

    def test_known_ios_boxed_false_keeps_every_settlement_gate(self):
        run = {'run_id': RUN, 'platform': 'ios', 'schema_version': 3,
               'sdk_version': '1.6.8-alpha.8', 'scenario': 'sdk_light'}
        value = boundary()
        value['next_round_blocked'] = 0
        value['queue_snapshot']['database_record_count'] = value['queue_snapshot'].pop('storage_record_count')
        original = json.dumps(value)
        self.assertTrue(settled_v4(RUN, value, run))
        require_settled_upload(run, {'run_id': RUN, 'status': 'completed',
                                    'workload_status': 'completed', 'upload_completion': value})
        self.assertEqual(json.dumps(value), original)
        for key, replacement in (('platform', 'android'), ('schema_version', 2), ('sdk_version', 'unknown')):
            self.assertFalse(settled_v4(RUN, value, {**run, key: replacement}))
        for key in ('database_record_count', 'inflight_request_count', 'upload_rejected_count'):
            changed = json.loads(original); changed['queue_snapshot'][key] = 1
            self.assertFalse(settled_v4(RUN, changed, run))
        for flag in (1, True, None, '0'):
            changed = json.loads(original); changed['next_round_blocked'] = flag
            self.assertFalse(settled_v4(RUN, changed, run))


if __name__ == '__main__':
    unittest.main()
