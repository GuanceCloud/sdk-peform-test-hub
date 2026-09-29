"""Separate upload settlement from permission to discard SDK storage."""
import json


from upload_settlement import require_settled_upload, read_recovery_attempts


def require_settled_history(root):
    """Check every recorded run before a launcher replaces the current process."""
    if not root.is_dir():
        raise RuntimeError('Run history is unavailable; refusing to replace the app process')
    for path in [root, *root.rglob('*')]:
        if path.is_symlink():
            raise RuntimeError('Run history contains a symbolic link')
        if path.is_dir() and (path / 'run.json').exists():
            summary = path / 'summary.json'
            if not summary.is_file():
                raise RuntimeError('Previous run is active or incomplete')
            require_settled_upload(json.loads((path / 'run.json').read_text()),
                                   json.loads(summary.read_text()), read_recovery_attempts(path))


def collection_budget(workload, cases=1, policy=None):
    """Keep collection outside the native hard limit, with export slack."""
    from drain_policy import collection_budget as budget
    return budget(workload, cases, policy)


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


def prepare_history(args, root):
    from pending_uploads import apply_policy, history_rows
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location('ios_upload_recovery', Path(__file__).with_name('run.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return apply_policy(args, history_rows(root), module.recover_uploads)
