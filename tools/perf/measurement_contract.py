"""Versioned interpretation of native measurements; never invent missing timings."""
import math
from portable_report_core import (weighted_metrics, status_dimensions as shared_status_dimensions,
                                  contract_pair_reasons, duration_statistics as shared_duration_statistics,
                                  workload_validity)

GENERATOR_VERSION = 'p1-v1'


def report_identity(run):
    """Separate OS and framework while retaining the recorded legacy discriminator."""
    raw_platform = run.get('platform')
    framework = run.get('framework') or ('cocos' if raw_platform == 'cocos' else 'native')
    platform = run.get('native_platform') if raw_platform == 'cocos' else raw_platform
    return {'platform': platform, 'framework': framework, 'raw_platform': raw_platform}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def uid_rates(rows, prefix='network_uid'):
    """Derive network deltas and rates from contiguous recorded counter intervals.

    The default prefix preserves Android UID behavior; process counters can use
    the same interval validation with an explicit prefix.

    Native exports may already contain interval values. Explicit observations,
    including missing values, retain precedence; raw rows are never changed.
    """
    result, previous = [], None
    for row in sorted(rows, key=lambda r: r.get('elapsed_ms') if finite(r.get('elapsed_ms')) else -1):
        current = dict(row)
        dt = row.get('sample_interval_ms')
        now, before_time = row.get('elapsed_ms'), previous.get('elapsed_ms') if previous else None
        gap = now - before_time if finite(now) and finite(before_time) else None
        same_case = previous is not None and all(row.get(key) == previous.get(key)
            for key in ('run_id', 'scenario', 'case_id', 'repetition'))
        for direction in ('rx', 'tx'):
            key = f'{prefix}_{direction}_bytes'
            before, after = previous.get(key) if previous else None, row.get(key)
            valid = (same_case and finite(dt) and dt > 0 and finite(gap) and gap > 0
                     and abs(gap-dt) <= max(1e-6, dt*1e-6)
                     and finite(before) and finite(after) and 0 <= before <= after)
            if key + '_delta' not in row:
                current[key + '_delta'] = after-before if valid else None
            if key + '_per_sec' not in row:
                current[key + '_per_sec'] = (after-before)*1000/dt if valid else None
        if prefix + '_total_bytes_per_sec' not in current:
            rx, tx = current.get(prefix + '_rx_bytes_per_sec'), current.get(prefix + '_tx_bytes_per_sec')
            current[prefix + '_total_bytes_per_sec'] = rx+tx if finite(rx) and finite(tx) else None
        result.append(current)
        previous = row
    return result


def contract(run):
    recorded = run.get('measurement_contract')
    if isinstance(recorded, dict):
        return recorded
    platform = run.get('platform', 'android')
    return {'version': 0, 'collector_version': 'unrecorded',
            'resource_phase': 'unrecorded' if platform == 'android' else 'measured',
            'resource_aggregation': 'legacy_arithmetic' if platform == 'android' else 'duration_weighted',
            'scheduler': 'legacy_platform_specific',
            'timing_provenance': 'inferred_from_legacy_platform_implementation; source_revision_unrecorded'}


def status_dimensions(run, summary, workload_validity=None):
    """Normalize host and legacy statuses without upgrading missing evidence."""
    return shared_status_dimensions({'run': {'run': run, 'summary': summary,
                                             'workload_validity': workload_validity}})['run']


def workload_validity_reasons(run, summary, stress_rows, compatibility_rows):
    """Use the portable workload gate for one recorded scenario on every host."""
    complete = [row for row in stress_rows if row.get('phase') == 'complete'
                and row.get('scenario') == run.get('scenario')]
    event = complete[0] if len(complete) == 1 else {}
    config = run.get('config') if isinstance(run.get('config'), dict) else {}
    reasons = workload_validity({'run': {
        'summary_status': summary.get('status'), 'workload_status': summary.get('workload_status'),
        'target_duration_seconds': config.get('duration_seconds'),
        'complete_event_count': len(complete), 'event': event,
        'compatibility_failed': any(row.get('status') == 'failed' for row in compatibility_rows)}})['run']['reasons']
    return complete, event, reasons


def duration_statistics(row, platform):
    return shared_duration_statistics({'event': {'platform': platform, 'row': row}})['event']


def duration_metrics(row, platform):
    return {f'{name}_{q}_ms': stats[f'{q}_ns'] / 1e6 if finite(stats.get(f'{q}_ns')) else None
            for name, stats in duration_statistics(row, platform).items() for q in ('p95', 'p99')}


def pairing_reasons(a, b):
    return contract_pair_reasons({'pair': {'current': a, 'reference': b}})['pair']['reasons']


def weighted_metric(rows, key):
    return weighted_metrics(rows, (key,))[key]


def android_resource_summary(rows, original, run):
    """Recompute v1 evidence; preserve explicitly labelled historical aggregates."""
    result = dict(original)
    result['measurement_contract'] = contract(run)
    result['generator_version'] = GENERATOR_VERSION
    result['estimated_overhead_vs_baseline'] = {}
    result['comparison_eligibility'] = {'eligible': False, 'reason': 'Sequential same-process scenarios; no verified isolated workload pair'}
    if contract(run).get('version') != 1:
        return result
    metric_keys = ('cpu_process_pct_total', 'cpu_process_pct_single_core', 'memory_pss_kb',
                   'memory_private_dirty_kb', 'memory_java_heap_used_bytes', 'memory_native_heap_allocated_bytes',
                   'memory_resident_bytes', 'disk_sdk_database_bytes', 'disk_sdk_event_cache_bytes',
                   'disk_sdk_file_datastore_bytes',
                   'network_workload_body_bytes_per_sec', 'network_workload_rx_body_bytes_per_sec',
                   'network_workload_tx_body_bytes_per_sec',
                   'thread_count', 'fd_count', 'network_uid_rx_bytes_per_sec', 'network_uid_tx_bytes_per_sec',
                   'network_total_rx_bytes_per_sec', 'network_total_tx_bytes_per_sec')
    def aggregate(samples, existing):
        out = dict(existing)
        measured = [r for r in samples if r.get('phase') == 'measured' and finite(r.get('sample_interval_ms')) and r['sample_interval_ms'] > 0]
        out.update(sample_count=len(measured), coverage_ms=sum(r['sample_interval_ms'] for r in measured),
                   aggregation='duration_weighted', phase='measured')
        calculated = weighted_metrics(samples, metric_keys)
        for key in metric_keys:
            stats = calculated[key]
            for suffix in ('avg', 'max', 'coverage_ms', 'sample_count'):
                out[f'{key}_{suffix}'] = stats[suffix]
        return out
    result.update(aggregate(rows, result))
    scenarios = sorted({r.get('scenario') for r in rows if r.get('phase') == 'measured' and r.get('scenario')})
    result['scenario_summaries'] = {name: aggregate([r for r in rows if r.get('scenario') == name],
                original.get('scenario_summaries', {}).get(name, {})) for name in scenarios}
    return result
