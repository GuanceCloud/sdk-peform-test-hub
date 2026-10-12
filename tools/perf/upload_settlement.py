"""Shared evidence checks for fresh-process continuation with retained storage."""

import json
import shutil


def attach_recovery_evidence(run_directory, recovery_directory):
    """Retain a verified export beside its original run without rewriting it."""
    original = (run_directory / 'run.json').read_bytes()
    if original != (recovery_directory / 'run.json').read_bytes():
        raise RuntimeError('Upload recovery export does not match the original run')
    run_id = json.loads(original)['run_id']
    attempts = read_recovery_attempts(recovery_directory)
    if not attempts or any(row.get('run_id') != run_id for row in attempts):
        raise RuntimeError('Upload recovery export contains missing or foreign run evidence')
    files = [recovery_directory / name for name in
             ('upload-recovery.jsonl', 'upload-recovery-drain.jsonl')]
    detail = recovery_directory / 'upload-recovery'
    if detail.is_dir():
        files.extend(path for path in detail.rglob('*') if path.is_file())
    # Validate the complete copy before adding any files. Logs are append-only;
    # immutable attempt details must never replace different retained evidence.
    updates = []
    for source in files:
        if not source.is_file():
            continue
        if source.is_symlink():
            raise RuntimeError('Upload recovery export contains a symbolic link')
        relative = source.relative_to(recovery_directory)
        destination = run_directory / relative
        if destination.exists():
            before, after = destination.read_bytes(), source.read_bytes()
            append_only = relative.name in ('upload-recovery.jsonl', 'upload-recovery-drain.jsonl')
            if before != after and (not append_only or not after.startswith(before)):
                raise RuntimeError('Upload recovery export would replace retained evidence')
            if before == after:
                continue
        updates.append((source, destination))
    for source, destination in updates:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + '.tmp')
        shutil.copyfile(source, temporary)
        temporary.replace(destination)
    return attempts


def read_recovery_attempts(run_directory):
    """Read append-only upload attempts without modifying the original summary."""
    path = run_directory / 'upload-recovery.jsonl'
    if not path.is_file():
        return []
    attempts = []
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            if not isinstance(row, dict):
                raise RuntimeError('Unreadable upload recovery evidence')
            attempts.append(row)
    return attempts


def settled_v4(run_id, boundary, run=None):
    # Native schema-3 alpha.8 boxed a logical expression as NSNumber(int),
    # producing JSON 0. Preserve those records while interpreting only this
    # known false flag; every queue/policy/identity check below still applies.
    run = run or {}
    legacy_ios_false = (run.get('platform') == 'ios' and run.get('schema_version') == 3
                        and run.get('sdk_version') == '1.6.8-alpha.8'
                        and isinstance(boundary, dict)
                        and type(boundary.get('next_round_blocked')) in (int, float)
                        and boundary['next_round_blocked'] == 0)
    if (not isinstance(boundary, dict) or boundary.get('version') != 4
            or boundary.get('run_id') != run_id
            or boundary.get('policy') != 'progress_aware_queue_drain_v1'
            or boundary.get('status') != 'queue_empty'
            or (boundary.get('next_round_blocked') is not False and not legacy_ios_false)
            or boundary.get('producer_closed') is not True):
        return False
    policy = boundary.get('drain_policy')
    try:
        from drain_policy import validate
        validate(policy)
    except ValueError:
        return False
    if (type(boundary.get('consecutive_empty_samples')) is not int
            or boundary['consecutive_empty_samples'] < policy['empty_samples']):
        return False
    coverage = boundary.get('queue_coverage')
    if (not isinstance(coverage, list) or not all(isinstance(item, str) for item in coverage)
            or not {'aggregate_sdk_database', 'replay_resource_files',
                    'inflight_sdk_requests'} <= set(coverage)):
        return False
    queues = boundary.get('queue_snapshot')
    if not isinstance(queues, dict) or queues.get('readable') is not True or queues.get('empty') is not True:
        return False
    for key in ('replay_pending_file_count', 'inflight_request_count', 'upload_rejected_count'):
        if type(queues.get(key)) is not int or queues[key] != 0:
            return False
    storage_key = 'storage_record_count' if 'storage_record_count' in queues else 'database_record_count'
    if type(queues.get(storage_key)) is not int or queues[storage_key] != 0:
        return False
    if 'producer_workers' in coverage and (type(queues.get('pending_worker_count')) is not int
            or queues['pending_worker_count'] != 0):
        return False
    if type(queues.get('discard_count')) is int and queues['discard_count'] != 0:
        return False
    if type(queues.get('http_400_count')) is int and queues['http_400_count'] != 0:
        return False
    return True


