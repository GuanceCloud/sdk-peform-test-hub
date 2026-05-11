#!/usr/bin/env python3
import html
import json
import pathlib
import sys
from datetime import datetime


RUN_MARKER_FILES = (
    "run.json",
    "summary.json",
    "stress.jsonl",
    "compatibility.jsonl",
    "resource_samples.jsonl",
    "resource_summary.json",
)


def read_json(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def fmt_float(value, digits=2):
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return ""


def fmt_percent(value):
    formatted = fmt_float(value)
    return f"{formatted}%" if formatted else ""


def fmt_kb_as_mb(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return ""
    sign = "-" if size < 0 else ""
    return f"{sign}{abs(size) / 1024:.2f} MB"


def fmt_bytes(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return ""
    if size < 0:
        return "unsupported"
    return fmt_signed_bytes(size)


def fmt_signed_bytes(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return ""
    sign = "-" if size < 0 else ""
    size = abs(size)
    units = ["B", "KB", "MB", "GB", "TB"]
    unit = 0
    while size >= 1024 and unit < len(units) - 1:
        size /= 1024
        unit += 1
    return f"{sign}{size:.2f} {units[unit]}"


def fmt_bytes_per_sec(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return ""
    if size < 0:
        return "unsupported"
    return f"{fmt_signed_bytes(size)}/s"


def fmt_signed_bytes_per_sec(value):
    formatted = fmt_signed_bytes(value)
    return f"{formatted}/s" if formatted else ""


def fmt_signed_percent(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{number:.2f}%"


def metric_row(label, value):
    return f"<tr><td>{html.escape(label)}</td><td>{html.escape(str(value))}</td></tr>"


def numeric_value(row, key, scale=1.0):
    try:
        value = float(row.get(key))
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value * scale


def fmt_seconds(value):
    try:
        return f"{float(value):.1f}s"
    except (TypeError, ValueError):
        return ""


def fmt_elapsed_ms(value):
    try:
        return f"{float(value) / 1000:.2f}s"
    except (TypeError, ValueError):
        return ""


def fmt_mb_value(value):
    try:
        return f"{float(value):.1f} MB"
    except (TypeError, ValueError):
        return ""


def fmt_count(value):
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return ""


def svg_text(x, y, value, size=11, color="#5f6368", anchor="start"):
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{color}" '
        f'text-anchor="{anchor}">{html.escape(str(value))}</text>'
    )


def series_points(rows, key, scale):
    points = []
    for row in rows:
        x = numeric_value(row, "elapsed_ms", 0.001)
        y = numeric_value(row, key, scale)
        if x is None or y is None:
            continue
        points.append((x, y))
    return points


def scenario_bands(rows, x_min, x_max, left, top, plot_width, plot_height):
    if not rows or x_max <= x_min:
        return ""
    bands = []
    current = None
    start = None
    last = None
    for row in rows:
        scenario = str(row.get("scenario", "unknown"))
        elapsed = numeric_value(row, "elapsed_ms", 0.001)
        if elapsed is None:
            continue
        if current is None:
            current = scenario
            start = elapsed
        elif scenario != current:
            bands.append((current, start, last if last is not None else elapsed))
            current = scenario
            start = elapsed
        last = elapsed
    if current is not None and start is not None and last is not None:
        bands.append((current, start, last))

    palette = ["#f8fbff", "#fff8ed", "#f4fbf7", "#fff5f7", "#f8f7ff"]
    parts = []
    for index, (scenario, start_s, end_s) in enumerate(bands):
        start_s = max(x_min, start_s)
        end_s = min(x_max, max(end_s, start_s + 0.001))
        x = left + (start_s - x_min) / (x_max - x_min) * plot_width
        width = max(2, (end_s - start_s) / (x_max - x_min) * plot_width)
        fill = palette[index % len(palette)]
        label_x = x + min(width / 2, 58)
        parts.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{width:.1f}" height="{plot_height:.1f}" fill="{fill}"/>')
        if width > 42:
            parts.append(svg_text(label_x, top + 14, scenario, size=10, color="#7a8088", anchor="middle"))
    return "\n".join(parts)


def build_time_series_chart(title, rows, series, y_formatter, include_zero=True):
    all_points = []
    prepared = []
    for item in series:
        points = series_points(rows, item["key"], item.get("scale", 1.0))
        if points:
            prepared.append((item, points))
            all_points.extend(points)
    if not all_points:
        return ""

    width = 1040
    height = 300
    left = 72
    right = 24
    top = 34
    bottom = 44
    plot_width = width - left - right
    plot_height = height - top - bottom
    x_values = [point[0] for point in all_points]
    y_values = [point[1] for point in all_points]
    x_min = 0
    x_max = max(x_values)
    if x_max <= x_min:
        x_max = x_min + 1
    y_min = 0 if include_zero else min(y_values)
    y_max = max(y_values)
    if y_max <= y_min:
        y_max = y_min + 1
    padding = (y_max - y_min) * 0.08
    if not include_zero:
        y_min -= padding
    y_max += padding

    def x_pos(value):
        return left + (value - x_min) / (x_max - x_min) * plot_width

    def y_pos(value):
        return top + plot_height - (value - y_min) / (y_max - y_min) * plot_height

    parts = [
        '<div class="chart-card">',
        f'<h4>{html.escape(title)}</h4>',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)} time series">',
        scenario_bands(rows, x_min, x_max, left, top, plot_width, plot_height),
    ]

    for i in range(5):
        value = y_min + (y_max - y_min) * i / 4
        y = y_pos(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#edf0f3" stroke-width="1"/>')
        parts.append(svg_text(left - 8, y + 4, y_formatter(value), anchor="end"))
    for i in range(5):
        value = x_min + (x_max - x_min) * i / 4
        x = x_pos(value)
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top + plot_height}" stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(svg_text(x, top + plot_height + 24, fmt_seconds(value), anchor="middle"))

    parts.append(f'<line x1="{left}" y1="{top + plot_height}" x2="{width - right}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')

    for item, points in prepared:
        coords = " ".join(f"{x_pos(x):.1f},{y_pos(y):.1f}" for x, y in points)
        color = item["color"]
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{coords}"/>')
        if points:
            x, y = points[-1]
            parts.append(f'<circle cx="{x_pos(x):.1f}" cy="{y_pos(y):.1f}" r="3.2" fill="{color}"/>')
    parts.append("</svg>")
    parts.append('<div class="legend">')
    for item, points in prepared:
        last_value = points[-1][1]
        parts.append(
            f'<span><i style="background:{item["color"]}"></i>'
            f'{html.escape(item["label"])} <strong>{html.escape(y_formatter(last_value))}</strong></span>'
        )
    parts.append("</div></div>")
    return "\n".join(parts)


def build_resource_charts(resource_samples):
    if not resource_samples:
        return ""
    charts = [
        build_time_series_chart(
            "CPU Usage",
            resource_samples,
            [
                {"label": "CPU total", "key": "cpu_process_pct_total", "color": "#2563eb"},
                {"label": "CPU single core", "key": "cpu_process_pct_single_core", "color": "#dc2626"},
            ],
            lambda value: f"{value:.0f}%",
            include_zero=True,
        ),
        build_time_series_chart(
            "Memory",
            resource_samples,
            [
                {"label": "PSS", "key": "memory_pss_kb", "scale": 1 / 1024, "color": "#059669"},
                {"label": "Java heap", "key": "memory_java_heap_used_bytes", "scale": 1 / 1024 / 1024, "color": "#7c3aed"},
                {"label": "Native heap", "key": "memory_native_heap_allocated_bytes", "scale": 1 / 1024 / 1024, "color": "#ea580c"},
            ],
            fmt_mb_value,
            include_zero=False,
        ),
        build_time_series_chart(
            "App UID Network",
            resource_samples,
            [
                {"label": "UID RX/s", "key": "network_uid_rx_bytes_per_sec", "color": "#0891b2"},
                {"label": "UID TX/s", "key": "network_uid_tx_bytes_per_sec", "color": "#be123c"},
            ],
            fmt_bytes_per_sec,
            include_zero=True,
        ),
        build_time_series_chart(
            "Device Network",
            resource_samples,
            [
                {"label": "Device RX/s", "key": "network_total_rx_bytes_per_sec", "color": "#0f766e"},
                {"label": "Device TX/s", "key": "network_total_tx_bytes_per_sec", "color": "#b45309"},
            ],
            fmt_bytes_per_sec,
            include_zero=True,
        ),
        build_time_series_chart(
            "Run Output Size",
            resource_samples,
            [
                {"label": "Run dir", "key": "disk_run_dir_bytes", "color": "#475569"},
            ],
            fmt_bytes,
            include_zero=True,
        ),
        build_time_series_chart(
            "Threads and File Descriptors",
            resource_samples,
            [
                {"label": "Threads", "key": "thread_count", "color": "#1d4ed8"},
                {"label": "FDs", "key": "fd_count", "color": "#9333ea"},
            ],
            fmt_count,
            include_zero=True,
        ),
    ]
    charts = [chart for chart in charts if chart]
    if not charts:
        return ""
    return '<div class="chart-grid">' + "\n".join(charts) + "</div>"


def is_run_dir(path):
    return path.is_dir() and any((path / name).exists() for name in RUN_MARKER_FILES)


def run_sort_key(path):
    try:
        summary = read_json(path / "summary.json")
        end_time_ms = summary.get("end_time_ms")
        if isinstance(end_time_ms, (int, float)):
            return float(end_time_ms)
    except Exception:
        pass
    try:
        run = read_json(path / "run.json")
        start_time_ms = run.get("start_time_ms")
        if isinstance(start_time_ms, (int, float)):
            return float(start_time_ms)
    except Exception:
        pass
    try:
        return datetime.strptime(path.name[:15], "%Y%m%d-%H%M%S").timestamp() * 1000
    except Exception:
        return path.stat().st_mtime * 1000


def latest_run_dir(parent):
    if not parent.exists() or not parent.is_dir():
        return None
    runs = [child for child in parent.iterdir() if is_run_dir(child)]
    if not runs:
        return None
    return max(runs, key=run_sort_key)


def default_result_roots():
    script_dir = pathlib.Path(__file__).resolve().parent
    roots = [
        pathlib.Path.cwd() / "perf-results",
        script_dir / "perf-results",
    ]
    unique = []
    seen = set()
    for root in roots:
        resolved = root.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(root)
    return unique


def resolve_run_dir(args):
    if len(args) > 3:
        raise ValueError(usage())
    if len(args) >= 2:
        selected = pathlib.Path(args[1]).expanduser()
        if is_run_dir(selected):
            return selected
        latest = latest_run_dir(selected)
        if latest is not None:
            print(f"Selected latest run under {selected}: {latest.name}", file=sys.stderr)
            return latest
        raise ValueError(f"No perf run found under {selected}\n{usage()}")

    checked = []
    for root in default_result_roots():
        checked.append(str(root))
        latest = latest_run_dir(root)
        if latest is not None:
            print(f"Selected latest run under {root}: {latest.name}", file=sys.stderr)
            return latest
    raise ValueError("No perf run found. Checked:\n  " + "\n  ".join(checked) + "\n" + usage())


def usage():
    return (
        "usage: generate_perf_report.py [run_dir|perf_results_dir] [out.html]\n"
        "  no args: choose the latest run under ./perf-results or tools/perf/perf-results\n"
        "  run_dir: generate report for that run\n"
        "  perf_results_dir: choose the latest run under that directory"
    )


def main():
    if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
        print(usage())
        return 0
    try:
        run_dir = resolve_run_dir(sys.argv)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    out = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else run_dir / "report.html"
    run = read_json(run_dir / "run.json")
    summary = read_json(run_dir / "summary.json")
    compat = read_jsonl(run_dir / "compatibility.jsonl")
    stress = read_jsonl(run_dir / "stress.jsonl")
    resource_summary = read_json(run_dir / "resource_summary.json")
    resource_samples = read_jsonl(run_dir / "resource_samples.jsonl")
    compat_rows = "\n".join(
        f"<tr><td>{html.escape(row.get('case_id', ''))}</td><td>{html.escape(row.get('status', ''))}</td><td>{html.escape(row.get('reason', ''))}</td></tr>"
        for row in compat
    )
    stress_rows = "\n".join(
        "<tr>"
        f"<td>{html.escape(row.get('scenario', ''))}</td>"
        f"<td>{html.escape(row.get('phase', ''))}</td>"
        f"<td>{html.escape(row.get('metric', ''))}</td>"
        f"<td>{html.escape(str(row.get('value', '')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('log_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('rum_action_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('rum_resource_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('rum_error_count')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('error_count')))}</td>"
        f"<td>{html.escape(fmt_float(row.get('actual_rate_per_second')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('api_call_p95_ns')))}</td>"
        f"<td>{html.escape(fmt_count(row.get('api_call_p99_ns')))}</td>"
        "</tr>"
        for row in stress
    )
    resource_summary_rows = ""
    resource_sample_rows = ""
    scenario_rows = ""
    overhead_rows = ""
    resource_charts = build_resource_charts(resource_samples)
    if resource_summary:
        resource_summary_rows = "\n".join([
            metric_row("Samples", resource_summary.get("sample_count", "")),
            metric_row("CPU cores", resource_summary.get("cpu_core_count", "")),
            metric_row("CPU avg (total device)", fmt_percent(resource_summary.get("cpu_process_pct_total_avg"))),
            metric_row("CPU max (total device)", fmt_percent(resource_summary.get("cpu_process_pct_total_max"))),
            metric_row("CPU avg (single core)", fmt_percent(resource_summary.get("cpu_process_pct_single_core_avg"))),
            metric_row("CPU max (single core)", fmt_percent(resource_summary.get("cpu_process_pct_single_core_max"))),
            metric_row("PSS avg", fmt_kb_as_mb(resource_summary.get("memory_pss_kb_avg"))),
            metric_row("PSS max", fmt_kb_as_mb(resource_summary.get("memory_pss_kb_max"))),
            metric_row("Private dirty max", fmt_kb_as_mb(resource_summary.get("memory_private_dirty_kb_max"))),
            metric_row("Java heap max", fmt_bytes(resource_summary.get("memory_java_heap_used_bytes_max"))),
            metric_row("Native heap max", fmt_bytes(resource_summary.get("memory_native_heap_allocated_bytes_max"))),
            metric_row("Run dir start", fmt_bytes(resource_summary.get("disk_run_dir_bytes_start"))),
            metric_row("Run dir end", fmt_bytes(resource_summary.get("disk_run_dir_bytes_end"))),
            metric_row("Run dir max", fmt_bytes(resource_summary.get("disk_run_dir_bytes_max"))),
            metric_row("Min usable disk", fmt_bytes(resource_summary.get("disk_usable_bytes_min"))),
            metric_row("UID network supported", resource_summary.get("network_uid_supported", "")),
            metric_row("UID RX", fmt_bytes(resource_summary.get("network_uid_rx_bytes_delta_sum"))),
            metric_row("UID TX", fmt_bytes(resource_summary.get("network_uid_tx_bytes_delta_sum"))),
            metric_row("UID traffic total", fmt_bytes(resource_summary.get("network_uid_total_bytes_delta_sum"))),
            metric_row("UID traffic avg", fmt_bytes_per_sec(resource_summary.get("network_uid_total_bytes_per_sec_avg"))),
            metric_row("UID traffic max", fmt_bytes_per_sec(resource_summary.get("network_uid_total_bytes_per_sec_max"))),
            metric_row("Device network supported", resource_summary.get("network_total_supported", "")),
            metric_row("Device RX", fmt_bytes(resource_summary.get("network_total_rx_bytes_delta_sum"))),
            metric_row("Device TX", fmt_bytes(resource_summary.get("network_total_tx_bytes_delta_sum"))),
            metric_row("Device traffic total", fmt_bytes(resource_summary.get("network_total_bytes_delta_sum"))),
            metric_row("Device traffic avg", fmt_bytes_per_sec(resource_summary.get("network_total_bytes_per_sec_avg"))),
            metric_row("Device traffic max", fmt_bytes_per_sec(resource_summary.get("network_total_bytes_per_sec_max"))),
            metric_row("Thread count max", resource_summary.get("thread_count_max", "")),
            metric_row("FD count max", resource_summary.get("fd_count_max", "")),
        ])
        scenarios = resource_summary.get("scenario_summaries", {})
        if isinstance(scenarios, dict):
            scenario_rows = "\n".join(
                "<tr>"
                f"<td>{html.escape(name)}</td>"
                f"<td>{html.escape(str(values.get('sample_count', '')))}</td>"
                f"<td>{html.escape(fmt_percent(values.get('cpu_process_pct_total_avg')))}</td>"
                f"<td>{html.escape(fmt_percent(values.get('cpu_process_pct_total_max')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_avg')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_max')))}</td>"
                f"<td>{html.escape(fmt_bytes(values.get('network_uid_total_bytes_delta_sum')))}</td>"
                f"<td>{html.escape(fmt_bytes_per_sec(values.get('network_uid_total_bytes_per_sec_avg')))}</td>"
                f"<td>{html.escape(fmt_bytes(values.get('network_total_bytes_delta_sum')))}</td>"
                f"<td>{html.escape(fmt_bytes_per_sec(values.get('network_total_bytes_per_sec_avg')))}</td>"
                f"<td>{html.escape(fmt_bytes(values.get('disk_run_dir_bytes_end')))}</td>"
                f"<td>{html.escape(str(values.get('thread_count_max', '')))}</td>"
                f"<td>{html.escape(str(values.get('fd_count_max', '')))}</td>"
                "</tr>"
                for name, values in scenarios.items()
                if isinstance(values, dict)
            )
        overhead = resource_summary.get("estimated_overhead_vs_baseline", {})
        if isinstance(overhead, dict):
            overhead_rows = "\n".join(
                "<tr>"
                f"<td>{html.escape(name)}</td>"
                f"<td>{html.escape(fmt_signed_percent(values.get('cpu_process_pct_total_avg_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_percent(values.get('cpu_process_pct_single_core_avg_delta')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_avg_delta')))}</td>"
                f"<td>{html.escape(fmt_kb_as_mb(values.get('memory_pss_kb_max_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_bytes(values.get('memory_java_heap_used_bytes_max_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_bytes(values.get('memory_native_heap_allocated_bytes_max_delta')))}</td>"
                f"<td>{html.escape(fmt_signed_bytes_per_sec(values.get('network_uid_total_bytes_per_sec_avg_delta')))}</td>"
                f"<td>{html.escape(str(values.get('thread_count_max_delta', '')))}</td>"
                f"<td>{html.escape(str(values.get('fd_count_max_delta', '')))}</td>"
                "</tr>"
                for name, values in overhead.items()
                if isinstance(values, dict)
            )
    if resource_samples:
        resource_sample_rows = "\n".join(
            "<tr>"
            f"<td>{html.escape(str(row.get('scenario', '')))}</td>"
            f"<td>{html.escape(fmt_elapsed_ms(row.get('elapsed_ms')))}</td>"
            f"<td>{html.escape(fmt_percent(row.get('cpu_process_pct_total')))}</td>"
            f"<td>{html.escape(fmt_percent(row.get('cpu_process_pct_single_core')))}</td>"
            f"<td>{html.escape(fmt_kb_as_mb(row.get('memory_pss_kb')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('memory_java_heap_used_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('memory_native_heap_allocated_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('disk_run_dir_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes(row.get('disk_usable_bytes')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_uid_rx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_uid_tx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_total_rx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(fmt_bytes_per_sec(row.get('network_total_tx_bytes_per_sec')))}</td>"
            f"<td>{html.escape(str(row.get('thread_count', '')))}</td>"
            f"<td>{html.escape(str(row.get('fd_count', '')))}</td>"
            "</tr>"
            for row in resource_samples
        )
    resource_html = (
        f"""
  <h2>Resource Metrics</h2>
  {resource_charts}
  <h3>Summary</h3>
  <table><tr><th>Metric</th><th>Value</th></tr>{resource_summary_rows}</table>
  <h3>Scenario Breakdown</h3>
  <table><tr><th>Scenario</th><th>Samples</th><th>CPU avg</th><th>CPU max</th><th>PSS avg</th><th>PSS max</th><th>UID traffic</th><th>UID traffic avg</th><th>Device traffic</th><th>Device traffic avg</th><th>Run dir</th><th>Threads max</th><th>FDs max</th></tr>{scenario_rows}</table>
  <h3>Estimated SDK Monitoring Overhead vs Baseline</h3>
  <table><tr><th>Scenario</th><th>CPU avg delta</th><th>Single-core CPU avg delta</th><th>PSS avg delta</th><th>PSS max delta</th><th>Java heap max delta</th><th>Native heap max delta</th><th>UID traffic avg delta</th><th>Threads max delta</th><th>FDs max delta</th></tr>{overhead_rows}</table>
  <h3>Samples</h3>
  <table><tr><th>Scenario</th><th>Elapsed since start</th><th>CPU total</th><th>CPU single core</th><th>PSS</th><th>Java heap</th><th>Native heap</th><th>Run dir</th><th>Usable disk</th><th>UID RX/s</th><th>UID TX/s</th><th>Device RX/s</th><th>Device TX/s</th><th>Threads</th><th>FDs</th></tr>{resource_sample_rows}</table>
"""
        if resource_summary or resource_samples
        else """
  <h2>Resource Metrics</h2>
  <p>No resource metrics found. Generate a new run with an APK that writes resource_samples.jsonl and resource_summary.json.</p>
"""
    )
    out.write_text(
        f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>FT Perf Report {html.escape(run.get('run_id', ''))}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 32px; color: #202124; }}
    table {{ border-collapse: collapse; width: 100%; margin: 16px 0 28px; }}
    th, td {{ border: 1px solid #dadce0; padding: 8px; text-align: left; vertical-align: top; }}
    th {{ background: #f7f8fa; }}
    pre {{ background: #f7f8fa; padding: 12px; overflow: auto; }}
    .chart-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(520px, 1fr)); gap: 18px; margin: 16px 0 28px; }}
    .chart-card {{ border: 1px solid #dadce0; border-radius: 8px; padding: 14px 14px 10px; background: #fff; overflow-x: auto; }}
    .chart-card h4 {{ margin: 0 0 8px; font-size: 15px; }}
    .chart-card svg {{ min-width: 640px; width: 100%; height: auto; display: block; }}
    .legend {{ display: flex; flex-wrap: wrap; gap: 10px 16px; color: #3c4043; font-size: 12px; }}
    .legend span {{ display: inline-flex; align-items: center; gap: 6px; }}
    .legend i {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; }}
  </style>
</head>
<body>
  <h1>FT Perf Report</h1>
  <h2>Summary</h2>
  <pre>{html.escape(json.dumps(summary, ensure_ascii=False, indent=2))}</pre>
  <h2>Run</h2>
  <pre>{html.escape(json.dumps(run, ensure_ascii=False, indent=2))}</pre>
  {resource_html}
  <h2>Compatibility</h2>
  <table><tr><th>Case</th><th>Status</th><th>Reason</th></tr>{compat_rows}</table>
  <h2>Stress</h2>
  <table><tr><th>Scenario</th><th>Phase</th><th>Metric</th><th>Value</th><th>Logs</th><th>RUM actions</th><th>RUM resources</th><th>RUM errors</th><th>Errors</th><th>Actual /s</th><th>P95 ns</th><th>P99 ns</th></tr>{stress_rows}</table>
</body>
</html>
""",
        encoding="utf-8",
    )
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
