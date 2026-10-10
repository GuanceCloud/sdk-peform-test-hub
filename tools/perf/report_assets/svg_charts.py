"""Shared offline SVG chart and metric-card primitives."""
import html
import math
from contextlib import contextmanager
from contextvars import ContextVar

_cocos_layout = ContextVar('cocos_bar_layout', default=False)
_comparison_groups = ContextVar('comparison_bar_groups', default=None)


def uses_cocos_bar_layout():
    return _cocos_layout.get()


@contextmanager
def cocos_bar_layout(enabled=True):
    """Keep deferred Cocos styling isolated from native report improvements."""
    token = _cocos_layout.set(enabled)
    try:
        yield
    finally:
        _cocos_layout.reset(token)


@contextmanager
def comparison_bar_groups(groups):
    """Keep validated baseline families together within each responsive chart."""
    token = _comparison_groups.set(dict(groups) if groups else None)
    try:
        yield
    finally:
        _comparison_groups.reset(token)


def _bar_comparison_sections(labels):
    groups = _comparison_groups.get()
    if not groups or not any(label in groups for label in labels):
        return None
    sections = []
    for index, label in enumerate(labels):
        baseline = groups.get(label)
        if not sections or sections[-1][0] != baseline:
            sections.append((baseline, []))
        sections[-1][1].append(index)
    return sections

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


def _bar_scale(values):
    """Readable Cartesian ticks; plotting bounds do not change observations."""
    low, high = min(0, min(values)), max(0, max(values))
    if low == high:
        high = low + 1
    span = high - low or 1
    step = span / 4
    power = 10 ** math.floor(math.log10(step))
    step = next(value for value in (1, 2, 2.5, 5, 10) if value * power >= step) * power
    lower = math.floor(low / step) * step
    upper = math.ceil(high / step) * step
    if upper == lower:
        upper = lower + step
    return lower, upper, [lower + index * step for index in range(round((upper - lower) / step) + 1)]


def _bar_text_width(value, size):
    return sum(size if ord(char) > 255 else size * .56 for char in str(value))


def _bar_caption(value, formatter, formatted):
    if value is None:
        return 'N/A'
    if formatted:
        return formatter(value)
    return (f'{value:.3g}' if abs(value) >= 10000 or 0 < abs(value) < .01
            else f'{value:.2f}'.rstrip('0').rstrip('.'))


