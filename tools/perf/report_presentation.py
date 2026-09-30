"""Shared offline presentation for Android, iOS, and Cocos reports."""
import html
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
from report_assets.svg_charts import (build_traffic_chart, build_grouped_bar_chart,
                                      build_time_series_chart, metric_card)

ASSETS = Path(__file__).parent / 'report_assets'
STYLE = (ASSETS / 'report.css').read_text(encoding='utf-8')
UPLOAD_ACCEPTANCE_NOTE = ('Upload is normal when SDK uploads succeed and observed queues drain without rejection or discard. '
                          'Backend ingestion receipts are not required for this test. '
                          'Performance verdicts are evaluated separately; no recovery attempt means recovery was not performed.')


def sdk_version_entries(run):
    """Name every recorded SDK package without consulting current build inputs.

    Legacy scalar fields describe native Android/iOS or the Cocos wrapper.
    Package maps retain additional integrations and take precedence over aliases.
    Missing versions stay explicit even for SDK-off baseline configurations.
    """
    platform = run.get('platform')
    framework = run.get('framework')
    if platform == 'cocos' or framework == 'cocos':
        aliases = (('@cloudcare/cocos-sdk', 'sdk_version'),
                   ('@cloudcare/cocos-session-replay', 'session_replay_version'))
    elif platform == 'android':
        aliases = (('ft-sdk', 'sdk_version'), ('ft-native', 'native_version'),
                   ('ft-session-replay', 'session_replay_version'))
        aliases += tuple((name, key) for name, key in
                         (('ft-diagnostics', 'diagnostics_version'), ('ft-plugin', 'plugin_version'))
                         if key in run and run[key] is not None)
    elif platform == 'ios':
        # Agent, Replay and Diagnostics share the native iOS SDK release.
        aliases = (('GuanceSDK', 'sdk_version'),)
    else:
        aliases = tuple((key, key) for key in
                        ('sdk_version', 'native_version', 'session_replay_version', 'diagnostics_version')
                        if key in run)
    versions = {name: run.get(key) for name, key in aliases}
    packages = run.get('sdk_versions')
    if isinstance(packages, dict):
        versions.update(packages)
    entries = list(versions.items())
    native = run.get('native_sdk_versions')
    if isinstance(native, dict):
        scope = run.get('native_platform') or platform or 'native'
        entries.extend((f'{scope} / {name}', version) for name, version in native.items())
    return entries


def sdk_versions_text(run):
    """Shared HTML/Word package labels and missing-version presentation."""
    return '\n'.join(f'{name}: {version if version not in (None, "") else "N/A"}'
                     for name, version in sdk_version_entries(run)) or 'N/A'

_TRANSLATABLE_TAGS = frozenset(('h1', 'h2', 'h3', 'h4', 'p', 'div', 'strong', 'summary',
                                'th', 'td', 'span', 'small', 'a', 'button', 'text',
                                'figcaption', 'title'))
_VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                        'link', 'meta', 'param', 'source', 'track', 'wbr'))


def _translate_report_text(value, dictionary):
    trimmed = value.strip()
    if not trimmed:
        return value
    translated = dictionary.get(trimmed)
    if translated is None and ' | ' in trimmed:
        parts = []
        prefixes = (('Different or missing measurement contract ', '测量契约字段不同或缺失：'),
                    ('Different Cocos measurement contract ', 'Cocos 测量契约字段不同：'),
                    ('Different or missing ', '字段不同或缺失：'),
                    ('Missing initial environment ', '初始环境字段缺失：'),
                    ('Excluded or unreadable runs: ', '排除或无法读取的运行：'),
                    ('Planned cases without evidence: ', '缺少证据的计划用例：'))
        for part in trimmed.split(' | '):
            replacement = dictionary.get(part)
            if replacement is None:
                replacement = next((zh + part[len(en):] for en, zh in prefixes
                                    if part.startswith(en)), part)
            parts.append(replacement)
        if parts != trimmed.split(' | '):
            translated = ' ｜ '.join(parts)
    if translated is None and re.fullmatch(r'\d+ excluded / unavailable', trimmed):
        translated = trimmed.replace('excluded / unavailable', '次排除 / 不可用')
    if translated is None:
        for suffix in (' delta vs baseline', ' (bytes)', ' (%)', ' (count)', ' (MiB)'):
            if trimmed.endswith(suffix) and trimmed[:-len(suffix)] in dictionary:
                translated = dictionary[trimmed[:-len(suffix)]] + (
                    ' 相对基线差值' if suffix == ' delta vs baseline' else suffix)
                break
    if translated is None and re.fullmatch(
            r'(ANDROID|IOS|COCOS)( / (ANDROID|IOS|COCOS))* SDK Performance Report', trimmed):
        translated = trimmed.replace('SDK Performance Report', dictionary['SDK Performance Report'])
    if translated is None:
        return value
    leading = len(value) - len(value.lstrip())
    trailing = len(value) - len(value.rstrip())
    return value[:leading] + translated + (value[len(value) - trailing:] if trailing else '')


