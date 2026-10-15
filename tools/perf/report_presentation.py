"""Shared offline presentation for Android, iOS, and Cocos reports."""
import html
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
from report_assets.svg_charts import (build_traffic_chart, build_grouped_bar_chart,
                                      build_time_series_chart, metric_card, uses_cocos_bar_layout)

ASSETS = Path(__file__).parent / 'report_assets'
STYLE = (ASSETS / 'report.css').read_text(encoding='utf-8')
CPU_TIMELINE_NOTE = ('CPU curves use complete windows at the recorded sampling interval, matching the CPU peak calculation. '
                     'Short boundary intervals contribute by duration; incomplete windows and gaps are not plotted as CPU values. '
                     'CPU legend values are duration-weighted measured means. Raw interval samples and maxima remain in evidence. '
                     'Historical series without recorded window timing are labeled legacy interval samples.')
CPU_KEYS = ('cpu_process_pct_total', 'cpu_process_pct_single_core')
NETWORK_TIMELINE_NOTE = ('Rate legends show duration-weighted measured means; counter legends show the last observed cumulative count. '
                         'Curves retain zero-transfer intervals and break at missing samples. '
                         'Workload HTTP includes SDK-added Trace headers, but excludes SDK upload requests and socket/TLS overhead.')
NETWORK_RATE_KEYS = ('network_workload_rx_bytes_per_sec', 'network_workload_tx_bytes_per_sec',
                     'network_total_rx_bytes_per_sec', 'network_total_tx_bytes_per_sec')
NETWORK_DEVICE_NOTE = ('Rate legends show duration-weighted measured means. Curves retain zero-transfer intervals and break at missing samples. '
                       'Physical-interface traffic covers all processes on the observed interfaces and is an environment reference, not an app total.')
NETWORK_COUNTER_NOTE = ('Counter legends show the last observed cumulative count, not measured-window transferred bytes. '
                        'Missing samples remain gaps. Total process traffic includes workload requests and SDK uploads within the recorded collector scope; '
                        'its measurement-through-drain totals are shown separately.')


def network_timeline_note(key, native_platform=None):
    if key.startswith('network_total_'):
        return NETWORK_DEVICE_NOTE + (' Native iOS physical-interface traffic excludes loopback.' if native_platform == 'ios' else '')
    if key.startswith('network_process_'):
        return NETWORK_COUNTER_NOTE
    return NETWORK_TIMELINE_NOTE if key.startswith('network_') else ''


def cpu_window_rows(rows, keys):
    """Project independent segments through the shared CPU window calculation."""
    from portable_report_core import cpu_timeline
    segments = {}
    for row in rows:
        segments.setdefault(row.get('segment_id', row.get('run_id')), []).append(row)
    projected, legacy = [], False
    for samples in segments.values():
        view = cpu_timeline(samples, keys)
        points = {}
        for key, metric in view.items():
            legacy |= metric.get('peak_aggregation') == 'legacy_interval_max'
            for sample in metric['samples']:
                point = points.setdefault(sample['elapsed_ms'], {**{field: samples[0][field] for field in
                         ('run_id', 'scenario', 'case_label', 'segment_id', 'segment_start_ms', 'segment_end_ms')
                         if field in samples[0]}, 'phase': 'measured',
                         'elapsed_ms': sample['elapsed_ms'], 'sample_interval_ms': sample['sample_interval_ms'],
                         **{key: None for key in keys}})
                point[key] = sample['value']
        projected.extend(points[time] for time in sorted(points))
    return projected, legacy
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

_TRANSLATABLE_TAGS = frozenset(('h1', 'h2', 'h3', 'h4', 'p', 'div', 'strong', 'summary', 'dt', 'dd', 'li',
                                'th', 'td', 'span', 'small', 'a', 'button', 'text',
                                'figcaption', 'title'))
_VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                        'link', 'meta', 'param', 'source', 'track', 'wbr'))


def _translate_report_text(value, dictionary):
    trimmed = value.strip()
    if not trimmed:
        return value
    translated = dictionary.get(trimmed)
    if translated is None and ': ' in trimmed:
        prefix, suffix = trimmed.rsplit(': ', 1)
        if suffix in dictionary:
            translated = prefix + ': ' + dictionary[suffix]
    if translated is None:
        for prefix in ('Execution or measurement is not verified for ',
                       'Delivery policy is not verified for ',
                       'Strict comparison eligibility is unverified for '):
            if trimmed.startswith(prefix) and prefix.strip() in dictionary:
                translated = dictionary[prefix.strip()] + ' ' + trimmed[len(prefix):]
                break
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


