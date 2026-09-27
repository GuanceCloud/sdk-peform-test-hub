"""Shared offline SVG chart and metric-card primitives."""
import html
import math

def numeric_value(row, key, scale=1.0):
    if isinstance(row.get(key), bool):
        return None
    try:
        value = float(row.get(key))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value * scale


def fmt_seconds(value):
    try:
        return f"{float(value):.1f}s"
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

    width = 640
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


def as_float(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def build_grouped_bar_chart(title, labels, series, y_formatter, note="", show_missing=False):
    prepared = []
    all_values = []
    for item in series:
        values = []
        for raw in item.get("values", []):
            value = as_float(raw)
            values.append(value)
            if value is not None:
                all_values.append(value)
        if show_missing or any(value is not None for value in values):
            prepared.append({**item, "values": values})
    if not labels or not prepared or not all_values:
        if show_missing:
            return (f'<div class="chart-card"><h4>{html.escape(title)}</h4><p>N/A</p>'
                    f'<p class="chart-note">{html.escape(note)}</p></div>')
        return ""

    # Compact charts fit a half-width card. Dense groups retain enough room for
    # labels and scroll only the plot, leaving its heading and legend visible.
    slot_width = (300 if len(prepared) >= 4 else 190) if show_missing else 160
    width = max(640, len(labels) * slot_width)
    height = 330
    left = 76
    right = 24
    top = 38
    bottom = 78
    plot_width = width - left - right
    plot_height = height - top - bottom
    y_min = min(0, min(all_values))
    y_max = max(all_values)
    if y_max <= y_min:
        y_max = y_min + 1
    padding = (y_max - y_min) * 0.08
    y_max += padding
    if y_min < 0:
        y_min -= padding

    def y_pos(value):
        return top + plot_height - (value - y_min) / (y_max - y_min) * plot_height

    parts = [
        '<div class="chart-card">',
        f'<h4>{html.escape(title)}</h4>',
        '<div class="chart-plot">',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}"'
        + (f' style="min-width:{width}px"' if width > 640 else '') + '>',
    ]
    for i in range(5):
        value = y_min + (y_max - y_min) * i / 4
        y = y_pos(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#edf0f3" stroke-width="1"/>')
        parts.append(svg_text(left - 8, y + 4, y_formatter(value), anchor="end"))

    zero_y = y_pos(0)
    parts.append(f'<line x1="{left}" y1="{zero_y:.1f}" x2="{width - right}" y2="{zero_y:.1f}" stroke="#c9ced6" stroke-width="1"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')

    group_width = plot_width / len(labels)
    bar_gap = 22 if show_missing and len(prepared) >= 4 else 6
    bar_width = max(5, min(42 if show_missing else 30, (group_width - 18) / len(prepared) - bar_gap))
    total_bar_width = len(prepared) * bar_width + (len(prepared) - 1) * bar_gap

    for label_index, label in enumerate(labels):
        group_left = left + label_index * group_width + (group_width - total_bar_width) / 2
        center_x = left + label_index * group_width + group_width / 2
        for line_index, line in enumerate(str(label).split("\n")):
            parts.append(svg_text(center_x, top + plot_height + 20 + line_index*13, line, size=10, color="#3c4043", anchor="middle"))
        for series_index, item in enumerate(prepared):
            value = item["values"][label_index] if label_index < len(item["values"]) else None
            x = group_left + series_index * (bar_width + bar_gap)
            if value is None:
                parts.append(svg_text(x + bar_width / 2, zero_y - 7, "N/A", size=9, anchor="middle"))
                continue
            y = y_pos(max(value, 0))
            zero = y_pos(0)
            height_px = abs(zero - y_pos(value))
            if height_px < 1:
                height_px = 1
            if value < 0:
                y = zero
            partial = item.get('partial', [])
            value_text = ('≥ ' if label_index < len(partial) and partial[label_index] else '') + y_formatter(value)
            tooltip = f'{label} · {item["label"]}: {value_text}'
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width:.1f}" height="{height_px:.1f}" '
                f'rx="2" fill="{item["color"]}"><title>{html.escape(tooltip)}</title></rect>'
            )
            if show_missing:
                caption = value_text
            else:
                caption = f"{value:.3g}" if abs(value) >= 10000 or 0 < abs(value) < 0.01 else f"{value:.2f}".rstrip("0").rstrip(".")
                if label_index < len(partial) and partial[label_index]:
                    caption = '≥ ' + caption
            parts.append(svg_text(x + bar_width / 2, y - 7 if value >= 0 else y + height_px + 12,
                                  caption, size=11 if show_missing else 9, anchor="middle"))

    parts.append("</svg></div>")
    parts.append('<div class="legend">')
    for item in prepared:
        parts.append(
            f'<span><i style="background:{item["color"]}"></i>'
            f'{html.escape(item["label"])}</span>'
        )
    parts.append("</div>")
    if note:
        parts.append(f'<p class="chart-note">{html.escape(note)}</p>')
    parts.append("</div>")
    return "\n".join(parts)


def metric_card(label, value, detail=""):
    return (
        '<div class="metric-card">'
        f'<div class="metric-label">{html.escape(label)}</div>'
        f'<div class="metric-value">{html.escape(str(value))}</div>'
        f'<div class="metric-detail">{html.escape(str(detail))}</div>'
        '</div>'
    )
