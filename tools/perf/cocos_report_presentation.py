"""Cocos frame/scene additions to the shared native report presentation."""
import json
from collections import defaultdict
from report_presentation import bars, chart_grid, finite, stress_chart_data
from measurement_contract import uid_rates  # Compatibility import for existing report callers.
from report_details import POOL_NOTE, cocos_pool_availability, cocos_scene_statistics

SCENARIOS = ('baseline', 'sdk_light', 'sdk_medium')


def configuration_panels(groups, labels):
    """Retain every recorded configuration, including both same-rate baselines.

    Callers supply the shared paired order and stable case labels. Sharing a
    panel does not establish comparison eligibility; only recorded links do.
    """
    cohorts = defaultdict(list)
    for group in groups:
        condition = group['conditions']
        if condition.get('platform') != 'cocos' and condition.get('framework') != 'cocos':
            continue
        key = {field: condition.get(field) for field in
               ('native_platform', 'device', 'build_identity', 'build_type', 'requested_engine')}
        key['applied_engine'] = (condition.get('applied_config') or {}).get('engine')
        cohorts[json.dumps(key, sort_keys=True)].append(group)
    return [dict(selected=members[start:start + 8],
                 labels=[labels[group['group_id']] for group in members[start:start + 8]])
            for members in cohorts.values() for start in range(0, len(members), 8)]


def scenario_panels(groups):
    cohorts = defaultdict(list)
    for index, group in enumerate(groups, 1):
        c = group['conditions']
        if c.get('platform') != 'cocos':
            continue
        key = {k: v for k, v in c.items() if k not in ('scenario', 'config', 'effective_config', 'applied_config', 'replay_enabled')}
        key['config'] = {k: v for k, v in (c.get('config') or {}).items()
                         if k not in ('rate_per_second', 'enable_session_replay')}
        # SDK-off has no applied SDK settings; retain the applied engine settings.
        key['effective_engine'] = (c.get('effective_config') or {}).get('engine')
        # Public SDK initialization evidence intentionally differs across SDK-off,
        # SDK-on and Replay-on. Keep the independently applied engine identity;
        # never drop it together with the SDK configuration envelope.
        key['applied_engine'] = (c.get('applied_config') or {}).get('engine')
        cohorts[json.dumps(key, sort_keys=True)].append((f'C{index}', group))
    panels = []
    for members in cohorts.values():
        light_rates = {(g['conditions'].get('config') or {}).get('rate_per_second') for _,g in members
                       if g['conditions'].get('scenario') == 'sdk_light'}
        inferred_light = next(iter(light_rates)) if len(light_rates) == 1 else None
        states = {g['conditions'].get('replay_enabled') for _, g in members
                  if g['conditions'].get('scenario') != 'baseline'} or {False}
        for state in sorted(states, key=str):
            selected, identifiers = [], []
            for name in SCENARIOS:
                candidates = []
                for identifier, group in members:
                    c = group['conditions']; rate = (c.get('config') or {}).get('rate_per_second')
                    expected = (c.get('workload') or {}).get('medium_rate_per_second' if name == 'sdk_medium' else 'light_rate_per_second')
                    if expected is None and name == 'baseline':
                        expected = inferred_light
                    if c.get('scenario') != name or (expected is not None and rate != expected):
                        continue
                    if name != 'baseline' and c.get('replay_enabled') != state:
                        continue
                    candidates.append((identifier, group))
                identifier, group = candidates[0] if len(candidates) == 1 else (None, None)
                identifiers.append(identifier); selected.append(group)
            c = members[0][1]['conditions']; engine = c.get('requested_engine') or {}
            title = (f"{c.get('native_platform', '?')} · {(c.get('device') or {}).get('model', '?')} · {engine.get('scene', '?')} · "
                     f"{engine.get('target_fps', '?')} FPS · game quality: {engine.get('quality', '?')} · "
                     f"Replay { {True:'on', False:'off'}.get(state, 'unrecorded') }")
            panels.append(dict(title=title, selected=selected, identifiers=identifiers, replay_enabled=state))
    return panels


