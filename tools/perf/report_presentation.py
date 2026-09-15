"""Android-style presentation for the iOS/Cocos evidence adapters.

Reuse Android's SVG renderers; keep platform statistics and eligibility in the
callers. All assets are inline so exported reports work offline.
"""
import html
import importlib.util
import math
from pathlib import Path

_path = Path(__file__).resolve().parents[2] / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'
_spec = importlib.util.spec_from_file_location('_android_perf_presentation', _path)
_android = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_android)
metric_card = _android.metric_card

# Same typography, spacing, colors and cards as the Android report, with narrow
# screen containment for long native configuration values and run identities.
STYLE = """
body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;margin:32px;color:#202124;background:#fbfcfe}
main{max-width:1280px;margin:0 auto}h1{margin-bottom:4px}h2{margin-top:34px;border-top:1px solid #e5e7eb;padding-top:22px}h3{margin-top:24px}
table{border-collapse:collapse;width:100%;margin:16px 0 28px}th,td{border:1px solid #dadce0;padding:8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#f7f8fa}
pre{background:#f7f8fa;padding:12px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.data-note,.notice{border-left:5px solid #2563eb;background:#eef5ff;padding:14px 16px;margin:18px 0;line-height:1.6}
.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin:18px 0 28px}
.metric-card{border:1px solid #dadce0;border-radius:8px;padding:14px;background:#fff;min-height:92px}
.metric-label{color:#5f6368;font-size:12px;font-weight:700;text-transform:uppercase}.metric-value{font-size:22px;font-weight:750;margin:8px 0 4px;color:#111827}.metric-detail{color:#5f6368;font-size:12px;line-height:1.45}
.chart-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(520px,1fr));gap:18px;margin:16px 0 28px}
.chart-card{border:1px solid #dadce0;border-radius:8px;padding:14px 14px 10px;background:#fff;overflow-x:auto;min-width:0}.chart-card h4{margin:0 0 8px;font-size:15px}.chart-card svg{min-width:640px;width:100%;height:auto;display:block}
.legend{display:flex;flex-wrap:wrap;gap:10px 16px;color:#3c4043;font-size:12px}.legend span{display:inline-flex;align-items:center;gap:6px}.legend i{display:inline-block;width:10px;height:10px;border-radius:50%}
.chart-note,.muted{color:#5f6368}.chart-note{font-size:12px;line-height:1.5;margin:10px 0 2px}
.scroll{overflow-x:auto}details{margin:16px 0}summary{cursor:pointer;font-weight:600}p,summary{overflow-wrap:anywhere}nav{display:flex;flex-wrap:wrap;gap:10px 20px;margin:20px 0}a{color:#2563eb}
@media(max-width:600px){body{margin:16px;font-size:14px}h1{font-size:26px}.chart-grid,.metric-grid{grid-template-columns:1fr}}
"""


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
    return isinstance(name, str) and (name.endswith(('_bytes', '_bytes_delta', 'Bytes', '(bytes)'))
                                      or name == 'frame_byte_limit')


def document(title, sections):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{STYLE}</style></head>'
            '<body><main>' + '\n'.join(sections) + '</main></body></html>')


def cards(items):
    return '<div class="metric-grid">' + ''.join(metric_card(*item) for item in items) + '</div>'


def chart_grid(charts, missing='N/A — no valid measurements recorded.'):
    charts = [chart for chart in charts if chart]
    return ('<div class="chart-grid">' + ''.join(charts) + '</div>' if charts
            else f'<p class="muted">{html.escape(missing)}</p>')


def bars(title, labels, series, unit, note=''):
    # Do not let unavailable, boolean or nonfinite values become zero bars.
    cleaned = [{**item, 'values': [value if finite(value) else None for value in item['values']]}
               for item in series]
    return _android.build_grouped_bar_chart(title, labels, cleaned,
                                           lambda value: f'{value:,.2f}{unit}', note)


# Deliberately separate memory definitions and CPU denominators.
RESOURCE_CHARTS = [
    ('cpu_process_pct_total', 'Process CPU / all active cores', '%', 1),
    ('cpu_process_pct_single_core', 'Process CPU / one core', '%', 1),
    ('memory_phys_footprint_bytes', 'Physical footprint', ' MiB', 1 / 1048576),
    ('memory_resident_bytes', 'Resident memory (RSS)', ' MiB', 1 / 1048576),
    ('memory_pss_kb', 'Android PSS', ' MiB', 1 / 1024),
    ('thread_count', 'Threads', '', 1),
    ('network_process_rx_bytes', 'Process RX counter', ' MiB', 1 / 1048576),
    ('network_process_tx_bytes', 'Process TX counter', ' MiB', 1 / 1048576),
]


def timelines(data):
    charts = []
    rows = sorted([row for row in data['resource_samples'] if row.get('phase') == 'measured'
                   and finite(row.get('elapsed_ms'))], key=lambda row: row['elapsed_ms'])
    for key, label, unit, scale in RESOURCE_CHARTS:
        clean = [{**row, key: row.get(key) if finite(row.get(key)) else None} for row in rows]
        charts.append(_android.build_time_series_chart(label, clean,
                      [{'key': key, 'label': label, 'color': '#2563eb', 'scale': scale}],
                      lambda value, unit=unit: f'{value:,.2f}{unit}'))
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


def stress_charts(labels, metrics, targets):
    def values(key, scale=1):
        return [row[key] * scale if finite(row.get(key)) else None for row in metrics]
    return chart_grid([
        bars('Stress Throughput: Target vs Actual', labels, [
            {'label': 'Target sample/s', 'color': '#94a3b8', 'values': targets},
            {'label': 'Actual sample/s', 'color': '#2563eb', 'values': values('actual_rate_per_second')}], '/s'),
        bars('Stress Completion Ratio', labels, [
            {'label': 'Actual / target', 'color': '#16a34a', 'values': values('throughput_ratio', 100)}], '%',
            'Lower throughput is an observation; it does not by itself identify SDK overhead.'),
        bars('API Tail Latency', labels, [
            {'label': 'P95', 'color': '#2563eb', 'values': values('api_call_p95_ms')},
            {'label': 'P99', 'color': '#f97316', 'values': values('api_call_p99_ms')}], ' ms'),
    ])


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