def format_bytes(value, decimal=False):
    """Preserve raw bytes and append the metric family's readable unit."""
    if not finite(value):
        return 'N/A'
    raw = int(value) if isinstance(value, float) and value.is_integer() else value
    scaled = value
    base = 1000 if decimal else 1024
    units = ('B', 'KB', 'MB', 'GB', 'TB', 'PB', 'EB') if decimal else ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB', 'EiB')
    for unit in units:
        if abs(scaled) < base or unit == units[-1]:
            break
        scaled /= base
    readable = f'{scaled:,.2f}'.rstrip('0').rstrip('.')
    return f'{raw:,} bytes ({readable} {unit})'


def byte_field(name):
    """Recognize byte-valued fields, never percentages or sample counts."""
    return isinstance(name, str) and (name.endswith(('_bytes', '_bytes_delta', '_bytes_peak', 'Bytes', '(bytes)'))
                                      or name == 'frame_byte_limit')


class ReportTranslations:
    """Keep generated HTML English and retain its localized presentation.

    Whole markup fragments supplement the shared text catalog for components
    with dynamic notes or labels. Both views render the same normalized facts.
    """

    def __init__(self, lang):
        if lang not in ('en', 'zh'):
            raise ValueError('Language must be en or zh')
        self.lang = lang
        self.fragments = {}

    def html(self, render):
        english = render('en')
        if self.lang == 'zh' and english:
            self.fragments[english] = render('zh')
        return english


def document(title, sections, lang='en', language_switch=True, *, fragment_translations=None):
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    translations_source = (ASSETS / 'translations.json').read_text()
    translations = translations_source.replace('<', '\\u003c')
    script = (ASSETS / 'report.js').read_text()
    original_content = '\n'.join(sections)
    if lang == 'zh':
        dictionary = json.loads(translations_source)
        visible_title = _translate_report_text(title, dictionary)
        localized_content = original_content
        # Replace complete generated components before text localization; raw
        # evidence is HTML-escaped and cannot match their literal markup.
        for english, localized in sorted((fragment_translations or {}).items(),
                                         key=lambda item: len(item[0]), reverse=True):
            localized_content = localized_content.replace(english, localized)
        visible_content = '<div id="report-content">' + _localized_html(localized_content, dictionary) + '</div>'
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
        return _translate_report_text(reason, translations)
    return '；'.join(translate(reason) for reason in reasons)


def status_cards(dimensions, lang='en', *, include_verdict=True):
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
    return cards([(label, value, status_source_text(dimensions, key, lang))
                  for key, label, value in zip(keys, labels[lang], values)
                  if include_verdict or label != labels[lang][-1]])


def assessment_details(status, lang='en'):
    """Localized shared presentation of an already-normalized report status."""
    from portable_report_core import report_assessment
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    details = report_assessment(status or {})
    if lang == 'zh':
        dictionary = json.loads((ASSETS / 'translations.json').read_text())
        for key in ('headline', 'gate', 'conclusion', 'primary_reason', 'usage', 'formal_conclusion', 'scope_note'):
            details[key] = _translate_report_text(details[key], dictionary)
        for key in ('reasons', 'next_steps'):
            details[key] = [_translate_report_text(value, dictionary) for value in details[key]]
    return details


DEFAULT_ACCEPTANCE_NOTE = ('Project defaults assess completed workload throughput and evidence validity. '
                           'Resource values and baseline differences are left to user judgment.')
ASSESSMENT_COLUMNS = [('case', 'Case'), ('metric', 'Metric'), ('limit', 'Threshold'),
                      ('median', 'Measured median'), ('range', 'Observed range'),
                      ('repetitions', 'Valid / required repetitions'), ('coverage', 'Minimum / required coverage'),
                      ('observation', 'Value comparison'), ('result', 'Rule result')]


def assessment_rule_rows(details, lang='en', case_labels=None):
    dictionary = json.loads((ASSETS / 'translations.json').read_text()) if lang == 'zh' else {}
    return [{'case': (case_labels or {}).get(rule['case_id'], rule['case_id']),
             **{key: _translate_report_text(str(value), dictionary)
                for key, value in rule['display'].items()}}
            for rule in details['rule_rows']]