def panel_data(panel):
    metrics, targets = [], []
    for group in panel['selected']:
        metrics.append({key: stats.get('median')
                        for key, stats in group['metrics'].items()} if group else {})
        targets.append((group['conditions'].get('config') or {}).get('rate_per_second') if group else None)
    return metrics, targets


def resource_specs(panel):
    metrics, _ = panel_data(panel)
    native = next((g['conditions'].get('native_platform') for g in panel['selected'] if g), None)
    memory, memory_label, scale = ('memory_pss_kb', 'PSS', 1/1024) if native == 'android' else ('memory_phys_footprint_bytes', 'Footprint', 1/1048576)
    def spec(title, unit, series, note):
        return dict(title=title, unit=unit, labels=list(SCENARIOS), note=note, series=[
            dict(label=label, color=color, values=[m.get(key)*factor if finite(m.get(key)) else None for m in metrics])
            for key, label, color, factor in series])
    return [
        spec('Scenario CPU', '%', [('cpu_process_pct_total','CPU mean / all cores','#2563eb',1),
                                  ('cpu_process_pct_total_peak','CPU peak / all cores','#dc2626',1)],
             'Mean: median of per-run duration-weighted means. Peak: highest measured sample across valid runs.'),
        spec('Scenario Memory', ' MiB', [(memory,memory_label+' mean','#059669',scale),
                                        (memory+'_max',memory_label+' peak','#7c3aed',scale)],
             'Android PSS and iOS physical footprint are different measures; platforms are never pooled.'),
        spec('Scenario App UID Network' if native == 'android' else 'Scenario Workload HTTP Network', ' B/s',
             [('network_uid_total_bytes_per_sec','App UID mean','#0891b2',1),('network_uid_total_bytes_per_sec_max','App UID peak','#be123c',1)] if native == 'android' else
             [('network_workload_bytes_per_sec','Workload HTTP mean','#0891b2',1),('network_workload_bytes_per_sec_max','Workload HTTP peak','#be123c',1)],
             'Android: interval deltas of app UID counters, including workload and SDK traffic; not SDK-only bytes. iOS: workload HTTP only when recorded; the current Cocos iOS collector does not supply it. Missing data stays N/A.'),
        spec('Threads and File Descriptors', '', [('thread_count_peak','Threads peak','#1d4ed8',1),('fd_count_peak','FD peak','#9333ea',1)],
             'Highest measured count across valid runs. Missing observations are not zero.'),
        spec('Render FPS', ' FPS', [('render_fps','Measured FPS','#16a34a',1)], 'Per-run measured FPS, median across repetitions.'),
    ]


def panel_specs(panel, section):
    metrics, targets = panel_data(panel)
    specs = (stress_chart_data(list(SCENARIOS), metrics, targets, scenarios=SCENARIOS) if section == 'stress' else
             frame_specs(panel) if section == 'frames' else resource_specs(panel))
    for spec in specs:
        case_names = spec['labels']
        missing = [name for name, group in zip(SCENARIOS, panel['selected'])
                   if name in case_names and group is None]
        spec['labels'] = [f'{identifier} {name}' if identifier else name
                          for name, identifier in zip(SCENARIOS, panel['identifiers']) if name in case_names]
        if missing:
            spec['note'] += ' Missing or ambiguous matching runs: ' + ', '.join(missing) + '.'
        if spec['title'] == 'SDK Call Group Tail Duration':
            spec['missing_labels'] = [
                'No matching run' if not g else
                'Not measured' if (g['conditions'].get('synthetic_fixture') or {}).get('sdk_call_duration') == 'not_modeled' else 'N/A'
                for name,g in zip(SCENARIOS,panel['selected']) if name in case_names]
            if 'Not measured' in spec['missing_labels']:
                spec['note'] = 'Not measured: mock SDK calls do not advance the synthetic clock. No real SDK latency conclusion is available.'
    return specs


FRAME_NOTE = 'Measured Cocos update intervals, not GPU presentation times. Percentiles are per-run values, then medians across repetitions; missing measurements remain N/A.'
FRAME_TIMELINE_NOTE = 'Each point describes one recorded Cocos update window, not GPU presentation timing. P99 uses frame intervals within that window; missing measurements remain N/A.'
SCENE_NOTE = 'Actual engine-thread scene operations. Scene update excludes rendering and SDK calls. Maximum window P99 is not a pooled run P99. Missing observations are N/A.'


