"""Cocos triplets: compare load tiers within one engine/device/Replay condition."""
import json
from collections import defaultdict
from report_presentation import bars, chart_grid, finite, stress_chart_data

SCENARIOS = ('baseline', 'sdk_light', 'sdk_medium')


def scenario_panels(groups):
    cohorts = defaultdict(list)
    for index, group in enumerate(groups, 1):
        c = group['conditions']
        if c.get('platform') != 'cocos':
            continue
        key = {k: v for k, v in c.items() if k not in ('scenario', 'config', 'effective_config', 'replay_enabled')}
        key['config'] = {k: v for k, v in (c.get('config') or {}).items()
                         if k not in ('rate_per_second', 'enable_session_replay')}
        # SDK-off has no applied SDK settings; retain the applied engine settings.
        key['effective_engine'] = (c.get('effective_config') or {}).get('engine')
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
                     f"{engine.get('target_fps', '?')} FPS · {engine.get('quality', '?')} · "
                     f"Replay { {True:'on', False:'off'}.get(state, 'unrecorded') }")
            panels.append(dict(title=title, selected=selected, identifiers=identifiers, replay_enabled=state))
    return panels


def panel_data(panel):
    metrics, targets = [], []
    for group in panel['selected']:
        metrics.append({key: stats.get('max' if key.endswith(('_peak', '_max')) else 'median')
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
    specs = (stress_chart_data(list(SCENARIOS), metrics, targets) if section == 'stress' else
             frame_specs(panel) if section == 'frames' else resource_specs(panel))
    missing = [name for name, group in zip(SCENARIOS, panel['selected']) if group is None]
    for spec in specs:
        spec['context'] = panel['title']
        if missing:
            spec['note'] += ' Missing or ambiguous matching runs: ' + ', '.join(missing) + '.'
        if spec['title'] == 'SDK Call Group Tail Duration':
            spec['missing_labels'] = [
                'No matching run' if not g else 'SDK off' if name == 'baseline' else
                'Not measured' if (g['conditions'].get('synthetic_fixture') or {}).get('sdk_call_duration') == 'not_modeled' else 'N/A'
                for name,g in zip(SCENARIOS,panel['selected'])]
            if 'Not measured' in spec['missing_labels']:
                spec['note'] = 'Not measured: mock SDK calls do not advance the synthetic clock. SDK-off baseline is not applicable. No real SDK latency conclusion is available.'
    return specs


FRAME_NOTE = 'Measured Cocos update intervals, not GPU presentation times. Percentiles are per-run values, then medians across repetitions; missing measurements remain N/A.'
FRAME_TIMELINE_NOTE = 'Each point describes one recorded Cocos update window, not GPU presentation timing. P99 uses frame intervals within that window; missing measurements remain N/A.'
SCENE_NOTE = 'Actual engine-thread scene operations. Scene update excludes rendering and SDK calls. Maximum window P99 is not a pooled run P99. Missing observations are N/A.'


def frame_specs(panel):
    metrics, _ = panel_data(panel)
    def spec(title, unit, series, note):
        return dict(title=title, unit=unit, labels=list(SCENARIOS), note=note, series=[
            dict(label=label, color=color, values=[m.get(key)*scale if finite(m.get(key)) else None for m in metrics])
            for key, label, color, scale in series])
    return [
        spec('Frame Interval Tail', ' ms', [('frame_time_p95_ms', 'P95', '#d97706', 1),
                                         ('frame_time_p99_ms', 'P99', '#dc2626', 1)], FRAME_NOTE),
        spec('Slow Frame Ratio', '%', [('slow_frame_ratio', 'Slow frames', '#be123c', 100)],
             'Slow frames exceed 1.5 times the effective target frame interval. Ratios use recorded slow counts and frame counts; missing counts remain N/A.'),
        spec('Scene Update Cost', ' ms', [('cocos_scene_update_mean_ms', 'Scene update mean ms', '#2563eb', 1),
                                        ('cocos_scene_update_window_p99_max_ms', 'Maximum window P99 ms', '#7c3aed', 1)], SCENE_NOTE),
        spec('Scene Node Activity', '', [('cocos_active_nodes_peak', 'Active nodes peak', '#059669', 1),
                                       ('cocos_created_nodes', 'Nodes created', '#2563eb', 1),
                                       ('cocos_destroyed_nodes', 'Nodes destroyed', '#be123c', 1)], SCENE_NOTE),
    ]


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


def frame_timeline_grid(rows):
    from ios_report_presentation import chart
    def spec(title, unit, series, note):
        return dict(title=title, unit=unit, note=note, series=[
            dict(key=key, label=label, color=color, scale=scale) for key, label, color, scale in series])
    specs = [
        spec('Render FPS', ' FPS', [('render_effective_target_fps', 'Effective target FPS', '#64748b', 1),
                                   ('render_fps', 'Measured FPS', '#16a34a', 1)], FRAME_TIMELINE_NOTE),
        spec('Frame Interval Tail', ' ms', [('frame_time_p99_ms', 'Window P99', '#dc2626', 1),
                                          ('slow_frame_threshold_ms', 'Slow frame threshold', '#64748b', 1)], FRAME_TIMELINE_NOTE),
        spec('Slow Frame Ratio', '%', [('slow_frame_ratio_pct', 'Slow frames', '#be123c', 1)],
             'Per-window slow frames / recorded frames. Missing counts remain N/A; curves break at run boundaries.'),
        spec('Scene Update Cost', ' ms', [('scene_update_duration_avg_ns', 'Scene update mean ms', '#2563eb', 1e-6),
                                        ('scene_update_duration_p99_ns', 'Window P99', '#7c3aed', 1e-6)], SCENE_NOTE),
        spec('Scene Node Activity', '', [('active_nodes', 'Active nodes', '#059669', 1),
                                       ('created_nodes', 'Nodes created', '#2563eb', 1),
                                       ('destroyed_nodes', 'Nodes destroyed', '#be123c', 1)], SCENE_NOTE),
    ]
    return chart_grid([chart(spec, rows, timeline=True) for spec in specs])


def render_specs(specs):
    # Keep all three scenario slots even if an entire metric is unavailable.
    charts = []
    for source in specs:
        import html
        spec = dict(source)
        context = spec.pop('context', None)
        missing = spec.pop('missing_labels', ['N/A']*len(spec['labels']))
        rendered = bars(**spec)
        if not rendered:
            # Android's primitive omits empty series; explicit placeholder SVGs
            # retain the labels and N/A without fabricating zero measurements.
            labels = ''.join(f'<text x="{170+i*330}" y="95" text-anchor="middle">{html.escape(missing[i])}</text>'
                             f'<text x="{170+i*330}" y="150" text-anchor="middle">{html.escape(label)}</text>'
                             for i,label in enumerate(spec['labels']))
            rendered = (f'<div class="chart-card"><h4>{html.escape(spec["title"])}</h4>'
                        f'<svg viewBox="0 0 1040 190" role="img" aria-label="{html.escape(spec["title"])}">{labels}</svg>'
                        f'<p class="chart-note">{html.escape(spec["note"])}</p></div>')
        if context:
            rendered = rendered.replace('</h4>', '</h4><p class="chart-context muted">'+html.escape(context)+'</p>', 1)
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
        unit, factor = chart_unit(spec['unit'], [row[s['key']]*s['scale'] for row in rows for s in spec['series'] if finite(row.get(s['key']))])
        spec['unit'] = unit
        for series in spec['series']:
            series['scale'] *= factor
    return chart_grid([chart(spec, rows, timeline=True) for spec in specs])


def uid_rates(rows):
    """Derive rates only from contiguous recorded counter intervals; keep raw keys."""
    result, previous = [], None
    for row in sorted(rows, key=lambda r: r.get('elapsed_ms') if finite(r.get('elapsed_ms')) else -1):
        current = dict(row)
        dt = row.get('sample_interval_ms')
        now, before_time = row.get('elapsed_ms'), previous.get('elapsed_ms') if previous else None
        gap = now - before_time if finite(now) and finite(before_time) else None
        for direction in ('rx', 'tx'):
            key = f'network_uid_{direction}_bytes'; rate_key = key+'_per_sec'
            # Recorded rates, including explicit missing values, take precedence.
            if rate_key in row:
                continue
            before, after = previous.get(key) if previous else None, row.get(key)
            valid = (finite(dt) and dt > 0 and finite(gap) and gap > 0 and abs(gap-dt) <= max(1e-6, dt*1e-6)
                     and finite(before) and finite(after) and 0 <= before <= after)
            current[rate_key] = (after-before)*1000/dt if valid else None
        if 'network_uid_total_bytes_per_sec' not in current:
            rx, tx = current.get('network_uid_rx_bytes_per_sec'), current.get('network_uid_tx_bytes_per_sec')
            current['network_uid_total_bytes_per_sec'] = rx+tx if finite(rx) and finite(tx) else None
        result.append(current); previous = row
    return result