def assessment_validity_rows(details, lang='en', case_labels=None):
    dictionary = json.loads((ASSETS / 'translations.json').read_text()) if lang == 'zh' else {}
    return [{'case': (case_labels or {}).get(check['case_id'], check['case_id']),
             **{key: _translate_report_text(str(value), dictionary)
                for key, value in check['display'].items()}}
            for check in details.get('validity_checks', [])]


def assessment_card(status, lang='en', *, evidence_href='#section-evidence', case_labels=None):
    details = assessment_details(status, lang)
    dictionary = json.loads((ASSETS / 'translations.json').read_text()) if lang == 'zh' else {}
    label = lambda value: html.escape(_translate_report_text(value, dictionary))
    esc = lambda value: html.escape(str(value), quote=True)
    reasons = ''.join('<li>' + esc(reason) + '</li>' for reason in details['reasons'])
    steps = ''.join('<li>' + esc(step) + '</li>' for step in details['next_steps'])
    rule_rows = assessment_rule_rows(details, lang, case_labels)
    findings = [row for rule, row in zip(details['rule_rows'], rule_rows)
                if rule.get('observed_relation') in ('outside_limit', 'crosses_limit')]
    findings_html = ('<div class="assessment-findings"><strong>' + label('Observed metric findings') + '</strong><ul>'
                     + ''.join('<li><span data-no-i18n>' + esc(row['case']) + '</span> · <span>'
                               + esc(row['metric']) + '</span>: ' + esc(row['median']) + ' (<span>'
                               + label('Threshold') + '</span> ' + esc(row['limit']) + ') · <span>'
                               + esc(row['observation']) + '</span></li>' for row in findings)
                     + '</ul></div>') if findings else ''
    rules_table = ('<h4>' + label('Threshold rule results') + '</h4><div class="scroll"><table><thead><tr>'
                   + ''.join('<th>' + label(title) + '</th>' for _, title in ASSESSMENT_COLUMNS)
                   + '</tr></thead><tbody>'
                   + ''.join('<tr>' + ''.join('<td>' + esc(row[key]) + '</td>' for key, _ in ASSESSMENT_COLUMNS)
                             + '</tr>' for row in rule_rows) + '</tbody></table></div>') if rule_rows else ''
    policy_note = ('<p class="muted">' + label(DEFAULT_ACCEPTANCE_NOTE) + '</p>') if details['uses_project_defaults'] else ''
    rule = ('<p class="assessment-rule"><span>' + label('Rule version') + '</span>: '
            + '<span data-no-i18n>' + esc(details['rule']) + '</span></p>') if details['rule'] else ''
    workload = details['assessment_scope'] == 'workload'
    validity_rows = assessment_validity_rows(details, lang, case_labels)
    validity_columns = [('case', 'Case'), ('metric', 'Metric'), ('repetitions', 'Valid / required repetitions'),
                        ('coverage', 'Minimum / required coverage'), ('result', 'Evidence result')]
    validity_table = ('<h4>' + label('Core metric evidence validity') + '</h4><div class="scroll"><table><thead><tr>'
                      + ''.join('<th>' + label(title) + '</th>' for _, title in validity_columns)
                      + '</tr></thead><tbody>'
                      + ''.join('<tr>' + ''.join('<td>' + esc(row[key]) + '</td>' for key, _ in validity_columns)
                                + '</tr>' for row in validity_rows) + '</tbody></table></div>') if validity_rows else ''
    status_html = ('<div><dt>' + label('Report validity' if workload else 'Acceptance status') + '</dt><dd>' + esc(details['gate']) + '</dd></div>'
                   + '<div><dt>' + label('Workload achievement' if workload else 'Performance verdict') + '</dt><dd>' + esc(details['conclusion']) + '</dd></div>')
    if not workload:
        status_html += '<div><dt>' + label('Formal physical-device acceptance') + '</dt><dd>' + esc(details['formal_conclusion']) + '</dd></div>'
    return ('<section class="assessment-card assessment-' + details['tone'] + '" aria-labelledby="performance-assessment-title">'
            '<div class="assessment-heading"><h3 id="performance-assessment-title">' + label('Workload and report validity' if workload else 'Performance conclusion') + '</h3>'
            '<span class="assessment-badge">' + esc(details['headline']) + '</span></div>'
            '<dl class="assessment-status">' + status_html + '</dl>'
            '<p class="assessment-scope">' + esc(details['scope_note']) + '</p>' + rule + policy_note
            + '<p class="assessment-reason"><span>' + label('Reason') + '</span>: <span>' + esc(details['primary_reason']) + '</span></p>'
            '<p class="muted">' + esc(details['usage']) + '</p>'
            + findings_html
            + '<div class="assessment-links"><a href="' + esc(evidence_href) + '">' + label('View metrics and source evidence') + '</a>'
            '<a href="#assessment-details">' + label('View assessment details') + '</a></div>'
            '<details id="assessment-details"><summary>' + label('Assessment details') + '</summary>'
            + rules_table + validity_table
            + ('<ul>' + reasons + '</ul>' if reasons else '<p>' + esc(details['primary_reason']) + '</p>')
            + '<h4>' + label('Next steps') + '</h4><ol>' + steps + '</ol></details></section>')


