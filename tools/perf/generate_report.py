#!/usr/bin/env python3
"""Render platform-aware evidence reports; preserve the existing Android renderer."""
import argparse
import html
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys

from report_presentation import bars, byte_field, cards, chart_grid, document, format_bytes, stress_charts, timelines
from ios_perf_transport import summarize as summarize_transport

ROOT = Path(__file__).resolve().parents[2]
METRICS = {
    'cpu_process_pct_total': ('Process CPU / all active cores', '%'),
    'cpu_process_pct_single_core': ('Process CPU / one core', '%'),
    'memory_phys_footprint_bytes': ('Physical footprint', 'bytes'),
    'memory_resident_bytes': ('Resident memory', 'bytes'),
    'memory_pss_kb': ('Android PSS', 'KiB'),
    'thread_count': ('Threads', 'count'),
    'fd_count': ('File descriptors', 'count'),
    'disk_run_dir_bytes': ('Run output size', 'bytes'),
    'disk_sdk_database_bytes': ('SDK SQLite + sidecars', 'bytes'),
    'network_workload_bytes_per_sec': ('Workload HTTP RX + TX', 'B/s'),
    'network_workload_rx_bytes_per_sec': ('Workload HTTP RX', 'B/s'),
    'network_workload_tx_bytes_per_sec': ('Workload HTTP TX', 'B/s'),
    'network_total_rx_bytes_per_sec': ('Device physical interfaces RX', 'B/s'),
    'network_total_tx_bytes_per_sec': ('Device physical interfaces TX', 'B/s'),
    'collector_duration_ms': ('Resource collector duration', 'ms'),
    'network_process_rx_bytes': ('Process RX', 'bytes'),
    'network_process_tx_bytes': ('Process TX', 'bytes'),
}


def read_json(path, fallback=None):
    return json.loads(path.read_text()) if path.exists() else fallback


def read_lines(path):
    if not path.exists():
        return []
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f'{path.name}:{number}: malformed JSON; report aborted') from error
        if not isinstance(row, dict):
            raise ValueError(f'{path.name}:{number}: expected an object')
        rows.append(row)
    return rows


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def measured(rows):
    return [row for row in rows if row.get('phase') == 'measured']


def summarize_resources(rows):
    result = {}
    for key in METRICS:
        valid = [(row[key], row.get('sample_interval_ms')) for row in measured(rows)
                 if numeric(row.get(key)) and numeric(row.get('sample_interval_ms')) and row['sample_interval_ms'] > 0]
        coverage = sum(weight for _, weight in valid)
        result[key] = {'avg': sum(value * weight for value, weight in valid) / coverage if coverage else None,
                       'max': max((value for value, _ in valid), default=None),
                       'sample_count': len(valid), 'coverage_ms': coverage}
    return result


def percentile(values, quantile):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * quantile) - 1)]


def summarize_frames(rows):
    rows = measured(rows)
    intervals = [dt for row in rows for dt in row.get('frame_times_ms', []) if numeric(dt) and dt > 0]
    duration = sum(row.get('foreground_duration_ms', 0) for row in rows if numeric(row.get('foreground_duration_ms')))
    frames = sum(row.get('frame_count', 0) for row in rows if numeric(row.get('frame_count')))
    slow = sum(row.get('slow_frame_count', 0) for row in rows if numeric(row.get('slow_frame_count')))
    return {'render_fps': frames * 1000 / duration if duration > 0 else None,
            'frame_time_p95_ms': percentile(intervals, .95), 'frame_time_p99_ms': percentile(intervals, .99),
            'slow_frame_ratio': slow / frames if frames else None, 'frame_count': frames,
            'foreground_duration_ms': duration, 'sources': sorted({r.get('source', 'unknown') for r in rows})}


