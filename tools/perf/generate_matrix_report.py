#!/usr/bin/env python3
"""Summarize independent iOS/Cocos repetitions without pooling unlike conditions.

Recomputes each run from raw samples, then reports the median and range across
runs. It never emits an iOS acceptance certificate or an optimal quality preset.
"""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import statistics
import re
import sys

from generate_report import (METRICS, comparison, display, load_run, numeric,
                             read_json, redact, summarize_frames, summarize_resources, table)

from report_presentation import cards, document, format_bytes, resource_charts, stress_charts, timelines
from ios_report_presentation import SCENARIOS, CHARTS as IOS_CHARTS, chart as ios_chart, align_samples, grid as ios_grid, scenario_rows
from cocos_report_presentation import scenario_panels as cocos_panels, panel_specs, render_specs, timeline_grid
from ios_perf_transport import summarize as summarize_transport

from report_details import cocos_scene_statistics, cocos_scene_table
from replay_evidence import replay_statistics, replay_table
from measurement_contract import GENERATOR_VERSION, contract, duration_statistics, duration_metrics

from report_details import extra_metrics, scenario_table, timing_table, events_table, disk_table, network_table

THRESHOLDS = {'throughput_ratio_min': .95, 'fps_drop_pct': 5., 'cpu_delta_pp': 5., 'memory_delta_mib': 20.}


def repeated(values):
    valid = [value for value in values if numeric(value)]
    return {'median': statistics.median(valid) if valid else None,
            'min': min(valid) if valid else None, 'max': max(valid) if valid else None,
            'count': len(valid)}



def execution_class(run):
    if run.get('evidence_kind') == 'synthetic_report_fixture':
        return 'synthetic_only'
    simulator = run.get('device', {}).get('simulator')
    if simulator is True or run.get('build_type') == 'debug':
        return 'functional_only'
    if simulator is False and run.get('build_type') == 'release':
        return 'physical_release'
    return 'device_or_build_unverified'


def conditions(data):
    run = data['run']; requested = run.get('requested_config', {})
    work = {key: value for key, value in requested.get('workload', {}).items() if key not in ('repetitions', 'scenarios')}
    result = {key: run.get(key) for key in (
        'platform', 'native_platform', 'device', 'build_type', 'sdk_version', 'session_replay_version',
        'sdk_versions', 'build_identity', 'creator_version', 'scene_hash', 'scenario', 'engine', 'http_workload_id', 'config', 'cache_isolation', 'ios_gate_evidence_digest', 'evidence_kind', 'synthetic_fixture')}
    duration_definitions = [
        {name: {key: stats[key] for key in ('scope', 'quantile_method', 'relative_error_bound', 'absolute_error_floor_ns')}
         for name, stats in duration_statistics(row, run.get('platform')).items()}
        for row in data['stress'] if row.get('phase') == 'complete'
    ]
    result.update(measurement_contract=contract(run), duration_definitions=duration_definitions,
                  execution_class=execution_class(run), workload=work,
                  measurement=requested.get('measurement'), modules=requested.get('modules'),
                  sdk_config=requested.get('sdk_config'), effective_config=run.get('effective_config'),
                  requested_engine=requested.get('engine'), replay_enabled=requested.get('replay_enabled'),
                  initial_thermal_state=run.get('environment', {}).get('thermal_state'),
                  low_power_mode=run.get('environment', {}).get('low_power_mode'),
                  frame_sources=sorted({row.get('source', 'unknown') for row in data['frame_samples'] if row.get('phase') == 'measured'}),
                  api_quantile_methods=sorted({row.get('api_quantile_method', 'unrecorded') for row in data['stress'] if row.get('phase') == 'complete'}))
    return redact(result)


def run_statistics(data):
    run, summary = data['run'], data['summary']
    reasons = []
    complete = [row for row in data['stress'] if row.get('phase') == 'complete' and row.get('scenario') == run.get('scenario')]
    if summary.get('status') != 'completed':
        reasons.append('Run is not completed')
    if len(complete) != 1:
        reasons.append('Expected one complete workload event for this scenario')
    event = complete[0] if len(complete) == 1 else {}
    duration, target = event.get('duration_ms'), run.get('config', {}).get('duration_seconds')
    if not numeric(target) or target <= 0 or not numeric(duration) or duration < target * 1000:
        reasons.append('Measured duration is missing or shorter than requested')
    if not numeric(event.get('value')) or event['value'] < 0:
        reasons.append('Generated sample count unavailable')
    if event.get('error_count', 0) or event.get('http_failure_count', 0):
        reasons.append('SDK or workload HTTP errors recorded')
    if any(row.get('status') == 'failed' for row in data['compatibility']):
        reasons.append('Failed compatibility case')
    resources = summarize_resources(data['resource_samples'])
    frames = summarize_frames(data['frame_samples'])
    coverage = target * 900 if numeric(target) and target > 0 else float('inf')
    metrics = {key: value['avg'] if value['coverage_ms'] >= coverage else None for key, value in resources.items()}
    metrics.update({key + '_peak': resources[key]['max'] if resources[key]['coverage_ms'] >= coverage else None
                    for key in ('cpu_process_pct_total', 'memory_phys_footprint_bytes', 'thread_count', 'fd_count', 'network_workload_bytes_per_sec')})
    metrics.update({key: frames[key] if frames['foreground_duration_ms'] >= coverage else None
                    for key in ('render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio')})
    completed = event.get('sample_completed_count', event.get('value'))
    rate = completed * 1000 / duration if numeric(completed) and numeric(duration) and duration > 0 else None
    target_rate = run.get('config', {}).get('rate_per_second')
    metrics.update(actual_rate_per_second=rate,
                   throughput_ratio=rate / target_rate if numeric(rate) and numeric(target_rate) and target_rate > 0 else None)
    for quantile in ('p95', 'p99'):
        ns = event.get(f'api_call_{quantile}_ns')
        metrics[f'api_call_{quantile}_ms'] = ns / 1e6 if numeric(ns) else None
    metrics.update({key: event.get(key) if numeric(event.get(key)) else None
                    for key in ('log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count')})
    metrics.update(extra_metrics(event, resources, data['resource_samples'], run.get('platform'), coverage))
    if run.get('platform') == 'cocos':
        metrics.update(cocos_scene_statistics(data['frame_samples']))
    metrics.update(replay_statistics(data['replay_samples']))
    return {'valid': not reasons, 'reasons': reasons, 'metrics': metrics,
            'frame_sources': frames['sources'],
            'resource_coverage_ms': {key: value['coverage_ms'] for key, value in resources.items()}}


