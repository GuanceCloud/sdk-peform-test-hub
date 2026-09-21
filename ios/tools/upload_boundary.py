"""Fail closed before replacing an installation with unverified SDK delivery.

Workload completion and report export do not authorize deleting SDK storage.
The pinned SDK has no whole-run delivery acknowledgement, so there is deliberately
no automatic 'confirmed' path based on file size, elapsed time or HTTP counters.
"""


def require_disposable_storage(run, summary):
    boundary = summary.get('upload_completion')
    if summary.get('status') == 'upload_pending':
        raise RuntimeError('SDK delivery is unverified; retain this installation and stop before the next case')
    if boundary is not None:
        if (not isinstance(boundary, dict) or boundary.get('run_id') != run.get('run_id')
                or boundary.get('status') != 'not_required'
                or boundary.get('safe_to_clear_sdk_storage') is not True
                or run.get('scenario') != 'baseline'):
            raise RuntimeError('SDK delivery has no verified completion boundary; refusing to erase its storage')
    elif run.get('scenario') in ('sdk_light', 'sdk_medium'):
        raise RuntimeError('Legacy SDK run has no delivery completion evidence; refusing to erase its storage')