class _LocalizedFragment(HTMLParser):
    """Translate visible text while preserving report markup and raw evidence."""

    def __init__(self, dictionary):
        super().__init__(convert_charrefs=False)
        self.dictionary = dictionary
        self.output = []
        self.stack = []
        self.pending = []

    def _flush(self):
        if not self.pending:
            return
        raw = ''.join(self.pending)
        self.pending.clear()
        protected = any(tag in ('pre', 'code', 'script', 'style') or
                        'language-switch' in (attrs.get('class') or '').split() or
                        'data-no-i18n' in attrs for tag, attrs in self.stack)
        if self.stack and self.stack[-1][0] in _TRANSLATABLE_TAGS and not protected:
            original = html.unescape(raw)
            translated = _translate_report_text(original, self.dictionary)
            if translated != original:
                raw = html.escape(translated, quote=False)
        self.output.append(raw)

    def handle_starttag(self, tag, attrs):
        self._flush()
        self.output.append(self.get_starttag_text())
        if tag not in _VOID_TAGS:
            self.stack.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self._flush()
        self.output.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        self._flush()
        self.output.append(f'</{tag}>')
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.pending.append(data)

    def handle_entityref(self, name):
        self.pending.append(f'&{name};')

    def handle_charref(self, name):
        self.pending.append(f'&#{name};')

    def handle_comment(self, data):
        self._flush()
        self.output.append(f'<!--{data}-->')

    def close(self):
        super().close()
        self._flush()


def _localized_html(fragment, dictionary):
    parser = _LocalizedFragment(dictionary)
    parser.feed(fragment)
    parser.close()
    return ''.join(parser.output)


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


def document(title, sections, lang='en', language_switch=True):
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    translations_source = (ASSETS / 'translations.json').read_text()
    translations = translations_source.replace('<', '\\u003c')
    script = (ASSETS / 'report.js').read_text()
    original_content = '\n'.join(sections)
    if lang == 'zh':
        dictionary = json.loads(translations_source)
        visible_title = _translate_report_text(title, dictionary)
        visible_content = '<div id="report-content">' + _localized_html(original_content, dictionary) + '</div>'
        original = json.dumps({'title': title, 'content': original_content}, ensure_ascii=False).replace('<', '\\u003c')
        original_script = '<script type="application/json" id="report-original-content">' + original + '</script>'
    else:
        visible_title = title
        visible_content = original_content
        original_script = ''
    return (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(visible_title)}</title><style>{STYLE}</style></head>'
            '<body><main>'
            + ('<div class="language-switch" aria-label="Report language">'
               '<button type="button" data-lang="en">English</button>'
               '<button type="button" data-lang="zh">中文</button></div>' if language_switch else '')
            + visible_content + '</main>'
            + original_script
            + '<script type="application/json" id="report-translations">' + translations + '</script>'
            + '<script type="text/javascript">' + script + '</script></body></html>')


REPLAY_CAPTURE_NOTE = ('Capture attempts, saved images and skip reasons refer to the measured observation window. '
                       'Near-static skips are not performance drops. Outcomes may cross phase boundaries; '
                       'the outcome balance is not a failure count. Recording duration remains unknown unless collected.')


def throughput_availability(provenance, metrics):
    """A null unavailability reason is not itself an unavailable metric."""
    result = dict(provenance)
    for label, metric in [('rate', 'actual_rate_per_second'), ('ratio', 'throughput_ratio')]:
        result[label + '_availability'] = (provenance.get(label + '_availability_reason') or
                                          ('Available' if finite(metrics.get(metric)) else 'Unverified'))
    return result


def cards(items):
    return '<div class="metric-grid">' + ''.join(metric_card(*item) for item in items) + '</div>'


