"""Android-style presentation for the iOS/Cocos evidence adapters.

Reuse Android's SVG renderers; keep platform statistics and eligibility in the
callers. All assets are inline so exported reports work offline.
"""
import html
import importlib.util
import math
import json
from pathlib import Path

_path = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
_spec = importlib.util.spec_from_file_location('_android_perf_presentation', _path)
_android = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_android)
metric_card = _android.metric_card

# Same typography, spacing, colors and cards as the Android report, with narrow
# screen containment for long native configuration values and run identities.
STYLE = _android.REPORT_STYLE


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def format_bytes(value):
    """Plain text: preserve the byte value and append a binary-unit reading."""
    if not finite(value):
        return 'N/A'
    raw = int(value) if isinstance(value, float) and value.is_integer() else value
    scaled = value
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB', 'EiB'):
        if abs(scaled) < 1024 or unit == 'EiB':
            break
        scaled /= 1024
    readable = f'{scaled:,.2f}'.rstrip('0').rstrip('.')
    return f'{raw:,} bytes ({readable} {unit})'


def byte_field(name):
    """Recognize byte-valued fields, never percentages or sample counts."""
    return isinstance(name, str) and (name.endswith(('_bytes', '_bytes_delta', '_bytes_peak', 'Bytes', '(bytes)'))
                                      or name == 'frame_byte_limit')


def document(title, sections, lang='en'):
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    assets = Path(__file__).parent / 'report_assets'
    translations = (assets / 'translations.json').read_text().replace('<', '\\u003c')
    script = (assets / 'report.js').read_text()
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{STYLE}</style></head>'
            '<body><main><div class="language-switch" aria-label="Report language">'
            '<button type="button" data-lang="en">English</button>'
            '<button type="button" data-lang="zh">中文</button></div>'
            + '\n'.join(sections) + '</main>'
            + '<script type="application/json" id="report-translations">' + translations + '</script>'
            + '<script type="text/javascript">' + script + '</script></body></html>')


def cards(items):
    return '<div class="metric-grid">' + ''.join(metric_card(*item) for item in items) + '</div>'


def chart_grid(charts, missing='N/A — no valid measurements recorded.'):
    charts = [chart for chart in charts if chart]
    return ('<div class="chart-grid">' + ''.join(charts) + '</div>' if charts
            else f'<p class="muted">{html.escape(missing)}</p>')


def chart_number(value, unit):
    # Preserve small nonzero measurements instead of displaying a false zero.
    number = f'{value:.3g}' if 0 < abs(value) < 0.01 else f'{value:,.2f}'
    return number + unit


def chart_unit(unit, values):
    """Choose one binary unit for the whole chart, including negative deltas."""
    known = [abs(value) for value in values if finite(value)]
    if unit == ' MiB' and known and max(known) < 1:
        return (' KiB', 1024) if max(known) >= 1 / 1024 else (' B', 1048576)
    if unit == ' B/s' and known and max(known) >= 1024:
        return (' MiB/s', 1/1048576) if max(known) >= 1048576 else (' KiB/s', 1/1024)
    return unit, 1


def bars(title, labels, series, unit, note=''):
    # Do not let unavailable, boolean or nonfinite values become zero bars.
    cleaned = [{**item, 'values': [value if finite(value) else None for value in item['values']]}
               for item in series]
    unit, factor = chart_unit(unit, [value for item in cleaned for value in item['values']])
    cleaned = [{**item, 'values': [value * factor if value is not None else None for value in item['values']]}
               for item in cleaned]
    return _android.build_grouped_bar_chart(title, labels, cleaned,
                                           lambda value: chart_number(value, unit), note)


# Deliberately separate memory definitions and CPU denominators.
RESOURCE_CHARTS = [
    ('cpu_process_pct_total', 'Process CPU / all active cores', '%', 1),
    ('cpu_process_pct_single_core', 'Process CPU / one core', '%', 1),
    ('memory_phys_footprint_bytes', 'Physical footprint', ' MiB', 1 / 1048576),
    ('memory_resident_bytes', 'Resident memory (RSS)', ' MiB', 1 / 1048576),
    ('memory_pss_kb', 'Android PSS', ' MiB', 1 / 1024),
    ('thread_count', 'Threads', '', 1),
    ('fd_count', 'File descriptors', '', 1),
    ('disk_sdk_database_bytes', 'SDK SQLite + sidecars', ' MiB', 1 / 1048576),
    ('disk_run_dir_bytes', 'Run directory', ' MiB', 1 / 1048576),
    ('network_workload_rx_bytes_per_sec', 'Workload HTTP RX (excludes SDK)', ' B/s', 1),
    ('network_workload_tx_bytes_per_sec', 'Workload HTTP TX (excludes SDK)', ' B/s', 1),
    ('network_total_rx_bytes_per_sec', 'Device physical interfaces RX', ' B/s', 1),
    ('network_total_tx_bytes_per_sec', 'Device physical interfaces TX', ' B/s', 1),
    ('network_process_rx_bytes', 'Process RX counter', ' MiB', 1 / 1048576),
    ('network_process_tx_bytes', 'Process TX counter', ' MiB', 1 / 1048576),
]


