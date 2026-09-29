"""Pre-launch upload policy shared by native and framework adapters.

This module owns decisions, evidence and progress; adapters own transport and PID
checks. It never clears storage or treats a completed workload as delivery.
"""
import copy
from contextlib import redirect_stdout
import io
import json
import re
import sys
import time

from upload_settlement import require_settled_upload, read_recovery_attempts

POLICIES = ('wait', 'fail', 'force')
CARRYOVER_POLICY = 'forced_preserved_process_v1'
CARRYOVER_REASON = 'Previous SDK uploads may affect this run; excluded from isolated overhead and acceptance'


def history_rows(root):
    if not root.is_dir():
        raise RuntimeError('Run history is unavailable; refusing to replace the app process')
    rows = []
    for path in [root, *root.rglob('*')]:
        if path.is_symlink():
            raise RuntimeError('Run history contains a symbolic link')
        if path.is_dir() and (path / 'run.json').exists():
            run = json.loads((path / 'run.json').read_text())
            summary = json.loads((path / 'summary.json').read_text()) if (path / 'summary.json').is_file() else {}
            rows.append((run, summary, read_recovery_attempts(path)))
    return sorted(rows, key=lambda row: (row[0].get('start_time_ms', 0), row[0].get('run_id', '')))


def pending_rows(rows):
    pending, covered = [], set()
    for run, summary, attempts in rows:
        if not isinstance(run, dict) or not isinstance(summary, dict):
            raise RuntimeError('Unreadable prior run or summary; refusing to replace the app process')
        identifier = run.get('run_id')
        if not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,159}', identifier):
            raise RuntimeError('Unverified previous run identity')
        if summary.get('run_id') != identifier:
            raise RuntimeError('Previous run is active or incomplete; uploads cannot be bypassed')
        try:
            require_settled_upload(run, summary, attempts)
        except RuntimeError:
            pending.append((run, summary, attempts))
        else:
            # A later full shared-queue drain covers its recorded carryover.
            boundary = run.get('process_boundary') or {}
            if boundary.get('policy') == CARRYOVER_POLICY and (summary.get('upload_completion') or {}).get('status') != 'not_required':
                covered.update(boundary.get('carryover_run_ids', []))
    return [row for row in pending if row[0]['run_id'] not in covered]


def require_finished_workload(run, summary):
    if (summary.get('run_id') != run.get('run_id')
            or summary.get('status') not in ('completed', 'upload_pending', 'failed', 'stopped')
            or summary.get('workload_status') != 'completed'):
        raise RuntimeError('Previous workload is active or incomplete; wait and force cannot start another workload')


def require_closed_workload(run, summary):
    boundary = summary.get('upload_completion') or {}
    queues = boundary.get('queue_snapshot') or {}
    if (summary.get('status') not in ('completed', 'upload_pending', 'failed', 'stopped')
            or summary.get('workload_status') != 'completed'
            or boundary.get('run_id') != run.get('run_id')
            or boundary.get('producer_closed') is not True
            or ('pending_worker_count' in queues and queues['pending_worker_count'] != 0)):
        raise RuntimeError('Previous workload has not settled: active work or unverified producer closure; wait and force cannot start another workload')


def recovery_arguments(args, run_id):
    child = copy.copy(args)
    child.mode = 'recover-uploads'
    child.recover_uploads = True
    child.run_id = run_id
    child.app = child.profile = child.resume = None
    child.fresh_install = child.preflight = False
    child.output = None  # Adapter allocates a unique retained evidence directory.
    for key, value in getattr(args, 'upload_drain', {}).items():
        if key != 'version':
            setattr(child, 'upload_' + key, value)
    return child


def apply_policy(args, rows, recover):
    """Return truthful launch evidence; fail before launch if recovery fails."""
    rows = list(rows)
    pending = pending_rows(rows)
    policy = getattr(args, 'pending_upload_policy', None) or 'wait'
    if policy not in POLICIES:
        raise ValueError('Invalid pending upload policy')
    evidence = {'version': 1, 'pending_upload_policy': policy,
                'policy': 'settled_preserved_process_v1', 'history_settled': True,
                'sdk_storage_retained': True,
                'previous_run_id': rows[-1][0]['run_id'] if rows else None,
                'carryover_run_ids': [],
                'settled_history_run_ids': [r['run_id'] for r, _, _ in rows if r['run_id'] not in {p[0]['run_id'] for p in pending}]}
    if not pending:
        return evidence
    identifiers = [run['run_id'] for run, _, _ in pending]
    if policy == 'fail':
        raise RuntimeError('Previous uploads are pending: ' + ', '.join(identifiers)
                           + '. Retry with --pending-upload-policy wait (default), or force for marked exploratory data')
    for run, summary, _ in pending:
        require_finished_workload(run, summary)
        if policy == 'force':
            require_closed_workload(run, summary)
    if policy == 'force':
        evidence.update(policy=CARRYOVER_POLICY, history_settled=False,
                        carryover_run_ids=identifiers, reason=CARRYOVER_REASON,
                        performance_eligible=False)
        print('Forcing continuation with retained SDK storage: ' + ', '.join(identifiers)
              + '. ' + CARRYOVER_REASON, file=sys.stderr, flush=True)
        return evidence
    # Recover newest first: a carryover successor may drain all older queues.
    remaining = set(identifiers)
    for run, _, _ in reversed(pending):
        if run['run_id'] not in remaining:
            continue
        print('Waiting for previous uploads: ' + run['run_id'], file=sys.stderr, flush=True)
        capture = io.StringIO()
        try:
            with redirect_stdout(capture):
                code = recover(recovery_arguments(args, run['run_id']))
            result = json.loads(capture.getvalue())
            if code or result.get('settled') is not True:
                raise RuntimeError('Upload queues did not settle within the observation window')
        except (RuntimeError, ValueError, OSError) as error:
            raise RuntimeError(f'{error}. Next workload has not started; storage and recovery evidence are retained. '
                               'Retry this command to wait again, or use --pending-upload-policy force for marked exploratory data') from error
        remaining.discard(run['run_id'])
        remaining.difference_update((run.get('process_boundary') or {}).get('carryover_run_ids', []))
    print('Previous uploads settled; continuing the requested test', file=sys.stderr, flush=True)
    evidence['settled_history_run_ids'] += identifiers
    evidence['recovered_run_ids'] = identifiers
    return evidence


class RecoveryProgress:
    """Rate-limited, sanitized progress on stderr so JSON stdout stays parseable."""
    def __init__(self, run_id, hard_seconds):
        self.run_id, self.hard = run_id, hard_seconds
        self.started = time.monotonic()
        self.last = -float('inf')

    def update(self, read_sample):
        now = time.monotonic()
        if now - self.last < 5:
            return
        self.last = now
        queues = {}
        try:
            raw = read_sample()
            lines = raw.splitlines()
            sample = json.loads(lines[-1]) if lines else {}
            sample = sample.get('sample', sample) if isinstance(sample, dict) else {}
            if isinstance(sample, dict):
                queues = sample.get('queue_snapshot', sample.get('queues', sample))
            if not isinstance(queues, dict):
                queues = {}
        except (OSError, ValueError, RuntimeError):
            pass
        def count(*keys):
            return next((str(queues[key]) for key in keys if type(queues.get(key)) is int), 'unknown')
        print(f'Upload recovery {self.run_id}: {int(now-self.started)}s / {self.hard}s; '
              f'records={count("storage_record_count", "database_record_count")}, '
              f'replay_files={count("replay_pending_file_count")}, '
              f'inflight={count("inflight_request_count")}', file=sys.stderr, flush=True)