def linked_pair(data, baseline, current_stats, baseline_stats, kind='sdk_total'):
    result = comparison(data, baseline, kind)
    if not result['eligible']:
        return {'eligible': False, 'reasons': result['reasons'], 'metrics': {}}
    a, b = current_stats['metrics'], baseline_stats['metrics']
    metrics = {}
    for key, delta in result['deltas'].items():
        covered = numeric(a.get(key)) and numeric(b.get(key))
        metrics[key + '_delta'] = delta['absolute'] if covered else None
        metrics[key + '_relative_pct'] = delta['relative_pct'] if covered else None
    for key in ('thread_count_peak', 'fd_count_peak'):
        metrics[key + '_delta'] = a[key] - b[key] if numeric(a.get(key)) and numeric(b.get(key)) else None
    same_source = current_stats['frame_sources'] == baseline_stats['frame_sources'] and bool(current_stats['frame_sources'])
    metrics['render_fps_relative_pct'] = ((a['render_fps'] - b['render_fps']) / b['render_fps'] * 100
                                          if same_source and numeric(a['render_fps']) and b['render_fps'] else None)
    reference_key = 'baseline_run_id' if kind == 'sdk_total' else 'replay_control_run_id'
    return {'eligible': True, reference_key: baseline['run']['run_id'], 'comparison_kind': kind, 'reasons': [], 'metrics': metrics}


def link_value(links, identifier, key='baseline_run_id'):
    """Legacy links are baseline strings; new links name both reference kinds."""
    value = links.get(identifier)
    if isinstance(value, str):
        return value if key == 'baseline_run_id' else None
    if isinstance(value, dict):
        return value.get(key)
    return None