def timelines(data):
    charts = []
    rows = sorted([row for row in data['resource_samples'] if row.get('phase') == 'measured'
                   and finite(row.get('elapsed_ms'))], key=lambda row: row['elapsed_ms'])
    for key, label, unit, scale in RESOURCE_CHARTS + [
            ('disk_run_dir_bytes', 'Run directory size', ' MiB', 1 / 1048576),
            ('disk_usable_bytes', 'Free disk space', ' MiB', 1 / 1048576)]:
        clean = [{**row, key: row.get(key) if finite(row.get(key)) else None} for row in rows]
        unit, factor = chart_unit(unit, [row[key] * scale for row in clean if row[key] is not None])
        charts.append(_android.build_time_series_chart(label, clean,
                      [{'key': key, 'label': label, 'color': '#2563eb', 'scale': scale * factor}],
                      lambda value, unit=unit: chart_number(value, unit)))
    frame_rows = []
    for row in data['frame_samples']:
        duration, count = row.get('foreground_duration_ms'), row.get('frame_count')
        if (row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))
                and finite(duration) and duration > 0 and finite(count)):
            frame_rows.append({**row, 'render_fps': count * 1000 / duration})
    charts.append(_android.build_time_series_chart('Render FPS', sorted(frame_rows, key=lambda row: row['elapsed_ms']),
                  [{'key': 'render_fps', 'label': 'Observed FPS per sample window', 'color': '#16a34a'}],
                  lambda value: f'{value:,.1f} FPS'))
    return chart_grid(charts, 'N/A — no measured samples with recorded elapsed times.')


def stress_chart_data(labels, metrics, targets):
    """One set of series and units for HTML and Word."""
    def values(key, scale=1):
        return [row[key] * scale if finite(row.get(key)) else None for row in metrics]
    def chart(title, series, unit, note=''):
        return dict(title=title, labels=labels, series=series, unit=unit, note=note)
    return [
        chart('Stress Throughput: Target vs Actual', [
            {'label': 'Target sample/s', 'color': '#94a3b8', 'values': targets},
            {'label': 'Completed sample/s', 'color': '#2563eb', 'values': values('actual_rate_per_second')}], '/s',
            'Legacy runs without completion counts use attempted throughput; that fallback does not prove success.'),
        chart('Stress Completion Ratio', [
            {'label': 'Completed / target', 'color': '#16a34a', 'values': values('throughput_ratio', 100)}], '%',
            'Completed rate includes in-flight tail time. Local completion does not prove SDK ingestion.'),
        *[chart(title, [
            {'label': 'P95', 'color': '#2563eb', 'values': values(prefix + '_p95_ms')},
            {'label': 'P99', 'color': '#f97316', 'values': values(prefix + '_p99_ms')}], ' ms',
            'Compare only matching scopes and quantile methods; missing timings are N/A.')
          for prefix, title in [('sample_duration', 'Sample Tail Duration (including HTTP)'),
                                ('sdk_api_duration', 'SDK Call Group Tail Duration'),
                                ('http_duration', 'HTTP Tail Duration')]],
        chart('SDK Generated Calls', [
            {'label': label, 'color': color, 'values': values(key)}
            for key, label, color in [('log_count', 'Log', '#2563eb'), ('rum_action_count', 'RUM action', '#059669'),
                                      ('rum_resource_count', 'RUM resource', '#7c3aed'), ('rum_error_count', 'RUM error', '#be123c')]],
            '', 'Generated calls, not delivered events. Repetitions show per-run medians, not sums.'),
    ]


def stress_charts(labels, metrics, targets):
    return chart_grid([bars(**chart) or '<div class="chart-card"><h4>' + html.escape(chart['title']) + '</h4><p>N/A — no recorded values for this chart.</p></div>'
                       for chart in stress_chart_data(labels, metrics, targets)])


def resource_charts(labels, metrics, delta=False):
    charts = []
    for key, title, unit, scale in RESOURCE_CHARTS:
        if key.startswith('network_'):
            continue  # Cumulative counters belong in timelines, not mean traffic comparisons.
        metric_key = key + '_delta' if delta else key
        values = [row.get(metric_key) * scale if finite(row.get(metric_key)) else None for row in metrics]
        charts.append(bars(title + (' delta vs baseline' if delta else ''), labels,
                      [{'label': 'Paired median delta' if delta else 'Per-run mean · median across runs',
                        'color': '#f97316' if delta else '#2563eb', 'values': values}],
                      ' pp' if delta and unit == '%' else unit))
    key = 'render_fps_relative_pct' if delta else 'render_fps'
    charts.append(bars('Render FPS change vs baseline' if delta else 'Render FPS', labels,
                  [{'label': 'Paired relative change' if delta else 'Per-run FPS · median across runs',
                    'color': '#16a34a', 'values': [row.get(key) for row in metrics]}], '%' if delta else ' FPS'))
    return chart_grid(charts, 'N/A — no eligible paired measurements. See the baseline exclusions below.' if delta
                      else 'N/A — no metrics meet measured coverage requirements.')