def frame_specs(panel):
    metrics, _ = panel_data(panel)
    def spec(title, unit, series, note):
        return dict(title=title, unit=unit, labels=panel.get('labels', list(SCENARIOS)), note=note, series=[
            dict(label=label, color=color, values=[m.get(key)*scale if finite(m.get(key)) else None for m in metrics])
            for key, label, color, scale in series])
    specs = [
        spec('Frame Interval Tail', ' ms', [('frame_time_p95_ms', 'P95', '#d97706', 1),
                                         ('frame_time_p99_ms', 'P99', '#dc2626', 1)], FRAME_NOTE),
        spec('Slow Frame Ratio', '%', [('slow_frame_ratio', 'Slow frames', '#be123c', 100)],
             'Slow frames exceed 1.5 times the effective target frame interval. Ratios use recorded slow counts and frame counts; missing counts remain N/A.'),
        spec('Scene Update Cost', ' ms', [('cocos_scene_update_mean_ms', 'Scene update mean ms', '#2563eb', 1),
                                        ('cocos_scene_update_window_p99_max_ms', 'Maximum window P99 ms', '#7c3aed', 1)], SCENE_NOTE),
        spec('Scene Node Activity', '', [('cocos_active_nodes_peak', 'Active nodes peak', '#059669', 1),
                                       ('cocos_created_nodes', 'Nodes created', '#2563eb', 1),
                                       ('cocos_destroyed_nodes', 'Nodes destroyed', '#be123c', 1)], SCENE_NOTE),
        spec('Scene Pool Activity', '', [('cocos_pool_acquire_count', 'Pool acquisitions', '#2563eb', 1),
                                       ('cocos_pool_release_count', 'Pool returns', '#059669', 1),
                                       ('cocos_pool_miss_count', 'Pool misses', '#be123c', 1)],
             POOL_NOTE),
        spec('Frame Callback FPS', ' FPS', [('render_fps', 'Observed callback FPS', '#16a34a', 1)],
             FRAME_NOTE),
    ]
    pool = next(item for item in specs if item['title'] == 'Scene Pool Activity')
    pool['availability'] = [cocos_pool_availability(group['conditions'] if group else {}, values)
                            for group, values in zip(panel['selected'], metrics)]
    return specs


def frame_rows(rows):
    """Derive chart values on copies; missing frame counts never imply zero jank."""
    from portable_report_core import frame_timings
    copied = [dict(source) for source in rows]
    summaries = frame_timings({str(index): [row]
                               for index, row in enumerate(copied)})
    result = []
    for index, row in enumerate(copied):
        count, duration = (row.get(k) for k in ('frame_count', 'foreground_duration_ms'))
        valid = finite(count) and count >= 0 and finite(duration) and duration > 0
        summary = summaries[str(index)]
        row['render_fps'] = summary['render_fps']
        ratio = summary['slow_frame_ratio']
        row['slow_frame_ratio_pct'] = ratio * 100 if ratio is not None else None
        row['frame_time_p95_ms'] = summary['frame_time_p95_ms']
        row['frame_time_p99_ms'] = summary['frame_time_p99_ms']
        row['frame_interval_count'] = summary['frame_interval_count']
        row['frame_time_quantile_method'] = summary['frame_time_quantile_method']
        # Historical Cocos samples did not record their wall-clock interval.
        # Use only the explicitly recorded foreground window as fallback.
        if 'sample_interval_ms' not in row:
            row['sample_interval_ms'] = duration if valid else None
        result.append(row)
    return result


