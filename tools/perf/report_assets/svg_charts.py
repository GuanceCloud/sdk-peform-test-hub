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


def build_time_series_chart(title, rows, series, y_formatter, include_zero=True,
                            show_missing=False, x_label=None, note=''):
    all_points = []
    prepared = []
    for item in series:
        # A comparison series may have its own elapsed clock and sample rows.
        points = series_points(item.get("rows", rows), item["key"], item.get("scale", 1.0))
        prepared.append((item, points))
        if points:
            all_points.extend(points)
    if not all_points:
        return ""

    width = 640
    height = 320 if x_label else 300
    left = 72
    right = 24
    top = 34
    bottom = 64 if x_label else 44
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
    if x_label:
        parts.append(svg_text(width / 2, height - 10, x_label, anchor="middle"))

    parts.append(f'<line x1="{left}" y1="{top + plot_height}" x2="{width - right}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" stroke="#c9ced6" stroke-width="1"/>')

    for item, points in prepared:
        if not points:
            continue
        color = item["color"]
        segments = [points]
        if item.get('break_on_missing'):
            segments, current = [], []
            for row in item.get('rows', rows):
                x = numeric_value(row, 'elapsed_ms', .001)
                y = numeric_value(row, item['key'], item.get('scale', 1.0))
                if x is None or y is None:
                    if current:
                        segments.append(current)
                        current = []
                else:
                    current.append((x, y))
            if current:
                segments.append(current)
        for segment in segments:
            coords = " ".join(f"{x_pos(x):.1f},{y_pos(y):.1f}" for x, y in segment)
            parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" points="{coords}"/>')
        if points:
            x, y = points[-1]
            parts.append(f'<circle cx="{x_pos(x):.1f}" cy="{y_pos(y):.1f}" r="3.2" fill="{color}"/>')
    parts.append("</svg>")
    parts.append('<div class="legend">')
    for item, points in prepared:
        if not points and not show_missing:
            continue
        if 'legend_value' in item:
            value = numeric_value({'value': item['legend_value']}, 'value', item.get('scale', 1.0))
            last_value = y_formatter(value) if value is not None else 'N/A'
        else:
            last_value = y_formatter(points[-1][1]) if points else 'N/A'
        parts.append(
            f'<span><i style="background:{item["color"]}"></i>'
            f'{html.escape(item["label"])} '
            + (f'<small>{html.escape(item["legend_stat"])}</small> ' if item.get('legend_stat') else '')
            + f'<strong>{html.escape(last_value)}</strong></span>'
        )
    if note:
        parts.append(f'</div><p class="chart-note">{html.escape(note)}</p></div>')
    else:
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


def build_grouped_bar_chart(title, labels, series, y_formatter, note="", show_missing=False, wide=False):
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
    slot_width = max(320, len(prepared) * 100) if show_missing and len(prepared) >= 3 else 190 if show_missing else 260 if wide else 160
    width = max(840 if wide else 640, len(labels) * slot_width)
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
        '<div class="chart-card chart-card-wide">' if wide else '<div class="chart-card">',
        f'<h4>{html.escape(title)}</h4>',
        '<div class="chart-plot">',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}"'
        + f' style="max-width:{width}px;margin-inline:auto;'
        + (f'min-width:{width}px;' if width > 640 else '') + '">',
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
    bar_gap = 44 if show_missing and len(prepared) >= 3 else 40 if wide else 6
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
            annotations = item.get('annotations', [])
            annotation = annotations[label_index] if label_index < len(annotations) else None
            tooltip = f'{label} · {item["label"]}: {value_text}'
            if annotation:
                tooltip += f' · {annotation}'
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
            if annotation:
                parts.append(svg_text(x + bar_width / 2, y - 21 if value >= 0 else y + height_px + 26,
                                      annotation, size=10, color="#ea580c", anchor="middle"))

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