def latest_valid_recovery(run_id, attempts):
    for attempt in reversed(tuple(attempts)):
        if (attempt.get('run_id') == run_id and attempt.get('status') == 'completed'
                and attempt.get('identity_verified') is True
                and attempt.get('config_verified') is True
                and attempt.get('storage_owner_verified') is True
                and settled_v4(run_id, attempt.get('upload_completion'))):
            return attempt
    return None

def require_settled_upload(run, summary, recovery_attempts=()):
    """Authorize a fresh process with retained caches, never deletion/ingestion."""
    platform = run.get('native_platform') if run.get('platform') == 'cocos' else run.get('platform')
    boundary = summary.get('upload_completion')
    if not isinstance(boundary, dict):
        raise RuntimeError('Missing upload settlement evidence; retain SDK storage')
    # Native iOS v4 boxed a C logical expression as NSNumber(0/1). Accept
    # exactly its numeric false on read, without rewriting retained evidence
    # or relaxing any run identity, policy, producer or queue checks below.
    if (run.get('platform') == 'ios' and boundary.get('version') == 4
            and boundary.get('policy') == 'progress_aware_queue_drain_v1'
            and type(boundary.get('next_round_blocked')) is int
            and boundary['next_round_blocked'] == 0):
        boundary = {**boundary, 'next_round_blocked': False}
    status = summary.get('status')
    if run.get('run_id') and summary.get('run_id') == run['run_id']:
        if status in ('completed', 'stopped') and settled_v4(run['run_id'], boundary, run):
            return
        if summary.get('workload_status') == 'completed':
            if latest_valid_recovery(run['run_id'], recovery_attempts):
                return
    # The first Cocos iOS collector boxed !settled as an integer in Objective-C.
    # JS's strict boolean check then mislabeled an SDK-off completed baseline.
    # Recover only that exact no-SDK shape; retain raw files and all SDK-on gates.
    if (run.get('platform') == 'cocos' and platform == 'ios'
            and run.get('scenario') == 'baseline' and status == 'upload_pending'
            and summary.get('run_id') == run.get('run_id')
            and summary.get('workload_status') == 'completed'
            and boundary.get('version') == 3
            and boundary.get('policy') == 'preserved_storage_queue_drain_v1'
            and boundary.get('status') == 'not_required'
            and type(boundary.get('next_round_blocked')) is int
            and boundary['next_round_blocked'] == 0
            and boundary.get('queue_snapshot') == {}
            and boundary.get('reason') == 'SDK was not initialized for this baseline'
            and all(type(boundary.get(key)) is int and boundary[key] == 0
                    for key in ('http_400_count', 'upload_rejected_count', 'upload_failure_count'))):
        status = 'completed'
    if (status not in ('completed', 'stopped')
            or not run.get('run_id') or boundary.get('run_id') != run['run_id']):
        raise RuntimeError('Previous run has not settled; retain its uploader and storage')
    if run.get('scenario') == 'baseline' and boundary.get('status') == 'not_required':
        return
    queues = boundary.get('queue_snapshot')
    if not isinstance(queues, dict):
        raise RuntimeError('Missing upload queue evidence; retain SDK storage')
    if (boundary.get('version') == 3
            and summary.get('run_id') == run['run_id']
            and boundary.get('policy') == 'preserved_storage_queue_drain_v1'
            and boundary.get('status') == 'queue_empty'
            and boundary.get('next_round_blocked') == False
            and type(boundary.get('consecutive_empty_samples')) is int
            and boundary['consecutive_empty_samples'] >= 3
            and queues.get('readable') == True and queues.get('empty') == True
            and type(queues.get('upload_failure_count')) is int and queues['upload_failure_count'] >= 0
            and all(type(queues.get(key)) is int and queues[key] == 0 for key in (
                ('storage_record_count' if platform == 'android' else 'database_record_count'),
                'replay_pending_file_count', 'inflight_request_count',
                'upload_rejected_count', *(() if platform == 'android' else ('http_400_count',))))):
        if platform == 'android' and any(type(queues.get(key)) is not int or queues[key] != 0
                for key in ('pending_worker_count', 'discard_count')):
            raise RuntimeError('Android producer queues or discard evidence prevent continuation')
        return
    raise RuntimeError('SDK uploads have not settled; retain the uploader and inspect upload-drain.jsonl')
