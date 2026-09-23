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
from replay_evidence import replay_statistics, replay_table

from measurement_contract import GENERATOR_VERSION, contract, duration_statistics, duration_metrics, pairing_reasons, weighted_metric

from report_details import (extra_metrics, observation_summary, scenario_table, timing_table,
                            events_table, disk_table, network_table, timing_details, cocos_scene_statistics, cocos_scene_table)

ROOT = Path(__file__).resolve().parents[2]
METRICS = {
    'cpu_process_pct_total': ('Process CPU / all active cores', '%'),
    'cpu_process_pct_single_core': ('Process CPU / one core', '%'),
    'memory_phys_footprint_bytes': ('Physical footprint', 'bytes'),
    'memory_resident_bytes': ('Resident memory', 'bytes'),
    'memory_pss_kb': ('Android PSS', 'KiB'),
    'thread_count': ('Threads', 'count'),
    'fd_count': ('File descriptors', 'count'),
    'disk_sdk_database_bytes': ('SDK SQLite + sidecars', 'bytes'),
    'network_workload_bytes_per_sec': ('Workload HTTP RX + TX', 'B/s'),
    'network_workload_rx_bytes_per_sec': ('Workload HTTP RX', 'B/s'),
    'network_workload_tx_bytes_per_sec': ('Workload HTTP TX', 'B/s'),
    'network_total_rx_bytes_per_sec': ('Device physical interfaces RX', 'B/s'),
    'network_total_tx_bytes_per_sec': ('Device physical interfaces TX', 'B/s'),
    'collector_duration_ms': ('Resource collector duration', 'ms'),
    'network_process_rx_bytes': ('Process RX', 'bytes'),
    'network_process_tx_bytes': ('Process TX', 'bytes'),
    'network_uid_rx_bytes_per_sec': ('App UID RX', 'B/s'),
    'network_uid_tx_bytes_per_sec': ('App UID TX', 'B/s'),
    'network_uid_total_bytes_per_sec': ('App UID RX + TX', 'B/s'),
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
    return {key: weighted_metric(rows, key) for key in METRICS}


def percentile(values, quantile):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * quantile) - 1)]


