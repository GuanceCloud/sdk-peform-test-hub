"""Normalize native Android/iOS FTDiagnostics for native and framework hosts.

Transport completions own their entire observed body count. Rates are window
averages, never instantaneous bandwidth. No delivery verdict is inferred.
"""
import json
import math
import copy
from collections import Counter
from html import escape
from portable_report_core import weighted_metrics, repeated_metrics
from measurement_contract import report_identity, uid_rates
from report_presentation import traffic_byte_label

CHANNELS = ('log', 'rum', 'replay', 'other')
LIFECYCLE_PHASE = 'measured_and_drain'


def traffic_groups(model):
    """Prefer explicitly collected measurement-through-drain totals."""
    return model.get('lifecycle_scenario_totals', model.get('scenario_totals', []))


def lifecycle_windows(stress, run, measured_windows, source, export_error=None):
    """Difference cumulative snapshots once, from measurement start to drain end."""
    drains = [event for event in stress if event.get('measurement_phase') == 'drain'
              and event.get('run_id', run.get('run_id')) == run.get('run_id')]
    if not drains:
        return None  # Historical measured-only exports keep their declared scope.
    result = []
    for measured in measured_windows:
        case_id, repetition = measured['case_id'], measured.get('repetition')
        def matches(event):
            return (event.get('case_id', event.get('scenario')) == case_id
                    and event.get('repetition') == repetition
                    and event.get('run_id', run.get('run_id')) == run.get('run_id'))
        starts = [event for event in stress if matches(event)
                  and event.get('measurement_phase') == 'measured'
                  and isinstance(event.get('sdk_traffic_window'), dict)]
        ends = [event for event in drains if matches(event)
                and isinstance(event.get('sdk_traffic_window'), dict)]
        if len(starts) != 1 or len(ends) != 1:
            window = copy.deepcopy(measured)
            window.update(incomplete=True, availability_reason='Upload drain boundary unavailable; measured traffic is a known subtotal')
            window['aggregate'] = aggregate_window(window)
        else:
            first, last = starts[0]['sdk_traffic_window'], ends[0]['sdk_traffic_window']
            begin, finish = first.get('start', {}), last.get('end', {})
            times = [item.get('elapsed_realtime_ms') for item in
                     (begin, first.get('end', {}), last.get('start', {}), finish)]
            valid_times = all(number(value) for value in times) and all(a <= b for a, b in zip(times, times[1:]))
            error = export_error or (None if valid_times else 'Invalid measurement-through-drain boundaries')
            initial = begin.get('summary')
            if not isinstance(initial, dict) or initial.get('schema_version') != 1 or not initial.get('session_id'):
                error = error or 'window_start_unavailable'
            window = normalize_window(str(case_id) + ' / ' + LIFECYCLE_PHASE,
                                      finish.get('summary'), initial,
                                      times[-1] - times[0] if valid_times else None, error, source)
        window.update(phase=LIFECYCLE_PHASE, case_id=case_id, repetition=repetition)
        result.append(window)
    return result


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def channel_inflight(snapshot):
    """Use channel counters only when they reconcile with the session gauge.

    Historical collectors may omit upload-start counters. Keep the global
    conservative fallback for those exports and for inconsistent snapshots.
    """
    counters = snapshot.get('counters', {})
    if (snapshot.get('schema_version') != 1 or not isinstance(counters, dict)
            or snapshot.get('incomplete') or snapshot.get('last_error')
            or not any(channel + '.upload_start.observations' in counters for channel in CHANNELS)):
        return None
    result = {}
    for channel in CHANNELS:
        started = counters.get(channel + '.upload_start.observations', 0)
        completed = counters.get(channel + '.upload_end.observations', 0)
        if not number(started) or not number(completed) or started < completed:
            return None
        result[channel] = started - completed
    total = snapshot.get('in_flight_uploads')
    return result if number(total) and sum(result.values()) == total else None


def aggregate_window(window):
    """Sum observed TX + RX once, retaining missing coverage instead of filling zeros."""
    observed = []
    missing = []
    for row in window['rows']:
        for direction in ('tx', 'rx'):
            metric = row[direction]
            samples, attempts = metric['sample_count'], row['completed_attempts']
            if (number(metric['observed_bytes']) and number(samples) and samples > 0
                    and number(attempts) and samples <= attempts):
                observed.append(metric['observed_bytes'])
            if metric['value'] is None:
                missing.append(row['channel'] + '.' + direction)
    value = sum(observed) if observed and not window['error'] else None
    inflight = [row.get('in_flight_uploads') for row in window['rows']]
    pending = sum(inflight) if all(number(value) for value in inflight) else window['in_flight_uploads']
    partial = bool(missing or window['incomplete'] or pending)
    duration = window['duration_ms']
    return {'observed_total_bytes': value,
            'observed_average_bytes_per_second': value * 1000 / duration
                if value is not None and number(duration) and duration > 0 else None,
            'total_bytes': value if not partial else None,
            'status': 'unavailable' if value is None else 'partial' if partial else 'complete',
            'missing_components': missing, 'method': 'sum_observed_tx_rx_across_channels',
            'duration_ms': duration}


def normalize_window(label, end, start=None, duration_ms=None, error=None, source=None):
    duration_ms = duration_ms if number(duration_ms) else None
    end = end if isinstance(end, dict) else {}
    start = start if isinstance(start, dict) else {}
    valid = end.get('schema_version') == 1 and isinstance(end.get('counters'), dict)
    if start:
        valid = valid and start.get('schema_version') == 1 and isinstance(start.get('counters'), dict) and bool(end.get('session_id')) and end.get('session_id') == start.get('session_id')
    before, after = start.get('counters', {}), end.get('counters', {})
    inflight = channel_inflight(end) if valid and not error else None

    def delta(key):
        a, b = before.get(key, 0), after.get(key)
        return b - a if valid and number(a) and number(b) and b >= a else None

    rows = []
    for channel in CHANNELS:
        prefix = channel + '.upload_end.'
        attempts = delta(prefix + 'observations')
        # Sparse counters do not emit a zero key before the first completion.
        # Reconciled start/end counters establish absence of completions, but
        # never establish a zero transferred-byte value for an open window.
        if (attempts is None and inflight is not None
                and prefix + 'observations' not in before and prefix + 'observations' not in after):
            attempts = 0
        row = {'channel': channel, 'completed_attempts': attempts,
               'in_flight_uploads': inflight[channel] if inflight is not None else None}
        for direction, field in (('tx', 'request_body_bytes'), ('rx', 'response_body_bytes')):
            observed, samples = delta(prefix + field), delta(prefix + field + '.samples')
            reason = None
            if not valid:
                reason = 'Missing or incompatible diagnostic snapshot'
            elif error:
                reason = 'Collector error: ' + error
            elif observed is None or samples is None or samples <= 0:
                reason = ('No completed upload in this window; transferred bytes are unknown' if attempts == 0
                          else 'No valid body-byte observation')
            elif attempts is None or samples != attempts:
                reason = 'Some completed attempts lack body-byte observations'
            value = observed if reason is None else None
            row[direction] = {'value': value, 'unit': 'bytes', 'observed_bytes': observed,
                              'sample_count': samples, 'availability_reason': reason,
                              'average_bytes_per_second': value * 1000 / duration_ms if value is not None and number(duration_ms) and duration_ms > 0 else None}
        rows.append(row)
    result = {'label': label, 'duration_ms': duration_ms, 'rows': rows,
            'incomplete': end.get('incomplete'), 'in_flight_uploads': end.get('in_flight_uploads'),
            'omitted_records': end.get('omitted_records'), 'error': error or end.get('last_error'),
            'state': end.get('state', 'unavailable'), 'measurement': 'exploratory',
            'scope': 'sdk_transport_body_bytes_caller_process',
            'source': source or 'FTDiagnostics schema 1 counters', 'method': 'completion_attributed_counter_difference'}
    result['aggregate'] = aggregate_window(result)
    return result


def load_sdk_traffic(run_dir, stress):
    path = run_dir / 'sdk_diagnostics.json'
    envelope = json.loads(path.read_text()) if path.exists() else {}
    if envelope and envelope.get('schema_version') != 1:
        envelope = {'error': 'unsupported_export_schema'}
    run_path = run_dir / 'run.json'
    run = json.loads(run_path.read_text()) if run_path.exists() else {}
    if envelope.get('run_id') and envelope['run_id'] != run.get('run_id'):
        envelope = {'error': 'export_run_identity_mismatch'}
    source = (str(envelope['collector_source']) + ' schema 1 counters'
              if envelope.get('collector_source') else 'FTDiagnostics schema 1 counters')
    windows = [normalize_window('whole_session', envelope.get('summary'), duration_ms=envelope.get('duration_ms'), error=envelope.get('error'), source=source)]
    for event in stress:
        window = event.get('sdk_traffic_window')
        if not isinstance(window, dict):
            continue
        start, end = window.get('start', {}), window.get('end', {})
        a, b = start.get('elapsed_realtime_ms'), end.get('elapsed_realtime_ms')
        duration = b - a if number(a) and number(b) and b >= a else None
        label = str(event.get('case_id', event.get('scenario', 'unknown'))) + ' / ' + str(event.get('measurement_phase', 'unknown'))
        initial = start.get('summary')
        error = None if isinstance(initial, dict) and initial.get('schema_version') == 1 and initial.get('session_id') else 'window_start_unavailable'
        if event.get('run_id', run.get('run_id')) != run.get('run_id'):
            error = 'window_run_identity_mismatch'
        normalized = normalize_window(label, end.get('summary'), start.get('summary'), duration, error, source)
        normalized.update(phase=event.get('measurement_phase'),
                          case_id=event.get('case_id', event.get('scenario', 'unknown')),
                          repetition=event.get('repetition'))
        windows.append(normalized)
    settled_windows = lifecycle_windows(stress, run, [w for w in windows if w.get('phase') == 'measured'],
                                        source, envelope.get('error'))
    for window in windows + (settled_windows or []):
        for row in window['rows']:
            if (window.get('phase') == 'measured' and not window['error']
                    and row.get('completed_attempts') == 0):
                drain = next((other for other in windows if other.get('phase') == 'drain'
                              and other.get('case_id') == window.get('case_id')), None)
                tail_row = next((item for item in (drain or {}).get('rows', [])
                                 if item['channel'] == row['channel']), None)
                if (tail_row and not drain['error'] and number(tail_row.get('completed_attempts'))
                        and tail_row['completed_attempts'] > 0):
                    for direction in ('tx', 'rx'):
                        if row[direction]['availability_reason'] == 'No completed upload in this window; transferred bytes are unknown':
                            row[direction]['availability_reason'] = 'No completed upload in measured phase; completed uploads are recorded in drain'
            for direction in ('tx', 'rx'):
                metric = row[direction]
                # Annotate explicit host/collector evidence without manufacturing zero bytes
                # or discarding unexpected observations from a disabled channel.
                if metric['value'] is not None or metric['observed_bytes'] is not None:
                    continue
                if envelope.get('status') == 'not_required' and run.get('scenario') == 'baseline':
                    metric['availability_reason'] = 'SDK not initialized for this baseline'
                elif (not window['error'] and run.get('platform') == 'cocos' and row['channel'] == 'replay'
                      and (run.get('config') or {}).get('enable_session_replay') is False):
                    metric['availability_reason'] = 'Replay disabled by configuration; no transport observation'
    model = {'schema_version': 1, 'collector_version': envelope.get('collector_version'),
             'collector_source': envelope.get('collector_source'), 'identity': report_identity(run),
             'simulator': (run.get('device') or {}).get('simulator') is True,
             'collection_status': envelope.get('status', 'observed' if envelope else 'unavailable'), 'windows': windows,
             'synthetic': run.get('synthetic') is True or run.get('evidence_kind') == 'synthetic_report_fixture'}
    sample_path = run_dir / 'resource_samples.jsonl'
    samples = [json.loads(line) for line in sample_path.read_text().splitlines() if line.strip()] if sample_path.exists() else []
    if model['identity']['platform'] == 'android':
        samples = uid_rates(samples)
    summary_path = run_dir / 'resource_summary.json'
    resources = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    model['scenario_totals'] = scenario_totals(model, stress, samples, resources, run.get('run_id'))
    if settled_windows is not None:
        model['lifecycle_windows'] = settled_windows
        model['lifecycle_scenario_totals'] = scenario_totals(
            model, stress, samples, resources, run.get('run_id'), traffic_phase=LIFECYCLE_PHASE)
    if model['identity']['platform'] == 'ios':
        from process_network_evidence import load_process_network, process_network_window
        if (run.get('device') or {}).get('simulator') is False:
            from rvi_network_evidence import load_rvi_network,rvi_network_window
            process_network = load_rvi_network(run_dir,run)
            window = rvi_network_window
        else:
            process_network = load_process_network(run_dir, run)
            window = process_network_window
        if process_network is not None:
            for field, phase in (('scenario_totals', 'measured'), ('lifecycle_scenario_totals', LIFECYCLE_PHASE)):
                for group in model.get(field, []):
                    if group.get('case_id') is not None:
                        metric, rate = window(process_network, stress, group['case_id'], run.get('run_id'), traffic_phase=phase)
                        # Never substitute host background or HTTP bodies for PID bytes.
                        group['metrics']['network_background'] = group['metrics']['network_total']
                        group['metrics']['network_total'], group['network_rate'] = metric, rate
    return model