def status_value(value, lang='en'):
    """Translate one already-normalized status for any presentation format."""
    zh_values = {
        'completed': '已完成', 'stopped': '已停止', 'failed': '失败',
        'skipped': '已跳过', 'unsupported': '不支持', 'valid': '有效',
        'exploratory': '探索性', 'invalid': '无效', 'confirmed': '上传正常',
        'pending': '待确认', 'unknown': '未知', 'not_required': '不适用',
        'pass': '通过', 'passed': '已通过', 'fail': '未通过', 'inconclusive': '结论未定',
        'not_applicable': '不适用',
    }
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    return zh_values.get(value, value) if lang == 'zh' else value


def report_reason_text(reasons, lang='en'):
    """Use the HTML translation catalog for report-level Word explanations."""
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    if lang == 'en':
        return '; '.join(reasons)
    translations = json.loads((ASSETS / 'translations.json').read_text())
    prefixes = (('Excluded or unreadable runs: ', '排除或无法读取的运行：'),
                ('Planned cases without evidence: ', '缺少证据的计划用例：'))
    def translate(reason):
        if reason in translations:
            return translations[reason]
        for prefix, translated in prefixes:
            if reason.startswith(prefix):
                return translated + reason[len(prefix):]
        return reason
    return '；'.join(translate(reason) for reason in reasons)


def status_cards(dimensions, lang='en'):
    """Show the four normalized statuses without deriving them in a renderer."""
    labels = {
        'en': ('Execution', 'Measurement', 'Delivery', 'Verdict'),
        'zh': ('执行', '测量', '上传', '结论'),
    }
    if lang not in labels:
        raise ValueError('Language must be en or zh')
    keys = ('execution', 'measurement', 'delivery', 'verdict')
    values = [dimensions.get(key) or 'N/A' for key in keys]
    values = [status_value(value, lang) for value in values]
    return cards([(label, value, '') for label, value in zip(labels[lang], values)])


def chart_grid(charts, missing='N/A — no valid measurements recorded.'):
    charts = [chart for chart in charts if chart]
    return ('<div class="chart-grid">' + ''.join(charts) + '</div>' if charts
            else f'<p class="muted">{html.escape(missing)}</p>')


def chart_number(value, unit):
    # Preserve small nonzero measurements instead of displaying a false zero.
    number = f'{value:.3g}' if 0 < abs(value) < 0.01 else f'{value:,.2f}'
    return number + unit


def traffic_byte_label(value, rate=False):
    """Format one raw traffic value without changing chart geometry or source data."""
    if not finite(value):
        return 'N/A'
    scaled = value
    unit = 'B'
    for candidate in ('KB', 'MB', 'GB'):
        if abs(scaled) < 1000:
            break
        scaled /= 1000
        unit = candidate
    return chart_number(scaled, ' ' + unit + ('/s' if rate else ''))


def chart_unit(unit, values):
    """Choose one binary unit for the whole chart, including negative deltas."""
    # Normalized metric units are semantic; chart labels use display units.
    # Accept them here so a new report entry point cannot render raw "bytes".
    unit = {'bytes': ' B', 'B/s': ' B/s'}.get(unit, unit)
    known = [abs(value) for value in values if finite(value)]
    if unit == ' MiB' and known and max(known) < 1:
        return (' KiB', 1024) if max(known) >= 1 / 1024 else (' B', 1048576)
    if unit in (' B', ' B/s') and known and max(known) >= 1024:
        suffix = '/s' if unit.endswith('/s') else ''
        return (' MiB' + suffix, 1/1048576) if max(known) >= 1048576 else (' KiB' + suffix, 1/1024)
    return unit, 1


def bars(title, labels, series, unit, note='', show_missing=False, wide=False):
    # Do not let unavailable, boolean or nonfinite values become zero bars.
    cleaned = [{**item, 'values': [value if finite(value) else None for value in item['values']]}
               for item in series]
    if unit in (' B', ' B/s', 'bytes', 'B/s'):
        return build_grouped_bar_chart(title, labels, cleaned,
                                       lambda value: traffic_byte_label(value, unit.endswith('/s')),
                                       note, show_missing=show_missing, wide=wide)
    unit, factor = chart_unit(unit, [value for item in cleaned for value in item['values']])
    cleaned = [{**item, 'values': [value * factor if value is not None else None for value in item['values']]}
               for item in cleaned]
    return build_grouped_bar_chart(title, labels, cleaned,
                                   lambda value: chart_number(value, unit), note,
                                   show_missing=show_missing, wide=wide)