def status_source_text(dimensions, key, lang='en'):
    source = (dimensions.get('sources') or {}).get(key)
    if not source:
        return '诊断来源未记录' if lang == 'zh' else 'Diagnostic source not recorded'
    return ('诊断来源：' if lang == 'zh' else 'Diagnostic source | ') + report_reason_text([source], lang)


def verdict_diagnostics(summary, lang='en'):
    """Project existing verdict evidence for HTML and Word without reevaluating it."""
    rows = []
    def add(scope, source, evidence):
        rows.append({'scope': '报告' if lang == 'zh' and scope == 'Report' else scope, 'source': source,
                     'evidence': report_reason_text(evidence, lang) if lang == 'zh' else ' | '.join(evidence)})
    status = summary.get('report_status') or {}
    if status.get('assessment_scope') == 'workload':
        details = summary.get('assessment') or assessment_details(status)
        add('Report', 'matrix_summary.json → assessment.reasons', details['reasons'] or [details['primary_reason']])
        baseline_groups = {group['group_id'] for group in summary.get('groups', [])
                           if group.get('conditions', {}).get('scenario') == 'baseline'}
        for row in summary.get('runs', []):
            dimensions = row.get('status_dimensions') or {}
            for key in ('execution', 'measurement', 'delivery'):
                add(row['run_id'], (dimensions.get('sources') or {}).get(key) or key,
                    [status_value(dimensions.get(key) or 'N/A', lang)])
            pair = row.get('pair') or {}
            provenance = row.get('execution_provenance') or {}
            if provenance:
                add(row['run_id'], ' + '.join(provenance.get('sources', [])),
                    provenance.get('reasons') or ['Recorded execution provenance'])
            if pair.get('reasons') and row.get('group_id') not in baseline_groups:
                add(row['run_id'], 'matrix_summary.json → runs[].pair.reasons', pair['reasons'])
        return rows
    if status.get('reasons'):
        add('Report', 'matrix_summary.json → report_status.reasons', status['reasons'])
    add('Report', 'matrix_summary.json → report_status.threshold_version',
        [str(status.get('threshold_version')) if status.get('threshold_version') is not None
         else 'No versioned acceptance thresholds configured'])
    for row in summary.get('runs', []):
        identifier = row['run_id']
        dimensions = row.get('status_dimensions') or {}
        for key in ('measurement', 'verdict'):
            source = (dimensions.get('sources') or {}).get(key)
            # Sources may be rule explanations rather than raw field pointers.
            pointer = ('summary.json → ' + source[len('summary.'):]
                       if source and source.startswith('summary.') else source)
            add(identifier, pointer or f'matrix_summary.json → runs[].status_dimensions.{key} (Diagnostic source not recorded)',
                [status_value(dimensions.get(key) or 'N/A', lang)])
        pair = row.get('pair') or {}
        if pair.get('strict_reasons'):
            add(identifier, 'matrix_summary.json → runs[].pair.strict_reasons',
                list(dict.fromkeys(pair['strict_reasons'])))
    return rows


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
    for candidate in ('KB', 'MB', 'GB', 'TB', 'PB', 'EB'):
        if abs(scaled) < 1000:
            break
        scaled /= 1000
        unit = candidate
    return chart_number(scaled, ' ' + unit + ('/s' if rate else ''))