def phase_traffic_presentation(records, lang='en', case_labels=None):
    """Present existing diagnostic windows; never move drain bytes into measurement."""
    tr = lambda en, zh: zh if lang == 'zh' else en
    headers = [tr('Case', '用例'), tr('Phase', '阶段'), tr('Observed duration', '观测时长'),
               tr('Log HTTP bodies', 'Log HTTP 正文'), tr('RUM HTTP bodies', 'RUM HTTP 正文'),
               tr('Replay HTTP bodies', 'Replay HTTP 正文'), tr('Availability reason', '可用性说明')]
    rows = []
    phases = {'warmup': tr('Warmup', '预热'), 'measured': tr('Measured', '正式测量'),
              'drain': tr('Upload drain', '上传排空')}
    for record in records:
        if not str(record.get('scenario', '')).startswith('sdk_'):
            continue
        for window in (record.get('model') or {}).get('windows', []):
            phase = phases.get(window.get('phase'), tr('Whole session (warmup + measured + drain)', '完整运行（预热 + 测量 + 排空）'))
            duration = window.get('duration_ms')
            cells = [(case_labels or {}).get(record['run_id'], record.get('matrix_case_id') or record['run_id']),
                     phase, f'{duration / 1000:.3f} s' if number(duration) else 'N/A']
            reasons = []
            for channel in ('log', 'rum', 'replay'):
                row = next((item for item in window['rows'] if item['channel'] == channel), None)
                labels = []
                for direction in ('tx', 'rx'):
                    metric = (row or {}).get(direction, {})
                    value = metric.get('value')
                    labels.append((traffic_byte_label(value) if number(value) else 'N/A') + (' ↑' if direction == 'tx' else ' ↓'))
                    if not number(value) and metric.get('availability_reason'):
                        reasons.append(metric['availability_reason'])
                count = (row or {}).get('completed_attempts')
                cells.append(' / '.join(labels) + (f'; {count} ' + tr('completed requests', '已完成请求') if number(count) else ''))
            reason_labels = {
                'No completed upload in measured phase; completed uploads are recorded in drain': tr(
                    'No completed upload in measured phase; completed uploads are recorded in drain',
                    '测量阶段未发生已完成上传；上传数据已记录在排空阶段。'),
                'No completed upload in this window; transferred bytes are unknown': tr(
                    'No completed upload in this window; transferred bytes are unknown', '此窗口未观测到已完成上传，传输字节数未知。')}
            cells.append('; '.join(reason_labels.get(reason, reason) for reason in dict.fromkeys(reasons)))
            rows.append(cells)
    return {'headers': headers, 'rows': rows,
            'note': tr('Per-run TX/RX HTTP body bytes and completed request counts; headers and TCP/TLS overhead are excluded. Measured and upload-drain windows remain separate.',
                       '逐轮列出 TX/RX HTTP 正文字节数及已完成请求数，不包含头部和 TCP/TLS 开销。测量阶段与上传排空阶段分开统计。')}


def render_phase_traffic(records, lang='en', case_labels=None):
    view = phase_traffic_presentation(records, lang, case_labels)
    if not view['rows']:
        return ''
    title = 'SDK 分阶段流量' if lang == 'zh' else 'SDK traffic by phase'
    def cell(value):
        suffix = 'completed requests' if lang == 'en' else '已完成请求'
        if value.endswith(' ' + suffix):
            return escape(value[:-len(suffix)]) + '<span>' + suffix + '</span>'
        return escape(value)
    return ('<div id="traffic-by-phase"><h3>' + title + '</h3><p class="data-note">' + escape(view['note'])
            + '</p><div class="scroll"><table><thead><tr>'
            + ''.join('<th>' + escape(value) + '</th>' for value in view['headers'])
            + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + cell(value) + '</td>' for value in row)
                                              + '</tr>' for row in view['rows']) + '</tbody></table></div></div>')


def traffic_record(run_dir, run, stress, status):
    """One identity-safe diagnostic model for every report entry point.

    A malformed optional diagnostic artifact does not discard completed workload
    observations. It remains visibly unavailable in every presentation.
    """
    identity = report_identity(run)
    if identity['platform'] not in ('android', 'ios') and not (run_dir / 'sdk_diagnostics.json').exists():
        return None
    requested = run.get('requested_config') or {}
    applied_rate = (run.get('config') or {}).get('rate_per_second')
    load_rate = (applied_rate if number(applied_rate) and applied_rate > 0 else
                 (requested.get('execution') or {}).get('baseline_rate_per_second'))
    record = {'run_id': run['run_id'], 'run_directory': run_dir.name,
              'matrix_case_id': run.get('matrix_case_id'), 'scenario': run.get('scenario'),
              'replay_enabled': requested.get('replay_enabled'),
              'load_rate_per_second': load_rate,
              'identity': identity, 'status_dimensions': status}
    try:
        record['model'] = load_sdk_traffic(run_dir, stress)
    except (ValueError, OSError, TypeError, KeyError) as error:
        record['model'] = None
        record['unavailable_reason'] = 'SDK traffic artifact could not be normalized: ' + str(error)
    replay_path = run_dir / 'replay_samples.jsonl'
    if identity['framework'] == 'cocos' and record['replay_enabled'] is True and replay_path.exists():
        from replay_evidence import capture_evidence
        try:
            samples = [json.loads(line) for line in replay_path.read_text().splitlines() if line.strip()]
            if any(row.get('run_id') != run['run_id'] for row in samples):
                raise ValueError('Replay capture run identity mismatch')
            record['replay_capture'] = capture_evidence(samples)
        except (ValueError, OSError, TypeError, AttributeError) as error:
            record['replay_capture'] = {'unavailable_reason': str(error)}
    # Keep queue settlement separate from workload and HTTP transport outcomes.
    # Only select evidence fields; diagnostics and private configuration stay raw.
    path = run_dir / 'upload_completion.json'
    if path.exists():
        try:
            settlement = json.loads(path.read_text())
            if settlement.get('run_id') != run['run_id']:
                raise ValueError('upload settlement run identity mismatch')
            record['upload_settlement'] = {key: settlement.get(key) for key in (
                'status', 'drain_duration_ms', 'timeout_seconds', 'next_round_blocked',
                'consecutive_empty_samples', 'required_empty_samples', 'retry_budget_resets')}
            probe = settlement.get('queue_snapshot') or {}
            record['upload_settlement']['queue_readable'] = probe.get('readable')
            # These fields describe host observations, not a network error diagnosis.
            record['upload_settlement']['probe_reason'] = probe.get('reason')
        except (ValueError, OSError, TypeError, AttributeError) as error:
            record['upload_settlement'] = {'unavailable_reason': str(error)}
    return record


