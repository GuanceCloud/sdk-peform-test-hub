"""Protect SDK storage until whole-round delivery can be confirmed."""


def collection_budget(workload, cases=1):
    """Allow the host's 120-second drain and collection slack for every case."""
    return (cases * (workload['duration_seconds'] + workload['warmup_seconds'] + 150)
            + ((cases - 1) * workload['cooldown_seconds'] if cases > 1 else 0))


def require_disposable_storage(run, summary):
    boundary = summary.get('upload_completion')
    if summary.get('status') == 'upload_pending':
        raise RuntimeError('SDK delivery is unverified; retain this installation and stop before the next case')
    # The pinned SDK exposes a queue snapshot and void flush, but no sealed
    # whole-round acknowledgement. Even three empty polls (including a 400 that
    # discarded a batch) cannot authorize deleting the app's persistent cache.
    # Objective-C NSNumber BOOL may serialize as integer 0/1; accept only 1.
    safe = boundary.get('safe_to_clear_sdk_storage') if isinstance(boundary, dict) else None
    explicitly_safe = safe is True or (type(safe) is int and safe == 1)
    baseline = (isinstance(boundary, dict) and boundary.get('status') == 'not_required'
                and run.get('scenario') == 'baseline')
    if (not baseline or boundary.get('run_id') != run.get('run_id')
            or not explicitly_safe):
        raise RuntimeError('Whole-round SDK delivery is unconfirmed; retain SDK storage and stop before the next case')
