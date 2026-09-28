"""Shared, bounded SDK upload observation policy.

An empty local queue is settlement evidence, not a backend ingestion receipt.
Hosts use these values for their native observer and every outer deadline.
"""

DEFAULT = dict(version=1, soft_seconds=120, step_seconds=30,
               hard_seconds=300, sample_seconds=1, empty_samples=3)


def validate(policy):
    if not isinstance(policy, dict) or set(policy) != set(DEFAULT):
        raise ValueError('upload_drain requires version, soft_seconds, step_seconds, hard_seconds, sample_seconds and empty_samples')
    for key, value in policy.items():
        if type(value) is not int:
            raise ValueError(f'upload_drain.{key} must be an integer')
    if (policy['version'] != 1 or not 1 <= policy['soft_seconds'] <= 3600
            or not 1 <= policy['step_seconds'] <= 600
            or not policy['soft_seconds'] <= policy['hard_seconds'] <= 7200
            or not 1 <= policy['sample_seconds'] <= 10
            or not 2 <= policy['empty_samples'] <= 10):
        raise ValueError('Invalid bounded upload_drain policy')
    return dict(policy)


def resolve(profile_policy=None, overrides=None):
    policy = {**DEFAULT, **(profile_policy or {})}
    policy.update({key: value for key, value in (overrides or {}).items() if value is not None})
    return validate(policy)


def collection_budget(workload, cases=1, policy=None, slack_seconds=30):
    policy = validate(policy or DEFAULT)
    return (cases * (workload['duration_seconds'] + workload['warmup_seconds']
                     + policy['hard_seconds'] + slack_seconds)
            + ((cases - 1) * workload['cooldown_seconds'] if cases > 1 else 0))