def evidence_presentation(record, lang):
    """Shared, visible explanations for HTML and Word, without new status rules."""
    def tr(en, zh):
        return zh if lang == 'zh' else en
    def seconds(value):
        return f'{value / 1000:,.3f} s' if number(value) else 'N/A'
    model = record.get('model') or {}
    windows = model.get('windows', [])
    notes = []
    if windows:
        phases = {'warmup': tr('warmup', '预热'), 'measured': tr('measured', '正式测量'),
                  'drain': tr('drain', '排空')}
        parts = [tr('Whole diagnostic session', '诊断全程') + ': ' + seconds(windows[0]['duration_ms'])]
        parts.extend(str(window.get('case_id', '')) + ' / ' + phases.get(window.get('phase'), str(window.get('phase')))
                     + ': ' + seconds(window['duration_ms']) for window in windows[1:])
        notes.append('; '.join(parts) + '. ' + tr(
            'The whole-session duration is not the requested measured duration. Phase snapshots may leave setup/finalization gaps; upload settlement uses its own clock boundary.',
            '诊断全程时长不是设定的正式测量时长。阶段快照之间可能存在初始化／收尾间隔；上传排空采用独立的计时边界。'))
    for window in windows:
        if window.get('phase') != 'measured':
            continue
        replay = next((row for row in window['rows'] if row['channel'] == 'replay'), None)
        if not replay:
            continue
        aggregate = aggregate_window({**window, 'rows': [replay]})
        value = aggregate['observed_total_bytes']
        if value is not None:
            prefix = '≥ ' if aggregate['status'] == 'partial' else ''
            notes.append(tr('Measured Replay HTTP bodies', '正式测量期 Replay HTTP 正文')
                         + f' ({window.get("case_id")}): {prefix}{value:,.0f} B ({prefix}{traffic_byte_label(value)}); '
                         + tr('completed attempts', '已完成请求') + ': ' + str(replay['completed_attempts']) + '. '
                         + tr('This is observed transport body traffic, not saved-image payload or a compression ratio. It excludes headers and TLS/TCP overhead and does not establish backend ingestion.',
                              '这是已观测的传输正文流量，不是保存的图片载荷或压缩率；不含头部和 TLS/TCP 开销，也不证明服务端入库。'))
    settlement = record.get('upload_settlement')
    capture = record.get('replay_capture') or {}
    if capture.get('unavailable_reason'):
        notes.append(tr('Replay capture evidence unavailable: ', 'Replay 截图证据不可用：') + capture['unavailable_reason'])
    elif capture:
        def count(value):
            return f'{value:,.0f}' if number(value) else 'N/A'
        notes.append(tr('Measured Replay capture', '正式测量期 Replay 截图') + ': '
                     + tr('attempts', '尝试') + '=' + count(capture['capture_attempt_count']) + ', '
                     + tr('saved images', '保存图片') + '=' + count(capture['image_saved_count']) + ', '
                     + tr('approximate-static skips', '近似静态跳过') + '=' + count(capture['skip_approx_static_count']) + '; '
                     + tr('saved-image payload', '保存图片载荷') + '=' + count(capture['replay_image_payload_bytes']) + ' B, '
                     + tr('encoded segments', '编码分段') + '=' + count(capture['replay_segment_payload_bytes']) + ' B. '
                     + tr('Capture skips can reduce saved-image volume. Producer payload and completion-attributed HTTP bodies have different boundaries; their ratio is not a measured compression ratio.',
                          '截图跳过会减少保存图片量。生成载荷与按请求完成时刻归属的 HTTP 正文边界不同，两者比值不是实测压缩率。'))
    if settlement:
        if settlement.get('unavailable_reason'):
            notes.append(tr('Upload settlement evidence unavailable: ', '上传排空证据不可用：') + settlement['unavailable_reason'])
        else:
            notes.append(tr('Upload settlement', '上传排空') + ': ' + str(settlement.get('status'))
                         + '; ' + tr('drain elapsed', '排空耗时') + ': ' + seconds(settlement.get('drain_duration_ms'))
                         + '; ' + tr('queue readable', '队列可读') + ': ' + str(settlement.get('queue_readable'))
                         + '; ' + tr('next case blocked', '后续用例阻止执行') + ': ' + str(settlement.get('next_round_blocked')) + '.')
            if settlement.get('probe_reason'):
                notes.append(tr('Last queue probe: ', '最后一次队列探测：') + str(settlement['probe_reason']))
            if settlement.get('queue_readable') is False:
                notes.append(tr('An unreadable queue leaves backlog and delivery unverified. A drain timeout alone does not prove an HTTP upload failure. Preserve storage and recover queue evidence before continuing.',
                                '队列不可读意味着积压量和交付状态未确认。排空超时本身不能证明 HTTP 上传失败。应保留存储并恢复队列证据后再继续。'))
            elif settlement.get('status') == 'queue_empty':
                notes.append(tr('Observed queue emptiness permits scheduling but does not confirm backend ingestion.',
                                '已观测到队列为空可用于继续调度，但不确认服务端入库。'))
    return {'title': tr('Observation windows and upload settlement', '观测窗口与上传排空'), 'notes': notes}


def scenario_totals(model, stress, samples, resources, run_id, *, traffic_phase='measured'):
    """Match phase-scoped UID and SDK evidence by exact case identity."""
    phases = ('measured', 'drain') if traffic_phase == LIFECYCLE_PHASE else ('measured',)
    events = [event for event in stress if event.get('phase') == 'complete'
              and event.get('measurement_phase', 'measured') == 'measured'
              and event.get('run_id', run_id) == run_id]
    case_counts = Counter(event.get('case_id', event.get('scenario')) for event in events)
    source_windows = model.get('lifecycle_windows', []) if traffic_phase == LIFECYCLE_PHASE else model['windows']
    windows = {(w['case_id'], w.get('repetition')): w for w in source_windows if w.get('phase') == traffic_phase}
    result = []
    def unavailable(reason):
        return {'value': None, 'status': 'unavailable', 'reason': reason}
    def unavailable_rate():
        return {'avg': None, 'max': None, 'sample_count': 0, 'coverage_ms': 0,
                'availability_reason': 'No unambiguous measured UID rates'}
    for scenario, label in (('baseline', 'baseline'), ('sdk_light', 'light'), ('sdk_medium', 'medium')):
        cases = [event for event in events if event.get('scenario') == scenario]
        if not cases:
            result.append({'label': label, 'case_id': None, 'scenario': scenario,
                           'uid_rate': unavailable_rate(),
                           'metrics': {key: unavailable('Scenario not collected') for key in ('uid', 'rum', 'log', 'replay')}})
        for event in cases:
            case_id = event.get('case_id', scenario)
            metrics = {}
            matched = [row for row in samples if row.get('scenario') == case_id and row.get('phase') in phases
                       and row.get('run_id', run_id) == run_id
                       and number(row.get('sample_interval_ms')) and row['sample_interval_ms'] > 0]
            valid = [row for row in matched if number(row.get('network_uid_rx_bytes_delta'))
                     and number(row.get('network_uid_tx_bytes_delta'))]
            uid_rate = unavailable_rate()
            if case_counts[case_id] == 1 and matched:
                rates = [{**row, 'uid_bytes_per_second': row['network_uid_rx_bytes_per_sec'] + row['network_uid_tx_bytes_per_sec']}
                         for row in matched if number(row.get('network_uid_rx_bytes_per_sec'))
                         and number(row.get('network_uid_tx_bytes_per_sec'))]
                uid_rate = {**weighted_metrics(rates, ['uid_bytes_per_second'])['uid_bytes_per_second'],
                            'source': 'resource_samples.jsonl measured UID RX + TX rates'}
            if case_counts[case_id] != 1:
                metrics['uid'] = unavailable('Ambiguous repeated case identity')
            elif valid:
                metrics['uid'] = {'value': sum(row['network_uid_rx_bytes_delta'] + row['network_uid_tx_bytes_delta'] for row in valid),
                                  'status': 'complete' if len(valid) == len(matched) else 'partial',
                                  'coverage_ms': sum(row['sample_interval_ms'] for row in valid),
                                  'source': 'resource_samples.jsonl measured UID deltas'}
            elif not samples and traffic_phase == 'measured':
                recorded = resources.get('scenario_summaries', {}).get(case_id, {})
                value = recorded.get('network_uid_total_bytes_delta_sum')
                coverage = recorded.get('network_uid_coverage_ms')
                duration = recorded.get('coverage_ms')
                if recorded.get('phase') == 'measured' and number(value) and number(coverage) and coverage > 0:
                    metrics['uid'] = {'value': value, 'coverage_ms': coverage,
                                      'status': 'complete' if number(duration) and coverage == duration else 'partial',
                                      'source': 'resource_summary.json measured UID total'}
                    uid_rate = {**unavailable_rate(),
                                'avg': recorded.get('network_uid_total_bytes_per_sec_avg'),
                                'max': recorded.get('network_uid_total_bytes_per_sec_max'),
                                'coverage_ms': coverage,
                                'availability_reason': 'Recorded summary; raw rate samples unavailable',
                                'source': 'resource_summary.json measured UID rates'}
                    for key in ('avg', 'max'):
                        if not number(uid_rate[key]):
                            uid_rate[key] = None
                else:
                    metrics['uid'] = unavailable('No valid measured UID total')
            else:
                metrics['uid'] = unavailable('No valid measured UID samples')
            window = windows.get((case_id, event.get('repetition'))) if case_counts[case_id] == 1 else None
            for channel in ('rum', 'log', 'replay'):
                row = next((r for r in window['rows'] if r['channel'] == channel), None) if window else None
                if row:
                    aggregate = aggregate_window({**window, 'rows': [row]})
                    metrics[channel] = {'value': aggregate['observed_total_bytes'], 'status': aggregate['status'],
                                        'missing_components': aggregate['missing_components'], 'duration_ms': window['duration_ms'],
                                        'phase': traffic_phase, 'scope': window['scope'], 'unit': 'bytes',
                                        'availability_reason': window.get('availability_reason') or '; '.join(dict.fromkeys(
                                            row[direction]['availability_reason'] for direction in ('tx', 'rx')
                                            if row[direction]['availability_reason'])) or None,
                                        'source': 'FTDiagnostics ' + traffic_phase + ' TX + RX bodies'}
                else:
                    metrics[channel] = unavailable('No unambiguous measured SDK window')
            case_label = label if case_id == scenario else str(case_id).replace('sdk_light', 'light').replace('sdk_medium', 'medium')
            if event.get('repetition') is not None and case_id == scenario:
                case_label += ' [r' + str(event['repetition']) + ']'
            result.append({'label': case_label, 'case_id': case_id, 'scenario': scenario,
                           'repetition': event.get('repetition'), 'metrics': metrics, 'uid_rate': uid_rate})
    # Retain the historical UID fields; the cross-platform projection is additive.
    for group in result:
        for metric in group['metrics'].values():
            metric.setdefault('phase', traffic_phase)
        if (model.get('identity') or {}).get('platform') != 'ios':
            group['metrics']['network_total'] = {**group['metrics']['uid'], 'scope': 'application_uid',
                                                 'unit': 'bytes', 'phase': traffic_phase}
            group['network_rate'] = group['uid_rate']
        else:
            if group['case_id'] is None or case_counts[group['case_id']] != 1:
                group['metrics']['network_total'] = unavailable('No unambiguous measured case')
                group['network_rate'] = unavailable_rate()
                continue
            matched = [row for row in samples if row.get('scenario') == group['case_id']
                       and row.get('phase') in phases and row.get('run_id', run_id) == run_id]
            metric, rate = ios_total_traffic(samples, matched, simulator=model.get('simulator') is True)
            group['metrics']['network_total'], group['network_rate'] = metric, rate
            metric['phase'] = traffic_phase
        if traffic_phase == LIFECYCLE_PHASE and group['case_id'] is not None:
            drain_samples = [row for row in samples if row.get('scenario') == group['case_id']
                             and row.get('phase') == 'drain' and row.get('run_id', run_id) == run_id]
            if not drain_samples:
                metric = group['metrics']['network_total']
                if number(metric.get('value')):
                    metric.update(status='partial', reason='Upload drain resource samples unavailable; measured traffic is a known subtotal')
    return result