def chart_unit(unit, values):
    """Choose one display unit from the chart's valid absolute values."""
    known = [abs(value) for value in values if finite(value)]
    if unit == ' MiB':
        if not known or not max(known):
            return unit, 1
        peak, base = max(known) * 1048576, 1024
        units = ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB', 'EiB')
        source_bytes = 1048576
        suffix = ''
    elif unit in ('storage_bytes', 'bytes', ' B', 'B/s', ' B/s'):
        peak, base = max(known, default=0), 1000
        units = ('B', 'KB', 'MB', 'GB', 'TB', 'PB', 'EB')
        source_bytes = 1
        suffix = '/s' if unit.endswith('/s') else ''
    else:
        return unit, 1
    index = 0
    while peak >= base and index + 1 < len(units):
        peak /= base
        index += 1
    return ' ' + units[index] + suffix, source_bytes / base ** index


def bars(title, labels, series, unit, note='', show_missing=False, wide=False, empty_axes=False):
    # Do not let unavailable, boolean or nonfinite values become zero bars.
    cleaned = [{**item, 'values': [value if finite(value) else None for value in item['values']]}
               for item in series]
    if unit in (' B', ' B/s', 'bytes', 'B/s'):
        return build_grouped_bar_chart(title, labels, cleaned,
                                       lambda value: traffic_byte_label(value, unit.endswith('/s')),
                                       note, show_missing=show_missing, wide=wide, empty_axes=empty_axes)
    unit, factor = chart_unit(unit, [value for item in cleaned for value in item['values']])
    cleaned = [{**item, 'values': [value * factor if value is not None else None for value in item['values']]}
               for item in cleaned]
    return build_grouped_bar_chart(title, labels, cleaned,
                                   lambda value: chart_number(value, unit), note,
                                   show_missing=show_missing, wide=wide, empty_axes=empty_axes)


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
    from sdk_traffic import matrix_traffic_presentation
    view = matrix_traffic_presentation([{'run_id': 'single', 'model': model}], lang)
    rendered = ([matrix_traffic_bar(view['network_chart']), sdk_traffic_bar(view['bandwidth_chart'])]
                if view and view['network_chart']['labels'] else [])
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
    ('disk_sdk_event_cache_bytes', 'SDK event cache occupancy', 'storage_bytes', 1),
    ('disk_sdk_database_bytes', 'SDK SQLite + sidecars', 'storage_bytes', 1),
    ('disk_run_dir_bytes', 'Run directory', 'storage_bytes', 1),
    ('network_workload_rx_bytes_per_sec', 'Workload HTTP RX (excludes SDK uploads)', ' B/s', 1),
    ('network_workload_tx_bytes_per_sec', 'Workload HTTP TX (excludes SDK uploads)', ' B/s', 1),
    ('network_total_rx_bytes_per_sec', 'Device physical interfaces RX', ' B/s', 1),
    ('network_total_tx_bytes_per_sec', 'Device physical interfaces TX', ' B/s', 1),
    ('network_process_rx_bytes', 'Process RX counter', ' B', 1),
    ('network_process_tx_bytes', 'Process TX counter', ' B', 1),
]