def summarize(paths, links=None, thresholds=None):
    links = links or {}; thresholds = {**THRESHOLDS, **(thresholds or {})}
    records, excluded, groups = {}, [], defaultdict(list)
    duplicate_ids = set()
    for path in paths:
        try:
            data = load_run(path)
            if data['run'].get('platform') not in ('ios', 'cocos'):
                raise ValueError('Use the existing Android report workflow for Android artifacts')
            identifier = data['run']['run_id']
            if identifier in records:
                duplicate_ids.add(identifier)
                raise ValueError('Duplicate run_id is not an independent repetition')
            stats = run_statistics(data)
            records[identifier] = {'data': data, 'path': path, 'statistics': stats}
        except (ValueError, OSError, TypeError, KeyError) as error:
            excluded.append({'path': str(path), 'reason': str(error)})
    for identifier in duplicate_ids:
        records.pop(identifier, None)  # Do not arbitrarily choose one conflicting copy.
    run_rows = []
    for identifier, record in records.items():
        data, stats = record['data'], record['statistics']
        if not stats['valid']:
            excluded.append({'run_id': identifier, 'path': str(record['path']), 'reason': '; '.join(stats['reasons']), 'metrics': stats['metrics']})
            continue
        manifest_reference = link_value(links, identifier)
        reference = manifest_reference or data['run'].get('baseline_run_id')
        if not reference:
            previous = read_json(record['path'] / 'report_summary.json', {})
            # Only reuse the link. All eligibility and numbers are recomputed.
            reference = previous.get('comparison', {}).get('baseline_run_id')
        baseline = records.get(reference)
        pair = (linked_pair(data, baseline['data'], stats, baseline['statistics']) if baseline and baseline['statistics']['valid'] else
                {'eligible': False, 'reasons': ['Linked valid baseline not supplied'], 'metrics': {}})
        if manifest_reference and data['run'].get('baseline_run_id') and manifest_reference != data['run']['baseline_run_id']:
            pair = {'eligible': False, 'reasons': ['Conflicting baseline links in manifest and run metadata'], 'metrics': {}}
        replay_reference = link_value(links, identifier, 'replay_control_run_id')
        raw_reference = data['run'].get('replay_control_run_id')
        control = records.get(replay_reference or raw_reference)
        replay_pair = (linked_pair(data, control['data'], stats, control['statistics'], 'replay_increment')
                       if control and control['statistics']['valid'] else
                       {'eligible': False, 'reasons': ['Linked valid no-Replay control not supplied'], 'metrics': {}})
        if replay_reference and raw_reference and replay_reference != raw_reference:
            replay_pair = {'eligible': False, 'reasons': ['Conflicting Replay control links in manifest and run metadata'], 'metrics': {}}
        condition = conditions(data)
        canonical = json.dumps(condition, sort_keys=True, ensure_ascii=False)
        group_id = hashlib.sha256(canonical.encode()).hexdigest()[:16]
        row = {'run_id': identifier, 'group_id': group_id, 'metrics': stats['metrics'],
               'resource_coverage_ms': stats['resource_coverage_ms'], 'pair': pair, 'replay_pair': replay_pair}
        row['sdk_transport'] = summarize_transport(data.get('sdk_transport_receipts', []), identifier)
        run_rows.append(row)
        groups[canonical].append(row)
    summaries = []
    for canonical, rows in groups.items():
        condition = json.loads(canonical)
        keys = sorted({key for row in rows for key in row['metrics']})
        metrics = {key: repeated([row['metrics'].get(key) for row in rows]) for key in keys}
        pairs = [row['pair'] for row in rows if row['pair']['eligible']]
        pair_keys = sorted({key for pair in pairs for key in pair['metrics']})
        deltas = {key: repeated([pair['metrics'].get(key) for pair in pairs]) for key in pair_keys}
        baseline_count = len({pair['baseline_run_id'] for pair in pairs})
        replay_pairs = [row['replay_pair'] for row in rows if row['replay_pair']['eligible']]
        replay_keys = sorted({key for pair in replay_pairs for key in pair['metrics']})
        replay_deltas = {key: repeated([pair['metrics'].get(key) for pair in replay_pairs]) for key in replay_keys}
        control_count = len({pair['replay_control_run_id'] for pair in replay_pairs})
        status = condition['execution_class']
        concerns = []
        if len(rows) < 3:
            concerns.append('Fewer than three valid independent repetitions')
        if condition['scenario'] != 'baseline' and (len(pairs) < 3 or baseline_count < 3):
            concerns.append('Fewer than three valid pairs with independent baselines')
        if condition['platform'] == 'cocos' and condition['scenario'] != 'baseline' and condition.get('replay_enabled') is True and (len(replay_pairs) < 3 or control_count < 3):
            concerns.append('Fewer than three valid Replay pairs with independent no-Replay controls')
        if condition['initial_thermal_state'] is None or condition['low_power_mode'] is None:
            concerns.append('Initial thermal/power metadata unavailable')
        elif condition['initial_thermal_state'] != 0 or condition['low_power_mode'] is not False:
            concerns.append('Initial thermal/power conditions require review')
        if condition.get('config', {}).get('duration_seconds', 0) < 60:
            concerns.append('Measurement shorter than the 60-second core acceptance duration')
        if condition['cache_isolation'] != 'fresh_install':
            concerns.append('Fresh-install cache isolation unverified')
        if metrics.get('cpu_process_pct_total', {}).get('count', 0) < 3:
            concerns.append('CPU lacks three runs with at least 90% measured coverage')
        if condition['platform'] == 'cocos' and metrics.get('render_fps', {}).get('count', 0) < 3:
            concerns.append('Cocos FPS lacks three runs with at least 90% measured coverage')
        if not numeric((condition.get('measurement') or {}).get('sample_interval_ms')):
            concerns.append('Measurement sample interval unavailable')
        if status == 'physical_release':
            status = 'review_required' if concerns else 'repeated_device_evidence'
        flags = []
        def flag(metric, threshold, below, label):
            aggregate = metrics.get(metric) or deltas.get(metric)
            value = aggregate['median'] if aggregate else None
            if numeric(value) and (value < threshold if below else value > threshold):
                flags.append({'metric': metric, 'median': value, 'threshold': threshold, 'reason': label, 'status': 'review'})
        flag('throughput_ratio', thresholds['throughput_ratio_min'], True, 'Actual throughput below target review line')
        flag('render_fps_relative_pct', -thresholds['fps_drop_pct'], True, 'FPS drop relative to matched baseline')
        flag('cpu_process_pct_total_delta', thresholds['cpu_delta_pp'], False, 'CPU increase in percentage points')
        for key in ('memory_phys_footprint_bytes_delta', 'memory_resident_bytes_delta'):
            flag(key, thresholds['memory_delta_mib'] * 1048576, False, 'Memory increase; inspect this native metric independently')
        flag('memory_pss_kb_delta', thresholds['memory_delta_mib'] * 1024, False, 'Android PSS increase')
        summaries.append({'group_id': rows[0]['group_id'], 'conditions': condition, 'status': status,
                          'run_ids': [row['run_id'] for row in rows], 'valid_repetitions': len(rows),
                          'paired_repetitions': len(pairs), 'independent_baselines': baseline_count,
                          'replay_paired_repetitions': len(replay_pairs), 'independent_replay_controls': control_count,
                          'replay_paired_deltas': replay_deltas,
                          'metrics': metrics, 'paired_deltas': deltas, 'concerns': concerns, 'review_flags': flags})
    summaries.sort(key=lambda group: (
        {'baseline': 0, 'sdk_light': 1, 'sdk_medium': 2}.get(group['conditions'].get('scenario'), 3),
        group['conditions'].get('config', {}).get('rate_per_second') or 0,
        group['group_id']))
    return {'schema_version': 1, 'generator_version': GENERATOR_VERSION, 'statistic_scope': 'Median/min/max of per-run values; per-run frame quantiles merge raw frames first',
            'acceptance_gate': 'not_evaluated', 'recommendation': None, 'thresholds': thresholds,
            'groups': summaries, 'runs': run_rows, 'excluded': excluded}


def condition_label(condition):
    config = condition.get('config') or {}
    engine = condition.get('requested_engine') or {}
    label = f"{condition.get('platform')} / {condition.get('scenario')} / {config.get('rate_per_second', '?')} samples/s"
    if condition.get('platform') == 'cocos':
        replay = (condition.get('sdk_config') or {}).get('replay') or {}
        state = 'on' if condition.get('replay_enabled') is True and condition.get('scenario') != 'baseline' else 'off' if condition.get('replay_enabled') is False or condition.get('scenario') == 'baseline' else 'unrecorded'
        label += f" / {engine.get('scene', '?')} / game {engine.get('target_fps', '?')} FPS {engine.get('quality', '?')} / Replay {state} · {replay.get('captureFps', '?')} FPS {replay.get('imagePolicy', {}).get('quality', '?')}"
    return label