def summarize_frames(rows):
    rows = measured(rows)
    intervals = [dt for row in rows for dt in row.get('frame_times_ms', []) if numeric(dt) and dt > 0]
    windows = [row for row in rows if numeric(row.get('foreground_duration_ms')) and row['foreground_duration_ms'] > 0
               and numeric(row.get('frame_count')) and row['frame_count'] >= 0]
    duration = sum(row['foreground_duration_ms'] for row in windows)
    frames = sum(row['frame_count'] for row in windows)
    slow_known = all(numeric(row.get('slow_frame_count')) and 0 <= row['slow_frame_count'] <= row['frame_count'] for row in windows)
    slow = sum(row['slow_frame_count'] for row in windows) if slow_known else None
    return {'render_fps': frames * 1000 / duration if duration > 0 else None,
            'frame_time_p95_ms': percentile(intervals, .95), 'frame_time_p99_ms': percentile(intervals, .99),
            'slow_frame_ratio': slow / frames if frames and slow is not None else None, 'frame_count': frames,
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
    if run.get('platform') == 'cocos' and run.get('native_platform') == 'android':
        from cocos_report_presentation import uid_rates
        artifact_rows['resource_samples'] = uid_rates(artifact_rows['resource_samples'])
    return {'run': run, 'summary': summary, **artifact_rows}


def comparison(current, baseline, kind='sdk_total'):
    a, b = current['run'], baseline['run']
    reasons = pairing_reasons(a, b)
    if kind not in ('sdk_total', 'replay_increment'):
        raise ValueError('Unknown comparison kind')
    if kind == 'sdk_total' and a.get('baseline_run_id') and a['baseline_run_id'] != b.get('run_id'):
        reasons.append('Reference differs from recorded baseline run identity')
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
    if needs_http and (a.get('http_workload_id') in ('unverified', 'unknown') or 'uncontrolled_public_response' in str(a.get('http_workload_id'))):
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
        deltas[key] = {'unit': 'pp' if key.startswith('cpu_') else METRICS[key][1], 'absolute': value-ref if value is not None and ref is not None else None,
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


def generate(path, baseline_path=None, lang="en"):
    data = load_run(path)
    run = data['run']; summary = data['summary']
    resources = summarize_resources(data['resource_samples']); frames = summarize_frames(data['frame_samples'])
    pair = comparison(data, load_run(baseline_path)) if baseline_path else {'eligible': False, 'reasons': ['No paired baseline supplied'], 'deltas': {}}
    evidence = {'generator_version': GENERATOR_VERSION, 'measurement_contract': contract(run),
                'duration_statistics': [duration_statistics(row, run.get('platform')) for row in data['stress'] if row.get('phase') == 'complete'],
                'disk_statistics': observation_summary(data['resource_samples']),
                'cocos_scene_statistics': cocos_scene_statistics(data['frame_samples']) if run.get('platform') == 'cocos' else {},
                'aggregation': 'single_run_duration_weighted_mean_and_peak', 'run_id': run['run_id'], 'resource_statistics': resources, 'frame_statistics': frames, 'comparison': pair,
                'workload_status': summary.get('workload_status', summary.get('status')),
                'upload_completion': summary.get('upload_completion')}
    evidence['replay_statistics'] = replay_statistics(data['replay_samples'])
    evidence['sdk_transport'] = summarize_transport(data['sdk_transport_receipts'], run['run_id'])
    (path / 'report_summary.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + '\n')
    compatibility_only = run.get('run_kind') == 'compatibility'
    title = 'SDK Compatibility Evidence' if compatibility_only else 'FT Perf Data Report'
    status = summary.get('status', 'missing')
    sections = [f'<h1>{display(run.get("platform", "unknown")).upper()} {"SDK Compatibility Evidence" if compatibility_only else "SDK Performance Report"}</h1>',
                f'<p class="muted"><span>Run</span>: <span data-no-i18n>{display(run["run_id"])}</span> · <span>Status</span>: <strong>{display(status)}</strong></p>',
                '<div class="data-note">Simulator/debug runs are functional evidence only. Missing measurements are N/A. API returns and workload HTTP success do not prove SDK ingestion.</div>']
    if run.get('evidence_kind') == 'synthetic_report_fixture':
        sections.insert(1, '<p class="notice">Synthetic report fixtures only. These values are not device measurements.</p>')
    boundary = summary.get('upload_completion')
    if isinstance(boundary, dict):
        sections += ['<h2>Upload boundary</h2>',
                     table([{'workload_status': summary.get('workload_status'), **boundary}],
                           [('workload_status', 'Workload status'), ('status', 'Delivery status'),
                            ('workload_end_time_ms', 'Workload ended (epoch ms)'), ('pending_event_count', 'Pending events'),
                            ('acknowledged_event_count', 'Acknowledged events'), ('http_400_count', 'SDK HTTP 400 responses'), ('safe_to_clear_sdk_storage', 'Safe to clear SDK storage'),
                            ('reason', 'Evidence / limitation')]),
                     '<p class="data-note">Workload end is not upload completion. Drain traffic belongs to this run and is excluded from measured-phase performance statistics. Queue-empty completion permits the next case but does not prove server ingestion. A drain timeout retains SDK storage and blocks continuation.</p>']
    upload_errors_path = path / 'sdk-upload-errors.jsonl'
    if upload_errors_path.exists():
        upload_errors = [json.loads(line) for line in upload_errors_path.read_text().splitlines() if line.strip()]
        sections += ['<h2>SDK HTTP 400 responses</h2>',
                     table(upload_errors, [('time_ms', 'Time (epoch ms)'), ('endpoint_path', 'Endpoint path'),
                                           ('status_code', 'HTTP status'), ('response_body', 'Response body'),
                                           ('body_encoding', 'Body encoding')])]
    if not compatibility_only:
        footprint = resources['memory_phys_footprint_bytes']['avg']
        cocos_android = run.get('platform') == 'cocos' and run.get('native_platform') == 'android'
        pss = resources['memory_pss_kb']['avg']
        sections += [cards([
            ('Process CPU / all active cores', display(resources['cpu_process_pct_total']['avg']) + ' %', 'Measured phase · duration-weighted mean'),
            ('Android PSS' if cocos_android else 'Physical footprint',
             format_bytes(pss * 1024 if numeric(pss) else None) if cocos_android else format_bytes(footprint),
             'Android PSS and iOS physical footprint are different measures; platforms are never pooled.' if cocos_android else 'Distinct from resident memory and Android PSS'),
            ('Render FPS', display(frames['render_fps']), 'Frames / recorded foreground duration'),
            ('Run status', status, 'Completion does not establish performance acceptance')]),
            '<nav><a href="#overview">Scenario Overview</a><a href="#stress">Stress Evidence</a><a href="#resources">Resource Evidence</a><a href="#compatibility">Compatibility</a><a href="#raw">Raw Tables</a><a href="#json">Raw JSON</a></nav>',
            '<h2 id="stress">Stress Evidence</h2>']
        complete = [row for row in data['stress'] if row.get('phase') == 'complete']
        metrics = []
        target = run.get('config', {}).get('rate_per_second')
        for row in complete:
            count, duration = row.get('sample_completed_count', row.get('value')), row.get('duration_ms')
            rate = count * 1000 / duration if numeric(count) and numeric(duration) and duration > 0 else None
            metrics.append({'label': f"{row.get('scenario', 'unknown')} · {target if numeric(target) else 'N/A'} sample/s",
                            'target': target, 'runs': 1,
                            **{key: stats['avg'] for key, stats in resources.items()},
                            **extra_metrics(row, resources, data['resource_samples'], run.get('platform')),
                            'actual_rate_per_second': rate,
                            'throughput_ratio': rate / target if numeric(rate) and numeric(target) and target > 0 else None,
                            **duration_metrics(row, run.get('platform'))})
        overview = '<h2 id="overview">Scenario Overview</h2>' + scenario_table(metrics)
        sections.insert(next(i for i, section in enumerate(sections) if section == '<h2 id="stress">Stress Evidence</h2>'), overview)
        sections += [timing_table(metrics), events_table(metrics), stress_charts([row['label'] for row in metrics], metrics, [target] * len(complete)),
            '<h3>Measurement definitions</h3>', table([contract(run)], [(key, key) for key in contract(run)]),
            table([{'timing': name, **stats} for row in complete for name, stats in duration_statistics(row, run.get('platform')).items()], [('timing', 'Timing'), ('scope', 'Scope'), ('count', 'Count'), ('quantile_method', 'Quantile method'), ('relative_error_bound', 'Relative error bound'), ('absolute_error_floor_ns', 'Absolute error floor ns'), ('availability_reason', 'Availability / provenance')]),
            '<h2 id="resources">Resource Evidence</h2>', '<h3>Summary</h3>',
            table([{'metric': f'{label} ({unit})', **resources[key]} for key, (label, unit) in METRICS.items()], [('metric', 'Metric'), ('avg', 'Weighted mean'), ('max', 'Peak'), ('sample_count', 'Samples'), ('coverage_ms', 'Coverage ms'), ('availability_reason', 'Availability')]),
            '<h3>Estimated Overhead vs Baseline</h3>', f'<p>{display(pair.get("reasons") or "Comparable workload pair. CPU absolute deltas are percentage points.")}</p>']
        delta_charts = []
        for key, label, divisor, unit in [('cpu_process_pct_total', 'Process CPU / all active cores', 1, ' pp'),
                                         ('memory_pss_kb', 'Android PSS', 1024, ' MiB') if cocos_android else ('memory_phys_footprint_bytes', 'Physical footprint', 1048576, ' MiB'),
                                         ('memory_resident_bytes', 'Resident memory (RSS)', 1048576, ' MiB')]:
            value = pair['deltas'].get(key, {}).get('absolute')
            delta_charts.append(bars(label + ' delta vs baseline', [run.get('scenario', 'unknown')],
                                [{'label': 'Absolute delta', 'color': '#f97316', 'values': [value / divisor if numeric(value) else None]}], unit))
        resource_timeline = timelines(data)
        if run.get('platform') == 'cocos':
            from cocos_report_presentation import timeline_grid
            from ios_report_presentation import align_samples
            resource_timeline = timeline_grid(align_samples([(run.get('scenario'), run['run_id'], data['resource_samples'])]), run.get('native_platform'))
        sections += [chart_grid(delta_charts, 'N/A — no eligible paired measurements.'),
            table([{'metric': key, **value} for key, value in pair['deltas'].items()], [('metric', 'Metric'), ('absolute', 'Absolute delta'), ('relative_pct', 'Relative %')]),
            '<h3>Disk Evidence</h3>', disk_table(metrics),
            '<h3>Network and Availability</h3>', network_table(metrics),
            '<h3>Time Series</h3>', '<p class="muted">Measured phase only. Legend values are the last sample, not the run average.</p>', resource_timeline,
            '<h3>Frame Timing</h3>', table([frames], [(key, key) for key in frames]),
            '<h3>Replay Evidence</h3>', table(data['replay_samples'], [(key, key) for key in ('phase', 'capture_target_fps', 'capture_attempt_count', 'image_saved_count', 'observed_saved_fps', 'observation_window_ms', 'image_payload_bytes', 'segment_payload_bytes', 'recorded_duration_ms', 'availability')]),
            '<p class="muted">Replay image bytes, segment bytes and process traffic have different scopes. Missing native recorder counters are not estimated from configured limits.</p>']
    if run.get('platform') == 'cocos' and not compatibility_only:
        from cocos_report_presentation import frame_rows, frame_timeline_grid
        from ios_report_presentation import align_samples
        segments = lambda rows: align_samples([(run.get('scenario'), run['run_id'], rows)])
        sections += ['<h3>Cocos Frame and Scene Timelines</h3>',
                     frame_timeline_grid(segments(frame_rows(data['frame_samples'])))]
        sections.append(cocos_scene_table([{'label': run.get('scenario'), **evidence['cocos_scene_statistics']}]))
        sections.append(replay_table([{'label': run.get('scenario'), **evidence['replay_statistics']}]))
    sections += ['<h3>SDK Transport Receipts</h3>', table([evidence['sdk_transport']], [(key, key) for key in ('status', 'source', 'received_unique_count', 'duplicate_count', 'failed_response_event_count', 'by_measurement', 'scope')]),
                 '<h2 id="compatibility">Compatibility</h2>', table(data['compatibility'], [('case_id', 'Case'), ('status', 'Status'), ('reason', 'Evidence / limitation'), ('details', 'Observed values')]),
                 '<h2>Environment and Versions</h2>', table([{'name': key, 'value': run.get(key)} for key in ('device', 'environment', 'sdk_version', 'session_replay_version', 'build_type', 'performance_eligible')], [('name', 'Field'), ('value', 'Recorded value')]),
                 '<h2>Requested and Effective Configuration</h2>', configuration_table(run)]
    if compatibility_only:
        sections.append('<p class="notice">This is a functional compatibility run. Completed means the probe sequence finished, not acceptance passed. Pending transport, association and privacy evidence must be reviewed independently.</p>')
    else:
        sections += ['<h2 id="raw">Raw Tables</h2>', '<details><summary>Stress raw rows</summary>',
                     table(data['stress'], [(key, key) for key in ('scenario', 'phase', 'time_ms', 'value', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count', 'log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count', 'error_count', 'http_success_count', 'http_failure_count', 'sample_duration_p95_ns', 'sample_duration_p99_ns', 'sdk_api_duration_p95_ns', 'sdk_api_duration_p99_ns', 'http_duration_p95_ns', 'http_duration_p99_ns', 'api_call_scope', 'api_quantile_method')]), '</details>']
    sections += ['<h2 id="json">Raw JSON</h2>', '<details><summary>Summary</summary><pre>' + display(evidence) + '</pre></details>',
                 '<details><summary>Run</summary><pre>' + display(run) + '</pre></details>']
    rendered = document(title if compatibility_only else 'SDK Performance Report', sections, lang=lang)
    (path / 'report.html').write_text(rendered)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--lang', choices=('en', 'zh'), default='en')
    args = parser.parse_args()
    try:
        run = read_json(args.run_dir / 'run.json', {})
        if run.get('platform', 'android') == 'android':
            if args.baseline:
                parser.error('Use the Android report workflow for Android baseline comparisons')
            return subprocess.call([sys.executable, str(ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'), str(args.run_dir), '--lang', args.lang])
        if run.get('platform') not in ('ios', 'cocos'):
            raise ValueError('Unsupported platform')
        generate(args.run_dir, args.baseline, args.lang)
        print(args.run_dir / 'report.html')
        return 0
    except (ValueError, OSError) as error:
        print(f'Report failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
