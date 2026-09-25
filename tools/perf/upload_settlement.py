"""Shared evidence checks for fresh-process continuation with retained storage."""

def require_settled_upload(run, summary):
    """Authorize a fresh process with retained caches, never deletion/ingestion."""
    platform = run.get('native_platform') if run.get('platform') == 'cocos' else run.get('platform')
    boundary = summary.get('upload_completion')
    if not isinstance(boundary, dict):
        raise RuntimeError('Missing upload settlement evidence; retain SDK storage')
    status = summary.get('status')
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