def ios_scenario_panels(groups):
    """Display three scenarios without pooling baseline loads or unlike settings."""
    cohorts = defaultdict(list)
    for index, group in enumerate(groups, 1):
        condition = group['conditions']
        if condition.get('platform') != 'ios':
            continue
        # Scenario/rate and SDK-off applied settings intentionally differ. All
        # other recorded settings must match before sharing a comparison panel.
        key = {k: v for k, v in condition.items() if k not in ('scenario', 'config', 'effective_config')}
        key['config'] = {k: v for k, v in (condition.get('config') or {}).items() if k != 'rate_per_second'}
        cohorts[json.dumps(key, sort_keys=True)].append((f'C{index}', group))
    panels = []
    labels = ['baseline', 'sdk_light', 'sdk_medium']
    for members in cohorts.values():
        light_rates = {(g['conditions'].get('config') or {}).get('rate_per_second')
                       for _, g in members if g['conditions'].get('scenario') == 'sdk_light'}
        requested_rates = {(g['conditions'].get('workload') or {}).get('light_rate_per_second') for _, g in members}
        requested_rates.discard(None)
        light_rate = next(iter(requested_rates)) if len(requested_rates) == 1 else next(iter(light_rates)) if len(light_rates) == 1 else None
        selected = []
        overview = []
        for scenario in labels:
            candidates = [(identifier, group) for identifier, group in members if group['conditions'].get('scenario') == scenario]
            if scenario == 'baseline' and light_rate is not None:
                candidates = [(identifier, group) for identifier, group in candidates
                              if (group['conditions'].get('config') or {}).get('rate_per_second') == light_rate]
            identifier, group = candidates[0] if len(candidates) == 1 else (None, None)
            selected.append(group)
            overview.append({'scenario': scenario, 'configuration': identifier,
                             'rate': (group['conditions'].get('config') or {}).get('rate_per_second') if group else None,
                             'scope': 'Recorded configuration' if group else 'Missing or ambiguous configuration; see exact groups below'})
        panels.append((overview, selected))
    return panels


def ios_scenario_charts(groups):
    return ''.join('<div class="chart-grid">' + ''.join(ios_chart(spec, scenario_rows(selected)) for spec in IOS_CHARTS['resources'] if not any(item['key'].startswith('network_') for item in spec['series'])) + '</div>' for _, selected in ios_scenario_panels(groups))


def ios_overview_timelines(rows):
    return '<div class="chart-grid">' + ''.join(
        ios_chart(spec, rows, timeline=True) for spec in IOS_CHARTS['timelines']
        if not any(item['key'].startswith('network_workload_') for item in spec['series'])) + '</div>'


def ios_network_comparison(summary, evidence):
    """Use recorded baseline links, never a single light baseline for both rates."""
    runs = {row['run_id']: row for row in summary['runs']}
    groups = [group for group in summary['groups'] if group['conditions'].get('platform') == 'ios'
              and group['conditions'].get('scenario') in ('sdk_light', 'sdk_medium')]
    if not groups:
        return ''
    out = ['<h3>同负载网络对比 / Matched Workload Network</h3>',
           '<p class="data-note">Light、Medium 分别使用记录中明确关联的同负载基线。下图仅统计业务 HTTP 请求，包含请求/响应头和编码正文，不含 SDK 上传及 socket/TLS 开销。速率是每轮采集期时长加权均值的中位数。</p>']
    spec = next(spec for spec in IOS_CHARTS['timelines'] if spec['title'] == 'Workload HTTP Network')
    for group in groups:
        scenario = group['conditions']['scenario']
        rate = group['conditions']['config']['rate_per_second']
        pairs = [(runs[identifier], runs[runs[identifier]['pair']['baseline_run_id']])
                 for identifier in group['run_ids'] if runs[identifier]['pair']['eligible']]
        out += [f'<h4>{display(scenario)} · {display(rate)} requests/s · {len(pairs)} matched pairs</h4>']
        rows = []
        for index, label in ((1, 'baseline'), (0, scenario)):
            row = {'chart_id': f'{label} · {rate}/s', 'scenario': label}
            for direction in ('rx', 'tx'):
                key = f'network_workload_{direction}_bytes_per_sec'
                row[key] = repeated([pair[index]['metrics'].get(key) for pair in pairs])['median']
                row[direction + '_kib_s'] = row[key] / 1024 if numeric(row[key]) else None
            rows.append(row)
        out += [ios_chart({**spec, 'title': f'{scenario} vs matched baseline · {rate}/s'}, rows),
                table(rows, [('chart_id', 'Scenario / target rate'), ('tx_kib_s', 'Workload TX KiB/s'), ('rx_kib_s', 'Workload RX KiB/s')])]
        delta = repeated([pair[0]['pair']['metrics'].get('network_workload_tx_bytes_per_sec_delta') for pair in pairs])['median']
        out.append('<p>配对业务 TX 增量中位数：' + display(delta / 1024 if numeric(delta) else None)
                   + ' KiB/s。该差值不是 SDK 自身上传量；SDK 会为业务请求添加 Trace 请求头。</p>')
        for index, (sdk, baseline) in enumerate(pairs, 1):
            if sdk['run_id'] not in evidence or baseline['run_id'] not in evidence:
                continue
            samples = [(label, row['run_id'], evidence[row['run_id']]['resource_samples'])
                       for label, row in (('baseline', baseline), (scenario, sdk))]
            out += [f'<details><summary>{display(scenario)} · pair {index} · workload timeline</summary>',
                    table([{'scenario': label, 'run_id': identifier} for label, identifier, _ in samples], [('scenario', 'Scenario'), ('run_id', 'Source run')]),
                    '<p>仅拼接这两个独立测试的采集期；不代表连续墙钟时间，不包含预热与排空阶段。</p>',
                    ios_chart(spec, align_samples(samples), timeline=True), '</details>']
    out += ['<h4>SDK 上传流量与业务＋SDK 总流量</h4>',
            '<p class="data-note">本次历史记录未采集 SDK 请求字节数，这两项为 N/A（不是零）。SDK 总上传量应包含采集期与排空期；不能用业务请求增量、数据库大小或宿主接口流量代替。需要新增该指标后重新采集。</p>',
            '<details><summary>宿主/设备接口流量 · 仅环境参考，不用于 SDK 对比</summary>',
            '<p>en*/pdp_ip* 接口计数混入其他进程流量，且不包含本地回环业务请求。此处保留各轮明细；下方 Time Series 的 Device Network 按重复轮次合并展示 baseline → sdk_light → sdk_medium，供观察环境流量变化。</p>']
    device_spec = next(spec for spec in IOS_CHARTS['timelines'] if spec['title'] == 'Device Network')
    for group in summary['groups']:
        if group['conditions'].get('platform') != 'ios':
            continue
        for identifier in group['run_ids']:
            if identifier not in evidence:
                continue
            run = evidence[identifier]['run']
            out += [f'<details><summary>{display(run["scenario"])} · {display(run["config"]["rate_per_second"])} /s · {display(identifier)}</summary>',
                    ios_chart({**device_spec, 'title': 'Environment Interface Traffic'},
                              align_samples([(run['scenario'], identifier, evidence[identifier]['resource_samples'])]), timeline=True), '</details>']
    out.append('</details>')
    return ''.join(out)