def _bar_panel(title, labels, prepared, formatter, formatted, indices, width, bounds, axis_label):
    lower, upper, ticks = bounds
    left = max(76, min(160, max(_bar_text_width(formatter(value), 12) for value in ticks) + 18))
    right, top, plot_height = 24, 76, 250
    plot_width = width - left - right
    slot = plot_width / len(indices)
    axis_labels = []
    for index in indices:
        lines = []
        for line in str(labels[index]).split('\n'):
            current = ''
            for word in line.split(' '):
                candidate = (current + ' ' + word).strip()
                if current and _bar_text_width(candidate, 12) > slot - 10:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            lines.append(current)
        axis_labels.append(lines)
    height = top + plot_height + max(72, max(map(len, axis_labels)) * 16 + 38)
    bottom = top + plot_height
    y_pos = lambda value: bottom - (value - lower) / (upper - lower) * plot_height
    zero = y_pos(0)
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}" '
             f'data-y-min="{lower:g}" data-y-max="{upper:g}">']
    if axis_label:
        parts.append(svg_text(left, 20, axis_label, size=12, color='#475569'))
    for value in ticks:
        y = y_pos(value)
        parts.append(f'<line x1="{left:.1f}" y1="{y:.1f}" x2="{width-right}" y2="{y:.1f}" stroke="#e5ebf2"/>')
        parts.append(f'<line x1="{left-5:.1f}" y1="{y:.1f}" x2="{left:.1f}" y2="{y:.1f}" stroke="#94a3b8"/>')
        parts.append(svg_text(left - 10, y + 4, formatter(value), size=12, anchor='end'))
    parts += [f'<line x1="{left:.1f}" y1="{top}" x2="{left:.1f}" y2="{bottom}" stroke="#94a3b8"/>',
              f'<line x1="{left:.1f}" y1="{bottom}" x2="{width-right}" y2="{bottom}" stroke="#94a3b8"/>']
    if lower < 0 < upper:
        parts.append(f'<line x1="{left:.1f}" y1="{zero:.1f}" x2="{width-right}" y2="{zero:.1f}" stroke="#94a3b8"/>')
    occupied = []

    def caption(x, y, value, size=11, color='#475569'):
        # Stagger colliding captions, retaining every value and its bar anchor.
        extent = _bar_text_width(value, size)
        x = max(left + extent / 2 + 2, min(width - right - extent / 2 - 2, x))
        origin_y = y
        for attempt in range(32):
            y = max(14, min(bottom + 13, origin_y - attempt * (size + 5)))
            box = (x - extent / 2, y - size, x + extent / 2, y + 3)
            if not any(box[0] < other[2] + 3 and box[2] > other[0] - 3
                       and box[1] < other[3] + 2 and box[3] > other[1] - 2 for other in occupied):
                break
        occupied.append(box)
        if abs(origin_y - y) > 2:
            parts.append(f'<line x1="{x:.1f}" y1="{origin_y+2:.1f}" x2="{x:.1f}" y2="{y+4:.1f}" stroke="#cbd5e1"/>')
        rendered = svg_text(x, y, value, size=size, color=color, anchor='middle')
        parts.append(rendered.replace('<text ', '<text class="bar-caption" ', 1))
        return y

    for position, index in enumerate(indices):
        center = left + (position + .5) * slot
        applicable = [item for item in prepared
                      if not (index < len(item.get('not_applicable', [])) and item['not_applicable'][index])]
        gap = max(8, min(60, (slot-24)/max(1,len(applicable))-34))
        bar_width = max(4, min(34, (slot - 26 - max(0, len(applicable)-1)*gap) / max(1, len(applicable))))
        total_width = len(applicable)*bar_width + max(0, len(applicable)-1)*gap
        parts.append(f'<line x1="{center:.1f}" y1="{bottom}" x2="{center:.1f}" y2="{bottom+5}" stroke="#94a3b8"/>')
        for line_index, line in enumerate(axis_labels[position]):
            parts.append(svg_text(center, bottom + 25 + line_index*16, line, size=12, color='#334155', anchor='middle'))
        for series_index, item in enumerate(applicable):
            x = center - total_width/2 + series_index*(bar_width+gap)
            value = item['values'][index] if index < len(item['values']) else None
            annotations, partial = item.get('annotations', []), item.get('partial', [])
            annotation = annotations[index] if index < len(annotations) else None
            prefix = ('≥ ' if index < len(partial) and partial[index] else
                      '+' if item.get('signed') and value is not None and value > 0 else '')
            if value is None:
                caption(x+bar_width/2, zero-9, 'N/A')
                continue
            y = min(zero, y_pos(value))
            bar_height = max(1, abs(zero-y_pos(value)))
            value_text = prefix + formatter(value)
            tooltip = f'{labels[index]} · {item["label"]}: {value_text}' + (f' · {annotation}' if annotation else '')
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width:.1f}" height="{bar_height:.1f}" rx="2" '
                         f'fill="{item["color"]}" data-case="{html.escape(str(labels[index]))}" '
                         f'data-series="{html.escape(item["label"])}" data-value="{value:g}"><title>{html.escape(tooltip)}</title></rect>')
            caption_y = caption(x+bar_width/2, y-9 if value >= 0 else y+bar_height+14,
                                prefix + _bar_caption(value, formatter, formatted))
            if annotation:
                caption(x+bar_width/2, caption_y-16, annotation, size=10, color='#ea580c')
    return '\n'.join(parts) + '\n</svg>'


