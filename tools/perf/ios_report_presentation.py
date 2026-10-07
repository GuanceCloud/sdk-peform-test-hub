"""Shared iOS chart contract, using Android's plot geometry and visual conventions."""
import html
import json
from pathlib import Path
from report_presentation import finite, chart_number, traffic_byte_label, CPU_KEYS, cpu_window_rows, chart_unit
from report_assets.svg_charts import build_grouped_bar_chart, uses_cocos_bar_layout

CHARTS = json.loads(Path(__file__).with_name('ios_report_charts.json').read_text())
SCENARIOS = ('baseline', 'sdk_light', 'sdk_medium')
RATE_TIMELINE_NOTE = ('Rate legends show per-run duration-weighted measured means; multi-run series use labels only. '
                      'Zero-transfer intervals remain zero, and missing observations remain gaps.')


def axis(value, unit):
    if unit in (' B', ' B/s'):
        return traffic_byte_label(value, unit.endswith('/s'))
    if unit.strip() in ('KB', 'MB', 'GB', 'TB', 'PB', 'EB', 'KiB', 'GiB', 'TiB', 'PiB', 'EiB') or 0 < abs(value) < 0.1:
        return chart_number(value, unit)
    return (f'{value:.1f}' if unit == ' MiB' else f'{value:.0f}') + unit


