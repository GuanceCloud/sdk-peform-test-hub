"""Preserved Cocos HTML geometry until its separately scoped report redesign.

These presentation functions retain the existing Cocos layout. Normalization,
statistics, eligibility and assessment continue to use the shared report model.
"""
import html
from report_assets.svg_charts import as_float, numeric_value, svg_text
from report_presentation import finite, chart_number, traffic_byte_label, CPU_KEYS, cpu_window_rows, chart_unit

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



def build_host_chart(spec, rows, timeline=False):
    from ios_report_presentation import axis, RATE_TIMELINE_NOTE
    """Keep missing series and chart slots; never draw across a run boundary."""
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
    low, high = min([0] + numbers), max([0] + numbers)
    if low == high:
        high = low + 1
    padding = (high - low) * .08
    high += padding
    if low < 0:
        low -= padding
    left, top, height = (72, 34, 222) if timeline else (76, 38, 214)
    canvas_width = 640 if timeline else max(640, len(rows) * 190)
    width = canvas_width - left - 24
    max_time = max([1] + [r['segment_end_ms'] for r in rows if finite(r.get('segment_end_ms'))])
    ypos = lambda value: top + height - (value - low) / (high - low) * height
    out = [f'<div class="chart-card"><h4>{esc(spec["title"])}</h4>',
           '<div class="chart-plot">',
           f'<svg viewBox="0 0 {canvas_width} {300 if timeline else 330}" role="img" aria-label="{esc(spec["title"])}"'
           + (f' style="min-width:{canvas_width}px"' if canvas_width > 640 else '') + '>']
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