def ios_total_traffic(samples, matched, *, simulator=False):
    """Integrate recorded interval rates, or contiguous physical-interface counters.

    Select one scope per case. Never fill gaps in process evidence with device or
    workload traffic, and never sum absolute counters as interval traffic.
    """
    process_keys = ('network_process_rx_bytes', 'network_process_tx_bytes',
                    'network_process_rx_bytes_per_sec', 'network_process_tx_bytes_per_sec',
                    'network_process_rx_bytes_delta', 'network_process_tx_bytes_delta')
    process = any(number(row.get(key)) for row in matched for key in process_keys)
    scope = 'process' if process else 'host_physical_interfaces' if simulator else 'device_physical_interfaces'
    prefix = 'network_process' if process else 'network_total'
    indexed = [{**row, '_traffic_index': index} for index, row in enumerate(samples)]
    prepared = uid_rates(indexed, prefix) if process else device_network_intervals(indexed)
    matched_ids = {id(row) for row in matched}
    indices = {index for index, row in enumerate(samples) if id(row) in matched_ids}
    selected = [row for row in prepared if row['_traffic_index'] in indices]
    rates, deltas = [], []
    for row in selected:
        dt = row.get('sample_interval_ms')
        if not number(dt) or dt <= 0:
            continue
        values = []
        for direction in ('rx', 'tx'):
            key = f'{prefix}_{direction}_bytes'
            delta = row.get(key + '_delta')
            rate = row.get(key + '_per_sec')
            values.append(delta if number(delta) else rate * dt / 1000 if number(rate) else None)
        if all(number(value) for value in values):
            total = sum(values)
            deltas.append((total, dt))
            rates.append({**row, 'network_bytes_per_second': total * 1000 / dt})
    coverage = sum(dt for _, dt in deltas)
    metric = {'value': sum(value for value, _ in deltas) if deltas else None,
              'status': 'complete' if deltas and len(deltas) == len(selected) else 'partial' if deltas else 'unavailable',
              'scope': scope, 'unit': 'bytes', 'phase': 'measured', 'coverage_ms': coverage,
              'sample_count': len(deltas), 'source': 'resource_samples.jsonl ' + prefix,
              'method': 'sum_interval_rx_tx',
              'reason': None if deltas and len(deltas) == len(selected) else 'Missing or invalid measured RX/TX intervals'}
    rate = weighted_metrics(rates, ['network_bytes_per_second'])['network_bytes_per_second']
    return metric, {**rate, 'scope': scope, 'source': metric['source']}


def device_network_intervals(samples):
    """Cocos iOS exports the same en*/pdp_ip* snapshots as the native iOS host."""
    result, previous = [], None
    for row in samples:
        current = dict(row)
        dt = row.get('sample_interval_ms')
        now = row.get('elapsed_ms')
        before_time = previous.get('elapsed_ms') if previous else None
        before = previous.get('network_device_interfaces') if previous else None
        after = row.get('network_device_interfaces')
        contiguous = (previous is not None and number(dt) and dt > 0
                      and number(now) and number(before_time) and now > before_time
                      and abs(now - before_time - dt) <= max(1e-6, dt * 1e-6)
                      and all(row.get(key) == previous.get(key)
                              for key in ('run_id', 'scenario', 'case_id', 'repetition')))
        for direction in ('rx', 'tx'):
            key = f'network_total_{direction}_bytes_per_sec'
            if key in row:
                continue  # Explicit missing native observations also retain precedence.
            valid = contiguous and isinstance(before, dict) and isinstance(after, dict) and bool(after) and before.keys() == after.keys()
            changes = []
            if valid:
                for name in after:
                    a = before[name].get(direction) if isinstance(before[name], dict) else None
                    b = after[name].get(direction) if isinstance(after[name], dict) else None
                    if not number(a) or not number(b) or b < a:
                        valid = False
                        break
                    changes.append(b - a)
            current[key] = sum(changes) * 1000 / dt if valid else None
        result.append(current)
        previous = row
    return result


def total_metric(metrics):
    """Legacy saved models used uid for this presentation slot."""
    return metrics.get('network_total', {**metrics.get('uid', {}), 'scope': 'application_uid'})


def traffic_scope_note(lang):
    return ('应用流量使用 Android UID、iOS 模拟器 PID 计数或 iOS 真机 RVI/PID 包观测。设备/宿主机物理网卡包含其他应用，仅保留背景证据，不能替代应用流量或计算应用基线差值。不同采集器的字节口径不同；差值仅使用完整、同口径且有效配对的数据。'
            if lang == 'zh' else 'Application traffic uses Android UID counters, iOS simulator PID counters or physical iOS RVI/PID packet observations. Device/host interfaces include other applications; retain them as background evidence, never application totals or application deltas. Collectors use different byte layers; differences require complete, compatible and eligible pairs.')


def traffic_scope_label(metric, lang):
    if metric.get('collector') == 'ios_rvi_pktap_v1':
        return ('App IP packet traffic (RVI)', '应用 IP 包流量（RVI）')[lang == 'zh']
    labels = {'application_uid': ('Application total (UID)', '应用总流量（UID）'),
              'process': ('Process total (all interfaces)', '进程总流量（含回环）'),
              'host_physical_interfaces': ('Host physical interfaces (excludes loopback)', '宿主机物理网卡（不含回环）'),
              'device_physical_interfaces': ('Device total (physical interfaces)', '设备总流量（物理网卡）')}
    return labels.get(metric.get('scope'), ('Unknown scope', '统计范围未知'))[lang == 'zh']


def process_sampling_note(lang):
    return ('按应用 PID 统计 TCP/UDP，包含回环及 HTTP 头。每秒采样，窗口起止使用边界后的首个计数（最多偏移 1.5 秒），不插值字节；实际观测时长和边界偏移见证据。这是采样窗口内的进程流量，非链路层线上字节；SDK 正文按请求完成时刻归属。'
            if lang == 'zh' else 'PID TCP/UDP counters include loopback and HTTP headers. Sampling is 1 Hz; each phase boundary uses the next observed counter (at most 1.5 s later), without byte interpolation. Evidence retains observed durations and boundary offsets. These are sampled process bytes, not link-layer wire bytes; SDK bodies use completion-time attribution.')


def traffic_totals_chart(model, lang):
    # The normalized model keeps canonical missing scenarios with reasons, but
    # a per-run chart should not draw cases that this run never executed.
    groups = [group for group in traffic_groups(model) if group.get('case_id') is not None]
    host_network = any(total_metric(group['metrics']).get('scope') == 'host_physical_interfaces' for group in groups)
    preview_note = ('合成数据预览，仅验证展示，不作为性能结论。' if lang == 'zh' else 'Synthetic preview only; not performance evidence. ') if model.get('synthetic') else ''
    if any(total_metric(group['metrics']).get('collector') == 'macos_nettop_pid_v1' for group in groups):
        preview_note += process_sampling_note(lang) + ' '
    if len(groups) == 1:
        title = '本次运行流量：总网络流量 / RUM / Log / Replay' if lang == 'zh' else 'Traffic in this run: Total network / RUM / Log / Replay'
    else:
        title = '各场景总流量对比：总网络流量 / RUM / Log / Replay' if lang == 'zh' else 'Scenario traffic totals: Total network / RUM / Log / Replay'
    chart = {'title': ('宿主网卡背景观测与 SDK HTTP 正文' if lang == 'zh' else 'Host interface background observations and SDK HTTP bodies') if host_network else title,
            'host_network': host_network,
            'labels': [group['label'] for group in groups], 'unit': 'bytes',
            'note': preview_note + '; '.join(group['label'] + ': ' + traffic_scope_label(total_metric(group['metrics']), lang) for group in groups) + '. ' + traffic_scope_note(lang) + ' ' + ('仅展示本次运行实际执行的场景；每组均为正式测量阶段的发送 + 接收。总网络流量包含该采集范围内全部收发；RUM、Log、Replay 是 SDK HTTP 正文字节，统计范围不同，不能相加后与总网络流量作等式对照。SDK 字节按请求完成时刻归属，采样边界也略有差异。≥ 表示仅已知部分，N/A 表示实际执行场景没有有效观测；baseline 未观测到 SDK 字节时保留 N/A。'
                     if lang == 'zh' else 'Only cases executed in this run are shown. Values are measured-phase TX + RX. Total network covers all traffic within the recorded scope; RUM, Log and Replay cover SDK HTTP bodies. Their scopes differ and do not form an accounting equality with total network traffic. SDK bytes are completion-attributed and sampling boundaries can differ slightly. ≥ marks a known subtotal; N/A means no usable observation for an executed case, including unobserved baseline SDK bytes.'),
            'series': [{'label': label, 'color': color,
                        'values': [(total_metric(group['metrics']) if key == 'uid' else group['metrics'][key])['value'] for group in groups],
                        'partial': [(total_metric(group['metrics']) if key == 'uid' else group['metrics'][key])['status'] == 'partial' for group in groups]}
                       for key, label, color in (('uid', traffic_scope_label({'scope': 'host_physical_interfaces'}, lang) if host_network else '总网络流量' if lang == 'zh' else 'Total network', '#64748b'), ('rum', 'RUM', '#0891b2'),
                                                 ('log', 'Log', '#059669'), ('replay', 'Replay', '#7c3aed'))]}
    return apply_traffic_span(chart, groups, lang)


def apply_traffic_span(chart, groups, lang):
    """Label the actual projected window without changing numeric observations."""
    if any(total_metric(group['metrics']).get('phase') == LIFECYCLE_PHASE for group in groups):
        replacements = (('measured-phase', 'measurement-through-drain'),
                        ('Measured-phase', 'Measurement-through-drain'),
                        ('per-run measured totals', 'per-run measurement-through-drain totals'),
                        ('正式测量阶段', '正式测量与上传排空阶段'),
                        ('各轮正式测量总量', '各轮测量与排空总量'))
        for old, new in replacements:
            chart['note'] = chart.get('note', '').replace(old, new)
        chart['note'] = ('统计窗口：正式测量开始至上传排空结束，不含预热。' if lang == 'zh' else
                         'Traffic window: measurement start through upload-drain end, excluding warmup. ') + chart.get('note', '')
    return chart