def redact(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            normalized = key.lower().replace('_', '')
            private = any(word in normalized for word in ('token', 'appid', 'requesturl', 'datakiturl', 'datawayurl', 'headers', 'body'))
            # Measured body byte counts and presence booleans are useful evidence.
            result[key] = '[redacted]' if private and not key.endswith(('_present', '_bytes')) else redact(item)
        return result
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def load_run(path):
    run = read_json(path / 'run.json')
    if not isinstance(run, dict) or not isinstance(run.get('run_id'), str) or not run['run_id']:
        raise ValueError('run.json must contain a run_id')
    # Early native hosts boxed the C macro as NSNumber(int), yielding JSON 0/1.
    # Normalize only these known boolean fields; unknown values remain unknown.
    for obj, key in ((run.get('device', {}), 'simulator'), (run, 'performance_eligible')):
        if isinstance(obj, dict) and type(obj.get(key)) is int and obj[key] in (0, 1):
            obj[key] = bool(obj[key])
    artifact_rows = {name: read_lines(path / (name + '.jsonl')) for name in
                     ('stress', 'resource_samples', 'frame_samples', 'replay_samples', 'compatibility', 'sdk_transport_receipts')}
    for name, rows in artifact_rows.items():
        if any(row.get('run_id') != run['run_id'] for row in rows):
            raise ValueError(f'{name}: rows from another run are not comparable')
    summary = read_json(path / 'summary.json', {'status': 'missing'})
    if not isinstance(summary, dict):
        raise ValueError('summary.json must contain an object')
    if summary.get('run_id', run['run_id']) != run['run_id']:
        raise ValueError('summary.json: artifact belongs to another run')
    return {'run': run, 'summary': summary, **artifact_rows}


def comparison(current, baseline, kind='sdk_total'):
    a, b = current['run'], baseline['run']
    reasons = []
    if kind not in ('sdk_total', 'replay_increment'):
        raise ValueError('Unknown comparison kind')
    if kind == 'sdk_total' and b.get('scenario') != 'baseline':
        reasons.append('Reference is not an SDK-off baseline')
    if kind == 'sdk_total' and a.get('platform') == 'cocos' and a.get('baseline_case_id') and a['baseline_case_id'] != b.get('matrix_case_id'):
        reasons.append('Reference differs from the recorded baseline case identity')
    if kind == 'replay_increment':
        if a.get('platform') != 'cocos' or b.get('platform') != 'cocos':
            reasons.append('Replay increment requires Cocos runs')
        if a.get('scenario') not in ('sdk_light', 'sdk_medium') or a.get('scenario') != b.get('scenario'):
            reasons.append('Replay control must use the same SDK-enabled scenario')
        if (a.get('baseline_case_id') or b.get('baseline_case_id')) and a.get('baseline_case_id') != b.get('baseline_case_id'):
            reasons.append('Replay control belongs to another baseline case or repetition')
        for run, enabled in ((a, True), (b, False)):
            if (run.get('requested_config', {}).get('replay_enabled') is not enabled
                    or run.get('config', {}).get('enable_session_replay') is not enabled):
                reasons.append('Replay on/off switches are missing or inconsistent')
        for field in ('sdk_versions', 'sdk_version', 'session_replay_version', 'ios_gate_evidence_digest'):
            if not a.get(field) or a.get(field) != b.get(field):
                reasons.append(f'Different or missing Replay control {field}')
        for field in ('sdk_config', 'engine', 'workload', 'measurement'):
            left = a.get('requested_config', {}).get(field)
            right = b.get('requested_config', {}).get(field)
            if not left or left != right:
                reasons.append(f'Different or missing requested {field} for Replay control')
        left = a.get('effective_config', {}).get('sdk', {})
        right = b.get('effective_config', {}).get('sdk', {})
        if not left.get('replay') or 'replay' in right or not right:
            reasons.append('Applied Replay configuration does not prove on/off control')
        if {k: v for k, v in left.items() if k != 'replay'} != right:
            reasons.append('Applied SDK settings differ beyond Replay')
    for key in ('platform', 'native_platform', 'device'):
        if key not in a or a.get(key) != b.get(key):
            reasons.append(f'Different or missing {key}')
    for key in ('rate_per_second', 'thread_count', 'enable_log', 'enable_rum', 'enable_trace', 'duration_seconds'):
        if key not in a.get('config', {}) or a.get('config', {}).get(key) != b.get('config', {}).get(key):
            reasons.append(f'Different or missing workload {key}')
    for key in ('engine', 'creator_version', 'scene_hash', 'build_type', 'http_workload_id'):
        if a.get(key) != b.get(key):
            reasons.append(f'Different {key}')
    interval_a = a.get('requested_config', {}).get('measurement', {}).get('sample_interval_ms')
    interval_b = b.get('requested_config', {}).get('measurement', {}).get('sample_interval_ms')
    if not numeric(interval_a) or interval_a <= 0 or interval_a != interval_b:
        reasons.append('Different or missing measurement sample interval')
    needs_http = a.get('config', {}).get('enable_rum') is True or b.get('config', {}).get('enable_rum') is True
    if needs_http and (not a.get('http_workload_id') or not b.get('http_workload_id')):
        reasons.append('HTTP workload identity not recorded')
    if needs_http and 'uncontrolled_public_response' in str(a.get('http_workload_id')):
        reasons.append('Public HTTP response is not a controlled workload fixture')
    if a.get('cache_isolation') != 'fresh_install' or b.get('cache_isolation') != 'fresh_install':
        reasons.append('SDK cache isolation is unverified; use fresh installations for paired runs')
    if a.get('environment', {}).get('thermal_state') != b.get('environment', {}).get('thermal_state'):
        reasons.append('Initial thermal state differs')
    if a.get('environment', {}).get('low_power_mode') != b.get('environment', {}).get('low_power_mode'):
        reasons.append('Initial low power mode differs')
    if current['summary'].get('status') != 'completed' or baseline['summary'].get('status') != 'completed':
        reasons.append('Both runs must be completed')
    if reasons:
        return {'eligible': False, 'reasons': reasons, 'deltas': {}}
    left = summarize_resources(current['resource_samples']); right = summarize_resources(baseline['resource_samples'])
    deltas = {}
    for key in METRICS:
        value, ref = left[key]['avg'], right[key]['avg']
        deltas[key] = {'absolute': value-ref if value is not None and ref is not None else None,
                       'relative_pct': (value-ref)/ref*100 if value is not None and ref else None}
    reference_key = 'baseline_run_id' if kind == 'sdk_total' else 'replay_control_run_id'
    return {'eligible': True, reference_key: b['run_id'], 'comparison_kind': kind, 'reasons': [], 'deltas': deltas}


def display(value):
    if value is None:
        return 'N/A'
    if isinstance(value, (dict, list)):
        return html.escape(json.dumps(redact(value), ensure_ascii=False, sort_keys=True))
    if isinstance(value, float):
        return f'{value:,.3f}'
    return html.escape(str(value))


def flatten(value, prefix=''):
    result = {}
    for key, item in value.items():
        name = f'{prefix}.{key}' if prefix else key
        if isinstance(item, dict):
            result.update(flatten(item, name))
        else:
            result[name] = item
    return result


def configuration_table(run):
    requested = flatten(redact(run.get('requested_config', {}).get('sdk_config', {})))
    applied = run.get('effective_config', {})
    effective = flatten(redact(applied.get('sdk', {}) if run.get('platform') == 'cocos' else applied))
    rows = [{'parameter': key, 'requested': requested.get(key), 'effective': effective.get(key)}
            for key in sorted(requested.keys() | effective.keys())]
    host = run.get('requested_config', {}).get('workload', {})
    engine = ''
    if run.get('platform') == 'cocos':
        engine = '<h3>Game rendering configuration</h3>' + table([
            {'stage': 'Requested', 'configuration': run.get('requested_config', {}).get('engine')},
            {'stage': 'Applied / unsupported', 'configuration': run.get('engine')},
        ], [('stage', 'Stage'), ('configuration', 'Configuration')])
    return (engine + table([{'parameter': k, 'value': v} for k, v in host.items()], [('parameter', 'Workload'), ('value', 'Value')])
            + '<details><summary>SDK parameter mapping: requested → effective</summary>'
            + table(rows, [('parameter', 'Parameter'), ('requested', 'Requested'), ('effective', 'Effective')]) + '</details>')


def table(rows, columns):
    if not rows:
        return '<p class="muted">No evidence recorded.</p>'
    head = ''.join(f'<th>{html.escape(label)}</th>' for _, label in columns)
    def cell(row, key):
        metric = row.get('metric', row.get('parameter'))
        is_bytes = byte_field(key) or (byte_field(metric) and key in
                   ('avg', 'max', 'median', 'min', 'absolute', 'threshold', 'value', 'requested', 'effective'))
        value = row.get(key)
        return html.escape(format_bytes(value)) if is_bytes and numeric(value) else display(value)
    body = ''.join('<tr>' + ''.join(f'<td>{cell(row, key)}</td>' for key, _ in columns) + '</tr>' for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def generate(path, baseline_path=None):
    data = load_run(path)
    run = data['run']; summary = data['summary']
    resources = summarize_resources(data['resource_samples']); frames = summarize_frames(data['frame_samples'])
    pair = comparison(data, load_run(baseline_path)) if baseline_path else {'eligible': False, 'reasons': ['No paired baseline supplied'], 'deltas': {}}
    evidence = {'run_id': run['run_id'], 'resource_statistics': resources, 'frame_statistics': frames, 'comparison': pair}
    evidence['sdk_transport'] = summarize_transport(data['sdk_transport_receipts'], run['run_id'])
    (path / 'report_summary.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + '\n')
    compatibility_only = run.get('run_kind') == 'compatibility'
    title = 'SDK Compatibility Evidence' if compatibility_only else 'FT Perf Data Report'
    status = summary.get('status', 'missing')
    sections = [f'<h1>{title}</h1>',
                f'<p class="muted">{display(str(run.get("platform", "unknown")).upper())} · Run: {display(run["run_id"])} · status: <strong>{display(status)}</strong></p>',
                '<div class="data-note">Simulator/debug runs are functional evidence only. Missing measurements are N/A. API returns and workload HTTP success do not prove SDK ingestion.</div>']
    if not compatibility_only:
        footprint = resources['memory_phys_footprint_bytes']['avg']
        sections += [cards([
            ('Process CPU / all active cores', display(resources['cpu_process_pct_total']['avg']) + ' %', 'Measured phase · duration-weighted mean'),
            ('Physical footprint', format_bytes(footprint), 'Distinct from resident memory and Android PSS'),
            ('Render FPS', display(frames['render_fps']), 'Frames / recorded foreground duration'),
            ('Run status', status, 'Completion does not establish performance acceptance')]),
            '<nav><a href="#stress">Stress Evidence</a><a href="#resources">Resource Evidence</a><a href="#compatibility">Compatibility</a><a href="#raw">Raw Tables</a><a href="#json">Raw JSON</a></nav>',
            '<h2 id="stress">Stress Evidence</h2>']
        complete = [row for row in data['stress'] if row.get('phase') == 'complete']
        metrics = []
        target = run.get('config', {}).get('rate_per_second')
        for row in complete:
            count, duration = row.get('sample_completed_count', row.get('value')), row.get('duration_ms')
            rate = count * 1000 / duration if numeric(count) and numeric(duration) and duration > 0 else None
            metrics.append({'actual_rate_per_second': rate,
                            'throughput_ratio': rate / target if numeric(rate) and numeric(target) and target > 0 else None,
                            **{f'api_call_{q}_ms': row[f'api_call_{q}_ns'] / 1e6 if numeric(row.get(f'api_call_{q}_ns')) else None for q in ('p95', 'p99')}})
        sections += [stress_charts([row.get('scenario', 'unknown') for row in complete], metrics, [target] * len(complete)),
            '<h2 id="resources">Resource Evidence</h2>', '<h3>Summary</h3>',
            table([{'metric': f'{label} ({unit})', **resources[key]} for key, (label, unit) in METRICS.items()], [('metric', 'Metric'), ('avg', 'Weighted mean'), ('max', 'Peak'), ('sample_count', 'Samples'), ('coverage_ms', 'Coverage ms')]),
            '<h3>Estimated Overhead vs Baseline</h3>', f'<p>{display(pair.get("reasons") or "Comparable workload pair. CPU absolute deltas are percentage points.")}</p>']
        delta_charts = []
        for key, label, divisor, unit in [('cpu_process_pct_total', 'Process CPU / all active cores', 1, ' pp'),
                                         ('memory_phys_footprint_bytes', 'Physical footprint', 1048576, ' MiB'),
                                         ('memory_resident_bytes', 'Resident memory (RSS)', 1048576, ' MiB')]:
            value = pair['deltas'].get(key, {}).get('absolute')
            delta_charts.append(bars(label + ' delta vs baseline', [run.get('scenario', 'unknown')],
                                [{'label': 'Absolute delta', 'color': '#f97316', 'values': [value / divisor if numeric(value) else None]}], unit))
        sections += [chart_grid(delta_charts, 'N/A — no eligible paired measurements.'),
            table([{'metric': key, **value} for key, value in pair['deltas'].items()], [('metric', 'Metric'), ('absolute', 'Absolute delta'), ('relative_pct', 'Relative %')]),
            '<h3>Time Series</h3>', '<p class="muted">Measured phase only. Legend values are the last sample, not the run average.</p>', timelines(data),
            '<h3>Frame Timing</h3>', table([frames], [(key, key) for key in frames]),
            '<h3>Replay Evidence</h3>', table(data['replay_samples'], [(key, key) for key in ('phase', 'capture_target_fps', 'capture_attempt_count', 'image_saved_count', 'observed_saved_fps', 'observation_window_ms', 'image_payload_bytes', 'segment_payload_bytes', 'recorded_duration_ms', 'availability')]),
            '<p class="muted">Replay image bytes, segment bytes and process traffic have different scopes. Missing native recorder counters are not estimated from configured limits.</p>']
    sections += ['<h3>SDK Transport Receipts</h3>', table([evidence['sdk_transport']], [(key, key) for key in ('status', 'source', 'received_unique_count', 'duplicate_count', 'failed_response_event_count', 'by_measurement', 'scope')]),
                 '<h2 id="compatibility">Compatibility</h2>', table(data['compatibility'], [('case_id', 'Case'), ('status', 'Status'), ('reason', 'Evidence / limitation'), ('details', 'Observed values')]),
                 '<h2>Environment and Versions</h2>', table([{'name': key, 'value': run.get(key)} for key in ('device', 'environment', 'sdk_version', 'session_replay_version', 'build_type', 'performance_eligible')], [('name', 'Field'), ('value', 'Recorded value')]),
                 '<h2>Requested and Effective Configuration</h2>', configuration_table(run)]
    if compatibility_only:
        sections.append('<p class="notice">This is a functional compatibility run. Completed means the probe sequence finished, not acceptance passed. Pending transport, association and privacy evidence must be reviewed independently.</p>')
    else:
        sections += ['<h2 id="raw">Raw Tables</h2>', '<details><summary>Stress raw rows</summary>',
                     table(data['stress'], [(key, key) for key in ('scenario', 'phase', 'time_ms', 'value', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count', 'log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count', 'error_count', 'http_success_count', 'http_failure_count', 'api_call_p95_ns', 'api_call_p99_ns', 'api_quantile_method')]), '</details>']
    sections += ['<h2 id="json">Raw JSON</h2>', '<details><summary>Summary</summary><pre>' + display(evidence) + '</pre></details>',
                 '<details><summary>Run</summary><pre>' + display(run) + '</pre></details>']
    rendered = document(title, sections)
    (path / 'report.html').write_text(rendered)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    try:
        run = read_json(args.run_dir / 'run.json', {})
        if run.get('platform', 'android') == 'android':
            if args.baseline:
                parser.error('Use the Android report workflow for Android baseline comparisons')
            return subprocess.call([sys.executable, str(ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'), str(args.run_dir)])
        if run.get('platform') not in ('ios', 'cocos'):
            raise ValueError('Unsupported platform')
        generate(args.run_dir, args.baseline)
        print(args.run_dir / 'report.html')
        return 0
    except (ValueError, OSError) as error:
        print(f'Report failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