def build_traffic_chart(title, labels, series, byte_formatter, note, axis_label):
    """UID, paired UID deltas and SDK body bytes share one signed byte scale."""
    if not labels or not series:
        return ""
    width = max(640, len(labels) * 300)
    height, left, right, top, bottom = 350, 76, 24, 42, 94
    plot_width = width - left - right
    plot_height = height - top - bottom
    values = [[as_float(raw) if item.get('signed') else numeric_value({'value': raw}, 'value')
               for raw in item.get('values', [])]
              for item in series]
    known = [value for group in values for value in group if value is not None]
    if not known:
        return (f'<div class="chart-card"><h4>{html.escape(title)}</h4><p>N/A</p>'
                f'<p class="chart-note">{html.escape(note)}</p></div>')
    lower = min(0, min(known)) * 1.08
    upper = max(0, max(known)) * 1.08
    if upper == lower:
        upper = lower + 1

    def y_pos(value):
        return top + plot_height - (value - lower) / (upper - lower) * plot_height

    zero_y = y_pos(0)
    parts = ['<div class="chart-card">', f'<h4>{html.escape(title)}</h4>',
             '<div class="chart-plot">',
             f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}"'
             + f' style="max-width:{width}px;margin-inline:auto;'
             + (f'min-width:{width}px;' if width > 640 else '') + '">',
             svg_text(left, 22, axis_label, size=10, color="#475569")]
    for tick in range(5):
        value = lower + (upper - lower) * tick / 4
        y = y_pos(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width-right}" y2="{y:.1f}" stroke="#edf0f3"/>')
        parts.append(svg_text(left - 7, y + 4, byte_formatter(value), anchor="end"))
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top+plot_height}" stroke="#c9ced6"/>')
    parts.append(f'<line x1="{left}" y1="{zero_y:.1f}" x2="{width-right}" y2="{zero_y:.1f}" stroke="#c9ced6"/>')

    group_width = plot_width / len(labels)
    bar_width, bar_gap = 24, 30
    for label_index, label in enumerate(labels):
        center = left + (label_index + .5) * group_width
        applicable = [(item, values[index][label_index] if label_index < len(values[index]) else None)
                      for index, item in enumerate(series)
                      if not (label_index < len(item.get('not_applicable', []))
                              and item['not_applicable'][label_index])]
        total_width = len(applicable) * bar_width + max(0, len(applicable) - 1) * bar_gap
        start = center - total_width / 2
        for line_index, line in enumerate(str(label).split('\n')):
            parts.append(svg_text(center, top + plot_height + 20 + line_index * 13, line,
                                  size=10, color="#3c4043", anchor="middle"))
        for item_index, (item, value) in enumerate(applicable):
            x = start + item_index * (bar_width + bar_gap)
            if value is None:
                parts.append(svg_text(x + bar_width / 2, zero_y - 7, 'N/A', size=9, anchor='middle'))
                continue
            y = y_pos(max(value, 0))
            bar_height = abs(zero_y - y_pos(value))
            partial = item.get('partial', [])
            prefix = ('≥ ' if label_index < len(partial) and partial[label_index] else
                      '+' if item.get('signed') and value > 0 else '')
            caption = prefix + byte_formatter(value)
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width}" height="{max(1, bar_height):.1f}" '
                         f'rx="2" fill="{item["color"]}"><title>'
                         + html.escape(f'{label} · {item["label"]}: {caption}') + '</title></rect>')
            parts.append(svg_text(x + bar_width / 2, y - 7 if value >= 0 else y + bar_height + 12,
                                  caption, size=10, anchor='middle'))
    parts.extend(['</svg></div>', '<div class="legend">'])
    for item in series:
        parts.append(f'<span><i style="background:{item["color"]}"></i>{html.escape(item["label"])}</span>')
    parts.extend(['</div>', f'<p class="chart-note">{html.escape(note)}</p>', '</div>'])
    return '\n'.join(parts)


def metric_card(label, value, detail=""):
    return (
        '<div class="metric-card">'
        f'<div class="metric-label">{html.escape(label)}</div>'
        f'<div class="metric-value">{html.escape(str(value))}</div>'
        f'<div class="metric-detail">{html.escape(str(detail))}</div>'
        '</div>'
    )