def traffic_display_charts(chart, scenarios, lang):
    """Compare total network traffic; show SDK body channels only for SDK cases."""
    def tr(en, zh):
        return zh if lang == 'zh' else en

    uid = {**chart, 'title': tr('Host interface background observations', '宿主网卡背景观测') if chart.get('host_network') else tr('Total network traffic across cases', '各用例总网络流量对比'),
           'series': chart['series'][:1]}
    sdk_indices = [index for index, scenario in enumerate(scenarios)
                   if str(scenario).startswith('sdk_')]
    if not sdk_indices:
        return [uid]
    sdk = {**chart, 'title': tr('SDK HTTP body traffic', 'SDK HTTP 正文流量'),
           'labels': [chart['labels'][index] for index in sdk_indices],
           'series': [{**series,
                       'values': [series['values'][index] for index in sdk_indices],
                       'partial': [series.get('partial', [False] * len(chart['labels']))[index]
                                   for index in sdk_indices]}
                      for series in chart['series'][1:]],
           'note': chart['note'] + ' ' + tr(
               'SDK-off baselines are omitted from this SDK-channel chart; their raw evidence remains in the table.',
               'SDK 关闭的基线不参与 SDK 通道图；其原始证据仍保留在表格中。')}
    return [uid, sdk]


def sdk_body_metric(model, case_id):
    """Project the shared aggregate, without summing channel or group medians."""
    phase = LIFECYCLE_PHASE if 'lifecycle_windows' in model else 'measured'
    windows = [window for window in model.get('lifecycle_windows', model.get('windows', []))
               if window.get('phase') == phase and window.get('case_id') == case_id]
    window = windows[0] if len(windows) == 1 else {}
    aggregate = window.get('aggregate', {})
    return {'value': aggregate.get('observed_total_bytes'),
            'status': aggregate.get('status', 'unavailable'), 'unit': 'bytes',
            'phase': phase, 'scope': 'sdk_transport_body_bytes_caller_process',
            'collector': window.get('source'),
            'availability_reason': ('No unambiguous SDK body-byte observation' if not window else
                                    '; '.join(aggregate.get('missing_components', [])) or window.get('error'))}


def aggregate_traffic_repetitions(rows, deltas, groups):
    """Use the report's configuration groups, after validating each run's pair.

    Totals are per-run medians, never sums across repetitions. A median containing
    partial observations is a lower bound for the observed subset. Missing runs
    stay missing, and every metric retains its own observation count and range.
    """
    by_run = {}
    for row, delta in zip(rows, deltas):
        by_run.setdefault(row['run_id'], []).append((row, delta))
    result, grouped_deltas, consumed = [], [], set()
    for group in groups:
        identifiers = group['run_ids']
        members = [entry for identifier in identifiers for entry in by_run.get(identifier, [])]
        # Legacy multi-scenario runs cannot be reduced to a run-level case.
        if not members or any(len(by_run.get(identifier, [])) > 1 for identifier in identifiers):
            continue
        if any(row['scenario'] != group['scenario'] for row, _ in members):
            continue
        metric_inputs, series = {}, {}
        for key in ('uid', 'rum', 'log', 'replay', 'sdk_http_body'):
            metrics = [row['metrics'].get(key, {}) for row, _ in members]
            scopes = {metric.get('scope', 'sdk_transport_body_bytes_caller_process' if key != 'uid' else None)
                      for metric in metrics if number(metric.get('value'))}
            phases = {metric.get('phase', 'measured') for metric in metrics}
            compatible = (len(scopes) == 1 and None not in scopes and len(phases) == 1
                          and len({metric.get('collector') for metric in metrics}) == 1
                          and len({metric.get('byte_layer') for metric in metrics}) == 1
                          and all(metric.get('unit', 'bytes') == 'bytes'
                                  and metric.get('phase', 'measured') in ('measured', LIFECYCLE_PHASE) for metric in metrics))
            observed = [metric for metric in metrics if number(metric.get('value'))
                        and metric.get('status') in ('complete', 'partial')] if compatible else []
            series[key] = [metric['value'] for metric in observed]
            metric_inputs[key] = (observed, next(iter(scopes)) if len(scopes) == 1 else None, compatible,
                                  next(iter(phases)) if len(phases) == 1 else None)
        # Do not subtract the two group medians: that can yield a different delta.
        series['delta'] = [delta for _, delta in members if delta is not None] if metric_inputs['uid'][2] else []
        statistics = repeated_metrics(series)
        metrics = {}
        for key, (observed, scope, compatible, phase) in metric_inputs.items():
            stats = statistics[key]
            partial = sum(metric['status'] == 'partial' for metric in observed)
            reasons = sorted({row['metrics'].get(key, {}).get('availability_reason') or row['metrics'].get(key, {}).get('reason')
                              for row, _ in members} - {None, ''})
            metrics[key] = {'value': stats['median'], 'unit': 'bytes', 'phase': phase, 'scope': scope,
                            'status': 'unavailable' if not observed else 'partial' if partial else 'complete',
                            'statistics': stats, 'expected_repetitions': len(identifiers),
                            'partial_repetitions': partial,
                            'availability_reason': '; '.join(reasons) if observed and partial else None if observed else '; '.join(reasons) or (
                                'No compatible observed totals' if compatible else 'Missing or incompatible traffic scope, unit or phase')}
            if observed and observed[0].get('collector'):
                metrics[key]['collector'] = observed[0]['collector']
                metrics[key]['byte_layer'] = observed[0].get('byte_layer')
                metrics[key]['window_observations'] = [
                    {'run_id': row['run_id'], **{field: row['metrics'][key].get(field) for field in
                     ('coverage_ms', 'boundary_offsets_ms', 'observed_start_ms', 'observed_end_ms', 'missing_tail_ms', 'kernel_dropped_packets')}}
                    for row, _ in members if row['metrics'].get(key, {}).get('status') in ('complete', 'partial')
                    and number(row['metrics'][key].get('coverage_ms'))]
        delta_stats = statistics['delta']
        rates = {}
        for key in ('avg', 'max'):
            values = [row.get('network_rate', {}).get(key) for row, _ in members]
            stats = repeated_metrics({key: [value for value in values if number(value) and value >= 0]
                                      if metric_inputs['uid'][2] else []})[key]
            rates[key] = stats['median']
            rates[key + '_statistics'] = stats
        result.append({'label': group['label'], 'case_id': group['group_id'], 'scenario': group['scenario'],
                       'run_ids': identifiers, 'state': 'repeated', 'metrics': metrics,
                       'network_rate': rates,
                       'expected_repetitions': len(identifiers), 'delta_statistics': delta_stats})
        grouped_deltas.append(delta_stats['median'])
        consumed.update(identifiers)
    for row, delta in zip(rows, deltas):
        if row['run_id'] not in consumed:
            result.append(row)
            grouped_deltas.append(delta)
    return result, grouped_deltas


