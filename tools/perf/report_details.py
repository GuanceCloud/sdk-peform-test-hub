"""Small presentation adapters shared by single and repeated native reports."""
import html
from measurement_contract import finite, duration_metrics, duration_statistics

GAME_FIELDS = ('game_move_count', 'game_fire_count', 'game_hit_count', 'game_round_start_count', 'game_round_complete_count')
ADMISSION_COLUMNS = [
    ('sample_backpressure_count', 'Capacity rejected', 1), ('sample_expired_count', 'Expired input slots', 1),
    ('business_target_count', 'Planned business inputs', 1), ('business_attempted_count', 'Admitted business inputs', 1),
    ('business_completed_count', 'Completed business inputs (including HTTP)', 1),
    ('business_failed_count', 'Failed business inputs', 1), ('business_expired_count', 'Expired business inputs', 1),
    ('business_backpressure_count', 'Business capacity rejected', 1), ('business_phase_closed_count', 'Business inputs not reached before close', 1),
    ('business_late_count', 'Business inputs delayed over 250 ms', 1), ('business_delay_max_ms', 'Maximum business admission delay ms', 1),
    ('pressure_backpressure_count', 'Pressure capacity rejected', 1), ('pressure_expired_count', 'Expired pressure inputs', 1)]

EVENT_FIELDS = GAME_FIELDS + tuple(column[0] for column in ADMISSION_COLUMNS) + ('business_action_count', 'synthetic_action_count', 'synthetic_error_count', 'network_image_displayed_count', 'schedule_late_count', 'schedule_delay_max_ms',
                'log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count',
                'http_success_count', 'http_failure_count', 'http_response_body_bytes',
                'uploaded_count',
                'sample_target_count', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count', 'sample_not_started_count', 'sample_backpressure_count', 'sample_inflight_count', 'sample_inflight_peak', 'max_inflight_samples', 'issued_rate_per_second', 'completed_rate_per_second', 'production_duration_ms', 'inflight_tail_duration_ms')


def event_cache_evidence(rows):
    measured = sorted((r for r in rows if r.get('phase') == 'measured' and finite(r.get('elapsed_ms'))),
                      key=lambda r: r['elapsed_ms'])
    def boundary(row):
        return {'elapsed_ms': row.get('elapsed_ms'),
                'files': row.get('sdk_event_cache_files'),
                'availability': row.get('metric_availability', {}).get('disk_sdk_event_cache_bytes')}
    return {'metric': 'disk_sdk_event_cache_bytes', 'phase': 'measured',
            'storage_types': sorted({kind for row in measured
                for kind in (row.get('sdk_event_cache_files') or {}).get('storage_types', [])}),
            'first_measured_snapshot': boundary(measured[0]) if measured else None,
            'last_measured_snapshot': boundary(measured[-1]) if measured else None,
            'snapshot_atomic': False}


def observation_summary(rows):
    # Endpoints belong to the first/last measured samples, not the first/last
    # available value. Missing boundary observations must remain missing.
    rows = sorted((r for r in rows if r.get('phase') == 'measured' and finite(r.get('elapsed_ms'))),
                  key=lambda r: r['elapsed_ms'])
    def value(row, key):
        v = row.get(key)
        return v if finite(v) and v >= 0 else None
    result = {}
    for key in ('disk_run_dir_bytes', 'disk_usable_bytes', 'network_process_rx_bytes', 'network_process_tx_bytes'):
        result[key + '_start'] = value(rows[0], key) if rows else None
        result[key + '_end'] = value(rows[-1], key) if rows else None
    start, end = result['disk_run_dir_bytes_start'], result['disk_run_dir_bytes_end']
    result['disk_run_dir_bytes_growth'] = end - start if start is not None and end is not None else None
    result['disk_usable_bytes_min'] = min((r['disk_usable_bytes'] for r in rows
                                         if value(r, 'disk_usable_bytes') is not None), default=None)
    disk_rows = [r for r in rows if value(r, 'disk_run_dir_bytes') is not None]
    result['disk_sample_count'] = len(disk_rows)
    result['disk_observation_span_ms'] = disk_rows[-1]['elapsed_ms'] - disk_rows[0]['elapsed_ms'] if len(disk_rows) > 1 else None
    return result


def extra_metrics(event, resources, rows, platform, minimum_coverage=0):
    result = {key + '_max': value['max'] if value['coverage_ms'] >= minimum_coverage else None
              for key, value in resources.items()}
    result.update({key: event.get(key) if finite(event.get(key)) and event[key] >= 0 else None
                   for key in EVENT_FIELDS})
    count = event.get('value') if finite(event.get('value')) else event.get('sample_count')
    result['sample_count'] = count if finite(count) else None
    result.update(duration_metrics(event, platform))
    for name, budget in (event.get('workload_budgets') or {}).items():
        for field in ('planned', 'completed'):
            value = budget.get(field) if isinstance(budget, dict) else None
            if finite(value): result[f'budget_{name}_{field}'] = value
    result.update(observation_summary(rows))
    return result


def stat(value, scale=1, digits=2):
    if isinstance(value, dict):
        mid = stat(value.get('median'), scale, digits)
        if not finite(value.get('median')):
            return 'N/A'
        return (mid + '<small class="range">' + stat(value.get('min'), scale, digits) + '–'
                + stat(value.get('max'), scale, digits) + f" · n={value.get('count', 0)}</small>")
    if scale == 'storage_bytes':
        from report_presentation import traffic_byte_label
        return traffic_byte_label(value)
    return f'{value / scale:,.{digits}f}' if finite(value) else 'N/A'


def grid(rows, columns):
    if not rows:
        return '<p class="muted">N/A — no valid measurements recorded.</p>'
    header = ''.join('<th scope="col">' + html.escape(label) + '</th>' for _, label, *_ in columns)
    body = ''
    for row in rows:
        cells = []
        for key, label, *scale in columns:
            if scale:
                text = stat(row.get(key), scale[0])
            else:
                text = html.escape(str(row[key])) if row.get(key) is not None else 'N/A'
            cells.append('<td class="stat">' + text + '</td>')
        body += '<tr>' + ''.join(cells) + '</tr>'
    return '<div class="scroll" tabindex="0" role="region" aria-label="Scrollable data table"><table><thead><tr>' + header + '</tr></thead><tbody>' + body + '</tbody></table></div>'


def scenario_table(rows, repeated=False):
    # Every row retains scenario + target rate + group identity. Never merge
    # baseline/light with baseline/medium just because both are SDK-off.
    enriched = []
    for row in rows:
        m = dict(row)
        memory = next((key for key in ('memory_phys_footprint_bytes', 'memory_pss_kb', 'memory_resident_bytes')
                       if isinstance(m.get(key), dict) and finite(m[key].get('median'))), None)
        if memory is None:
            memory = next((key for key in ('memory_phys_footprint_bytes', 'memory_pss_kb', 'memory_resident_bytes')
                           if finite(m.get(key))), 'memory_phys_footprint_bytes')
        m['memory_metric'] = {'memory_phys_footprint_bytes': 'Physical footprint',
                              'memory_pss_kb': 'Android PSS', 'memory_resident_bytes': 'Resident memory'}[memory]
        factor = 1024 if memory.endswith('_kb') else 1048576
        def to_mib(v):
            return {k: x / factor if k != 'count' and finite(x) else x for k, x in v.items()} if isinstance(v, dict) else v / factor if finite(v) else None
        m['memory_mean_mib'], m['memory_peak_mib'] = to_mib(m.get(memory)), to_mib(m.get(memory + '_max'))
        enriched.append(m)
    label = ('Repeated medians with min–max and valid run count. Means and peaks are aggregated separately.'
             if repeated else 'Single-run duration-weighted means and observed peaks; measured phase only.')
    return '<p class="muted">' + label + '</p>' + grid(enriched, [
        ('label', 'Scenario / load'), ('runs', 'Runs', 1), ('target', 'Target sample/s', 1),
        ('actual_rate_per_second', 'Reported workload sample/s', 1), ('throughput_ratio', 'Actual / target %', .01),
        ('cpu_process_pct_total', 'CPU mean % / all cores', 1), ('cpu_process_pct_total_max', 'CPU peak % / all cores', 1),
        ('memory_metric', 'Memory metric'), ('memory_mean_mib', 'Memory mean MiB', 1), ('memory_peak_mib', 'Memory peak MiB', 1),
        ('thread_count', 'Threads mean', 1), ('thread_count_max', 'Threads peak', 1),
        ('fd_count', 'FD mean', 1), ('fd_count_max', 'FD peak', 1),
    ])


def timing_table(rows):
    columns = [('label', 'Scenario / load')]
    for prefix, label in [('sample_duration', 'Sample'), ('sdk_api_duration', 'SDK call groups'), ('http_duration', 'HTTP')]:
        columns += [(prefix + '_p95_ms', label + ' P95 ms', 1), (prefix + '_p99_ms', label + ' P99 ms', 1)]
    return '<p class="muted">Compare only matching scopes and quantile methods; missing timings are N/A.</p>' + grid(rows, columns)


def events_table(rows):
    return '<p class="muted">Issued rate uses the production window; completed rate includes in-flight completion. Not started includes capacity rejection, scheduler delay and early stop. Counts are not server ingestion. Repetitions show per-run medians, not sums.</p>' + grid(rows, [
        ('label', 'Scenario / load'), ('sample_count', 'Samples', 1),
        ('sample_target_count', 'Planned', 1), ('sample_attempted_count', 'Issued', 1), ('sample_completed_count', 'Completed', 1), ('sample_failed_count', 'Failed', 1), ('sample_not_started_count', 'Not started', 1), ('sample_backpressure_count', 'Capacity rejected', 1), ('sample_inflight_count', 'In flight', 1), ('sample_inflight_peak', 'Peak in flight', 1), ('max_inflight_samples', 'In-flight limit', 1), ('issued_rate_per_second', 'Issued sample/s', 1), ('completed_rate_per_second', 'Completed sample/s', 1), ('production_duration_ms', 'Production ms', 1), ('inflight_tail_duration_ms', 'In-flight tail ms', 1),
        ('log_count', 'Log', 1),
        ('rum_action_count', 'RUM action', 1), ('rum_resource_count', 'RUM resource', 1), ('rum_error_count', 'RUM error', 1)]
        + ([(key, label, 1) for key, label in zip(GAME_FIELDS, ['Game moves', 'Game shots', 'Game hits', 'Rounds started', 'Rounds completed'])]
           if any(any(row.get(k) is not None for k in GAME_FIELDS) for row in rows) else [])) + browsing_budget_table(rows)


def workload_budget_keys(rows):
    game = any(row.get('budget_moves_planned') is not None for row in rows)
    keys = ('steps', 'logs', 'actions', 'views', 'http', 'errors', 'moves', 'fires', 'rounds') if game else (
        'steps', 'logs', 'actions', 'views', 'scrolls', 'http', 'images', 'errors')
    return [key for key in keys if key != 'errors' or any(row.get('budget_errors_planned') is not None for row in rows)]


def browsing_budget_table(rows):
    if not any(row.get('budget_steps_planned') is not None for row in rows):
        return ''
    budgets = [{'label': row['label'], 'operation': key,
                'planned': row.get(f'budget_{key}_planned'), 'completed': row.get(f'budget_{key}_completed')}
               for row in rows if row.get('budget_steps_planned') is not None
               for key in workload_budget_keys([row])]
    game = any(row.get('budget_moves_planned') is not None for row in rows)
    admission = [column for column in ADMISSION_COLUMNS if any(row.get(column[0]) is not None for row in rows)]
    admission_rows = [{'label': row['label'], 'metric': label, 'value': row.get(key)}
                      for row in rows for key, label, _ in admission]
    note = ('Business commands and pressure inputs retain their original input budgets. Admission deadlines do not bound HTTP completion. '
            'Achievement is the minimum of duration-adjusted completed throughput and operation budget completion.' if game else
            'Business and synthetic inputs are separate from SDK uploads. Light counts meaningful scripted steps, excluding idle time. '
            'Medium counts mixed samples across all producers; its browsing requests replace mixed requests. Load achievement uses the lowest completion ratio across budgets '
            'and duration-adjusted completed steps. Network image display does not prove Replay asset upload.')
    return ('<h4>' + ('Scripted gameplay budgets' if game else 'Browsing workload budgets') + '</h4><p class="muted">' + note + '</p>'
            + grid(budgets, [('label', 'Scenario / load'), ('operation', 'Operation'), ('planned', 'Planned', 1), ('completed', 'Completed', 1)])
            + '<h4>Throughput and script fidelity</h4>'
            + grid(rows, [('label', 'Scenario / load'), ('completed_throughput_ratio', 'Completed throughput / target %', .01),
                          ('budget_completion_ratio', 'Lowest operation budget completion %', .01),
                          ('throughput_ratio', 'Workload achievement %', .01)])
            + ('<h4>Admission evidence</h4>' + grid(admission_rows, [('label', 'Scenario / load'), ('metric', 'Event metric'), ('value', 'Event value', 1)]) if admission else '')
            + ('' if game else grid(rows, [('label', 'Scenario / load'),
                ('business_action_count', 'Business actions', 1), ('synthetic_action_count', 'Synthetic actions', 1),
                ('network_image_displayed_count', 'Network images displayed', 1), ('schedule_late_count', 'Late slots skipped', 1),
                ('schedule_delay_max_ms', 'Maximum scheduling delay ms', 1)])))



def disk_table(rows):
    return '<p class="muted">First/last measured observations. Run directory growth is not SDK cache size or bytes written.</p>' + grid(rows, [
        ('label', 'Scenario / load'), ('disk_run_dir_bytes_start', 'Run directory start', 'storage_bytes'),
        ('disk_run_dir_bytes_end', 'Run directory end', 'storage_bytes'), ('disk_run_dir_bytes_growth', 'Run directory growth', 'storage_bytes'),
        ('disk_usable_bytes_min', 'Minimum free disk', 'storage_bytes'), ('disk_sample_count', 'Disk samples', 1),
        ('disk_observation_span_ms', 'Observed span ms', 1)])


UPLOAD_NOTE = ('Reconstructed SDK uploaded events count Log + RUM records in successful requests across the whole diagnostic session '
               '(including warmup and drain), not just measured work or unique generated events. Replay is excluded. '
               'Ambiguous batches remain unavailable. Historical recorded counts retain their unverified scope. '
               'HTTP counts and body bytes cover measured workload requests only.')


def uploaded_event_cells(value, evidence):
    evidence = evidence if isinstance(evidence, list) else [evidence or {}]
    if evidence and all(item.get('status') == 'not_required' for item in evidence):
        return 'Not applicable', 'SDK not initialized for this baseline'
    reasons = sorted({item['reason'] for item in evidence if item.get('reason')})
    note = '; '.join(reasons) if reasons else 'Serial batch and successful request evidence'
    def count(number):
        return f'{number:,.3f}'.rstrip('0').rstrip('.')
    if isinstance(value, dict):
        result = (f"{count(value['median'])} ({count(value['min'])}–{count(value['max'])}; n={value['count']})"
                  if finite(value.get('median')) else 'N/A')
    else:
        result = count(value) if finite(value) else 'N/A'
    return result, note


def network_table(rows):
    displayed = []
    title = 'SDK uploaded events (Log + RUM, whole session)'
    for row in rows:
        evidence = row.get('uploaded_events') or {}
        if any(item.get('status') == 'legacy' for item in (evidence if isinstance(evidence, list) else [evidence])):
            title = 'SDK uploaded events'
        value, reason = uploaded_event_cells(row.get('uploaded_count'), row.get('uploaded_events'))
        displayed.append({**row, 'uploaded_value': value, 'uploaded_reason': reason})
    return (grid(displayed, [('label', 'Scenario / load'), ('http_success_count', 'HTTP successes', 1),
                ('http_failure_count', 'HTTP failures', 1),
                ('uploaded_value', title),
                ('uploaded_reason', 'Upload count evidence')])
            + '<p class="muted">' + UPLOAD_NOTE + '</p>')


def timing_details(events, platform):
    rows = []
    for row in events:
        for name, stats in duration_statistics(row, platform).items():
            rows.append({'label': row.get('scenario'), 'timing': name, **stats})
    return grid(rows, [('label', 'Scenario'), ('timing', 'Timing'), ('scope', 'Scope'),
                       ('count', 'Count', 1), ('quantile_method', 'Quantile method'),
                       ('relative_error_bound', 'Relative error bound', 1), ('absolute_error_floor_ns', 'Absolute error floor ns'), ('availability_reason', 'Availability / provenance')])


def cocos_scene_statistics(rows):
    """Aggregate actual procedural scene operations; never infer from a preset."""
    rows = [r for r in rows if r.get('phase') == 'measured']
    result = {}
    for key in ('created_nodes', 'destroyed_nodes', 'transform_updates',
                'pool_acquire_count', 'pool_release_count', 'pool_miss_count'):
        values = [r[key] for r in rows if finite(r.get(key)) and r[key] >= 0]
        result['cocos_' + key] = sum(values) if values else None
    counts = [(r.get('scene_update_duration_count'), r.get('scene_update_duration_avg_ns')) for r in rows]
    counts = [(n, avg) for n, avg in counts if finite(n) and n > 0 and finite(avg)]
    result['cocos_scene_update_mean_ms'] = sum(n*avg for n, avg in counts)/sum(n for n, _ in counts)/1e6 if counts else None
    result['cocos_scene_update_window_p99_max_ms'] = max((r['scene_update_duration_p99_ns']/1e6 for r in rows
        if finite(r.get('scene_update_duration_p99_ns'))), default=None)
    result['cocos_active_nodes_peak'] = max((r['active_nodes'] for r in rows if finite(r.get('active_nodes'))), default=None)
    return result


COCOS_SCENE_COLUMNS = [('label', 'Scenario / load'), ('cocos_active_nodes_peak', 'Active nodes peak', 1),
    ('cocos_created_nodes', 'Nodes created', 1), ('cocos_destroyed_nodes', 'Nodes destroyed', 1),
    ('cocos_transform_updates', 'Node transform updates', 1),
    ('cocos_pool_acquire_count', 'Pool acquisitions', 1), ('cocos_pool_release_count', 'Pool returns', 1),
    ('cocos_pool_miss_count', 'Pool misses', 1), ('cocos_scene_update_mean_ms', 'Scene update mean ms', 1),
    ('cocos_scene_update_window_p99_max_ms', 'Maximum window P99 ms', 1)]


POOL_METRICS = ('cocos_pool_acquire_count', 'cocos_pool_release_count', 'cocos_pool_miss_count')
POOL_NOTE = ('For gameplay_2d, projectile and hit-effect slots reuse nodes; acquisitions and returns '
             'are not node creation or destruction. Other scenes may declare pool activity not applicable. '
             'Unrecorded counters remain N/A.')


def cocos_pool_availability(identity, metrics):
    """Use recorded engine scope, never infer availability from a scene preset."""
    values = [metrics.get(key) for key in POOL_METRICS]
    values = [value.get('median') if isinstance(value, dict) else value for value in values]
    if any(finite(value) and value >= 0 for value in values):
        return {'status': 'observed', 'reason': 'Recorded pool counters; unrecorded counters remain N/A.'}
    engines = [identity.get('engine') or {}]
    engines += [(identity.get(key) or {}).get('engine') or {}
                for key in ('applied_config', 'effective_config')]
    scopes = {engine.get('pool_activity_scope') for engine in engines
              if engine.get('pool_activity_scope') is not None}
    if scopes == {'not_applicable'}:
        return {'status': 'not_applicable', 'reason':
                'Not applicable: the recorded scene does not use projectile or hit-effect pools.'}
    return {'status': 'unavailable', 'reason':
            'N/A: no measured pool counters were recorded; not-applicable status is not established.'}


def cocos_scene_table(rows, identities=None):
    columns = COCOS_SCENE_COLUMNS
    if identities is not None:
        rows = [{**row, 'pool_availability': cocos_pool_availability(identity, row)['reason']}
                for row, identity in zip(rows, identities)]
        columns = columns + [('pool_availability', 'Pool activity availability')]
    return ('<h3>Cocos Scene Evidence</h3><p class="muted">Actual engine-thread scene operations. Scene update excludes rendering and SDK calls. Maximum window P99 is not a pooled run P99. Missing observations are N/A.</p>'
            + grid(rows, columns))


PHASE_NOTE = ('Resource means and peaks are computed separately for each recorded phase. '
              'Drain is upload-tail observation, not measured workload or proof of ingestion. '
              'Coverage is metric-specific; missing intervals are not zero.')
PHASE_COLUMNS = [('run_id', 'Run'), ('phase', 'Phase'), ('metric', 'Metric'),
                 ('unit', 'Unit'), ('avg', 'Weighted mean'), ('max', 'Peak'),
                 ('coverage_ms', 'Coverage ms'), ('sample_count', 'Samples')]

CPU_PEAK_COLUMNS = [('run_id', 'Run'), ('metric', 'Metric'), ('peak_window_ms', 'CPU peak window ms'),
                    ('raw_interval_max', 'Raw CPU interval max'), ('peak_sample_count', 'Complete CPU windows'),
                    ('peak_coverage_ms', 'CPU peak coverage ms'),
                    ('peak_incomplete_duration_ms', 'Incomplete CPU duration ms'), ('peak_aggregation', 'Peak method')]


def cpu_peak_rows(runs):
    result = []
    for run in runs:
        for key, label in (('cpu_process_pct_total', 'CPU % / all active cores'),
                           ('cpu_process_pct_single_core', 'CPU % / one core')):
            metric = run.get('resource_peak_provenance', {}).get(key, {})
            if metric:
                result.append({'run_id': run['run_id'], 'metric': label, **metric})
    return result


def phase_resource_rows(runs):
    definitions = [('cpu_process_pct_total', 'Process CPU / all active cores', '%', 1),
                   ('memory_phys_footprint_bytes', 'Physical footprint', 'MiB', 1048576),
                   ('memory_pss_kb', 'Android PSS', 'MiB', 1024),
                   ('memory_java_heap_used_bytes', 'Java heap used', 'MiB', 1048576),
                   ('memory_native_heap_allocated_bytes', 'Native heap allocated', 'MiB', 1048576),
                   ('memory_private_dirty_kb', 'Private dirty memory', 'MiB', 1024),
                   ('thread_count', 'Threads', 'count', 1),
                   ('fd_count', 'File descriptors', 'count', 1)]
    result = []
    for run in runs:
        for phase, metrics in run.get('resource_phases', {}).items():
            for key, label, unit, scale in definitions:
                metric = metrics.get(key, {})
                if key != 'cpu_process_pct_total' and not metric.get('sample_count'):
                    continue
                result.append({'run_id': run['run_id'], 'phase': phase, 'metric': label,
                               'unit': unit, 'avg': metric.get('avg') / scale if finite(metric.get('avg')) else None,
                               'max': metric.get('max') / scale if finite(metric.get('max')) else None,
                               **{field: metric.get(field) for field in
                                  ('peak_window_ms', 'raw_interval_max', 'peak_sample_count', 'peak_coverage_ms')},
                               'coverage_ms': metric.get('coverage_ms'), 'sample_count': metric.get('sample_count')})
    return result