def ios_timeline_panels(selected, evidence, renderer=None, sample_source='resource_samples', transform=None):
    repetitions = defaultdict(list)
    single = all(not g or len(g['run_ids']) <= 1 for g in selected)
    for scenario, group in zip(SCENARIOS, selected):
        for identifier in group['run_ids'] if group else []:
            if identifier not in evidence:
                continue
            data = evidence[identifier]
            case = str(data['run'].get('matrix_case_id') or '')
            match = re.search(r'(?:^|-)r([0-9]+)(?:-|$)', case)
            repetition = ('Repetition ' + match[1]) if match else 'Repetition 1' if single else 'Unassigned repetition: ' + identifier
            samples = data[sample_source]
            repetitions[repetition].append((scenario, identifier, transform(samples) if transform else samples))
    if not repetitions:
        repetitions['Repetition 1'] = []
    result = []
    for index, (repetition, segments) in enumerate(sorted(repetitions.items())):
        # A repetition with duplicate scenario identities is not one triplet.
        # Keep these runs individually visible instead of choosing one silently.
        batches = [[segment] for segment in segments] if len({s[0] for s in segments}) != len(segments) else [segments]
        for batch in batches:
            batch.sort(key=lambda s: SCENARIOS.index(s[0]))
            result += [f'<details {"open" if index == 0 else ""}><summary>{display(repetition)} · aligned measured phases</summary>',
                       table([{'scenario': scenario, 'run_id': identifier} for scenario, identifier, _ in batch], [('scenario', 'Scenario'), ('run_id', 'Source run')]),
                       (renderer(align_samples(batch)) if renderer else ios_grid('timelines', align_samples(batch))), '</details>']
    return ''.join(result)