def matrix_traffic_presentation(records, lang, case_order=None, case_labels=None, baseline_pairs=None,
                                repetition_groups=None):
    """Project completed cases into one chart while retaining observed table cells."""
    if lang not in ('en', 'zh'):
        raise ValueError('Language must be en or zh')
    if not records:
        return None

    def tr(en, zh):
        return zh if lang == 'zh' else en

    case_order = case_order or {}
    case_labels = case_labels or {}
    baseline_pairs = baseline_pairs or {}

    def label(scenario, rate, replay_enabled, case_id):
        scenario_name = {'baseline': tr('Baseline', '基线'),
                         'sdk_light': tr('Light', '轻负载'),
                         'sdk_medium': tr('Medium', '中负载')}.get(scenario, str(scenario or tr('Unknown', '未知')))
        rate_label = f'{rate:g} sample/s' if number(rate) else ''
        replay_label = (tr('Replay on', 'Replay 开启') if replay_enabled else tr('Replay off', 'Replay 关闭')) if isinstance(replay_enabled, bool) else ''
        lines = [scenario_name, ' · '.join(part for part in (rate_label, replay_label) if part), str(case_id)]
        return '\n'.join(part for part in lines if part)

    rows = []
    for record in records:
        model = record.get('model') or {}
        groups = [group for group in traffic_groups(model) if group.get('case_id') is not None]
        if not groups:
            groups = [{'scenario': record.get('scenario'), 'case_id': None, 'metrics': {}}]
        for group in groups:
            case_id = record.get('matrix_case_id') or group.get('case_id') or record['run_id']
            if len(groups) > 1:
                case_id = str(case_id) + ' · ' + str(group.get('case_id') or group.get('label'))
            scenario = group.get('scenario') or record.get('scenario')
            short_label = case_labels.get(record['run_id']) if len(groups) == 1 else None
            rows.append({'label': short_label or label(scenario,
                                         record.get('load_rate_per_second'), record.get('replay_enabled'), case_id),
                         'case_id': case_id, 'scenario': scenario, 'run_id': record['run_id'], 'state': 'observed',
                         'upload_status': (record.get('upload_settlement') or {}).get('status'),
                         'matrix_order': case_order.get(record['run_id'], record.get('matrix_order')),
                         'network_rate': group.get('network_rate', group.get('uid_rate', {})),
                         'metrics': {**(group.get('metrics') or {}), 'uid': total_metric(group.get('metrics') or {}),
                                     'sdk_http_body': sdk_body_metric(model, group.get('case_id'))}})
    if not rows:
        return None
    rows.sort(key=lambda row: row['matrix_order'] if isinstance(row['matrix_order'], int) else float('inf'))

    # Use the report's validated pair, never the adjacent bar or a guessed baseline.
    # A multi-scenario legacy run cannot supply an unambiguous run-level UID pair.
    by_run = {}
    for row in rows:
        by_run.setdefault(row['run_id'], []).append(row)
    deltas = []
    for row in rows:
        pair = baseline_pairs.get(row['run_id']) or {}
        references = by_run.get(pair.get('baseline_run_id'), [])
        delta = None
        if (str(row['scenario']).startswith('sdk_') and pair.get('eligible') is True
                and len(by_run[row['run_id']]) == 1 and len(references) == 1
                and references[0]['scenario'] == 'baseline'):
            current = row['metrics'].get('uid', {})
            reference = references[0]['metrics'].get('uid', {})
            if (current.get('status') == reference.get('status') == 'complete'
                    and current.get('scope') != 'host_physical_interfaces'
                    and current.get('scope') is not None and current.get('scope') == reference.get('scope')
                    and current.get('unit', 'bytes') == reference.get('unit', 'bytes') == 'bytes'
                    and current.get('phase', 'measured') == reference.get('phase', 'measured')
                    and current.get('phase', 'measured') in ('measured', LIFECYCLE_PHASE)
                    and current.get('collector') == reference.get('collector')
                    and current.get('byte_layer') == reference.get('byte_layer')
                    and number(current.get('value')) and number(reference.get('value'))):
                delta = current['value'] - reference['value']
        deltas.append(delta)

    if repetition_groups is not None:
        rows, deltas = aggregate_traffic_repetitions(rows, deltas, repetition_groups)

    host_rows = [row['metrics']['uid'].get('scope') == 'host_physical_interfaces' for row in rows]
    host_note = tr('Host physical-interface observations exclude loopback and are not the total traffic of this app. No baseline delta is shown for this scope; SDK HTTP body bytes remain independently measured.',
                   '宿主机物理网卡观测不包含回环请求，不是本应用总流量；该范围不展示基线差值。SDK HTTP 正文字节仍按独立观测展示。')
    network_label = (traffic_scope_label({'scope': 'host_physical_interfaces'}, lang) if all(host_rows)
                     else tr('Network observation (see scope)', '网络观测（详见范围）') if any(host_rows)
                     else tr('Total network', '总网络流量'))
    definitions = (('uid', network_label, '#64748b'), ('rum', 'RUM', '#0891b2'),
                   ('log', 'Log', '#059669'), ('replay', 'Replay', '#7c3aed'))
    chart = {'title': tr('Matrix traffic evidence: completed cases',
                         '矩阵流量证据：本次测试用例'),
             'labels': [row['label'] for row in rows], 'unit': 'bytes',
             'note': traffic_scope_note(lang) + ' ' + tr('All bars use the left byte axis and measured-phase TX + RX. Total network Δ vs baseline is this SDK case’s total minus its validated paired baseline total; negative differences are retained. Missing pairs or incomplete total network observations give N/A. Total network covers the recorded network scope; SDK channels cover HTTP bodies, so their totals are not an accounting equality. SDK channels and total network deltas are shown only for SDK cases. ≥ marks a known subtotal; N/A is unavailable, never zero.',
                        '所有柱形统一使用左侧字节刻度，均为正式测量阶段发送 + 接收。总网络流量基线差值 = 当前 SDK 用例总量 − 已验证配对的 baseline 总量，保留负值；缺少有效配对或总网络流量观测不完整时为 N/A。总网络流量取决于实际采集范围，SDK 通道仅统计 HTTP 正文，两者不能相加作等式核对。SDK 通道和差值柱仅展示 SDK 用例。≥ 表示已知部分；N/A 表示不可用，不代表零。'),
             'series': [{'label': name, 'color': color,
                         'values': [row['metrics'].get(key, {}).get('value') for row in rows],
                         'partial': [row['metrics'].get(key, {}).get('status') == 'partial' for row in rows]}
                        for key, name, color in definitions]}
    if any(row['state'] == 'repeated' for row in rows):
        counts = '; '.join(row['label'] + ': ' + str(row['expected_repetitions']) + tr(' runs', ' 轮')
                           for row in rows if row['state'] == 'repeated')
        chart['title'] = tr('Traffic by configuration: median across runs', '配置流量对比：各轮中位数')
        chart['note'] = counts + '. ' + tr(
            'Bars show medians of per-run measured totals, not sums across runs. Δ is the median of valid per-run paired differences. Evidence lists each metric’s observed n / expected runs and min–max; missing observations are excluded, and ≥ marks medians containing partial subtotals. ',
            '柱形为各轮正式测量总量的中位数，不累加多轮流量；Δ 为各轮有效配对差值的中位数。数据证据列出每项指标的有效 n / 总轮数及最小—最大值；缺失观测不计入，含部分观测的中位数标记为 ≥。') + chart['note']

    def cell(metric, *, exact=False):
        value = metric.get('value')
        label = (('≥ ' if metric.get('status') == 'partial' else '')
                + (f'{value:,} B' if exact else traffic_byte_label(value))) if number(value) else 'N/A'
        missing_or_partial = not number(value) or metric.get('status') == 'partial'
        reason = metric.get('availability_reason') if missing_or_partial else None
        reason = reason or (metric.get('reason') if missing_or_partial else None)
        if reason == 'No completed upload in this window; transferred bytes are unknown':
            reason = tr(reason, '此窗口无上传完成记录，传输字节数未知；请查看排空阶段及全程数据')
        elif reason == 'No completed upload in measured phase; completed uploads are recorded in drain':
            reason = tr(reason, '测量阶段未发生已完成上传；上传数据已记录在下方 SDK 分阶段流量的排空阶段。')
        windows = metric.get('window_observations', [metric] if metric.get('boundary_offsets_ms') else [])
        timing = '; '.join(tr('observed ', '观测 ') + f"{window['coverage_ms'] / 1000:.3f} s"
                           + tr(', boundary offsets ', '，起止偏移 ')
                           + '/'.join(f'{offset:.1f}' for offset in (window.get('boundary_offsets_ms') or [])) + ' ms'
                           + (tr(', missing drain tail ', '，缺少排空尾部 ') + f"{window['missing_tail_ms']:.1f} ms"
                              if number(window.get('missing_tail_ms')) and window['missing_tail_ms'] > 0 else '')
                           for window in windows)
        return (label + repetition_detail(metric.get('statistics'), metric.get('expected_repetitions'), exact)
                + ('; ' + reason if reason else '') + ('; ' + timing if timing else ''))

    def repetition_detail(stats, expected, exact):
        if stats is None:
            return ''
        count = f"; n={stats['count']}/{expected}"
        if stats['count'] == 0:
            return count
        format_value = (lambda value: f'{value:,} B') if exact else traffic_byte_label
        return count + '; ' + format_value(stats['min']) + ' … ' + format_value(stats['max'])

    def table_rows(*, exact=False):
        result = [[row['label'].replace('\n', ' / '),
                   (tr('Median across runs', '各轮中位数') if row['state'] == 'repeated' else tr('Observed', '已观测'))
                   + '; ' + traffic_scope_label(row['metrics']['uid'], lang)
                   + (tr('; measurement + drain', '；正式测量 + 上传排空')
                      if row['metrics']['uid'].get('phase') == LIFECYCLE_PHASE else tr('; measured only', '；仅正式测量'))
                   + (tr('; upload settlement: ', '；上传排空：') + str(row['upload_status']) if row.get('upload_status') else ''),
                   *(cell(row['metrics'].get(key, {}), exact=exact) for key, _, _ in definitions)] for row in rows]
        for index, cells in enumerate(result):
            delta = deltas[index]
            label = 'N/A' if delta is None else (f'{delta:+,} B' if exact else
                    ('+' if delta >= 0 else '') + traffic_byte_label(delta))
            if str(rows[index]['scenario']).startswith('sdk_'):
                label += repetition_detail(rows[index].get('delta_statistics'), rows[index].get('expected_repetitions'), exact)
                if host_rows[index]:
                    label += '; ' + host_note
            cells.insert(3, label)
        return result
    display_series = []
    for index, series in enumerate(chart['series']):
        omitted = [index > 0 and not str(row['scenario']).startswith('sdk_') for row in rows]
        display_series.append({**series,
                               'values': [None if omitted[position] else value
                                          for position, value in enumerate(series['values'])],
                               'partial': [False if omitted[position] else partial
                                           for position, partial in enumerate(series['partial'])],
                               'not_applicable': omitted})
    delta_label = tr('Total network Δ vs baseline', '总网络流量基线差值')
    if not all(host_rows):
        display_series.insert(1, {'label': delta_label, 'color': '#ea580c', 'values': deltas,
                                  'signed': True,
                                  'not_applicable': [host_rows[index] or not str(row['scenario']).startswith('sdk_')
                                                     for index, row in enumerate(rows)]})
    display_chart = {**chart,
                     'title': tr('Total network and SDK HTTP body traffic', '总网络流量与 SDK HTTP 正文流量'),
                     'axis_label': tr('Traffic · shared left axis', '流量 · 统一左轴'),
                     'series': display_series}
    if any(row['state'] == 'repeated' for row in rows):
        scopes = list(dict.fromkeys(traffic_scope_label(row['metrics']['uid'], lang) for row in rows))
        display_chart['note'] = counts + tr('. ', '。') + tr(
            'Medians of per-run measured totals; Δ is the median of validated paired differences. Total network scope: ',
            '柱形为各轮正式测量总量的中位数；Δ 先逐轮配对计算，再取中位数。总网络范围：') + ' / '.join(scopes) + tr(
            '. RUM/Log/Replay cover SDK HTTP bodies, a different scope. Counts, ranges and missing/partial observations are in traffic evidence.',
            '；RUM / Log / Replay 为 SDK HTTP 正文，两者口径不同。有效轮数、范围及缺失 / 部分观测详见流量数据证据。')
    if any(host_rows):
        chart['note'] += ' ' + host_note
        display_chart['title'] = tr('Host interface observations and SDK HTTP bodies — different scopes',
                                    '宿主网卡观测与 SDK HTTP 正文（不同范围）')
        display_chart['note'] += ' ' + host_note
    if all(host_rows):
        chart['note'] = host_note + ' ' + tr('All values are measured-phase TX + RX. Repeated runs use per-run medians; observation counts and ranges remain in the evidence.',
                                            '所有值均为正式测量阶段的发送 + 接收，多轮时展示各轮中位数；有效轮数及范围保留在数据证据中。')
        display_chart['note'] = chart['note']
    if any(row['metrics']['uid'].get('collector') == 'macos_nettop_pid_v1' for row in rows):
        sampled_note = process_sampling_note(lang)
        chart['note'] += ' ' + sampled_note
        display_chart['note'] += ' ' + sampled_note
    apply_traffic_span(chart, rows, lang)
    apply_traffic_span(display_chart, rows, lang)
    view = {'chart': chart, 'display_chart': display_chart, 'cases': rows,
            'headers': [tr('Case', '用例'), tr('State', '状态'), network_label, delta_label, 'RUM', 'Log', 'Replay'],
            'rows': table_rows(), 'exact_rows': table_rows(exact=True)}
    view.update(network_summary_presentation(rows, deltas, lang))
    return view