def frame_timeline_specs():
    def spec(title, unit, series, note):
        return dict(title=title, unit=unit, note=note, series=[
            dict(key=key, label=label, color=color, scale=scale) for key, label, color, scale in series])
    return [
        spec('Frame Callback FPS', ' FPS', [('render_effective_target_fps', 'Effective target FPS', '#64748b', 1),
                                           ('render_fps', 'Observed callback FPS', '#16a34a', 1)], FRAME_TIMELINE_NOTE),
        spec('Frame Interval Tail', ' ms', [('frame_time_p99_ms', 'Window P99', '#dc2626', 1),
                                          ('slow_frame_threshold_ms', 'Slow frame threshold', '#64748b', 1)], FRAME_TIMELINE_NOTE),
        spec('Slow Frame Ratio', '%', [('slow_frame_ratio_pct', 'Slow frames', '#be123c', 1)],
             'Per-window slow frames / recorded frames. Missing counts remain N/A; curves break at run boundaries.'),
        spec('Scene Update Cost', ' ms', [('scene_update_duration_avg_ns', 'Scene update mean ms', '#2563eb', 1e-6),
                                        ('scene_update_duration_p99_ns', 'Window P99', '#7c3aed', 1e-6)], SCENE_NOTE),
        spec('Scene Node Activity', '', [('active_nodes', 'Active nodes', '#059669', 1),
                                       ('created_nodes', 'Nodes created', '#2563eb', 1),
                                       ('destroyed_nodes', 'Nodes destroyed', '#be123c', 1)], SCENE_NOTE),
        spec('Scene Pool Activity', '', [('pool_acquire_count', 'Pool acquisitions', '#2563eb', 1),
                                       ('pool_release_count', 'Pool returns', '#059669', 1),
                                       ('pool_miss_count', 'Pool misses', '#be123c', 1)],
             POOL_NOTE),
    ]


def pool_availability_html(labels, availability):
    import html
    return ''.join('<p class="chart-note"><strong>' + html.escape(label) + '</strong>: <span>'
                   + html.escape(item['reason']) + '</span></p>'
                   for label, item in zip(labels, availability) if item['status'] != 'observed')


def pool_empty_card(labels, availability):
    return ('<div class="chart-card pool-availability"><h4>Scene Pool Activity</h4>'
            + pool_availability_html(labels, availability) + '</div>')


def frame_timeline_grid(rows, identity=None):
    from ios_report_presentation import chart
    availability = cocos_pool_availability(identity or {}, cocos_scene_statistics(rows))
    return chart_grid([pool_empty_card([(identity or {}).get('scenario', 'Scene Pool Activity')], [availability])
                      if spec['title'] == 'Scene Pool Activity' and availability['status'] != 'observed'
                      else chart(spec, rows, timeline=True) for spec in frame_timeline_specs()])


def frame_comparison_timelines(runs):
    """Overlay independent update windows without concatenating run clocks."""
    from report_assets.svg_charts import build_time_series_chart
    from report_presentation import chart_number
    palette = ('#2563eb', '#f97316', '#16a34a', '#7c3aed', '#be123c', '#0891b2', '#a16207', '#475569')
    prepared = []
    for label, data in runs:
        rows = sorted([row for row in frame_rows(data.get('frame_samples', []))
                       if row.get('phase') == 'measured' and finite(row.get('elapsed_ms'))
                       and row.get('run_id', data['run']['run_id']) == data['run']['run_id']],
                      key=lambda row: row['elapsed_ms'])
        if rows:
            origin = rows[0]['elapsed_ms']
            rows = [{**row, 'elapsed_ms': row['elapsed_ms'] - origin} for row in rows]
        prepared.append((label, rows))
    availability = [cocos_pool_availability(data['run'], cocos_scene_statistics(rows))
                    for (_, data), (_, rows) in zip(runs, prepared)]
    charts = []
    for spec in frame_timeline_specs():
        if spec['title'] == 'Scene Pool Activity' and all(item['status'] != 'observed' for item in availability):
            charts.append(pool_empty_card([label for label, _ in prepared], availability))
            continue
        series = [{**metric, 'label': label + ' · ' + metric['label'], 'rows': rows,
                   'color': palette[(run_index * len(spec['series']) + metric_index) % len(palette)],
                   'break_on_missing': True, 'legend_stat': 'Last observed window'}
                  for run_index, (label, rows) in enumerate(prepared)
                  for metric_index, metric in enumerate(spec['series'])]
        rendered = build_time_series_chart(spec['title'], [], series,
                    lambda value, unit=spec['unit']: chart_number(value, unit), show_missing=True,
                    x_label='Time since first measured frame sample (s)',
                    note=spec['note'] + ' Runs are independent; each series starts at its own first measured frame sample.')
        if not rendered:
            import html
            rendered = ('<div class="chart-card"><h4>' + html.escape(spec['title'])
                        + '</h4><p>N/A — no recorded measured frame windows.</p><p class="chart-note">'
                        + html.escape(spec['note']) + '</p></div>')
        if spec['title'] == 'Scene Pool Activity':
            content, closing = rendered.rsplit('</div>', 1)
            rendered = content + pool_availability_html([label for label, _ in prepared], availability) + '</div>' + closing
        charts.append(rendered)
    return chart_grid(charts)


