"""Continuation decisions and evidence across adapters, without device workloads."""
import copy
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import android_runner
from pending_uploads import (apply_policy, pending_rows, history_rows, RecoveryProgress,
                             CARRYOVER_POLICY, CARRYOVER_REASON)
from test_upload_settlement_v4 import RUN, boundary
from test_profile_contract import arguments
from profile_contract import resolve_profile
from measurement_contract import status_dimensions
from portable_report_core import pair_identity_reasons


def row(identifier=RUN, pending=True):
    upload = boundary()
    upload['run_id'] = identifier
    if pending:
        upload.update(status='timeout', next_round_blocked=True)
        upload['queue_snapshot'].update(storage_record_count=5, empty=False)
    return ({'run_id': identifier, 'scenario': 'sdk_light', 'platform': 'android'},
            {'run_id': identifier, 'status': 'upload_pending' if pending else 'completed',
             'workload_status': 'completed', 'upload_completion': upload}, [])


def args(policy='wait'):
    return SimpleNamespace(pending_upload_policy=policy, platform='android', framework='native',
                           device='selected', target='simulator', upload_drain=boundary()['drain_policy'],
                           app=Path('app.apk'), profile=Path('profile.json'), fresh_install=False)


class PendingUploadsTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.redirect = redirect_stderr(self.output)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def test_default_wait_recovers_without_install_or_profile_override(self):
        recover = Mock()
        def observed(child):
            self.assertIsNone(child.app)
            self.assertIsNone(child.profile)
            self.assertEqual(child.run_id, RUN)
            self.assertEqual(child.upload_hard_seconds, 300)
            print(json.dumps({'settled': True}))
            return 0
        recover.side_effect = observed
        original = row()
        before = copy.deepcopy(original)
        evidence = apply_policy(args(), [original], recover)
        self.assertTrue(evidence['history_settled'])
        self.assertEqual(evidence['recovered_run_ids'], [RUN])
        self.assertEqual(original, before)
        self.assertIn('continuing the requested test', self.output.getvalue())

    def test_wait_can_drain_sdk_workers_but_force_cannot_drop_them(self):
        original = row()
        original[1]['upload_completion']['queue_snapshot']['pending_worker_count'] = 3
        def recover(child):
            print(json.dumps({'settled': True}))
            return 0
        self.assertTrue(apply_policy(args(), [original], recover)['history_settled'])
        with self.assertRaises(RuntimeError):
            apply_policy(args('force'), [original], recover)

    def test_fail_never_recovers_and_force_keeps_truthful_history(self):
        recover = Mock()
        with self.assertRaisesRegex(RuntimeError, 'pending'):
            apply_policy(args('fail'), [row()], recover)
        evidence = apply_policy(args('force'), [row()], recover)
        self.assertFalse(evidence['history_settled'])
        self.assertEqual(evidence['policy'], CARRYOVER_POLICY)
        self.assertEqual(evidence['carryover_run_ids'], [RUN])
        self.assertTrue(evidence['sdk_storage_retained'])
        recover.assert_not_called()

    def test_force_never_bypasses_running_missing_or_unclosed_work(self):
        for mutate in (lambda s: s.update(status='running'),
                       lambda s: s.pop('workload_status'),
                       lambda s: s.update(workload_status='stopped'),
                       lambda s: s['upload_completion'].update(producer_closed=False),
                       lambda s: s['upload_completion']['queue_snapshot'].update(pending_worker_count=1)):
            current = row()
            mutate(current[1])
            with self.subTest(summary=current[1]), self.assertRaises(RuntimeError):
                apply_policy(args('force'), [current], Mock())
        with self.assertRaises(RuntimeError):
            apply_policy(args('force'), [(row()[0], {}, [])], Mock())

    def test_timeout_and_cold_process_never_fall_back_to_force(self):
        for fail in (False, True):
            def recover(child):
                if fail:
                    raise RuntimeError('Original uploader is not running; cold recovery is unsupported')
                print(json.dumps({'settled': False}))
                return 1
            with self.subTest(cold=fail), self.assertRaisesRegex(RuntimeError, 'Next workload has not started'):
                apply_policy(args(), [row()], recover)

    def test_settled_successor_covers_recorded_carryover_without_editing_original(self):
        original = row()
        successor = row('successor', pending=False)
        successor[0]['process_boundary'] = {'policy': CARRYOVER_POLICY, 'carryover_run_ids': [RUN]}
        self.assertEqual(pending_rows([original, successor]), [])
        self.assertEqual(original[1]['status'], 'upload_pending')
        successor[0]['scenario'] = 'baseline'
        successor[1]['upload_completion']['status'] = 'not_required'
        self.assertEqual(pending_rows([original, successor]), [original])

    def test_force_baseline_cannot_claim_delivery_not_required_or_acceptance(self):
        run, summary, _ = row()
        run.update(scenario='baseline', process_boundary={'policy': CARRYOVER_POLICY})
        summary.update(status='completed', measurement_status='valid', delivery_status='not_required', verdict='pass')
        status = status_dimensions(run, summary)
        self.assertEqual(status['measurement'], 'exploratory')
        self.assertEqual(status['delivery'], 'pending')
        self.assertEqual(status['verdict'], 'inconclusive')
        self.assertEqual(status['sources']['measurement'], CARRYOVER_REASON)

    def test_forced_pair_excluded_even_if_claiming_fresh_installation(self):
        a = {'platform': 'android', 'scenario': 'sdk_light', 'cache_isolation': 'fresh_install',
             'process_boundary': {'policy': CARRYOVER_POLICY}}
        b = {'platform': 'android', 'scenario': 'baseline', 'cache_isolation': 'fresh_install'}
        result = pair_identity_reasons({'pair': {'kind': 'sdk_total', 'current': {'run': a}, 'reference': {'run': b}}})
        self.assertIn(CARRYOVER_REASON, result['pair']['reasons'])

    def test_history_missing_summary_or_symlink_is_not_authorized(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / RUN
            run_dir.mkdir()
            (run_dir / 'run.json').write_text(json.dumps(row()[0]))
            with self.assertRaises(RuntimeError):
                apply_policy(args('force'), history_rows(root), Mock())
            (root / 'alias').symlink_to(run_dir, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, 'symbolic link'):
                history_rows(root)

    def test_progress_is_bounded_sanitized_and_handles_wrapped_samples(self):
        with patch('pending_uploads.time.monotonic', side_effect=[10, 10, 12, 15]):
            progress = RecoveryProgress(RUN, 300)
            reader = Mock(return_value=json.dumps({'sample': {'database_record_count': 7,
                'inflight_request_count': 2, 'secret': 'never-print-this'}}))
            progress.update(reader)
            progress.update(reader)
            progress.update(reader)
        self.assertEqual(reader.call_count, 2)
        self.assertIn('records=7', self.output.getvalue())
        self.assertIn('inflight=2', self.output.getvalue())
        self.assertNotIn('never-print-this', self.output.getvalue())

    def test_profile_precedence_and_fresh_install_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'profile.json'
            path.write_text(json.dumps({'schema_version': 2, 'pending_upload_policy': 'fail'}))
            selected = arguments('android', ['--profile', str(path)], platform='android')
            _, evidence = resolve_profile(selected)
            self.assertEqual(selected.pending_upload_policy, 'fail')
            self.assertEqual(evidence['config_sources']['pending_upload_policy'], 'profile')
            selected = arguments('android', ['--profile', str(path), '--pending-upload-policy', 'force'], platform='android')
            _, evidence = resolve_profile(selected)
            self.assertEqual(evidence['resolved_config']['pending_upload_policy'], 'force')
            selected.fresh_install = True
            with self.assertRaisesRegex(ValueError, 'preserves SDK storage'):
                resolve_profile(selected)

    def test_android_force_stops_only_closed_owned_process_and_keeps_storage(self):
        run, summary, _ = row()
        calls = []
        def adb(device, *command, **options):
            calls.append(command)
            value = ''
            if 'pidof' in command: value = '345'
            elif 'ls' in command: value = RUN
            elif command[-1].endswith('/run.json'): value = json.dumps(run)
            elif command[-1].endswith('/summary.json'): value = json.dumps(summary)
            return SimpleNamespace(stdout=value, stderr='', returncode=0)
        with patch.object(android_runner, 'adb', side_effect=adb):
            evidence = android_runner.prepare_previous_uploads(args('force'))
        self.assertEqual(evidence['carryover_run_ids'], [RUN])
        self.assertIn(('shell', 'am', 'force-stop', android_runner.PACKAGE), calls)
        self.assertFalse(any('uninstall' in call or 'rm' in call or 'clear' in call for call in calls))
        summary['workload_status'] = 'running'
        calls.clear()
        with patch.object(android_runner, 'adb', side_effect=adb), self.assertRaises(RuntimeError):
            android_runner.prepare_previous_uploads(args('force'))
        self.assertFalse(any('force-stop' in call for call in calls))

    def test_comparison_reaches_next_gate_after_completed_pending_case(self):
        from contextlib import redirect_stdout, nullcontext
        from test_ios_compare import PreservedCompareTests
        from preserved_compare import execute_compare
        fixture = PreservedCompareTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        selected = arguments('ios', ['--mode', 'compare', '--repetitions', '1',
            '--duration-seconds', '1', '--warmup-seconds', '0', '--cooldown-seconds', '0'])
        profile, _ = resolve_profile(selected)
        selected.device, selected.target, selected.output = 'selected', 'simulator', fixture.output
        entered = []
        def fake_case(child, profile, source_environment):
            entered.append(child.scenario)
            if len(entered) == 3:
                raise RuntimeError('Fixture reached the next pre-launch recovery gate')
            captured = io.StringIO()
            with redirect_stdout(captured):
                code = fixture.fake_case(child, profile, source_environment)
            result = json.loads(captured.getvalue())
            if len(entered) == 2:
                path = Path(result['run_dir']) / 'summary.json'
                summary = json.loads(path.read_text())
                summary.update(status='upload_pending', workload_status='completed')
                summary['upload_completion'].update(status='timeout', next_round_blocked=True, producer_closed=True)
                path.write_text(json.dumps(summary))
                result.update(status='upload_pending', workload_status='completed', upload_completion=summary['upload_completion'])
                code = 1
            print(json.dumps(result))
            return code
        with redirect_stdout(io.StringIO()):
            self.assertEqual(execute_compare(selected, profile, fake_case, lambda path: nullcontext({})), 1)
        self.assertEqual(entered, ['baseline', 'sdk_light', 'baseline'])
        matrix = json.loads((fixture.output / 'matrix.json').read_text())
        self.assertEqual(matrix['cases'][1]['status'], 'completed')
        self.assertEqual(matrix['cases'][1]['delivery_status'], 'pending')
        self.assertEqual(matrix['cases'][3]['status'], 'pending')

    def test_carryover_is_visible_in_single_matrix_and_word_reports(self):
        import importlib.util
        from test_matrix_report import MatrixReportTests
        from generate_report import generate
        from generate_matrix_report import summarize, render
        fixture = MatrixReportTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        directory = fixture.run_fixture('forced-report', changes=lambda run: run.update(
            process_boundary={'policy': CARRYOVER_POLICY, 'carryover_run_ids': ['prior']}))
        single = generate(directory)
        matrix = summarize([directory])
        self.assertEqual(single['status_dimensions'], matrix['runs'][0]['status_dimensions'])
        self.assertIn(CARRYOVER_REASON, (directory / 'report.html').read_text())
        self.assertIn(CARRYOVER_REASON, render(matrix, [directory]))
        # Explicit legacy templates must fail instead of dropping the warning.
        import subprocess, sys
        root = Path(__file__).resolve().parents[2]
        for script in ('generate_perf_report.py', 'generate_perf_word_report.py'):
            run_path = directory / 'run.json'
            metadata = json.loads(run_path.read_text())
            metadata['platform'] = 'android'
            run_path.write_text(json.dumps(metadata))
            result = subprocess.run([sys.executable, str(root / 'android/ft-perf-test-app/tools/perf' / script),
                str(directory), '--legacy-layout'], text=True, capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('forced carryover', result.stderr)
            metadata['platform'] = 'cocos'
            run_path.write_text(json.dumps(metadata))
        if importlib.util.find_spec('docx'):
            from generate_word_report import build_analysis, render_docx
            from docx import Document
            analysis = build_analysis([directory])
            self.assertEqual(single['status_dimensions'], analysis['runs'][0]['status_dimensions'])
            output = fixture.root / 'forced.docx'
            render_docx(analysis, output)
            self.assertIn(CARRYOVER_REASON, '\n'.join(p.text for p in Document(output).paragraphs))

    def test_android_process_replacement_is_not_stopped(self):
        run, summary, _ = row()
        pids = iter(['123', '456'])
        def adb(device, *command, **options):
            value = ''
            if 'pidof' in command: value = next(pids)
            elif 'ls' in command: value = RUN
            elif command[-1].endswith('/run.json'): value = json.dumps(run)
            elif command[-1].endswith('/summary.json'): value = json.dumps(summary)
            self.assertNotIn('force-stop', command)
            return SimpleNamespace(stdout=value, stderr='', returncode=0)
        with patch.object(android_runner, 'adb', side_effect=adb), self.assertRaisesRegex(RuntimeError, 'changed'):
            android_runner.prepare_previous_uploads(args('force'))


if __name__ == '__main__':
    unittest.main()