def build_grouped_bar_chart(title, labels, series, y_formatter, note="", show_missing=False, wide=False,
                            axis_label=None, empty_axes=False):
    """Sparse cards share a row; dense bars retain full-width Cartesian axes."""
    if uses_cocos_bar_layout():
        from report_assets.cocos_bar_charts import build_grouped_bar_chart as preserved
        return preserved(title, labels, series, y_formatter, note, show_missing, wide)
    prepared, known = [], []
    for item in series:
        values = [as_float(value) for value in item.get('values', [])]
        applicable = [value for index, value in enumerate(values) if value is not None
                      and not (index < len(item.get('not_applicable', [])) and item['not_applicable'][index])]
        if show_missing or applicable:
            prepared.append({**item, 'values': values})
            known.extend(applicable)
    if not labels or not prepared or (not known and not empty_axes):
        if show_missing:
            return (f'<div class="chart-card chart-card-wide"><h4>{html.escape(title)}</h4><p>N/A</p>'
                    + (f'<p class="chart-note">{html.escape(note)}</p>' if note else '') + '</div>')
        return ''
    bounds = _bar_scale(known or [0])
    caption_length = max(len(_bar_caption(value, y_formatter, show_missing))
                         for item in prepared for value in item['values'])
    longest_label = max(max(len(line) for line in str(label).split('\n')) for label in labels)
    slot = max(100, longest_label*6+18, len(prepared)*(caption_length*5+10)+18)
    caption_width = max([_bar_text_width(_bar_caption(value, y_formatter, show_missing), 11)
                         for item in prepared for value in item['values']]
                        + [_bar_text_width(annotation, 10) for item in prepared
                           for annotation in item.get('annotations', []) if annotation])
    label_width = max(_bar_text_width(line, 12) for label in labels for line in str(label).split('\n'))
    compact_slot = max(slot, label_width + 18, len(prepared)*(caption_width + 14) + 18)
    axis_width = max(76, min(160, max(_bar_text_width(y_formatter(value), 12) for value in bounds[2]) + 18))
    required_width = axis_width + 24 + len(labels)*compact_slot
    card_layout = 'compact' if len(labels) <= 3 and required_width <= 500 else 'wide'
    parts = [f'<div class="chart-card chart-card-{card_layout}" data-bar-chart '
             f'data-bar-groups="{len(labels)}" data-bar-required-width="{required_width:.0f}">',
             f'<h4>{html.escape(title)}</h4>', '<div class="bar-chart-layout">']
    comparison_sections = _bar_comparison_sections(labels)
    for layout, width in (('large', 1100), ('medium', 720), ('compact', 520), ('small', 360)):
        # A baseline / SDK / Replay comparison remains one Cartesian plot even
        # in narrow containers. Wrap labels and stagger captions within it.
        per_panel = len(labels) if len(labels) <= 3 else min(6, max(1, (width-116)//slot))
        if comparison_sections is None and per_panel > 1 and per_panel < len(labels):
            per_panel -= per_panel % 2
        parts.append(f'<div class="bar-panels bar-panels-{layout}">')
        for baseline, members in comparison_sections or [(None, list(range(len(labels))))]:
            if comparison_sections is not None:
                parts.append('<div class="bar-comparison-group" data-comparison-group="'
                             + html.escape(baseline or '', quote=True) + '">')
                parts.append('<p class="chart-context muted">'
                             + html.escape(' / '.join(labels[index] for index in members)) + '</p>')
            for start in range(0, len(members), per_panel):
                indices = members[start:start+per_panel]
                parts.append('<div class="bar-panel">' + _bar_panel(title, labels, prepared, y_formatter,
                             show_missing, indices, width, bounds, axis_label) + '</div>')
            if comparison_sections is not None:
                parts.append('</div>')
        parts.append('</div>')
    parts.append('</div><div class="legend">')
    for item in prepared:
        parts.append(f'<span><i style="background:{item["color"]}"></i>{html.escape(item["label"])}</span>')
    parts.append('</div>')
    if note:
        parts.append(f'<p class="chart-note">{html.escape(note)}</p>')
    parts.append('</div>')
    return '\n'.join(parts)


def build_traffic_chart(title, labels, series, byte_formatter, note, axis_label):
    """Reuse Cartesian bars, preserving signed deltas and channel applicability."""
    if uses_cocos_bar_layout():
        from report_assets.cocos_bar_charts import build_traffic_chart as preserved
        return preserved(title, labels, series, byte_formatter, note, axis_label)
    cleaned = []
    for item in series:
        values = [as_float(value) if item.get('signed') else numeric_value({'value':value}, 'value')
                  for value in item.get('values', [])]
        cleaned.append({**item, 'values':values})
    return build_grouped_bar_chart(title, labels, cleaned, byte_formatter, note,
                                   show_missing=True, wide=True, axis_label=axis_label)


def metric_card(label, value, detail=""):
    return (
        '<div class="metric-card">'
        f'<div class="metric-label">{html.escape(label)}</div>'
        f'<div class="metric-value">{html.escape(str(value))}</div>'
        f'<div class="metric-detail">{html.escape(str(detail))}</div>'
        '</div>'
    )
