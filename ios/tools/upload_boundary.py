"""Permit isolated test continuation after SDK queues drain, not server ingestion."""


def collection_budget(workload, cases=1):
    """Allow the host's 120-second drain and collection slack for every case."""
    return (cases * (workload['duration_seconds'] + workload['warmup_seconds'] + 150)
            + ((cases - 1) * workload['cooldown_seconds'] if cases > 1 else 0))


def require_disposable_storage(run, summary):
    boundary = summary.get('upload_completion')
    if summary.get('status') == 'upload_pending':
        raise RuntimeError('SDK delivery is unverified; retain this installation and stop before the next case')
    if boundary is not None:
        # Objective-C NSNumber BOOL expressions can serialize as integer 0/1.
        # Accept only true or integer 1, never other truthy JSON values.
        safe_to_clear = boundary.get('safe_to_clear_sdk_storage') if isinstance(boundary, dict) else None
        explicitly_safe = safe_to_clear is True or (type(safe_to_clear) is int and safe_to_clear == 1)
        queue = boundary.get('queue_snapshot', {}) if isinstance(boundary, dict) else {}
        queue_empty = (isinstance(queue, dict) and boundary.get('version') == 2
                       and boundary.get('status') == 'queue_empty'
                       and queue.get('readable') in (True, 1)
                       and all(type(queue.get(key)) is int and queue[key] == 0 for key in
                               ('database_record_count', 'replay_pending_file_count', 'inflight_request_count')))
        baseline = (isinstance(boundary, dict) and boundary.get('status') == 'not_required'
                    and run.get('scenario') == 'baseline')
        if (not isinstance(boundary, dict) or boundary.get('run_id') != run.get('run_id')
                or not explicitly_safe or not (baseline or queue_empty)):
            raise RuntimeError('SDK delivery has no verified completion boundary; refusing to erase its storage')
    elif run.get('scenario') in ('sdk_light', 'sdk_medium'):
        raise RuntimeError('Legacy SDK run has no delivery completion evidence; refusing to erase its storage')