def sdk_traffic_bar(spec):
    """Use per-value decimal units while plotting raw traffic bytes or B/s."""
    if spec.get('unit') not in ('bytes', 'B/s'):
        raise ValueError('SDK traffic chart values require raw bytes or B/s')
    cleaned = [{**item, 'values': [value if finite(value) else None for value in item['values']]}
               for item in spec['series']]
    return build_grouped_bar_chart(spec['title'], spec['labels'], cleaned,
                                   lambda value: traffic_byte_label(value, spec['unit'] == 'B/s'),
                                   spec.get('note', ''), show_missing=True)


def matrix_traffic_bar(spec):
    """Keep UID, paired UID deltas and SDK traffic on one left byte axis."""
    if spec.get('unit') != 'bytes':
        raise ValueError('Matrix traffic chart requires raw bytes')
    return build_traffic_chart(
        spec['title'], spec['labels'], spec['series'], traffic_byte_label,
        spec.get('note', ''), spec['axis_label'])


def sdk_traffic_charts(model, lang, include_uid=True):
    """Keep the default and historical HTML entry points on one chart projection."""
    from sdk_traffic import traffic_totals_chart, traffic_display_charts, comparison_charts, uid_network_chart
    groups = [group for group in model.get('scenario_totals', []) if group.get('case_id') is not None]
    totals = traffic_totals_chart(model, lang)
    specs = [*traffic_display_charts(totals, [group.get('scenario') for group in groups], lang),
             *comparison_charts(model, lang)[1:]]
    if include_uid:
        specs.append(uid_network_chart(model, lang))
    rendered = [sdk_traffic_bar(spec) for spec in specs if spec['labels']]
    if not rendered:
        rendered = ['<p class="muted">' + ('N/A — 本次没有可展示的流量用例。' if lang == 'zh'
                                          else 'N/A — no traffic cases to chart.') + '</p>']
    return '<div class="chart-grid sdk-traffic-charts">' + ''.join(rendered) + '</div>'


# Keep memory definitions and CPU denominators as distinct metrics.
RESOURCE_CHARTS = [
    ('cpu_process_pct_total', 'Process CPU / all active cores', '%', 1),
    ('cpu_process_pct_single_core', 'Process CPU / one core', '%', 1),
    ('memory_phys_footprint_bytes', 'Physical footprint', ' MiB', 1 / 1048576),
    ('memory_resident_bytes', 'Resident memory (RSS)', ' MiB', 1 / 1048576),
    ('memory_pss_kb', 'Android PSS', ' MiB', 1 / 1024),
    ('memory_java_heap_used_bytes', 'Java heap used', ' MiB', 1 / 1048576),
    ('memory_native_heap_allocated_bytes', 'Native heap allocated', ' MiB', 1 / 1048576),
    ('memory_private_dirty_kb', 'Private dirty memory', ' MiB', 1 / 1024),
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
        traffic = unit in (' B', ' B/s')
        unit, factor = (unit, 1) if traffic else chart_unit(unit, [row[key] * scale for row in clean if row[key] is not None])
        charts.append(build_time_series_chart(label, clean,
                      [{'key': key, 'label': label, 'color': '#2563eb', 'scale': scale * factor}],
                      (lambda value, unit=unit: traffic_byte_label(value, unit.endswith('/s'))) if traffic
                      else (lambda value, unit=unit: chart_number(value, unit))))
    frame_rows = []
    for row in data['frame_samples']:
        duration, count = row.get('foreground_duration_ms'), row.get('frame_count')
        if (row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))
                and finite(duration) and duration > 0 and finite(count)):
            frame_rows.append({**row, 'render_fps': count * 1000 / duration})
    charts.append(build_time_series_chart('Render FPS', sorted(frame_rows, key=lambda row: row['elapsed_ms']),
                  [{'key': 'render_fps', 'label': 'Observed FPS per sample window', 'color': '#16a34a'}],
                  lambda value: f'{value:,.1f} FPS'))
    return chart_grid(charts, 'N/A — no measured samples with recorded elapsed times.')