def render(summary, paths=(), lang="en"):
    # Only accepted run identities can supply presentation evidence. Raw samples
    # remain outside the statistical JSON schema and each timeline has its own clock.
    accepted = {row['run_id'] for row in summary['runs']}
    evidence = {}
    for path in paths:
        try:
            data = load_run(path)
        except (ValueError, OSError):
            continue
        if data['run']['run_id'] in accepted:
            evidence[data['run']['run_id']] = data
    overview = []
    for index, group in enumerate(summary['groups'], 1):
        metric = group['metrics']
        memory = 'N/A'
        for key, divisor, label in [('memory_phys_footprint_bytes', 1048576, 'footprint'),
                                    ('memory_pss_kb', 1024, 'PSS'), ('memory_resident_bytes', 1048576, 'RSS')]:
            value = metric.get(key, {}).get('median')
            if numeric(value):
                memory = (f'{value:,} KiB ({value/divisor:.2f} MiB)' if key == 'memory_pss_kb'
                          else format_bytes(value)) + f' {label}'
                break
        overview.append({'id': f'C{index}', 'condition': condition_label(group['conditions']), 'runs': group['valid_repetitions'],
                         'cpu': metric.get('cpu_process_pct_total', {}).get('median'),
                         'fps': metric.get('render_fps', {}).get('median'), 'memory': memory,
                         'status': group['status'].replace('_', ' ')})
    platforms = ' / '.join(sorted({str(g['conditions'].get('platform', 'unknown')).upper() for g in summary['groups']})) or 'No valid platform evidence'
    sections = ['<h1>SDK Performance Report</h1>',
                f'<p class="muted">{display(platforms)} · <span>Repeated-run comparison</span></p>',
                '<div class="data-note">Values are medians of independent runs with identical recorded conditions, not pooled samples. Simulator/debug data is functional evidence only. Missing measurements are N/A; API returns and workload HTTP success do not prove SDK ingestion.</div>',
                cards([('Valid runs', len(summary['runs']), f"{len(summary['excluded'])} excluded / unavailable"),
                       ('Configurations', len(summary['groups']), 'Each chart label maps to an exact configuration below'),
                       ('Matched baseline pairs', sum(g['paired_repetitions'] for g in summary['groups']), 'Only eligible pairs contribute overhead'),
                       ('Acceptance gate', 'Not evaluated', 'Review flags do not establish SDK causality or acceptance')]),
                '<nav><a href="#overview">Scenario Overview</a><a href="#stress">Stress Evidence</a><a href="#resources">Resource Evidence</a><a href="#compatibility">Compatibility</a><a href="#raw">Raw Tables</a><a href="#json">Raw JSON</a></nav>',
                '<h2>Configuration Overview</h2>', table(overview, [('id', 'Chart ID'), ('condition', 'Configuration'), ('runs', 'Runs'), ('cpu', 'CPU % / all cores'), ('fps', 'Measured FPS'), ('memory', 'Native memory'), ('status', 'Evidence scope')]),
                '<p class="muted">Compare matched workloads on the same device. Footprint, RSS and PSS are distinct memory measures. Different chart IDs may have different devices or workloads; juxtaposition does not establish comparability.</p>',
                '<h2 id="stress">Stress Evidence</h2>']
    overview_rows = [{**group['metrics'], 'label': f"C{index} · {condition_label(group['conditions'])}",
                      'target': (group['conditions'].get('config') or {}).get('rate_per_second'),
                      'runs': group['valid_repetitions']} for index, group in enumerate(summary['groups'], 1)]
    sections.insert(next(i for i, section in enumerate(sections) if section == '<h2 id="stress">Stress Evidence</h2>'),
                    '<h2 id="overview">Scenario Overview</h2>' + scenario_table(overview_rows, repeated=True))
    sections += [timing_table(overview_rows), '<h3>SDK Generated Calls</h3>', events_table(overview_rows)]
    panels = ios_scenario_panels(summary['groups'])
    cocos = cocos_panels(summary['groups'])
    def cocos_heading(panel):
        rows = [{'scenario': name, 'configuration': identifier,
                 'rate': (group['conditions'].get('config') or {}).get('rate_per_second') if group else None}
                for name, identifier, group in zip(SCENARIOS, panel['identifiers'], panel['selected'])]
        return ('<h3>' + display(panel['title']) + '</h3>'
                + table(rows, [('scenario', 'Scenario'), ('configuration', 'Configuration'), ('rate', 'Target sample/s')]))
    for overview, selected in panels:
        sections += [table(overview, [('scenario', 'Scenario'), ('configuration', 'Configuration'), ('rate', 'Target sample/s')]),
                     '<p class="muted">Non-network overview charts use baseline → sdk_light → sdk_medium. Network comparisons use matched baselines at each load. Baseline uses the light-load SDK-off configuration. The medium-load control remains in the detail tables and matched-pair deltas.</p>',
                     ios_grid('stress', scenario_rows(selected))]
    for panel in cocos:
        sections += [cocos_heading(panel),
                     '<p class="muted">Non-network overview charts use baseline → sdk_light → sdk_medium. Network comparisons use matched baselines at each load. Baseline uses the light-load SDK-off configuration. The medium-load control remains in the detail tables and matched-pair deltas.</p>',
                     '<div class="cocos-comparison">' + render_specs(panel_specs(panel, 'stress')) + '</div>']
    other = [(f'C{index}', group) for index, group in enumerate(summary['groups'], 1) if group['conditions'].get('platform') not in ('ios', 'cocos')]
    batches = [other[start:start + 8] for start in range(0, len(other), 8)]
    for batch in batches:
        labels = []
        for label, group in batch:
            c = group['conditions']; rate = (c.get('config') or {}).get('rate_per_second')
            tier = 'medium' if c['scenario'] == 'sdk_medium' or rate == (c.get('workload') or {}).get('medium_rate_per_second') else 'light'
            scene = (c.get('requested_engine') or {}).get('scene', '?')
            state = 'on' if c.get('replay_enabled') else 'off'
            labels.append(f"{label} {c['scenario']}\n{tier} {rate} sample/s\n{scene} Replay {state}")
        metrics = [{key: value['median'] for key, value in group['metrics'].items()} for _, group in batch]
        targets = [(group['conditions'].get('config') or {}).get('rate_per_second') for _, group in batch]
        sections.append(stress_charts(labels, metrics, targets))
    sections += ['<h2 id="resources">Resource Evidence</h2>', '<h3>Scenario Comparison</h3>',
                 '<p class="muted">Mean bars show medians of per-run duration-weighted means; peak bars show the highest measured sample across valid completed runs. Per-configuration tables retain ranges and valid counts.</p>']
    sections.append(ios_scenario_charts(summary['groups']))
    sections.append(ios_network_comparison(summary, evidence))
    for panel in cocos:
        sections += [cocos_heading(panel), '<div class="cocos-comparison">' + render_specs(panel_specs(panel, 'resources')) + '</div>']
    for batch in batches:
        sections.append(resource_charts([label for label, _ in batch], [{key: value['median'] for key, value in group['metrics'].items()} for _, group in batch]))
    sections += ['<h3>Estimated Overhead vs Baseline</h3>',
                 '<p class="muted">Deltas require explicitly linked, comparable baseline runs. CPU absolute deltas use percentage points. Same-process cache isolation cannot supply accepted overhead.</p>']
    for _, selected in panels:
        sections.append(ios_grid('overhead', scenario_rows(selected)[1:]))
    for panel in cocos:
        selected = panel['selected'][1:]
        sections += [cocos_heading(panel), resource_charts(list(SCENARIOS[1:]),
                     [{key: value['median'] for key, value in group['paired_deltas'].items()} if group else {} for group in selected], delta=True)]
    for batch in batches:
        sections.append(resource_charts([label for label, _ in batch], [{key: value['median'] for key, value in group['paired_deltas'].items()} for _, group in batch], delta=True))
    rejected = [{'run_id': row['run_id'], 'reason': '; '.join(row['pair']['reasons'])}
                for row in summary['runs'] if not row['pair']['eligible']]
    sections.append(table(rejected, [('run_id', 'Unavailable baseline comparison'), ('reason', 'Reason')]))
    if any(g['conditions'].get('platform') == 'cocos' for g in summary['groups']):
        sections.append('<h3>Cocos Frame Quality</h3>')
        for panel in cocos:
            sections += [cocos_heading(panel), '<div class="cocos-comparison">' + render_specs(panel_specs(panel, 'frames')) + '</div>']
        sections.append(cocos_scene_table(overview_rows))
        sections.append(replay_table(overview_rows))
    failed_rows = [{'label': row.get('run_id'), **row['metrics']} for row in summary.get('excluded', []) if row.get('metrics')]
    if failed_rows:
        sections += ['<h3>Excluded Run Load Evidence</h3>', events_table(failed_rows)]
    sections += ['<h3>Disk Evidence</h3>', disk_table(overview_rows),
                 '<h3>Network and Availability</h3>', network_table(overview_rows)]
    sections += ['<h3>Time Series</h3>', '<p class="muted">Measured phase only. Each run uses its own elapsed clock; curves are not joined across runs. Legend values are the last sample, not the run average.</p>']
    if panels:
        sections.append('<p class="muted">Aligned measured phases: baseline → sdk_light → sdk_medium, one panel per recorded repetition. Warmup, cooldown and gaps are omitted; this is not wall-clock time. Paths break at run boundaries and never interpolate between runs.</p>')
    for _, selected in panels:
        sections.append(ios_timeline_panels(selected, evidence, ios_overview_timelines))
    for panel in cocos:
        from cocos_report_presentation import frame_rows, frame_timeline_grid
        native = next((g['conditions'].get('native_platform') for g in panel['selected'] if g), None)
        sections += [cocos_heading(panel), '<p class="muted">Aligned measured phases: baseline → sdk_light → sdk_medium. Warmup and gaps are omitted; this is not wall-clock time.</p>',
                     '<div class="cocos-comparison">' + ios_timeline_panels(panel['selected'], evidence, lambda rows: timeline_grid(rows, native)) + '</div>']
        sections += ['<h3>Cocos Frame and Scene Timelines</h3>',
                     '<div class="cocos-comparison">' + ios_timeline_panels(panel['selected'], evidence, frame_timeline_grid,
                         sample_source='frame_samples', transform=frame_rows) + '</div>']
    for index, group in enumerate(summary['groups'], 1):
        if group['conditions'].get('platform') == 'ios':
            continue
        for identifier in group['run_ids']:
            if identifier in evidence:
                sections.append(f'<details><summary>C{index} · {display(identifier)}</summary>' + timelines(evidence[identifier]) + '</details>')
    if not evidence:
        sections.append('<p class="muted">N/A — raw run inputs were not supplied for time series.</p>')
    sections += ['<h3>SDK Inner Log Signals</h3>', '<p class="muted">N/A — no Android-style structured SDK log signal summary is recorded by these native adapters. Raw logs, when present, remain in the exported run directory.</p>',
                 '<h3>Summary and Scenario Breakdown</h3>',
                 '<details><summary>Review lines</summary>' + table([{'parameter': key, 'value': value} for key, value in summary['thresholds'].items()], [('parameter', 'Parameter'), ('value', 'Value')]) + '</details>']
    if any(group['conditions'].get('evidence_kind') == 'synthetic_report_fixture' for group in summary['groups']):
        sections.insert(1, '<p class="notice">Synthetic report fixtures only. These values are not device measurements.</p>')
    for index, group in enumerate(summary['groups'], 1):
        c = group['conditions']
        sections += [f'<h3>C{index} · {display(condition_label(c))}</h3>',
                     f'<p>Status: {display(group["status"])} · runs: {group["valid_repetitions"]} · pairs: {group["paired_repetitions"]} · independent baselines: {group["independent_baselines"]}</p>',
                     f'<p>{display("; ".join(group["concerns"]))}</p>',
                     '<details><summary>Exact configuration and environment</summary><pre>' + display(c) + '</pre></details>',
                     table([{'metric': key, **value} for key, value in group['metrics'].items()], [('metric', 'Per-run metric'), ('median', 'Median'), ('min', 'Minimum'), ('max', 'Maximum'), ('count', 'Valid runs')]),
                     '<h3>Matched baseline deltas</h3>',
                     table([{'metric': key, **value} for key, value in group['paired_deltas'].items()], [('metric', 'Metric (CPU absolute = pp)'), ('median', 'Median'), ('min', 'Minimum'), ('max', 'Maximum'), ('count', 'Pairs')]),
                     table(group['review_flags'], [('metric', 'Review metric'), ('median', 'Median'), ('threshold', 'Review line'), ('reason', 'Reason')]),
                     '<details><summary>Run identities</summary><pre>' + display(group['run_ids']) + '</pre></details>']
        if c['platform'] == 'cocos':
            engine = c.get('requested_engine') or {}; replay = (c.get('sdk_config') or {}).get('replay', {})
            sections.insert(len(sections)-5, table([{
                'game_fps': engine.get('target_fps'), 'game_quality': engine.get('quality'), 'scene': engine.get('scene'),
                'replay_fps': replay.get('captureFps'), 'image_quality': replay.get('imagePolicy', {}).get('quality'),
                'image_dimension': replay.get('maxImageDimension'), 'frame_byte_limit': replay.get('imagePolicy', {}).get('maxFrameBytes'),
                'sdk_active': c.get('scenario') != 'baseline', 'replay_enabled': c.get('replay_enabled'),
            }], [('game_fps', 'Game target FPS'), ('game_quality', 'Game quality'), ('scene', 'Scene'),
                 ('replay_fps', 'Replay target FPS'), ('image_quality', 'Replay image quality'),
                 ('image_dimension', 'Longest edge px'), ('frame_byte_limit', 'Frame byte cap'),
                 ('sdk_active', 'SDK active'), ('replay_enabled', 'Replay switch')]))
            if c.get('replay_enabled') is True and c['scenario'] != 'baseline':
                sections += ['<h3>Replay increment relative to SDK without Replay</h3>',
                             f'<p>{group["replay_paired_repetitions"]} valid pairs · {group["independent_replay_controls"]} independent controls</p>',
                             table([{'metric': key, **value} for key, value in group['replay_paired_deltas'].items()],
                                   [('metric', 'Replay increment (CPU absolute = pp)'), ('median', 'Median'), ('min', 'Minimum'), ('max', 'Maximum'), ('count', 'Pairs')])]
                rejected = [{'run_id': row['run_id'], 'reason': '; '.join(row['replay_pair']['reasons'])}
                            for row in summary['runs'] if row['group_id'] == group['group_id'] and not row['replay_pair']['eligible']]
                if rejected:
                    sections.append(table(rejected, [('run_id', 'Replay pair excluded'), ('reason', 'Reason')]))
    compatibility = [{'source_run': identifier, **row} for identifier, data in evidence.items() for row in data['compatibility']]
    stress = [{'source_run': identifier, **row} for identifier, data in evidence.items() for row in data['stress']]
    sections += ['<h3>SDK Transport Receipts</h3>',
                 table([{'run_id': row['run_id'], **row.get('sdk_transport', {})} for row in summary['runs']], [('run_id', 'Run'), ('status', 'Evidence'), ('received_unique_count', 'Locally received unique events'), ('duplicate_count', 'Duplicates'), ('failed_response_event_count', 'Failed response events'), ('scope', 'Scope')]),
                 '<h2 id="compatibility">Compatibility</h2>',
                 table(compatibility, [('source_run', 'Run'), ('case_id', 'Case'), ('status', 'Status'), ('reason', 'Evidence / limitation'), ('details', 'Observed values')]),
                 '<h2 id="raw">Raw Tables</h2>', '<details><summary>Stress raw rows</summary>',
                 table(stress, [('source_run', 'Run'), ('scenario', 'Scenario'), ('phase', 'Phase'), ('value', 'Samples'), ('log_count', 'Logs'), ('rum_action_count', 'RUM actions'), ('rum_resource_count', 'RUM resources'), ('http_failure_count', 'HTTP failures'), ('error_count', 'Errors'), ('sample_duration_p95_ns', 'Sample P95 ns'), ('sample_duration_p99_ns', 'Sample P99 ns'),
                     ('sdk_api_duration_p95_ns', 'SDK call groups P95 ns'), ('sdk_api_duration_p99_ns', 'SDK call groups P99 ns'),
                     ('http_duration_p95_ns', 'HTTP P95 ns'), ('http_duration_p99_ns', 'HTTP P99 ns'),
                     ('api_call_p95_ns', 'Legacy api_call P95 ns'), ('api_call_p99_ns', 'Legacy api_call P99 ns'),
                     ('api_call_scope', 'Legacy api_call scope'), ('rum_error_count', 'RUM errors')]), '</details>',
                 '<h3>Excluded / unavailable runs</h3>', table(summary['excluded'], [('run_id', 'Run'), ('path', 'Source'), ('reason', 'Reason')]),
                 '<h2 id="json">Raw JSON</h2>', '<details><summary>Matrix summary</summary><pre>' + display(summary) + '</pre></details>',
                 '<details><summary>Run configuration and environment</summary><pre>' + display([data['run'] for data in evidence.values()]) + '</pre></details>']
    return document('SDK Performance Report', sections, lang=lang)



