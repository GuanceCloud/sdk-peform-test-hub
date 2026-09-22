"""Versioned interpretation of native measurements; never invent missing timings."""
import math

GENERATOR_VERSION = 'p1-v1'
DURATIONS = ('sample_duration', 'sdk_api_duration', 'http_duration')


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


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


def duration_statistics(row, platform):
    result = {}
    for prefix in DURATIONS:
        stats = {key: row.get(f'{prefix}_{key}') for key in
                 ('count', 'avg_ns', 'p95_ns', 'p99_ns', 'scope', 'quantile_method',
                  'relative_error_bound', 'absolute_error_floor_ns')}
        stats['availability_reason'] = row.get(f'{prefix}_availability_reason') or (None if stats['scope'] else 'Not collected with an explicit scope')
        result[prefix] = stats
    if not row.get('measurement_contract_version'):
        # Historical Android api_call is a whole producer iteration. Historical
        # iOS is an adapter call group; neither establishes per-SDK-API latency.
        prefix = 'sample_duration' if platform == 'android' else 'sdk_api_duration'
        scope = 'legacy_producer_iteration_including_http' if platform == 'android' else 'legacy_adapter_groups_excluding_http_wait'
        result[prefix] = {**result[prefix], **{key: row.get(f'api_call_{key}') for key in ('avg_ns', 'p95_ns', 'p99_ns')},
                          'count': row.get('value') if platform == 'android' else row.get('api_call_count'),
                          'scope': scope, 'quantile_method': row.get('api_quantile_method') or ('nearest_rank' if platform == 'android' else 'unrecorded'),
                          'availability_reason': 'Legacy scope inferred; collector source revision unrecorded'}
    return result


def duration_metrics(row, platform):
    return {f'{name}_{q}_ms': stats[f'{q}_ns'] / 1e6 if finite(stats.get(f'{q}_ns')) else None
            for name, stats in duration_statistics(row, platform).items() for q in ('p95', 'p99')}


def pairing_reasons(a, b):
    reasons = []
    left, right = contract(a), contract(b)
    if left.get('version') != 1 or right.get('version') != 1:
        reasons.append('Missing or unsupported measurement contract; legacy runs are exploratory')
    for key in ('version', 'cpu_total_denominator', 'resource_phase', 'resource_aggregation',
                'scheduler', 'sample_unit', 'event_count_scope', 'throughput_window',
                'warmup_seconds', 'drain_seconds', 'workload_revision'):
        if key not in left or left.get(key) != right.get(key):
            reasons.append(f'Different or missing measurement contract {key}')
    if a.get('platform') == 'cocos' or b.get('platform') == 'cocos':
        for key in ('collector_version', 'execution_model', 'producer_count', 'max_inflight_samples', 'http_fixture'):
            if left.get(key) != right.get(key):
                reasons.append(f'Different Cocos measurement contract {key}')
    for key in ('build_type', 'build_identity', 'sdk_version'):
        if not a.get(key) or a.get(key) != b.get(key):
            reasons.append(f'Different or missing {key}')
    for key in ('thermal_state', 'low_power_mode'):
        if key not in a.get('environment', {}) or key not in b.get('environment', {}):
            reasons.append(f'Missing initial environment {key}')
    for run in (a, b):
        if not isinstance(run.get('device'), dict) or not run['device']:
            reasons.append('Device identity is unrecorded')
    left_work = {k: v for k, v in a.get('requested_config', {}).get('workload', {}).items() if k not in ('scenarios', 'repetitions')}
    right_work = {k: v for k, v in b.get('requested_config', {}).get('workload', {}).items() if k not in ('scenarios', 'repetitions')}
    if left_work != right_work:
        reasons.append('Different requested workload payload or timing')
    return reasons


def weighted_metric(rows, key):
    valid = [(row[key], row.get('sample_interval_ms')) for row in rows
             if row.get('phase') == 'measured' and finite(row.get(key)) and row[key] >= 0
             and finite(row.get('sample_interval_ms')) and row['sample_interval_ms'] > 0]
    coverage = sum(weight for _, weight in valid)
    reasons = sorted({str(row.get('metric_availability', {}).get(key, {}).get('reason'))
                      for row in rows if row.get('metric_availability', {}).get(key, {}).get('reason')})
    return {'avg': sum(value * weight for value, weight in valid) / coverage if coverage else None,
            'max': max((value for value, _ in valid), default=None),
            'sample_count': len(valid), 'coverage_ms': coverage,
            'aggregation': 'duration_weighted', 'phase': 'measured',
            'availability_reason': None if coverage else '; '.join(reasons) or 'No valid measured samples'}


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
                   'thread_count', 'fd_count', 'network_uid_rx_bytes_per_sec', 'network_uid_tx_bytes_per_sec',
                   'network_total_rx_bytes_per_sec', 'network_total_tx_bytes_per_sec')
    def aggregate(samples, existing):
        out = dict(existing)
        measured = [r for r in samples if r.get('phase') == 'measured' and finite(r.get('sample_interval_ms')) and r['sample_interval_ms'] > 0]
        out.update(sample_count=len(measured), coverage_ms=sum(r['sample_interval_ms'] for r in measured),
                   aggregation='duration_weighted', phase='measured')
        for key in metric_keys:
            stats = weighted_metric(samples, key)
            for suffix in ('avg', 'max', 'coverage_ms', 'sample_count'):
                out[f'{key}_{suffix}'] = stats[suffix]
        return out
    result.update(aggregate(rows, result))
    scenarios = sorted({r.get('scenario') for r in rows if r.get('phase') == 'measured' and r.get('scenario')})
    result['scenario_summaries'] = {name: aggregate([r for r in rows if r.get('scenario') == name],
                original.get('scenario_summaries', {}).get(name, {})) for name in scenarios}
    return result