def comparison_timelines(runs):
    """Overlay independent runs by time since their first measured sample."""
    palette = ('#2563eb', '#f97316', '#16a34a', '#7c3aed', '#be123c', '#0891b2', '#a16207', '#475569')
    native_platforms = {(data.get('run') or {}).get('native_platform') or (data.get('run') or {}).get('platform')
                        for _, data in runs}
    prepared = []
    for index, (label, data) in enumerate(runs):
        samples = [row for source in ('resource_samples', 'frame_samples')
                   for row in data.get(source, [])
                   if row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))]
        if not samples:
            continue
        origin = min(row['elapsed_ms'] for row in samples)
        resources = sorted([{**row, 'elapsed_ms': row['elapsed_ms'] - origin}
                            for row in data.get('resource_samples', [])
                            if row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))],
                           key=lambda row: row['elapsed_ms'])
        frames = []
        for row in data.get('frame_samples', []):
            duration, count = row.get('foreground_duration_ms'), row.get('frame_count')
            if (row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))
                    and finite(duration) and duration > 0 and finite(count)):
                frames.append({**row, 'elapsed_ms': row['elapsed_ms'] - origin,
                               'render_fps': count * 1000 / duration})
        prepared.append((label, palette[index % len(palette)], resources,
                         sorted(frames, key=lambda row: row['elapsed_ms']),
                         data.get('run', {}).get('scenario')))

    charts = []
    for key, title, unit, scale in RESOURCE_CHARTS + [
            ('disk_usable_bytes', 'Free disk space', ' MiB', 1 / 1048576)]:
        if key == 'memory_pss_kb' and 'android' not in native_platforms:
            continue
        if key == 'memory_phys_footprint_bytes' and 'ios' not in native_platforms:
            continue
        values = [row[key] * scale for _, _, rows, _, scenario in prepared for row in rows
                  if key != 'disk_sdk_database_bytes' or scenario != 'baseline'
                  if finite(row.get(key))]
        traffic = unit in (' B', ' B/s')
        unit, factor = (unit, 1) if traffic else chart_unit(unit, values)
        series = [{'key': key, 'label': label, 'color': color, 'rows': rows,
                   'scale': scale * factor} for label, color, rows, _, scenario in prepared
                  if key != 'disk_sdk_database_bytes' or scenario != 'baseline']
        charts.append(build_time_series_chart(title, [], series,
                      (lambda value, unit=unit: traffic_byte_label(value, unit.endswith('/s'))) if traffic
                      else (lambda value, unit=unit: chart_number(value, unit)),
                      show_missing=key != 'disk_sdk_database_bytes',
                      x_label='Time since first measured sample (s)'))
    charts.append(build_time_series_chart('Render FPS', [], [
        {'key': 'render_fps', 'label': label, 'color': color, 'rows': frames}
        for label, color, _, frames, _ in prepared],
        lambda value: f'{value:,.1f} FPS', show_missing=True,
        x_label='Time since first measured sample (s)'))
    return chart_grid(charts, 'N/A — no measured samples with recorded elapsed times.')


def stress_chart_data(labels, metrics, targets, lang='en', scenarios=None):
    """One set of series and units for HTML and Word."""
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    translations = json.loads((ASSETS / 'translations.json').read_text()) if lang == 'zh' else {}
    def translated(value):
        return translations.get(value, value)
    def values(key, scale=1):
        return [row[key] * scale if finite(row.get(key)) else None for row in metrics]
    def chart(title, series, unit, note='', sdk_only=False):
        indices = ([index for index, scenario in enumerate(scenarios)
                    if str(scenario).startswith('sdk_')]
                   if sdk_only and scenarios is not None else range(len(labels)))
        return dict(title=translated(title), labels=[labels[index] for index in indices],
                    series=[{**item, 'label': translated(item['label']),
                             'values': [item['values'][index] for index in indices]} for item in series],
                    unit=unit, note=translated(note))
    charts = [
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
            'Compare only matching scopes and quantile methods; missing timings are N/A.',
            sdk_only=prefix == 'sdk_api_duration')
          for prefix, title in [('sample_duration', 'Sample Tail Duration (including HTTP)'),
                                ('sdk_api_duration', 'SDK Call Group Tail Duration'),
                                ('http_duration', 'HTTP Tail Duration')]],
        chart('SDK Generated Calls', [
            {'label': label, 'color': color, 'values': values(key)}
            for key, label, color in [('log_count', 'Log', '#2563eb'), ('rum_action_count', 'RUM action', '#059669'),
                                      ('rum_resource_count', 'RUM resource', '#7c3aed'), ('rum_error_count', 'RUM error', '#be123c')]],
            '', 'Generated calls, not delivered events. Repetitions show per-run medians, not sums.',
            sdk_only=True),
    ]
    return [item for item in charts if item['labels']]