def collect_inputs(run_dirs, manifests):
    """Resolve raw run inputs and pairing links for both HTML and Word reports."""
    paths, links, planned = list(run_dirs), {}, []
    for manifest_path in manifests:
        manifest = read_json(manifest_path, {})
        if not isinstance(manifest, dict) or not isinstance(manifest.get('cases'), list):
            raise ValueError(f'{manifest_path.name}: expected a matrix cases array')
        for case in manifest['cases']:
            if not isinstance(case, dict):
                raise ValueError(f'{manifest_path.name}: expected a case object')
            if not case.get('run_dir'):
                planned.append({'path': str(manifest_path), 'reason': 'No run output: ' + str(case.get('matrix_case_id', 'unknown')) + ' (' + str(case.get('status', 'unknown')) + ')'})
                continue
            path = Path(case['run_dir'])
            if not path.is_absolute():
                path = manifest_path.parent / path
            registration = case.get('registration')
            if registration is not None:
                try:
                    if not isinstance(registration, dict) or registration.get('method') != 'ft-perf-cocos-registration-v1':
                        raise ValueError('Unknown registration method')
                    hashes = registration.get('artifact_sha256', {})
                    required = {'run.json', 'summary.json', 'stress.jsonl', 'compatibility.jsonl', 'resource_samples.jsonl', 'frame_samples.jsonl'}
                    if not isinstance(hashes, dict) or not required <= set(hashes) or set(hashes) - required - {'replay_samples.jsonl'}:
                        raise ValueError('Invalid registered artifact set')
                    for name, expected in hashes.items():
                        with (path / name).open('rb') as stream:
                            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                        if actual != expected:
                            raise ValueError('Registered raw artifact changed: ' + name)
                    raw = read_json(path / 'run.json', {})
                    if raw.get('run_id') != case.get('run_id') or raw.get('matrix_case_id') != case.get('matrix_case_id'):
                        raise ValueError('Registered run identity differs from the manifest')
                except (ValueError, OSError, TypeError) as error:
                    planned.append({'path': str(path), 'run_id': case.get('run_id'), 'reason': str(error)})
                    continue
            paths.append(path)
            if case.get('baseline_run_id') or case.get('replay_control_run_id'):
                run = read_json(path / 'run.json', {})
                if run.get('run_id'):
                    identifier = run['run_id']
                    combined = {key: link_value(links, identifier, key) for key in ('baseline_run_id', 'replay_control_run_id')}
                    for key in combined:
                        if case.get(key):
                            if not isinstance(case[key], str):
                                raise ValueError(f'{identifier}: reference IDs must be strings')
                            if combined[key] and combined[key] != case[key]:
                                label = 'baseline' if key == 'baseline_run_id' else 'Replay control'
                                raise ValueError(f'{identifier}: conflicting {label} links across manifests')
                            combined[key] = case[key]
                    links[identifier] = combined if combined['replay_control_run_id'] else combined['baseline_run_id']
    return paths, links, planned


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dirs', nargs='*', type=Path)
    parser.add_argument('--matrix', action='append', type=Path, default=[])
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--lang', choices=('en', 'zh'), default='en')
    parser.add_argument('--throughput-ratio-min', type=float, default=.95)
    parser.add_argument('--fps-drop-pct', type=float, default=5)
    parser.add_argument('--cpu-delta-pp', type=float, default=5)
    parser.add_argument('--memory-delta-mib', type=float, default=20)
    args = parser.parse_args()
    thresholds = {key: getattr(args, key) for key in THRESHOLDS}
    if any(not numeric(value) or value < 0 for value in thresholds.values()):
        parser.error('Review lines require finite, nonnegative values')
    paths, links, planned = collect_inputs(args.run_dirs, args.matrix)
    if not paths and not planned:
        parser.error('Supply run directories or a matrix manifest')
    summary = summarize(paths, links, thresholds)
    summary['excluded'].extend(planned)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'matrix_summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n')
    (args.output / 'matrix_report.html').write_text(render(summary, paths, args.lang))
    print(f"{len(summary['groups'])} groups, {len(summary['excluded'])} excluded; {args.output / 'matrix_report.html'}")
    return 0 if summary['groups'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f'Matrix report failed: {error}', file=sys.stderr)
        sys.exit(1)