def network_summary_presentation(rows, deltas, lang):
    """Share the combined traffic overview and bandwidth across report formats."""
    def tr(en, zh):
        return zh if lang == 'zh' else en

    deltas = [delta if row['metrics']['uid'].get('scope') in ('process', 'application_uid') else None
              for row, delta in zip(rows, deltas)]
    totals, averages, peaks, partial, cells, exact_cells = [], [], [], [], [], []
    scopes = []
    for row, delta in zip(rows, deltas):
        metric = row['metrics']['uid']
        usable_scope = metric.get('scope') in ('process', 'application_uid')
        scopes.append(traffic_scope_label(metric, lang) if usable_scope else
                      tr('App traffic unavailable', '应用流量不可用'))
        value = metric.get('value') if usable_scope else None
        rate = row.get('network_rate', {}) if usable_scope else {}
        total_statistics = metric.get('statistics') if usable_scope else None
        totals.append(value)
        averages.append(rate.get('avg'))
        peaks.append(rate.get('max'))
        partial.append(metric.get('status') == 'partial' and number(value))

        def cell(value, stats=None, *, rate=False, prefix='', exact=False):
            format_value = (lambda value: f'{value:,} B' + ('/s' if rate else '')) if exact else (lambda value: traffic_byte_label(value, rate))
            result = prefix + format_value(value) if number(value) else 'N/A'
            if stats is not None:
                result += f"; n={stats['count']}/{row.get('expected_repetitions', stats['count'])}"
                if stats['count']:
                    result += '; ' + format_value(stats['min']) + ' … ' + format_value(stats['max'])
            return result

        cells.append([row['label'].replace('\n', ' / '),
                      cell(value, total_statistics, prefix='≥ ' if partial[-1] else ''),
                      cell(delta, row.get('delta_statistics'), prefix='+' if number(delta) and delta >= 0 else ''),
                      cell(rate.get('avg'), rate.get('avg_statistics'), rate=True),
                      cell(rate.get('max'), rate.get('max_statistics'), rate=True)])
        exact_cells.append([row['label'].replace('\n', ' / '),
                            cell(value, total_statistics, prefix='≥ ' if partial[-1] else '', exact=True),
                            cell(delta, row.get('delta_statistics'), prefix='+' if number(delta) and delta >= 0 else '', exact=True),
                            cell(rate.get('avg'), rate.get('avg_statistics'), rate=True, exact=True),
                            cell(rate.get('max'), rate.get('max_statistics'), rate=True, exact=True)])
        for key in ('rum', 'log', 'replay'):
            channel = row['metrics'].get(key, {})
            if str(row['scenario']).startswith('sdk_'):
                prefix = '≥ ' if channel.get('status') == 'partial' else ''
                cells[-1].append(cell(channel.get('value'), channel.get('statistics'), prefix=prefix))
                exact_cells[-1].append(cell(channel.get('value'), channel.get('statistics'), prefix=prefix, exact=True))
            else:
                cells[-1].append(tr('Not applicable', '不适用'))
                exact_cells[-1].append(tr('Not applicable', '不适用'))
    scope_note = tr('Scope: ', '统计范围：') + ' / '.join(dict.fromkeys(scopes)) + tr(
        '. TX + RX; warmup excluded. N/A means unavailable; ≥ marks partial totals.',
        '。发送 + 接收，不含预热；N/A 表示不可用，≥ 表示部分总量。')
    if any(row['metrics']['uid'].get('collector') == 'ios_rvi_pktap_v1' for row in rows):
        scope_note += tr(
            ' RVI counts IP packet lengths attributed to the launched App PID on physical interfaces: IP/TCP/UDP/TLS overhead, ACKs and observed retransmissions are included; link/radio overhead and delegated or unattributed traffic are excluded. Peaks use complete, fixed 1-second windows. This byte layer differs from simulator nettop counters; do not compare across collectors.',
            ' RVI 按启动 App 的 PID 统计物理网卡 IP 包长度，含 IP/TCP/UDP/TLS 开销、ACK 和已观测重传；不含链路/无线开销及委托进程或无法归属的流量。峰值使用完整固定 1 秒窗口。此字节口径与模拟器 nettop 不同，不跨采集器比较。')
    repeated_note = tr(' Repeated runs show per-run medians; Δ is calculated from valid pairs before aggregation.',
                       ' 多轮展示各轮中位数；Δ 先按有效配对计算，再取中位数。') if any(row['state'] == 'repeated' for row in rows) else ''
    channel_note = tr(
        ' RUM/Log/Replay are SDK HTTP body bytes, a different scope from total application traffic; these are not an accounting equality. SDK channels are shown only for SDK cases.',
        ' RUM / Log / Replay 为 SDK HTTP 正文，与应用总流量口径不同，两者不能按等式核对；SDK 通道仅展示 SDK 用例。')
    total_chart = {'title': tr('Total network and SDK HTTP body traffic', '总网络流量与 SDK HTTP 正文流量'),
                   'labels': [row['label'] for row in rows], 'unit': 'bytes',
                   'axis_label': tr('Traffic · shared left axis', '流量 · 统一左轴'),
                   'note': scope_note + repeated_note + channel_note,
                   'series': [{'label': tr('Total network', '总网络流量'), 'color': '#64748b',
                               'values': totals, 'partial': partial},
                              {'label': tr('Total network Δ vs baseline', '总网络流量基线差值'), 'color': '#ea580c',
                               'values': deltas, 'signed': True,
                               'not_applicable': [not str(row['scenario']).startswith('sdk_') for row in rows]}]}
    for key, label, color in (('rum', 'RUM', '#0891b2'), ('log', 'Log', '#059669'), ('replay', 'Replay', '#7c3aed')):
        omitted = [not str(row['scenario']).startswith('sdk_') for row in rows]
        total_chart['series'].append({
            'label': label, 'color': color,
            'values': [None if omitted[index] else row['metrics'].get(key, {}).get('value')
                       for index, row in enumerate(rows)],
            'partial': [not omitted[index] and row['metrics'].get(key, {}).get('status') == 'partial'
                        for index, row in enumerate(rows)],
            'not_applicable': omitted})
    apply_traffic_span(total_chart, rows, lang)
    bandwidth_chart = {'title': tr('Network bandwidth comparison', '网络带宽对比'),
                       'labels': [label + (' *' if incomplete else '')
                                  for label, incomplete in zip(total_chart['labels'], partial)], 'unit': 'B/s',
                       'note': scope_note + repeated_note + tr(
                           ' Means are duration-weighted; peaks are sampled interval rates. * marks partial coverage.',
                           ' 平均带宽按观测时长加权，峰值为采样区间速率；* 表示覆盖不完整。'),
                       'series': [{'label': tr('Average bandwidth', '平均带宽'), 'color': '#0891b2', 'values': averages},
                                  {'label': tr('Peak bandwidth', '峰值带宽'), 'color': '#be123c', 'values': peaks}]}
    apply_traffic_span(bandwidth_chart, rows, lang)
    return {'network_chart': total_chart, 'bandwidth_chart': bandwidth_chart,
            'network_headers': [tr('Case', '用例'), tr('Total network', '总网络流量'),
                                tr('Δ vs baseline', '相对基线增量'), tr('Average bandwidth', '平均带宽'),
                                tr('Peak bandwidth', '峰值带宽'), 'RUM', 'Log', 'Replay'],
            'network_rows': cells, 'network_exact_rows': exact_cells}


def uid_network_chart(model, lang):
    groups = [group for group in traffic_groups(model) if group.get('case_id') is not None]
    host_network = any(total_metric(group['metrics']).get('scope') == 'host_physical_interfaces' for group in groups)
    chart = {'title': ('宿主机物理网卡流速（不含回环）' if lang == 'zh' else 'Host physical-interface rates (excludes loopback)') if host_network else '场景总网络流速' if lang == 'zh' else 'Scenario Total Network Rates',
            'labels': [group['label'] for group in groups], 'unit': 'B/s',
            'note': traffic_scope_note(lang) + ' ' + ('仅展示本次运行实际执行的场景。正式测量阶段的总网络收发流速；均值按有效采样时长加权，峰值为采样区间峰值。预热不计入，缺失数据为 N/A。'
                     if lang == 'zh' else 'Only cases executed in this run are shown. Measured-phase total network TX + RX rates. Means are weighted by valid sampling duration; peaks are sampling-interval peaks. Warmup is excluded; missing observations are N/A.'),
            'series': [{'label': label, 'color': color,
                        'values': [group.get('network_rate', group.get('uid_rate', {})).get(key) for group in groups]}
                       for key, label, color in (
                           ('avg', ('宿主网卡平均流速' if lang == 'zh' else 'Host interface avg') if host_network else '总网络平均流速' if lang == 'zh' else 'Total network avg', '#0891b2'),
                           ('max', ('宿主网卡流速峰值' if lang == 'zh' else 'Host interface max') if host_network else '总网络流速峰值' if lang == 'zh' else 'Total network max', '#be123c'))]}
    return apply_traffic_span(chart, groups, lang)


def comparison_charts(model, lang):
    """One SDK total and average per measured SDK case; repeats stay independent."""
    def tr(en, zh):
        return zh if lang == 'zh' else en
    sdk_case_ids = {group.get('case_id') for group in traffic_groups(model)
                    if str(group.get('scenario')).startswith('sdk_') and group.get('case_id') is not None}
    phase = LIFECYCLE_PHASE if 'lifecycle_windows' in model else 'measured'
    windows = [window for window in model.get('lifecycle_windows', model['windows'])
               if window.get('phase') == phase and window.get('case_id') in sdk_case_ids]
    labels, aggregates = [], []
    for window in windows:
        case = str(window['case_id'])
        if window.get('repetition') is not None:
            case += ' [r' + str(window['repetition']) + ']'
        if window['aggregate']['status'] == 'partial':
            case += ' *'
        labels.append(case)
        aggregates.append(window['aggregate'])
    note = tr(
        'Measured phase only. SDK traffic combines observed sent and received HTTP body bytes across all channels. * means a known subtotal: missing bytes are not treated as zero. N/A means no usable observation. Repetitions remain separate.',
        '仅统计各场景正式测量阶段。SDK 流量合并所有通道已观测到的发送和接收正文。* 表示数据不完整、仅为已知部分，缺失字节不按零计算；N/A 表示无有效观测。各次重复运行分别展示。')
    charts = []
    if phase == LIFECYCLE_PHASE:
        note = note.replace('Measured phase only.', 'Measurement start through upload-drain end; warmup excluded.').replace('仅统计各场景正式测量阶段。', '统计正式测量开始至上传排空结束，不含预热。')
    for key, unit, title in (
            ('observed_total_bytes', 'bytes', tr('SDK traffic by test scenario', '各测试场景 SDK 流量总量')),
            ('observed_average_bytes_per_second', 'B/s', tr('Average SDK traffic rate by test scenario', '各测试场景 SDK 平均流速'))):
        detail = tr('Average rate = observed traffic / window duration; attributed at completion, not instantaneous speed.', '平均流速 = 已观测流量 ÷ 测量时长；按请求完成时刻归属，不代表瞬时流速。') if unit == 'B/s' else tr('Totals are attributed at request completion and depend on the recorded window duration.', '总量按请求完成时刻归属，受记录的测量窗口时长影响。')
        if phase == LIFECYCLE_PHASE:
            detail = detail.replace('测量时长', '测量与排空窗口时长').replace('测量窗口时长', '测量与排空窗口时长')
        charts.append({'title': title, 'labels': labels, 'unit': unit, 'note': note + ' ' + detail,
                       'series': [{'label': tr('Observed SDK traffic (TX + RX)', 'SDK 已观测流量（收 + 发）')
                                   if unit == 'bytes' else tr('Observed average rate', 'SDK 已观测平均流速'),
                                   'color': '#0891b2' if unit == 'bytes' else '#2563eb',
                                   'values': [aggregate[key] for aggregate in aggregates]}]})
    return charts