def stress_charts(labels, metrics, targets, scenarios=None):
    return chart_grid([bars(**chart) or '<div class="chart-card"><h4>' + html.escape(chart['title']) + '</h4><p>N/A — no recorded values for this chart.</p></div>'
                       for chart in stress_chart_data(labels, metrics, targets, scenarios=scenarios)])


def resource_charts(labels, metrics, delta=False, paired_metrics=None,
                    prepend_charts=None, cpu_wide=True, native_platform=None, include_peaks=False):
    charts = list(prepend_charts or [])
    paired_metrics = paired_metrics or []

    def annotations(key, unit, scale=1):
        suffix = ' pp' if unit == '%' else unit
        result = []
        for row in paired_metrics:
            value = row.get(key)
            if finite(value):
                scaled = value * scale
                sign = '+' if scaled > 0 else ''
                result.append('Δ ' + sign + chart_number(scaled, suffix))
            else:
                result.append(None)
        return result

    cpu_series = []
    for key, name, color in (('cpu_process_pct_total', 'All active cores', '#2563eb'),
                             ('cpu_process_pct_single_core', 'One core', '#7c3aed')):
        metric_key = key + '_delta' if delta else key
        cpu_series.append({'label': name, 'color': color,
                           'values': [row.get(metric_key) if finite(row.get(metric_key)) else None
                                      for row in metrics],
                           'annotations': annotations(key + '_delta', '%') if not delta else []})
    charts.append(bars('Process CPU by denominator' + (' delta vs baseline' if delta else ''),
                       labels, cpu_series, ' pp' if delta else '%',
                       'All-core and one-core percentages have different denominators. One-core CPU may exceed 100%. Compare baseline and SDK within the same series; Δ marks a paired percentage-point change.',
                       wide=cpu_wide))

    if include_peaks and not delta:
        charts.append(bars('Process CPU peaks by denominator', labels, [
            {'label': name, 'color': color, 'values': [row.get(key + '_max') for row in metrics]}
            for key, name, color in (('cpu_process_pct_total', 'All active cores', '#2563eb'),
                                     ('cpu_process_pct_single_core', 'One core', '#7c3aed'))], '%',
            'Per-run measured peaks, median across runs. CPU denominators remain separate.', wide=cpu_wide))

    for key, title, unit, scale in RESOURCE_CHARTS:
        if key in ('cpu_process_pct_total', 'cpu_process_pct_single_core'):
            continue  # Both denominators share the CPU chart above.
        if key == 'memory_pss_kb' and native_platform not in (None, 'android'):
            continue
        if key == 'memory_phys_footprint_bytes' and native_platform not in (None, 'ios'):
            continue
        if key.startswith('network_'):
            continue  # Cumulative counters belong in timelines, not mean traffic comparisons.
        metric_key = key + '_delta' if delta else key
        values = [row.get(metric_key) * scale if finite(row.get(metric_key)) else None for row in metrics]
        series = [{'label': 'Paired median delta' if delta else 'Per-run mean · median across runs',
                   'color': '#f97316' if delta else '#2563eb', 'values': values,
                   'annotations': annotations(key + '_delta', unit, scale) if not delta else []}]
        if include_peaks and not delta and any(finite(row.get(key + '_max')) for row in metrics):
            series.append({'label': 'Per-run peak · median across runs', 'color': '#0d9488',
                           'values': [row[key + '_max'] * scale if finite(row.get(key + '_max')) else None for row in metrics]})
        charts.append(bars(title + (' delta vs baseline' if delta else ''), labels,
                      series,
                      ' pp' if delta and unit == '%' else unit))
    key = 'render_fps_relative_pct' if delta else 'render_fps'
    charts.append(bars('Render FPS change vs baseline' if delta else 'Render FPS', labels,
                  [{'label': 'Paired relative change' if delta else 'Per-run FPS · median across runs',
                    'color': '#16a34a', 'values': [row.get(key) for row in metrics],
                    'annotations': annotations('render_fps_relative_pct', '%') if not delta else []}],
                  '%' if delta else ' FPS'))
    return chart_grid(charts, 'N/A — no eligible paired measurements. See the baseline exclusions below.' if delta
                      else 'N/A — no metrics meet measured coverage requirements.')
