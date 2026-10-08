"""Normalize independent simulator PID counters without rewriting app exports."""
import json
import math


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def load_process_network(run_dir, run):
    root = run_dir / 'process-network'
    if not root.exists():
        return None
    try:
        metadata = json.loads((root / 'metadata.json').read_text())
        rows = [json.loads(line) for line in (root / 'samples.jsonl').read_text().splitlines() if line.strip()]
        isolation = run.get('isolation_evidence') or {}
        if (metadata.get('schema_version') != 1 or metadata.get('collector') != 'macos_nettop_pid_v1'
                or metadata.get('run_id') != run.get('run_id')
                or not isolation.get('launch_id') or metadata.get('launch_id') != isolation['launch_id']
                or type(metadata.get('pid')) is not int or metadata['pid'] <= 0
                or metadata['pid'] != isolation.get('process_id')
                or metadata.get('bundle_id') != run.get('package')
                or (run.get('device') or {}).get('simulator') is not True
                or metadata.get('interfaces') != 'all_including_loopback'
                or metadata.get('protocols') != ['tcp', 'udp']
                or metadata.get('interval_ms') != 1000
                or metadata.get('boundary_policy') != 'first_sample_at_or_after_phase_boundary'
                or metadata.get('error')):
            raise ValueError('Invalid process-network identity, scope, or collector status')
        for index, row in enumerate(rows):
            if (row.get('pid') != metadata.get('pid')
                    or not all(finite(row.get(key)) and row[key] >= 0
                               for key in ('time_ms', 'monotonic_ms', 'rx_bytes', 'tx_bytes'))):
                raise ValueError('Invalid process-network counter sample')
            if index:
                previous = rows[index - 1]
                wall = row['time_ms'] - previous['time_ms']
                mono = row['monotonic_ms'] - previous['monotonic_ms']
                if wall <= 0 or mono <= 0 or abs(wall - mono) > 100:
                    raise ValueError('Process-network clock discontinuity')
        return {'metadata': metadata, 'samples': rows}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        return {'error': str(error)}


def process_network_window(evidence, stress, case_id, run_id, *, traffic_phase='measured'):
    """Actual counter differences at sampled boundaries, never interpolated bytes.

    Sampling is 1 Hz. Both boundaries use the first following observation, with
    offsets retained; the observed duration is NOT claimed to be the exact app
    phase duration. This is exploratory sampled process traffic, not wire bytes.
    """
    if traffic_phase not in ('measured', 'measured_and_drain'):
        raise ValueError('Unsupported process traffic phase')
    metric = {'value': None, 'status': 'unavailable', 'unit': 'bytes', 'scope': 'process',
              'phase': traffic_phase, 'source': 'process-network/samples.jsonl',
              'collector': 'macos_nettop_pid_v1', 'method': 'boundary_sampled_counter_difference',
              'coverage_ms': 0, 'sample_count': 0}
    rate = {'avg': None, 'max': None, 'sample_count': 0, 'coverage_ms': 0, 'scope': 'process',
            'source': metric['source']}
    reason = evidence.get('error')
    case_events = [row for row in stress if row.get('run_id', run_id) == run_id
                   and row.get('case_id', row.get('scenario')) == case_id]
    events = [row for row in case_events if row.get('measurement_phase') == 'measured']
    starts = [row for row in events if row.get('phase') == 'start']
    ends = [row for row in events if row.get('phase') == 'complete']
    if traffic_phase == 'measured_and_drain':
        ends = [row for row in case_events if row.get('measurement_phase') == 'drain'
                and row.get('phase') in ('drain_complete', 'complete', 'diagnostics_window')]
    if not reason and (len(starts) != 1 or len(ends) != 1):
        reason = 'Missing unambiguous ' + traffic_phase + ' phase boundaries'
    partial_end = False
    if not reason:
        start, end = starts[0].get('time_ms'), ends[0].get('time_ms')
        if not finite(start) or not finite(end) or end <= start:
            reason = 'Invalid measured phase times'
    if not reason:
        samples = evidence['samples']
        left = next((i for i, row in enumerate(samples) if row['time_ms'] >= start), None)
        right = next((i for i, row in enumerate(samples) if row['time_ms'] >= end), None)
        if right is None and traffic_phase == 'measured_and_drain' and samples:
            right = len(samples) - 1
            partial_end = True
        if left is None or right is None or right <= left:
            reason = 'Process samples do not cover both phase boundaries'
        elif max(samples[left]['time_ms'] - start, samples[right]['time_ms'] - end) > 1500:
            reason = 'Process sample boundary offset exceeds 1500 ms'
    if not reason:
        selected = samples[left:right + 1]
        intervals = []
        for before, after in zip(selected, selected[1:]):
            duration = after['monotonic_ms'] - before['monotonic_ms']
            rx, tx = (after[key] - before[key] for key in ('rx_bytes', 'tx_bytes'))
            if duration <= 0 or duration > 1500 or min(rx, tx) < 0:
                reason = 'Process counter reset or missing sample interval'
                break
            intervals.append((rx + tx, duration))
        if not reason:
            total = sum(value for value, _ in intervals)
            duration = sum(dt for _, dt in intervals)
            metric.update(value=total, status='partial' if partial_end else 'complete', sample_count=len(intervals), coverage_ms=duration,
                          requested_start_ms=start, requested_end_ms=end,
                          observed_start_ms=selected[0]['time_ms'], observed_end_ms=selected[-1]['time_ms'],
                          boundary_offsets_ms=[selected[0]['time_ms'] - start, selected[-1]['time_ms'] - end],
                          rx_bytes=selected[-1]['rx_bytes'] - selected[0]['rx_bytes'],
                          tx_bytes=selected[-1]['tx_bytes'] - selected[0]['tx_bytes'])
            if partial_end:
                metric.update(reason='Final process counter does not cover upload drain; known subtotal only',
                              missing_tail_ms=end - selected[-1]['time_ms'])
            rate.update(avg=total * 1000 / duration,
                        max=max(value * 1000 / dt for value, dt in intervals),
                        sample_count=len(intervals), coverage_ms=duration)
    metric['reason'] = reason or metric.get('reason')
    return metric, rate


def process_network_timeline(evidence, stress, run, resources):
    """Project validated sampled PID counters at their own recorded timestamps."""
    metric, _ = process_network_window(evidence, stress, run.get('scenario'), run['run_id'])
    if metric['status'] != 'complete':
        return [], metric['reason']
    anchor = next((row for row in resources if finite(row.get('time_ms'))
                   and finite(row.get('elapsed_ms'))), None)
    origin = (anchor['time_ms'] - anchor['elapsed_ms']) if anchor else run.get('start_time_ms')
    if not finite(origin):
        return [], 'No recorded clock origin for process traffic timeline'
    rows = [{'time_ms': row['time_ms'], 'elapsed_ms': row['time_ms'] - origin,
             'phase': 'measured', 'run_id': run['run_id'],
             'network_process_rx_bytes': row['rx_bytes'],
             'network_process_tx_bytes': row['tx_bytes'],
             'source': 'process-network/samples.jsonl'}
            for row in evidence['samples']
            if metric['observed_start_ms'] <= row['time_ms'] <= metric['observed_end_ms']]
    return rows, None