def aggregate_presentation(window, lang):
    def tr(en, zh):
        return zh if lang == 'zh' else en
    def quantity(value, rate=False):
        if not number(value):
            return 'N/A'
        return traffic_byte_label(value, rate)
    aggregate = window['aggregate']
    prefix = '≥ ' if aggregate['status'] == 'partial' else ''
    status = {'partial': tr('Partial observation; known subtotal', '数据不完整，仅为已知部分'),
              'complete': tr('Complete byte observations', '字节观测完整'),
              'unavailable': tr('No usable SDK body-byte observations', '无有效 SDK 正文字节观测')}[aggregate['status']]
    duration = aggregate['duration_ms']
    return {'total_label': tr('SDK traffic total', 'SDK 流量总量'),
            'total': prefix + quantity(aggregate['observed_total_bytes']),
            'rate_label': tr('Average SDK traffic rate', 'SDK 平均流速'),
            'rate': (prefix if number(aggregate['observed_average_bytes_per_second']) else '') + quantity(aggregate['observed_average_bytes_per_second'], True),
            'duration_label': tr('Observation duration', '统计时长'),
            'duration': f'{duration / 1000:,.2f} s' if number(duration) else 'N/A',
            'status': status}


def render_overview(model, lang):
    if not model['windows']:
        return ''
    view = aggregate_presentation(model['windows'][0], lang)
    title = '测试全程 SDK 流量' if lang == 'zh' else 'SDK traffic over the full test'
    note = ('统计诊断开启至停止的整个测试窗口，包含初始化、预热及收尾。总量 = 各通道已观测发送 + 接收；平均流速 = 总量 ÷ 统计时长。仅统计 SDK HTTP 正文，不含 HTTP 头及 TLS/TCP 开销。'
            if lang == 'zh' else 'Entire diagnostic observation window, including setup, warmup and finalization. Total = observed sent + received bytes across all channels; average rate = total / duration. SDK HTTP bodies only; excludes headers and TLS/TCP overhead.')
    cards = ''.join('<div class="metric-card"><div class="metric-label">' + escape(view[key + '_label'])
                    + '</div><div class="metric-value">' + escape(view[key]) + '</div></div>'
                    for key in ('total', 'rate', 'duration'))
    return ('<section class="sdk-traffic-overview"><h3>' + escape(title) + '</h3><p>' + escape(note)
            + '</p><div class="metric-grid">' + cards + '</div><p class="data-note">'
            + escape(view['status']) + '</p></section>')


def presentation(model, lang):
    def tr(en, zh):
        return zh if lang == 'zh' else en
    def fmt(value):
        return f'{value:,.2f}' if number(value) else 'N/A'
    note = tr(
        'Caller-process SDK HTTP bodies only; excludes workload requests, headers and TLS/TCP overhead. Bytes are attributed at completion; B/s is a window average, not a peak. Whole session includes setup, warmup and drain; phase windows remain separate and may include earlier in-flight uploads or cached data. Missing observations are N/A. Inspect sdk-diagnostics/events.jsonl for byte_source and byte_availability. Incomplete sessions retain observed counters but cannot establish complete traffic. Collector overhead is included. Transport success does not prove ingestion.',
        '仅统计当前进程 SDK HTTP 正文，不包含业务请求、头部和 TLS/TCP 开销。字节归入完成时刻；B/s 是窗口均值，不是峰值。整段会话包含初始化、预热和收尾；各阶段独立展示，可能包含此前在途上传或缓存数据。缺失观测显示 N/A。字节来源和可用性详见 sdk-diagnostics/events.jsonl 的 byte_source、byte_availability。不完整会话保留已观测计数，但不能证明完整流量。结果包含采集器开销。传输成功不证明服务端入库。')
    if model.get('identity', {}).get('framework') == 'cocos':
        note += tr(' Replay here is observed SDK transport body traffic; the separate Cocos capture metric replay_upload_bytes remains N/A.',
                   '此处 Replay 是已观测的 SDK 传输正文字节；另一项 Cocos 采集指标 replay_upload_bytes 仍为 N/A。')
    if model.get('collector_source'):
        note += tr(' Collector: ', ' 采集器：') + str(model['collector_source'])
        if model.get('collector_version'):
            note += ' ' + str(model['collector_version'])
        note += '.'
    windows = []
    for window in model['windows']:
        rows, reasons = [], {}
        for row in window['rows']:
            cells = [row['channel']]
            for direction in ('tx', 'rx'):
                metric = row[direction]
                cells.append(fmt(metric['value']) + ' B / ' + fmt(metric['average_bytes_per_second']) + ' B/s')
                if metric['availability_reason']:
                    reasons.setdefault(metric['availability_reason'], []).append(row['channel'] + ' ' + direction.upper())
            cells += [fmt(row['completed_attempts']), fmt(row['tx']['sample_count']) + ' / ' + fmt(row['rx']['sample_count'])]
            rows.append(cells)
        label = tr('Whole session', '整段会话') if window['label'] == 'whole_session' else window['label']
        status = f"{window['state']}; duration_ms={fmt(window['duration_ms'])}; incomplete={window['incomplete']}; in_flight={window['in_flight_uploads']}; omitted={window['omitted_records']}; error={window['error']}"
        aggregate = aggregate_presentation(window, lang)
        overview = ' | '.join([aggregate['total_label'] + ': ' + aggregate['total'],
                               aggregate['rate_label'] + ': ' + aggregate['rate'], aggregate['status']])
        windows.append({'label': label, 'status': status, 'overview': overview, 'rows': rows, 'reasons': '; '.join(reason + ': ' + ', '.join(channels) for reason, channels in reasons.items())})
    totals = traffic_totals_chart(model, lang)
    comparison_rows = []
    for index, label in enumerate(totals['labels']):
        cells = [label]
        for series in totals['series']:
            value = series['values'][index]
            cells.append(('≥ ' if series['partial'][index] else '') + fmt(value) + (' B' if number(value) else ''))
        comparison_rows.append(cells)
    return {'title': tr('SDK transport traffic', 'SDK 传输流量'), 'note': note,
            'comparison': {'title': totals['title'], 'note': totals['note'],
                           'headers': [tr('Scenario', '场景'), totals['series'][0]['label'], 'RUM', 'Log', 'Replay'], 'rows': comparison_rows},
            'headers': [tr('Channel', '通道'), tr('TX total / average', '发送总量 / 均值'), tr('RX total / average', '接收总量 / 均值'), tr('Completed attempts', '已完成请求'), tr('TX / RX samples', '发送 / 接收样本数')], 'windows': windows}


def render_html(model, lang):
    view = presentation(model, lang)
    detail_title = '收发方向与通道明细' if lang == 'zh' else 'Direction and channel details'
    output = ['<details class="sdk-traffic-details"><summary>' + detail_title + '</summary><h3>' + escape(view['title']) + '</h3><p>' + escape(view['note']) + '</p>']
    for window in view['windows']:
        output.append('<h4>' + escape(window['label']) + '</h4><p>' + escape(window['overview']) + '</p><p>' + escape(window['status']) + '</p><table><tr>' + ''.join('<th>' + escape(h) + '</th>' for h in view['headers']) + '</tr>')
        output.extend('<tr>' + ''.join('<td>' + escape(cell) + '</td>' for cell in row) + '</tr>' for row in window['rows'])
        output.append('</table><p>' + escape(window['reasons']) + '</p>')
    return ''.join(output) + '</details>'


def traffic_title(record, lang):
    identity = record.get('identity', {})
    native = {'android': 'Android', 'ios': 'iOS'}.get(identity.get('platform'), 'Unrecorded OS')
    target = ('Cocos / ' if identity.get('framework') == 'cocos' else '') + native
    case_id = record.get('matrix_case_id')
    run_label = (str(case_id) + ' · ' if case_id else '') + record['run_id']
    return target + (' SDK 传输流量：' if lang == 'zh' else ' SDK transport traffic: ') + run_label


def render_matrix_report(records, lang, case_order=None, *, part='all', case_labels=None, baseline_pairs=None,
                         repetition_groups=None):
    from report_assets.svg_charts import cocos_bar_layout, uses_cocos_bar_layout
    cocos = uses_cocos_bar_layout() or any(record.get('identity', {}).get('framework') == 'cocos'
                or record.get('identity', {}).get('raw_platform') == 'cocos'
                or record.get('identity', {}).get('platform') == 'cocos' for record in records)
    with cocos_bar_layout(cocos):
        return _render_matrix_report(records, lang, case_order, part=part, case_labels=case_labels,
                                     baseline_pairs=baseline_pairs,repetition_groups=repetition_groups)


def _render_matrix_report(records, lang, case_order=None, *, part='all', case_labels=None, baseline_pairs=None,
                         repetition_groups=None):
    """Show completed matrix cases together before their individual evidence."""
    from report_presentation import matrix_traffic_bar, sdk_traffic_bar
    view = matrix_traffic_presentation(records, lang, case_order, case_labels, baseline_pairs, repetition_groups)
    if view is None:
        return ''
    if part not in ('all', 'chart', 'table'):
        raise ValueError('part must be all, chart, or table')
    chart = view['network_chart']
    chart_html = matrix_traffic_bar(chart) + sdk_traffic_bar(view['bandwidth_chart'])
    table_html = ('<div class="scroll"><table><thead><tr>'
            + ''.join('<th>' + escape(header) + '</th>' for header in view['network_headers'])
            + '</tr></thead><tbody>'
            + ''.join('<tr>' + ''.join('<td title="' + escape(exact, quote=True) + '">' + escape(cell) + '</td>'
                                      for cell, exact in zip(row, exact_row)) + '</tr>'
                      for row, exact_row in zip(view['network_rows'], view['network_exact_rows']))
            + '</tbody></table></div>')
    table_html += ''.join('<p class="data-note">' + escape(record['run_id']) + ': '
                          + escape(record['unavailable_reason']) + '</p>' for record in records
                          if record.get('model') is None and record.get('unavailable_reason'))
    if part == 'chart':
        return chart_html.replace('<div class="chart-card',
                                  '<div id="sdk-traffic-matrix" class="chart-card', 1)
    heading = '<h3>' + escape(chart['title']) + '</h3>'
    if repetition_groups is not None:
        heading += '<p class="data-note">' + escape(chart['note']) + '</p>'
    if part == 'table':
        return '<div id="sdk-traffic-matrix-evidence">' + heading + table_html + '</div>'
    return ('<div id="sdk-traffic-matrix">' + heading
            + '<div class="chart-grid">' + chart_html + '</div>' + table_html + '</div>')


def render_report(record, lang, *, include_charts=True):
    """Present the same optional traffic evidence in single and matrix HTML."""
    return ('<div id="sdk-traffic-' + escape(record['run_id'], quote=True) + '">'
            + render_matrix_report([record], lang, part='all' if include_charts else 'table') + '</div>')
