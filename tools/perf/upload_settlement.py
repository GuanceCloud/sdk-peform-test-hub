"""Shared evidence checks for fresh-process continuation with retained storage."""

def require_settled_upload(run, summary):
    """Authorize a fresh process with retained caches, never deletion/ingestion."""
    boundary = summary.get('upload_completion')
    if not isinstance(boundary, dict):
        raise RuntimeError('Missing upload settlement evidence; retain SDK storage')
    if (summary.get('status') not in ('completed', 'stopped')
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
                ('storage_record_count' if run.get('platform') == 'android' else 'database_record_count'),
                'replay_pending_file_count', 'inflight_request_count',
                'upload_rejected_count', *(() if run.get('platform') == 'android' else ('http_400_count',))))):
        if run.get('platform') == 'android' and any(type(queues.get(key)) is not int or queues[key] != 0
                for key in ('pending_worker_count', 'discard_count')):
            raise RuntimeError('Android producer queues or discard evidence prevent continuation')
        return
    raise RuntimeError('SDK uploads have not settled; retain the uploader and inspect upload-drain.jsonl')