def timelines(data, include_frames=True):
    from portable_report_core import cpu_timeline, weighted_metrics
    charts = []
    rows = sorted([row for row in data['resource_samples'] if row.get('phase') == 'measured'
                   and finite(row.get('elapsed_ms'))], key=lambda row: row['elapsed_ms'])
    cpu = cpu_timeline(data['resource_samples'], CPU_KEYS)
    network = weighted_metrics(data['resource_samples'], NETWORK_RATE_KEYS)
    for key, label, unit, scale in RESOURCE_CHARTS + [
            ('disk_run_dir_bytes', 'Run directory size', 'storage_bytes', 1),
            ('disk_usable_bytes', 'Free disk space', 'storage_bytes', 1)]:
        if key.startswith('network_'):
            continue
        selected = (data.get('process_network_samples') or rows) if key.startswith('network_process_') else rows
        clean = [{**row, key: row.get(key) if finite(row.get(key)) else None} for row in selected]
        if key in CPU_KEYS:
            clean = [{'elapsed_ms': sample['elapsed_ms'], key: sample['value']} for sample in cpu[key]['samples']]
        traffic = unit in (' B', ' B/s')
        unit, factor = (unit, 1) if traffic else chart_unit(unit, [row[key] * scale for row in clean if row[key] is not None])
        charts.append(build_time_series_chart(label, clean,
                      [{'key': key, 'label': label + (' · legacy interval samples' if key in CPU_KEYS and cpu[key]['peak_aggregation'] == 'legacy_interval_max' else ''),
                        'color': '#2563eb', 'scale': scale * factor,
                        **({'legend_value': cpu[key]['avg'], 'break_on_missing': True} if key in CPU_KEYS else {}),
                        **({'legend_value': network[key]['avg'], 'legend_stat': 'Measured mean', 'break_on_missing': True}
                           if key in NETWORK_RATE_KEYS else
                           {'legend_stat': 'Last observed counter', 'break_on_missing': True} if key.startswith('network_') else {})}],
                      (lambda value, unit=unit: traffic_byte_label(value, unit.endswith('/s'))) if traffic
                      else (lambda value, unit=unit: chart_number(value, unit)),
                      note=network_timeline_note(key, (data.get('run') or {}).get('native_platform')
                                                 or (data.get('run') or {}).get('platform'))))
    frame_rows = []
    for row in data['frame_samples']:
        duration, count = row.get('foreground_duration_ms'), row.get('frame_count')
        if (row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))
                and finite(duration) and duration > 0 and finite(count)):
            frame_rows.append({**row, 'render_fps': count * 1000 / duration})
    if include_frames:
        charts.append(build_time_series_chart('Render FPS', sorted(frame_rows, key=lambda row: row['elapsed_ms']),
                  [{'key': 'render_fps', 'label': 'Observed FPS per sample window', 'color': '#16a34a'}],
                  lambda value: f'{value:,.1f} FPS'))
    return '<p class="data-note">' + CPU_TIMELINE_NOTE + '</p>' + chart_grid(charts, 'N/A — no measured samples with recorded elapsed times.')


def _resource_timeline_rows(rows, key):
    process = [row for row in rows if row.get('source') == 'process-network/samples.jsonl']
    if key.startswith('network_process_') and process:
        return process
    return [row for row in rows if row.get('source') != 'process-network/samples.jsonl']