def chart(spec, rows, timeline=False):
    """Keep missing series and chart slots; never draw across a run boundary."""
    if not timeline and uses_cocos_bar_layout():
        from report_assets.cocos_bar_charts import build_host_chart
        return build_host_chart(spec, rows)
    esc = lambda value: html.escape(str(value), quote=True)
    series, unit = spec['series'], spec['unit']
    cpu = timeline and all(item['key'] in CPU_KEYS for item in series)
    rate = timeline and unit == ' B/s'
    rate_metrics = None
    if rate:
        from portable_report_core import weighted_metrics
        identities = {row.get('segment_id', row.get('run_id', row.get('scenario', 'single'))) for row in rows}
        if len(identities) <= 1:
            rate_metrics = weighted_metrics(rows, [item['key'] for item in series])
        spec = {**spec, 'note': spec['note'] + ' ' + RATE_TIMELINE_NOTE}
    if cpu:
        rows, legacy = cpu_window_rows(rows, [item['key'] for item in series])
        if legacy:
            spec = {**spec, 'note': spec['note'] + ' Legacy interval samples: recorded window timing unavailable.'}
    numbers = [row[item['key']] * item['scale'] for row in rows for item in series
               if finite(row.get(item['key'])) and (not timeline or finite(row.get('elapsed_ms')))
               and (not rate or row[item['key']] >= 0)]
    unit, factor = chart_unit(unit, numbers) if unit in ('storage_bytes', ' MiB') else (unit, 1)
    series = [{**item, 'scale': item['scale'] * factor} for item in series]
    numbers = [value * factor for value in numbers]
    if not timeline:
        projected = [{**item, 'values': [row[item['key']] * item['scale']
                      if finite(row.get(item['key'])) else None for row in rows]} for item in series]
        formatter = (lambda value: traffic_byte_label(value, unit.endswith('/s'))) if unit in (' B', ' B/s') else (lambda value: chart_number(value, unit))
        return build_grouped_bar_chart(spec['title'], [row['chart_id'] for row in rows],
                                       projected, formatter, spec['note'], show_missing=True, wide=True, empty_axes=True)
    low, high = min([0] + numbers), max([0] + numbers)
    if low == high:
        high = low + 1
    padding = (high - low) * .08
    high += padding
    if low < 0:
        low -= padding
    left, top, height = (72, 34, 222) if timeline else (76, 38, 214)
    canvas_width = 640
    width = canvas_width - left - 24
    max_time = max([1] + [r['segment_end_ms'] for r in rows if finite(r.get('segment_end_ms'))])
    ypos = lambda value: top + height - (value - low) / (high - low) * height
    out = [f'<div class="chart-card"><h4>{esc(spec["title"])}</h4>',
           '<div class="chart-plot">',
           f'<svg viewBox="0 0 {canvas_width} {300 if timeline else 330}" role="img" aria-label="{esc(spec["title"])}"'
           + '>']
    if timeline:
        seen = set()
        for row in rows:
            identity = row.get('segment_id')
            if not identity or identity in seen:
                continue
            seen.add(identity)
            x = left + row['segment_start_ms'] / max_time * width
            band = (row['segment_end_ms'] - row['segment_start_ms']) / max_time * width
            color = dict(baseline='#f4fbf7', sdk_light='#fff5f7', sdk_medium='#f8f7ff').get(row['scenario'], '#f8fbff')
            out += [f'<rect x="{x:.1f}" y="{top}" width="{max(2, band):.1f}" height="{height}" fill="{color}"/>',
                    f'<text x="{x + min(band / 2, 58):.1f}" y="{top + 14}" font-size="10" fill="#7a8088" text-anchor="middle">{esc(row.get("case_label") or row["scenario"])}</text>']
    for tick in range(5):
        value = low + (high - low) * tick / 4
        y = ypos(value)
        out += [f'<line x1="{left}" y1="{y:.1f}" x2="{canvas_width - 24}" y2="{y:.1f}" stroke="#edf0f3"/>',
                f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" fill="#5f6368">{esc(axis(value, unit))}</text>']
    out += [f'<line x1="{left}" y1="{ypos(0):.1f}" x2="{canvas_width - 24}" y2="{ypos(0):.1f}" stroke="#c9ced6"/>',
            f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + height}" stroke="#c9ced6"/>']
    slot = width / max(1, len(rows))
    bar_width = max(5, min(30, (slot - 18) / len(series) - 6))
    total_width = len(series) * bar_width + (len(series) - 1) * 6
    for s, item in enumerate(series):
        points, previous = [], None
        def flush():
            if points:
                out.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{item["color"]}" stroke-width="2.3"/>')
                points.clear()
        for i, row in enumerate(rows):
            valid = (finite(row.get(item['key'])) and (not timeline or finite(row.get('elapsed_ms')))
                     and (not rate or row[item['key']] >= 0))
            if timeline and (not valid or (previous is not None and previous != row.get('segment_id'))):
                flush()
            previous = row.get('segment_id')
            x = left + row.get('elapsed_ms', 0) / max_time * width if timeline else left + slot * i + (slot - total_width) / 2 + s * (bar_width + 6)
            if not valid:
                if not timeline:
                    out.append(f'<text x="{x + bar_width / 2:.1f}" y="{ypos(0) - 5:.1f}" text-anchor="middle" font-size="10" fill="#5f6368">N/A</text>')
                continue
            value = row[item['key']] * item['scale']
            y = ypos(value)
            if timeline:
                points.append(f'{x:.1f},{y:.1f}')
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.5" fill="{item["color"]}"><title>{esc(axis(value, unit) if unit in (" B", " B/s") else f"{value:.2f}{unit}")}</title></circle>')
            else:
                out.append(f'<rect x="{x:.1f}" y="{min(y, ypos(0)):.1f}" width="{bar_width:.1f}" height="{max(1, abs(y-ypos(0))):.1f}" rx="2" fill="{item["color"]}"><title>{esc(row["chart_id"])}: {esc(axis(value, unit) if unit in (" B", " B/s") else f"{value:.2f}{unit}")}</title></rect>')
        if timeline:
            flush()
    if timeline:
        for tick in range(5):
            out.append(f'<text x="{left + width * tick / 4:.1f}" y="{top + height + 24}" text-anchor="middle" font-size="11" fill="#5f6368">{max_time * tick / 4000:.1f}s</text>')
    else:
        for i, row in enumerate(rows):
            out.append(f'<text x="{left + slot * (i+.5):.1f}" y="{top + height + 27}" text-anchor="middle" font-size="10" fill="#3c4043">{esc(row["chart_id"])}</text>')
    out.append('</svg></div><div class="legend">')
    for item in series:
        valid = [row[item['key']] for row in rows if finite(row.get(item['key'])) and (not rate or row[item['key']] >= 0)]
        if rate and rate_metrics is not None:
            mean = rate_metrics[item['key']]['avg']
            value = ' ' + (axis(mean * item['scale'], unit) if finite(mean) else 'N/A')
        else:
            value = (' ' + axis(valid[-1] * item['scale'], unit) if timeline and not (cpu or rate) else '') if valid else ' N/A'
        stat = '<small>Measured mean</small>' if rate_metrics is not None else ''
        out.append(f'<span><i style="background:{item["color"]}"></i>{esc(item["label"])}{stat}<strong>{esc(value)}</strong></span>')
    out.append(f'</div><p class="chart-note">{esc(spec["note"])}</p></div>')
    return ''.join(out)


def grid(section, rows):
    charts = []
    for spec in CHARTS[section]:
        if any(item['key'].startswith('network_') for item in spec['series']):
            continue
        selected = ([row for row in rows if row.get('scenario', row.get('chart_id')) != 'baseline']
                    if spec.get('sdk_only') else rows)
        if selected:
            charts.append(chart(spec, selected, section == 'timelines'))
    return '<div class="chart-grid">' + ''.join(charts) + '</div>'


def scenario_rows(selected, scenarios=SCENARIOS):
    mapping = {'rate': None, 'actual_rate': 'actual_rate_per_second', 'throughput_ratio': 'throughput_ratio',
               'api_p95_ns': 'api_call_p95_ms', 'api_p99_ns': 'api_call_p99_ms',
               'cpu_total_pct': 'cpu_process_pct_total', 'cpu_total_pct_peak': 'cpu_process_pct_total_peak',
               'footprint_bytes': 'memory_phys_footprint_bytes', 'footprint_peak_bytes': 'memory_phys_footprint_bytes_peak',
               'thread_peak': 'thread_count_peak', 'fd_peak': 'fd_count_peak',
               'network_rate_avg': 'network_workload_bytes_per_sec', 'network_rate_peak': 'network_workload_bytes_per_sec_peak',
               **{key: key for key in ('disk_sdk_event_cache_bytes', 'disk_sdk_event_cache_bytes_max', 'log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count')}}
    deltas = {'delta_cpu_total_pct': 'cpu_process_pct_total_delta', 'delta_footprint_bytes': 'memory_phys_footprint_bytes_delta',
              'delta_thread_peak': 'thread_count_peak_delta', 'delta_fd_peak': 'fd_count_peak_delta'}
    rows = []
    for name, group in zip(scenarios, selected):
        row = {'chart_id': name, 'scenario': name}
        if group:
            row['rate'] = (group['conditions'].get('config') or {}).get('rate_per_second')
            for key, source in mapping.items():
                if source is None:
                    continue
                value = group['metrics'].get(source, {}).get('max' if source.endswith('_peak') else 'median')
                row[key] = value * 1e6 if key.startswith('api_') and finite(value) else value
            row.update({key: group['paired_deltas'].get(source, {}).get('median') for key, source in deltas.items()})
        rows.append(row)
    return rows


def align_samples(segments):
    aligned, cursor = [], 0
    for scenario, run_id, samples in segments:
        samples = sorted([r for r in samples if r.get('phase') == 'measured' and finite(r.get('elapsed_ms'))
                          and r.get('run_id', run_id) == run_id], key=lambda r: r['elapsed_ms'])
        if not samples:
            continue
        interval = samples[0].get('sample_interval_ms')
        start = max(0, samples[0]['elapsed_ms'] - (max(0, interval) if finite(interval) else 0))
        duration = max(1, samples[-1]['elapsed_ms'] - start)
        aligned.extend({**r, 'elapsed_ms': cursor + r['elapsed_ms'] - start,
                        'segment_id': run_id, 'scenario': scenario, 'segment_start_ms': cursor,
                        'segment_end_ms': cursor + duration} for r in samples)
        cursor += duration
    return aligned