def render_specs(specs):
    from report_assets.svg_charts import cocos_bar_layout
    with cocos_bar_layout(False):
        return _render_specs(specs)


def _render_specs(specs):
    # Keep all three scenario slots even if an entire metric is unavailable.
    charts = []
    for source in specs:
        import html
        spec = dict(source)
        context = spec.pop('context', None)
        missing = spec.pop('missing_labels', ['N/A']*len(spec['labels']))
        availability = spec.pop('availability', [])
        if availability and all(item['status'] != 'observed' for item in availability):
            charts.append(pool_empty_card(spec['labels'], availability))
            continue
        # An empty metric still uses responsive shared axes. Never place six
        # case labels on the old fixed three-slot placeholder canvas.
        rendered = bars(**spec, show_missing=True, empty_axes=True)
        if not rendered:
            # Android's primitive omits empty series; explicit placeholder SVGs
            # retain the labels and N/A without fabricating zero measurements.
            labels = ''.join(f'<text x="{110+i*210}" y="95" text-anchor="middle">{html.escape(missing[i])}</text>'
                             f'<text x="{110+i*210}" y="150" text-anchor="middle">{html.escape(label)}</text>'
                             for i,label in enumerate(spec['labels']))
            rendered = (f'<div class="chart-card"><h4>{html.escape(spec["title"])}</h4>'
                        f'<svg viewBox="0 0 640 190" role="img" aria-label="{html.escape(spec["title"])}">{labels}</svg>'
                        f'<p class="chart-note">{html.escape(spec["note"])}</p></div>')
        if context:
            rendered = rendered.replace('</h4>', '</h4><p class="chart-context muted">'+html.escape(context)+'</p>', 1)
        if availability:
            content, closing = rendered.rsplit('</div>', 1)
            rendered = content + pool_availability_html(spec['labels'], availability) + '</div>' + closing
        charts.append(rendered)
    return chart_grid(charts)


def timeline_grid(rows, native):
    from copy import deepcopy
    from ios_report_presentation import CHARTS, chart
    from report_presentation import chart_unit
    specs = deepcopy(CHARTS['timelines'])
    for spec in specs:
        if spec['title'] == 'Memory' and native == 'android':
            spec['series'] = [dict(key='memory_pss_kb', label='App PSS', color='#059669', scale=1/1024)]
            spec['note'] = 'Android PSS and iOS physical footprint are different measures; platforms are never pooled.'
        if spec['title'] == 'Workload HTTP Network' and native == 'android':
            spec['title'] = 'App UID Network'
            for series, direction in zip(spec['series'], ('rx', 'tx')):
                series.update(key=f'network_uid_{direction}_bytes_per_sec', label=f'App UID {direction.upper()}/s')
            spec['note'] = 'App UID interval counters include workload and SDK traffic; these are not SDK-only bytes.'
        elif spec['title'] == 'Workload HTTP Network':
            spec['note'] = 'Cocos iOS workload HTTP byte counters are not currently collected. Missing data stays N/A.'
        spec['note'] += ' Recorded measured samples only. Missing metrics remain N/A. Curves break at run boundaries.'
        unit, factor = ((spec['unit'], 1) if spec['unit'] in (' B', ' B/s') else
                        chart_unit(spec['unit'], [row[s['key']]*s['scale'] for row in rows for s in spec['series'] if finite(row.get(s['key']))]))
        spec['unit'] = unit
        for series in spec['series']:
            series['scale'] *= factor
    return chart_grid([chart(spec, rows, timeline=True) for spec in specs
                       if not any(item['key'].startswith('network_') for item in spec['series'])])