def comparison_timelines(runs, include_frames=True):
    """Overlay independent runs by time since their first measured sample."""
    palette = ('#2563eb', '#f97316', '#16a34a', '#7c3aed', '#be123c', '#0891b2', '#a16207', '#475569')
    native_platforms = {(data.get('run') or {}).get('native_platform') or (data.get('run') or {}).get('platform')
                        for _, data in runs}
    from portable_report_core import cpu_timeline, weighted_metrics
    prepared, cpu_views, network_views = [], {}, {}
    for index, (label, data) in enumerate(runs):
        samples = [row for source in ('resource_samples', 'frame_samples', 'process_network_samples')
                   for row in data.get(source, [])
                   if row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))]
        if not samples:
            continue
        origin = min(row['elapsed_ms'] for row in samples)
        resources = sorted([{**row, 'elapsed_ms': row['elapsed_ms'] - origin}
                            for row in data.get('resource_samples', [])
                            if row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))],
                           key=lambda row: row['elapsed_ms'])
        # Let the shared core validate every measured interval. Dropping rows
        # without elapsed times would hide invalid timing from window checks.
        raw_resources = data.get('resource_samples', [])
        cpu = cpu_timeline(raw_resources, CPU_KEYS)
        network_views[label] = weighted_metrics(raw_resources, NETWORK_RATE_KEYS)
        cpu_views[label] = {}
        for key, metric in cpu.items():
            cpu_origin = metric.get('window_origin_ms')
            cpu_origin = cpu_origin if finite(cpu_origin) else origin
            cpu_views[label][key] = {**metric, 'rows': [
                {'run_id': (data.get('run') or {}).get('run_id'), 'phase': 'measured',
                 'elapsed_ms': sample['elapsed_ms'] - cpu_origin, key: sample['value']}
                for sample in metric['samples']]}
        frames = []
        for row in data.get('frame_samples', []):
            duration, count = row.get('foreground_duration_ms'), row.get('frame_count')
            if (row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))
                    and finite(duration) and duration > 0 and finite(count)):
                frames.append({**row, 'elapsed_ms': row['elapsed_ms'] - origin,
                               'render_fps': count * 1000 / duration})
        process = sorted([{**row, 'elapsed_ms': row['elapsed_ms'] - origin}
                          for row in data.get('process_network_samples', [])
                          if row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))],
                         key=lambda row: row['elapsed_ms'])
        # These sparse rows contain only PID counters. Never copy them into app
        # resource samples or interpolate values across the two collectors.
        resources.extend(process)
        prepared.append((label, palette[index % len(palette)], resources,
                         sorted(frames, key=lambda row: row['elapsed_ms']),
                         data.get('run', {}).get('scenario')))

    charts = []
    for key, title, unit, scale in RESOURCE_CHARTS + [
            ('disk_usable_bytes', 'Free disk space', 'storage_bytes', 1)]:
        if key.startswith('network_'):
            continue
        if key == 'memory_pss_kb' and 'android' not in native_platforms:
            continue
        if key == 'memory_phys_footprint_bytes' and 'ios' not in native_platforms:
            continue
        values = [row[key] * scale for _, _, rows, _, scenario in prepared for row in rows
                  if key != 'disk_sdk_database_bytes' or scenario != 'baseline'
                  if finite(row.get(key))]
        traffic = unit in (' B', ' B/s')
        unit, factor = (unit, 1) if traffic else chart_unit(unit, values)
        series = [{'key': key, 'label': label, 'color': color,
                   'rows': cpu_views[label][key]['rows'] if key in CPU_KEYS else _resource_timeline_rows(rows, key),
                   **({'legend_value': cpu_views[label][key]['avg'], 'break_on_missing': True,
                       'label': label + (' · legacy interval samples' if cpu_views[label][key]['peak_aggregation'] == 'legacy_interval_max' else '')}
                      if key in CPU_KEYS else {}),
                   **({'legend_value': network_views[label][key]['avg'], 'legend_stat': 'Measured mean', 'break_on_missing': True}
                      if key in NETWORK_RATE_KEYS else
                      {'legend_stat': 'Last observed counter', 'break_on_missing': True} if key.startswith('network_') else {}),
                   'scale': scale * factor} for label, color, rows, _, scenario in prepared
                  if key != 'disk_sdk_database_bytes' or scenario != 'baseline']
        x_label = 'Time since first measured sample (s)'
        if key in CPU_KEYS:
            origins = [finite(cpu_views[label][key].get('window_origin_ms')) for label, *_ in prepared]
            if origins and all(origins):
                x_label = 'Time since first measured interval start (s)'
            elif any(origins):
                x_label = 'Time since measured origin (see series scope) (s)'
        charts.append(build_time_series_chart(title, [], series,
                      (lambda value, unit=unit: traffic_byte_label(value, unit.endswith('/s'))) if traffic
                      else (lambda value, unit=unit: chart_number(value, unit)),
                      show_missing=key != 'disk_sdk_database_bytes',
                      x_label=x_label,
                      note=network_timeline_note(key, 'ios' if native_platforms == {'ios'} else None)))
    if include_frames:
        charts.append(build_time_series_chart('Render FPS', [], [
        {'key': 'render_fps', 'label': label, 'color': color, 'rows': frames}
        for label, color, _, frames, _ in prepared],
        lambda value: f'{value:,.1f} FPS', show_missing=True,
        x_label='Time since first measured sample (s)'))
    return '<p class="data-note">' + CPU_TIMELINE_NOTE + '</p>' + chart_grid(charts, 'N/A — no measured samples with recorded elapsed times.')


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
    scripted = any(finite(row.get('budget_steps_planned')) for row in metrics)
    charts = [
        chart('Stress Throughput: Target vs Actual', [
            {'label': 'Target sample/s', 'color': '#94a3b8', 'values': targets},
            {'label': 'Completed sample/s', 'color': '#2563eb', 'values': values('actual_rate_per_second')}], '/s',
            'Legacy runs without completion counts use attempted throughput; that fallback does not prove success.'),
        chart('Stress Completion Ratio', [
            *([{'label': 'Completed throughput / target', 'color': '#2563eb', 'values': values('completed_throughput_ratio', 100)},
               {'label': 'Lowest operation budget completion', 'color': '#f97316', 'values': values('budget_completion_ratio', 100)}] if scripted else []),
            {'label': 'Workload achievement' if scripted else 'Completed / target', 'color': '#16a34a', 'values': values('throughput_ratio', 100)}], '%',
            ('Scripted achievement is the lowest operation-budget completion and duration-adjusted step ratio. Image display does not prove Replay upload.'
             if scripted else 'Completed rate includes in-flight tail time. Local completion does not prove SDK ingestion.')),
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
                    prepend_charts=None, cpu_wide=True, native_platform=None, include_peaks=False,
                    include_frames=True, baseline_indices=None):
    charts = list(prepend_charts or [])
    paired_metrics = paired_metrics or []
    baseline_indices = baseline_indices or []
    show_peak_deltas = not uses_cocos_bar_layout()

    def annotations(key, unit, scale=1, relative=False):
        suffix = ' pp' if unit == '%' and not relative else unit
        metric_key = key.removesuffix('_relative_pct' if relative else '_delta')
        result = []
        for index, current in enumerate(metrics):
            # Paired statistics establish eligibility only. A label on a value
            # bar must describe that bar minus its displayed baseline bar.
            reference = baseline_indices[index] if index < len(baseline_indices) else None
            paired = paired_metrics[index] if index < len(paired_metrics) else {}
            value = None
            if (finite(paired.get(key)) and isinstance(reference, int)
                    and 0 <= reference < len(metrics) and reference != index):
                a, b = current.get(metric_key), metrics[reference].get(metric_key)
                if finite(a) and finite(b):
                    if not relative:
                        value = a - b
                    elif b != 0:
                        value = (a - b) / abs(b) * 100
            if finite(value):
                scaled = value * scale
                sign = '+' if scaled > 0 else ''
                # Near-zero relative changes are shown as a bound, with exact
                # values retained in evidence. This is display precision only.
                display_unit, factor = chart_unit(suffix, [scaled])
                result.append('Δ |change| <0.01%' if relative and 0 < abs(scaled) < .01
                              else 'Δ ' + sign + chart_number(scaled * factor, display_unit))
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
                       'All-core and one-core percentages have different denominators. One-core CPU may exceed 100%. Δ is the SDK bar value minus its linked baseline bar value, in percentage points, within the same series.',
                       wide=cpu_wide))

    if include_peaks and not delta:
        charts.append(bars('Process CPU peaks by denominator', labels, [
            {'label': name, 'color': color, 'values': [row.get(key + '_max') for row in metrics],
             'annotations': annotations(key + '_max_delta', '%') if show_peak_deltas else []}
            for key, name, color in (('cpu_process_pct_total', 'All active cores', '#2563eb'),
                                     ('cpu_process_pct_single_core', 'One core', '#7c3aed'))], '%',
            'Per-run measured CPU peaks use complete windows at the recorded sampling interval when timing is available, then the median across runs. Short boundary samples are integrated by duration; raw interval maxima and incomplete-window coverage remain in evidence. Historical untimed peaks retain their recorded interval scope. CPU denominators remain separate.', wide=cpu_wide))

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
                           'values': [row[key + '_max'] * scale if finite(row.get(key + '_max')) else None for row in metrics],
                           'annotations': annotations(key + '_max_delta', unit, scale) if show_peak_deltas else []})
        charts.append(bars(title + (' delta vs baseline' if delta else ''), labels,
                      series,
                      ' pp' if delta and unit == '%' else unit,
                      'SDK database file size includes retained files unless the run records a clean storage reset. A baseline with SDK initialization disabled can still contain old cache files; paired file-size changes are not isolated SDK allocations.'
                      if key == 'disk_sdk_database_bytes' else
                      'SDK event cache occupancy measures logical file sizes: Android FileDataStore tree plus SQLite/sidecars; iOS SQLite/sidecars. Includes retained history and storage metadata; excludes Replay, host outputs and memory queues. Samples are not atomic; missing or bounded-out scans remain N/A. Paired changes are not isolated new SDK allocations.'
                      if key == 'disk_sdk_event_cache_bytes' else ''))
    key = 'render_fps_relative_pct' if delta else 'render_fps'
    if include_frames:
        charts.append(bars('Render FPS change vs baseline' if delta else 'Render FPS', labels,
                  [{'label': 'Paired relative change' if delta else 'Per-run FPS · median across runs',
                    'color': '#16a34a', 'values': [row.get(key) for row in metrics],
                    'annotations': annotations('render_fps_relative_pct', '%', relative=True) if not delta else []}],
                  '%' if delta else ' FPS',
                  'Δ is the relative change between the SDK and linked baseline bar values. |change| <0.01% is a display bound; exact values remain in evidence.'))
    return chart_grid(charts, 'N/A — no eligible paired measurements. See the baseline exclusions below.' if delta
                      else 'N/A — no metrics meet measured coverage requirements.')
