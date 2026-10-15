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
import re
import sys

from report_presentation import throughput_availability, UPLOAD_ACCEPTANCE_NOTE, sdk_versions_text, verdict_diagnostics
from report_details import PHASE_NOTE, PHASE_COLUMNS, phase_resource_rows, CPU_PEAK_COLUMNS, cpu_peak_rows
from generate_report import (METRICS, comparison, display, load_run, numeric,
                             read_json, redact, summarize_frames, summarize_resources, summarize_resource_phases, table)

from report_presentation import (assessment_card, bars, cards, chart_grid, document,
                                 comparison_timelines, resource_charts, stress_charts, ReportTranslations)
from ios_report_presentation import SCENARIOS, CHARTS as IOS_CHARTS, chart as ios_chart, align_samples, grid as ios_grid, scenario_rows
from cocos_report_presentation import configuration_panels as cocos_panels, frame_specs, render_specs, frame_comparison_timelines

from report_details import cocos_scene_statistics, cocos_scene_table
from replay_evidence import replay_statistics, replay_table
from sdk_traffic import traffic_record, render_matrix_report as sdk_traffic_matrix_report, evidence_presentation
from measurement_contract import (GENERATOR_VERSION, contract, duration_statistics,
                                  duration_metrics, report_identity, status_dimensions, workload_validity_reasons)

from report_details import extra_metrics, event_cache_evidence, grid, disk_table, network_table, browsing_budget_table
from report_sections import SECTIONS, assemble_sections
from report_review_context import attach_review_context, review_html
from portable_report_core import repeated_metrics, paired_deltas, report_status, report_assessment, selected_acceptance_input, workload_throughput, pair_context_reasons
from default_acceptance import resolve_default_acceptance, select_acceptance_policy, metric_definition
from sdk_inner_log import SIGNAL_KEYS, count_log_signals
from compatibility_evidence import collect_compatibility, compatibility_html

THRESHOLDS = {'throughput_ratio_min': .95, 'fps_drop_pct': 5., 'cpu_delta_pp': 5., 'memory_delta_mib': 20.}
ACCEPTANCE_CATALOG = read_json(Path(__file__).with_name('report_assets') / 'acceptance_metric_catalog.json')


def stress_evidence_table(rows):
    """Keep event values distinct from samples and surface phase-end statistics."""
    identity = [('source_run', 'Run'), ('scenario', 'Scenario'),
                ('measurement_phase', 'Measurement phase'), ('phase', 'Phase')]
    metrics = [('log_count', 'Logs'), ('rum_action_count', 'RUM actions'),
               ('rum_resource_count', 'RUM resources'), ('http_failure_count', 'HTTP failures'),
               ('error_count', 'Errors'), ('sample_duration_p95_ns', 'Sample P95 ns'),
               ('sample_duration_p99_ns', 'Sample P99 ns'),
               ('sdk_api_duration_p95_ns', 'SDK call groups P95 ns'),
               ('sdk_api_duration_p99_ns', 'SDK call groups P99 ns'),
               ('http_duration_p95_ns', 'HTTP P95 ns'), ('http_duration_p99_ns', 'HTTP P99 ns'),
               ('api_call_p95_ns', 'Legacy api_call P95 ns'), ('api_call_p99_ns', 'Legacy api_call P99 ns'),
               ('api_call_scope', 'Legacy api_call scope'), ('rum_error_count', 'RUM errors')]
    completed = [row for row in rows if row.get('phase') == 'complete']
    warmup = [row for row in rows if row.get('phase') == 'warmup_complete']
    raw_columns = identity + [('metric', 'Event metric'), ('value', 'Event value'),
                              ('sample_count', 'Samples')] + metrics
    return ('<div class="stress-evidence"><p class="data-note">'
            'These are event records, not individual samples. Event value follows the event metric; '
            'a start value of 1 is a lifecycle marker, not a sample count. '
            'Android start/produce records do not include duration quantiles or HTTP failure totals; '
            'read complete records for measured results and warmup_complete for warmup. '
            'SDK-off baselines have no SDK call-group duration. Other absent fields remain N/A; '
            'N/A never means zero.</p>'
            '<h4>Measured completion records</h4>' + table(completed, raw_columns)
            + '<details><summary>Warmup completion records</summary>' + table(warmup, raw_columns)
            + '</details><details><summary>All stress events in source order</summary>'
            + table(rows, raw_columns) + '</details></div>')


def repeated(values):
    return repeated_metrics({'value': values})['value']


def environment_card(index, conditions, *, case_label=None):
    """Show a readable identity first and retain complete recorded evidence."""
    device = conditions.get('device')
    if isinstance(device, dict):
        target = [device.get('model') or conditions.get('native_platform') or conditions.get('platform')]
        os_version = device.get('release') or device.get('os_version')
        if os_version:
            target.append(f'{conditions.get("native_platform") or conditions.get("platform") or "OS"} {os_version}')
        if device.get('api_level') is not None:
            target.append(f'API {device["api_level"]}')
        if device.get('abi'):
            target.append(device['abi'])
        if device.get('simulator') is True:
            target.append('Simulator')
        elif device.get('simulator') is False:
            target.append('Physical device')
        device_detail = ('<details><summary>Device metadata</summary><pre>'
                         + display(json.dumps(device, ensure_ascii=False, sort_keys=True, indent=2))
                         + '</pre></details>')
    else:
        target = [device or 'N/A']
        device_detail = ''
    platform = conditions.get('platform')
    framework = conditions.get('framework')
    context_parts = [platform] if platform else []
    if framework and framework != platform:
        context_parts.append(framework)
    context = ' / '.join(str(value) for value in context_parts)
    creator = conditions.get('creator_version')
    framework_version = ('<p class="environment-context">Cocos Creator: ' + display(creator) + '</p>'
                         if creator not in (None, '') else '')
    target_html = ' · '.join('<span>' + display(value) + '</span>' for value in target if value)
    versions = '<br>'.join(display(line) for line in sdk_versions_text(conditions).splitlines())
    build = conditions.get('build_identity')
    build_text = str(build) if build not in (None, '') else 'N/A'
    return ('<article class="environment-card"><h3>' + display(case_label or chart_case_label(index, conditions))
            + '</h3><div class="environment-grid">'
            + '<div><h4>Device</h4><p class="environment-primary">' + target_html
            + '</p><p class="environment-context">' + display(context or 'N/A') + '</p>'
            + framework_version + device_detail + '</div>'
            + '<div><h4>SDK versions</h4><p class="environment-versions">' + versions + '</p></div>'
            + '<div><h4>Build identity</h4><p><code>' + display(build_text) + '</code></p></div>'
            + '<div><h4>Collector version</h4><p>'
            + display((conditions.get('measurement_contract') or {}).get('collector_version'))
            + '</p></div></div></article>')


def matrix_environment_cards(groups):
    """Share identical displayed environments without merging case statistics."""
    environments = {}
    for index, group in enumerate(groups, 1):
        condition = group['conditions']
        identity = {key: condition.get(key) for key in
                    ('device', 'platform', 'native_platform', 'framework', 'creator_version', 'build_identity')}
        identity['sdk_versions'] = sdk_versions_text(condition)
        identity['collector_version'] = (condition.get('measurement_contract') or {}).get('collector_version')
        key = json.dumps(identity, sort_keys=True)
        entry = environments.setdefault(key, {'index': index, 'condition': condition, 'labels': []})
        entry['labels'].append(chart_case_label(index, condition))
    return [environment_card(item['index'], item['condition'], case_label=' / '.join(item['labels']))
            for item in environments.values()]


def evidence_details(identifier, title, content):
    return (f'<details class="evidence-detail" id="{identifier}"><summary>{display(title)}</summary>'
            + '<div class="evidence-body">' + content + '</div></details>')


def evidence_link(identifier, label='View data evidence'):
    return f'<a class="evidence-link" href="#{identifier}">{display(label)} <span aria-hidden="true">↗</span></a>'


def report_block(identifier, title, content, *, evidence_id=None):
    return (f'<div class="report-block" id="{identifier}"><div class="block-heading"><h3>{display(title)}</h3>'
            + (evidence_link(evidence_id) if evidence_id else '') + '</div>' + content + '</div>')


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
    applied = run.get('applied_config')
    if isinstance(applied, dict):
        applied = {key: value for key, value in applied.items() if key != 'run_id'}
    work = {key: value for key, value in requested.get('workload', {}).items() if key not in ('repetitions', 'scenarios')}
    result = {key: run.get(key) for key in (
        'platform', 'framework', 'native_platform', 'device', 'build_type', 'sdk_version', 'native_version',
        'session_replay_version', 'diagnostics_version', 'plugin_version',
        'sdk_versions', 'native_sdk_versions', 'build_identity', 'creator_version', 'scene_hash', 'scenario', 'engine', 'http_workload_id',
        'workload_definition', 'config', 'cache_isolation', 'ios_gate_evidence_digest', 'evidence_kind', 'synthetic_fixture')}
    duration_definitions = [
        {name: {key: stats[key] for key in ('scope', 'quantile_method', 'relative_error_bound', 'absolute_error_floor_ns')}
         for name, stats in duration_statistics(row, run.get('platform')).items()}
        for row in data['stress'] if row.get('phase') == 'complete'
    ]
    result.update(identity=report_identity(run), measurement_contract=contract(run), duration_definitions=duration_definitions,
                  execution_class=execution_class(run), workload=work,
                  measurement=requested.get('measurement'), modules=requested.get('modules'),
                  sdk_config=requested.get('sdk_config'), effective_config=run.get('effective_config'),
                  applied_config=applied,
                  requested_engine=requested.get('engine'), replay_enabled=requested.get('replay_enabled'),
                  initial_thermal_state=run.get('environment', {}).get('thermal_state'),
                  low_power_mode=run.get('environment', {}).get('low_power_mode'),
                  frame_sources=sorted({row.get('source', 'unknown') for row in data['frame_samples'] if row.get('phase') == 'measured'}),
                  api_quantile_methods=sorted({row.get('api_quantile_method', 'unrecorded') for row in data['stress'] if row.get('phase') == 'complete'}))
    if run.get('native_platform') == 'ios':
        thermal = pair_context_reasons({'run': {'kind': 'sdk_total', 'current': data, 'reference': data}})['run']
        result.update(thermal_policy=thermal['thermal_policy'], thermal_reasons=thermal['thermal_reasons'])
        if not thermal['thermal_reasons']:
            # Pool nominal/fair repetitions under the same permitted heat band.
            # Each row retains the actual launch state; raw artifacts stay intact.
            result['initial_thermal_state'] = 'nominal_or_fair'
    return redact(result)


def run_statistics(data):
    run, summary = data['run'], data['summary']
    complete, event, reasons = workload_validity_reasons(run, summary, data['stress'], data['compatibility'])
    duration, target = event.get('duration_ms'), run.get('config', {}).get('duration_seconds')
    resources = summarize_resources(data['resource_samples'])
    frames = summarize_frames(data['frame_samples'])
    coverage = target * 900 if numeric(target) and target > 0 else float('inf')
    metrics = {key: value['avg'] if value['coverage_ms'] >= coverage else None for key, value in resources.items()}
    metrics.update({key + '_peak': resources[key]['max'] if resources[key]['coverage_ms'] >= coverage else None
                    for key in ('cpu_process_pct_total', 'memory_phys_footprint_bytes', 'thread_count', 'fd_count', 'network_workload_bytes_per_sec')})
    metrics.update({key: frames[key] if isinstance(frames['foreground_duration_ms'], (int, float))
                    and frames['foreground_duration_ms'] >= coverage else None
                    for key in ('render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio')})
    target_rate = run.get('config', {}).get('rate_per_second')
    throughput = workload_throughput({'run': {'event': event,
        'target_rate_per_second': target_rate}})['run']
    metrics.update(actual_rate_per_second=throughput['actual_rate_per_second'],
                   throughput_ratio=throughput['throughput_ratio'],
                   completed_throughput_ratio=throughput.get('completed_throughput_ratio'),
                   budget_completion_ratio=throughput.get('budget_completion_ratio'))
    for quantile in ('p95', 'p99'):
        ns = event.get(f'api_call_{quantile}_ns')
        metrics[f'api_call_{quantile}_ms'] = ns / 1e6 if numeric(ns) else None
    metrics.update({key: event.get(key) if numeric(event.get(key)) else None
                    for key in ('log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count')})
    metrics.update(extra_metrics(event, resources, data['resource_samples'], run.get('platform'), coverage))
    metrics['uploaded_count'] = data.get('uploaded_events', {}).get('value')
    if run.get('platform') == 'cocos':
        metrics.update(cocos_scene_statistics(data['frame_samples']))
    metrics.update(replay_statistics(data['replay_samples']))
    metric_coverage = {key: value['coverage_ms'] for key, value in resources.items()}
    metric_coverage['throughput_ratio'] = duration if numeric(duration) else None
    metric_coverage['render_fps'] = frames.get('foreground_duration_ms')
    return {'valid': not reasons, 'reasons': reasons, 'metrics': metrics,
            'sdk_event_cache_evidence': event_cache_evidence(data['resource_samples']),
            'resource_peak_provenance': {key: {field: value for field, value in resources[key].items()
                                             if field.startswith('peak_') or field == 'raw_interval_max'}
                                         for key in ('cpu_process_pct_total', 'cpu_process_pct_single_core')},
            'resource_phases': summarize_resource_phases(data['resource_samples']),
            'throughput_provenance': {key: throughput.get(key) for key in
                                      ('count_source', 'rate_availability_reason',
                                       'ratio_availability_reason', 'target_rate_per_second',
                                       'load_basis', 'budget_ratios', 'budget_availability_reason',
                                       'completed_throughput_ratio', 'budget_completion_ratio', 'limiting_budgets')},
            'frame_sources': frames['sources'],
            'resource_coverage_ms': {key: value['coverage_ms'] for key, value in resources.items()},
            'metric_coverage_ms': metric_coverage}


def linked_pair(data, baseline, current_stats, baseline_stats, kind='sdk_total'):
    result = comparison(data, baseline, kind)
    if not result['eligible']:
        return {'eligible': False, 'reasons': result['reasons'], 'metrics': {},
                'strict_eligible': False, 'strict_reasons': result['strict_reasons']}
    a, b = current_stats['metrics'], baseline_stats['metrics']
    metrics = {}
    for key, delta in result['deltas'].items():
        covered = numeric(a.get(key)) and numeric(b.get(key))
        metrics[key + '_delta'] = delta['absolute'] if covered else None
        metrics[key + '_relative_pct'] = delta['relative_pct'] if covered else None
    same_source = current_stats['frame_sources'] == baseline_stats['frame_sources'] and bool(current_stats['frame_sources'])
    peak_keys = ('thread_count_peak', 'fd_count_peak', *(key + '_max' for key in METRICS))
    extra_pairs = {key: {'current': a.get(key), 'reference': b.get(key)} for key in peak_keys}
    extra_pairs['render_fps'] = {'current': a.get('render_fps') if same_source else None,
                                 'reference': b.get('render_fps') if same_source else None}
    extras = paired_deltas(extra_pairs)
    for key in peak_keys:
        metrics[key + '_delta'] = extras[key]['absolute']
    metrics['render_fps_relative_pct'] = extras['render_fps']['relative_pct']
    reference_key = 'baseline_run_id' if kind == 'sdk_total' else 'replay_control_run_id'
    return {'eligible': True, reference_key: baseline['run']['run_id'], 'comparison_kind': kind, 'reasons': [], 'metrics': metrics,
            'strict_eligible': result['strict_eligible'], 'strict_reasons': result['strict_reasons']}


def link_value(links, identifier, key='baseline_run_id'):
    """Legacy links are baseline strings; new links name both reference kinds."""
    value = links.get(identifier)
    if isinstance(value, str):
        return value if key == 'baseline_run_id' else None
    if isinstance(value, dict):
        return value.get(key)
    return None


def acceptance_evidence(profile, summaries, run_rows, records):
    """Project raw-backed repeated facts onto a declared acceptance profile."""
    if not isinstance(profile, dict):
        raise ValueError('Acceptance profile must be a JSON object')
    target_policy = profile.get('target') if isinstance(profile.get('target'), dict) else {}
    by_run = {row['run_id']: row for row in run_rows}
    runs = [records[identifier]['data']['run'] for identifier in by_run]
    def common(values):
        return values[0] if values and values[0] is not None and all(value == values[0] for value in values) else None
    platform = common([run.get('platform') for run in runs])
    devices = [run.get('device') if isinstance(run.get('device'), dict) else {} for run in runs]
    device_model = common([device.get('model') for device in devices])
    simulator = common([device.get('simulator') for device in devices])
    build_type = common([run.get('build_type') for run in runs])
    synthetic = False if runs and all(run.get('synthetic') is False and
                                      run.get('evidence_kind') != 'synthetic_report_fixture' for run in runs) else None
    isolation_rows = [run.get('isolation_evidence') for run in runs]
    launch_ids = [row.get('launch_id') if isinstance(row, dict) else None for row in isolation_rows]
    # Preserve formal uncertainty while using identity-matched native diagnostics
    # and runner sidecars for the narrower workload/engineering assessment.
    recorded_execution = bool(runs) and all(
        records[identifier]['data']['execution_provenance']['recorded'] for identifier in by_run)
    isolated = bool(runs) and all(isinstance(row, dict) and
                                  row.get('process_identity_verified') is True and
                                  row.get('clean_storage_verified') is True and
                                  row.get('previous_round_pending') is False and
                                  isinstance(row.get('launch_id'), str) and row['launch_id']
                                  for row in isolation_rows) and len(set(launch_ids)) == len(launch_ids)
    device_models = target_policy.get('device_models')
    device_tier = (target_policy.get('device_tier') if isinstance(device_models, list) and
                   device_model in device_models else None)
    target = {'platform': platform, 'device_tier': device_tier,
              'device_model': device_model,
              'target_kind': 'physical' if simulator is False else None,
              'simulator': simulator, 'build_type': build_type,
              'synthetic': synthetic,
              'recorded_device_execution': recorded_execution,
              'isolation': 'fresh_process_clean_storage' if isolated else None}
    catalog = ACCEPTANCE_CATALOG['metrics']
    cases = {}
    policies = profile.get('cases')
    if not isinstance(policies, dict):
        raise ValueError('Acceptance profile cases must be a JSON object')
    for group in summaries:
        identifier = group['group_id']
        members = [by_run[run_id] for run_id in group['run_ids']]
        def same_status(key):
            return common([row['status_dimensions'].get(key) for row in members])
        metrics = {}
        policy = policies.get(identifier, {})
        native = group['conditions'].get('native_platform') or platform
        required_metrics = ['cpu_process_pct_total',
                            'memory_pss_kb' if native == 'android' else 'memory_phys_footprint_bytes']
        if platform == 'cocos':
            required_metrics.append('render_fps')
        data_metrics = {}
        rules = policy.get('rules', []) if isinstance(policy, dict) else []
        for rule in [*rules, *({'metric_id': key} for key in required_metrics)]:
            metric_id = rule.get('metric_id') if isinstance(rule, dict) else None
            if not isinstance(metric_id, str):
                continue
            definition = metric_definition(metric_id, group['conditions'])
            contract_versions = [contract(records[row['run_id']]['data']['run']).get('version') for row in members]
            if not definition or platform not in definition['platforms'] or not contract_versions or any(version != 1 for version in contract_versions):
                definition = {}
            else:
                definition = {key: definition[key] for key in ('version', 'unit', 'scope', 'method')}
            paired = definition.get('method') in ('median_of_independent_paired_differences',
                                                   'median_of_independent_paired_relative_changes')
            stats = (group['paired_deltas'] if paired else group['metrics']).get(metric_id, {})
            if paired:
                base_metric = 'render_fps' if metric_id == 'render_fps_relative_pct' else metric_id.removesuffix('_delta')
                valid = [row for row in members if row['pair']['eligible'] and
                         numeric(row['pair']['metrics'].get(metric_id))]
                coverages = []
                for row in valid:
                    reference = records[row['pair']['baseline_run_id']]
                    coverage = [row['metric_coverage_ms'].get(base_metric),
                                reference['statistics']['metric_coverage_ms'].get(base_metric)]
                    coverages.append(min(coverage) if all(numeric(value) for value in coverage) else None)
                    if contract(reference['data']['run']).get('version') != 1:
                        definition = {}
            else:
                valid = [row for row in members if numeric(row['metrics'].get(metric_id))]
                coverages = [row['metric_coverage_ms'].get(metric_id) for row in valid]
                if metric_id == 'throughput_ratio' and any(
                        row['throughput_provenance'].get('count_source') != 'sample_completed_count' for row in valid):
                    definition = {}
            minimum = min(coverages) if coverages and all(numeric(value) for value in coverages) else None
            facts = {'median': stats.get('median'), 'min': stats.get('min'),
                                  'max': stats.get('max'), 'count': stats.get('count'),
                                  'round_ids': [row['run_id'] for row in valid],
                                  'minimum_run_coverage_ms': minimum,
                                  'definition': definition}
            if metric_id in required_metrics:
                # Coverage/availability evidence has no resource-value budget.
                data_metrics[metric_id] = facts
            if any(item.get('metric_id') == metric_id for item in rules):
                metrics[metric_id] = facts
            if paired and len({row['pair']['baseline_run_id'] for row in valid}) < len(valid):
                # Reusing a baseline does not supply independent paired evidence.
                metrics[metric_id]['count'] = len({row['pair']['baseline_run_id'] for row in valid})
        cases[identifier] = {'status': {key: same_status(key) for key in
                                        ('execution', 'measurement', 'delivery')},
                             'delivery_evidence_reasons': sorted({reason for row in members
                                 for reason in row['status_dimensions'].get('delivery_evidence_reasons', [])}),
                             'execution_provenance_reasons': [run_id + ': ' + reason
                                 for run_id in group['run_ids']
                                 for reason in records[run_id]['data']['execution_provenance']['reasons']],
                             'analytical_comparison_eligible': (group['conditions'].get('scenario') == 'baseline' or
                                                               (group['paired_repetitions'] >= 3 and group['independent_baselines'] >= 3)),
                             'comparison_eligible': (group['conditions'].get('scenario') == 'baseline' or
                                                     (group['strict_paired_repetitions'] >= 3 and
                                                      len({row['pair']['baseline_run_id'] for row in members
                                                           if row['pair']['strict_eligible']}) >= 3)),
                             'metrics': metrics, 'data_metrics': data_metrics}
    return {'profile': profile, 'target': target, 'cases': cases}


def summarize(paths, links=None, thresholds=None, *, allowed_platforms=('ios', 'cocos', 'android'), planned_excluded=(), acceptance_profile=None, acceptance_policy='none', compatibility_paths=(), assessment_scope='workload', review_context=None):
    if assessment_scope not in ('workload', 'engineering', 'acceptance'):
        raise ValueError('Assessment scope must be workload, engineering or acceptance')
    links = links or {}; thresholds = {**THRESHOLDS, **(thresholds or {})}
    pending = [row for row in planned_excluded if row.get('case_status') == 'pending']
    records, excluded, groups = {}, [row for row in planned_excluded if row.get('case_status') != 'pending'], defaultdict(list)
    duplicate_ids = set()
    reserved_positions = {row['matrix_order'] for row in planned_excluded
                          if isinstance(row.get('matrix_order'), int)}
    observed_positions = (index for index in range(len(paths) + len(planned_excluded))
                          if index not in reserved_positions)
    for path, position in zip(paths, observed_positions):
        try:
            data = load_run(path)
            if data['run'].get('platform') not in allowed_platforms:
                raise ValueError('Unsupported report platform for this entry point')
            identifier = data['run']['run_id']
            if identifier in records:
                duplicate_ids.add(identifier)
                raise ValueError('Duplicate run_id is not an independent repetition')
            stats = run_statistics(data)
            records[identifier] = {'data': data, 'path': path, 'statistics': stats,
                                   'matrix_order': position}
        except (ValueError, OSError, TypeError, KeyError) as error:
            excluded.append({'path': str(path), 'reason': str(error)})
    for identifier in duplicate_ids:
        records.pop(identifier, None)  # Do not arbitrarily choose one conflicting copy.
    run_rows = []
    sdk_traffic = []
    observed_statuses = {}
    for identifier, record in records.items():
        data, stats = record['data'], record['statistics']
        dimensions = status_dimensions(data['run'], data['summary'],
                                       {'reasons': stats['reasons']})
        observed_statuses[identifier] = dimensions
        if not stats['valid']:
            excluded.append({'run_id': identifier, 'path': str(record['path']),
                             'reason': '; '.join(stats['reasons']), 'metrics': stats['metrics'],
                             'throughput_provenance': stats['throughput_provenance'],
                             'metric_coverage_ms': stats['metric_coverage_ms'],
                             'status_dimensions': dimensions})
            continue
        traffic = traffic_record(record['path'], data['run'], data['stress'], dimensions)
        if traffic is not None:
            sdk_traffic.append(traffic)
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
        for candidate in (pair, replay_pair):
            candidate.setdefault('strict_eligible', False)
            candidate.setdefault('strict_reasons', candidate['reasons'])
        condition = conditions(data)
        canonical = json.dumps(condition, sort_keys=True, ensure_ascii=False)
        group_id = hashlib.sha256(canonical.encode()).hexdigest()[:16]
        row = {'run_id': identifier, 'group_id': group_id, 'metrics': stats['metrics'],
               'initial_thermal_state': data['run'].get('environment', {}).get('thermal_state'),
               'normalization_sources': data.get('normalization_sources', []),
               'cache_isolation_evidence': data['run'].get('cache_isolation_evidence'),
               'execution_provenance': data['execution_provenance'],
               'sdk_event_cache_evidence': stats['sdk_event_cache_evidence'],
               'uploaded_events': data.get('uploaded_events', {}),
               'network_images': data.get('network-images', []),
               'throughput_provenance': stats['throughput_provenance'],
               'resource_coverage_ms': stats['resource_coverage_ms'],
               'resource_phases': stats['resource_phases'],
               'resource_peak_provenance': stats['resource_peak_provenance'],
               'metric_coverage_ms': stats['metric_coverage_ms'],
               'pair': pair, 'replay_pair': replay_pair,
               'status_dimensions': dimensions,
               'workflow_status': data['summary'].get('workflow_status', data['summary'].get('status')),
               'upload_status': (data['summary'].get('upload_completion') or {}).get('status')}
        from upload_settlement import read_recovery_attempts
        row['upload_recovery_attempts'] = read_recovery_attempts(record['path'])
        run_rows.append(row)
        groups[canonical].append(row)
    summaries = []
    for canonical, rows in groups.items():
        condition = json.loads(canonical)
        keys = sorted({key for row in rows for key in row['metrics']})
        metrics = repeated_metrics({key: [row['metrics'].get(key) for row in rows] for key in keys})
        pairs = [row['pair'] for row in rows if row['pair']['eligible']]
        strict_pair_count = sum(pair.get('strict_eligible') is True for pair in pairs)
        pair_keys = sorted({key for pair in pairs for key in pair['metrics']})
        deltas = repeated_metrics({key: [pair['metrics'].get(key) for pair in pairs] for key in pair_keys})
        baseline_count = len({pair['baseline_run_id'] for pair in pairs})
        replay_pairs = [row['replay_pair'] for row in rows if row['replay_pair']['eligible']]
        strict_replay_pair_count = sum(pair.get('strict_eligible') is True for pair in replay_pairs)
        replay_keys = sorted({key for pair in replay_pairs for key in pair['metrics']})
        replay_deltas = repeated_metrics({key: [pair['metrics'].get(key) for pair in replay_pairs] for key in replay_keys})
        control_count = len({pair['replay_control_run_id'] for pair in replay_pairs})
        status = condition['execution_class']
        concerns = []
        if len(rows) < 3:
            concerns.append('Fewer than three valid independent repetitions')
        if condition['scenario'] != 'baseline' and (len(pairs) < 3 or baseline_count < 3):
            concerns.append('Fewer than three analytical workload pairs with independent baselines')
        if condition['scenario'] != 'baseline' and strict_pair_count < 3:
            concerns.append('Fewer than three strict pairs with verified execution, measurement and whole-round delivery')
        if condition['platform'] == 'cocos' and condition['scenario'] != 'baseline' and condition.get('replay_enabled') is True and (len(replay_pairs) < 3 or control_count < 3):
            concerns.append('Fewer than three analytical Replay pairs with independent no-Replay controls')
        if condition['platform'] == 'cocos' and condition['scenario'] != 'baseline' and condition.get('replay_enabled') is True and strict_replay_pair_count < 3:
            concerns.append('Fewer than three strict Replay pairs with verified delivery')
        if condition['initial_thermal_state'] is None or condition['low_power_mode'] is None:
            concerns.append('Initial thermal/power metadata unavailable')
        elif (condition.get('thermal_policy') != 'ios_nominal_fair_v1' and condition['initial_thermal_state'] != 0
              or condition['low_power_mode'] is not False):
            concerns.append('Initial thermal/power conditions require review')
        concerns.extend(condition.get('thermal_reasons', []))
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
        if assessment_scope != 'workload':
            flag('throughput_ratio', thresholds['throughput_ratio_min'], True, 'Actual throughput below target review line')
            flag('render_fps_relative_pct', -thresholds['fps_drop_pct'], True, 'FPS drop relative to matched baseline')
            flag('cpu_process_pct_total_delta', thresholds['cpu_delta_pp'], False, 'CPU increase in percentage points')
            for key in ('memory_phys_footprint_bytes_delta', 'memory_resident_bytes_delta'):
                flag(key, thresholds['memory_delta_mib'] * 1048576, False, 'Memory increase; inspect this native metric independently')
            flag('memory_pss_kb_delta', thresholds['memory_delta_mib'] * 1024, False, 'Android PSS increase')
        summaries.append({'group_id': rows[0]['group_id'], 'conditions': condition, 'status': status,
                          'run_ids': [row['run_id'] for row in rows], 'valid_repetitions': len(rows),
                          'paired_repetitions': len(pairs), 'strict_paired_repetitions': strict_pair_count,
                          'independent_baselines': baseline_count,
                          'replay_paired_repetitions': len(replay_pairs),
                          'strict_replay_paired_repetitions': strict_replay_pair_count,
                          'independent_replay_controls': control_count,
                          'replay_paired_deltas': replay_deltas,
                          'metrics': metrics, 'paired_deltas': deltas, 'concerns': concerns, 'review_flags': flags})
    summaries.sort(key=lambda group: (
        {'baseline': 0, 'sdk_light': 1, 'sdk_medium': 2}.get(group['conditions'].get('scenario'), 3),
        group['conditions'].get('config', {}).get('rate_per_second') or 0,
        group['group_id']))
    rejected_with_status = sum(not record['statistics']['valid'] for record in records.values())
    run_status = report_status(observed_statuses,
                                  planned_count=len(paths) + len(planned_excluded),
                                  excluded_count=len(excluded) - rejected_with_status,
                                  analysis_ready=True,
                                  comparison_eligible=all(group['conditions'].get('scenario') == 'baseline' or
                                                          group['strict_paired_repetitions'] >= 3
                                                          for group in summaries))
    policy_source = {'kind': 'custom'} if acceptance_profile is not None else {'kind': 'none'}
    if acceptance_profile is None and acceptance_policy == 'default' and summaries:
        acceptance_profile, policy_source = resolve_default_acceptance(summaries)
    acceptance = (acceptance_evidence(acceptance_profile, summaries, run_rows, records)
                  if acceptance_profile is not None else None)
    if acceptance is not None:
        group_statuses = {identifier: {**item['status'], 'verdict': 'not_applicable'}
                          for identifier, item in acceptance['cases'].items()}
        parent_status = report_status(group_statuses,
                                      planned_count=len(summaries) + len(excluded) + len(pending),
                                      excluded_count=len(excluded), analysis_ready=True,
                                      comparison_eligible=all(item['comparison_eligible'] is True
                                                              for item in acceptance['cases'].values()),
                                      acceptance=acceptance)
    else:
        parent_status = run_status
    parent_status['assessment_scope'] = assessment_scope
    result = {'schema_version': 1, 'generator_version': GENERATOR_VERSION, 'statistic_scope': 'Median/min/max of per-run values; per-run frame quantiles merge raw frames first',
            'acceptance_gate': 'evaluated' if acceptance else 'not_evaluated',
            'acceptance_input': selected_acceptance_input(acceptance) if acceptance else None,
            'acceptance_policy_source': policy_source,
            'recommendation': None, 'thresholds': (thresholds if assessment_scope != 'workload' else
                                                   {'throughput_ratio_min': thresholds['throughput_ratio_min']}),
            'report_status': parent_status, 'run_report_status': run_status,
            'assessment': report_assessment(parent_status),
            'groups': summaries, 'runs': run_rows, 'sdk_traffic': sdk_traffic,
            'compatibility': collect_compatibility(
                [(records[row['run_id']]['data'], records[row['run_id']]['path']) for row in run_rows], compatibility_paths),
            'traffic_case_order': {row['run_id']: records[row['run_id']]['matrix_order']
                                   for row in run_rows},
            'pending': pending, 'excluded': excluded}
    return attach_review_context(result, review_context)


def workload_target(condition):
    definition = condition.get('workload_definition') or {}
    count, duration = definition.get('planned_sample_count'), definition.get('planned_duration_ms')
    if definition.get('implementation_id') in ('cocos-gameplay-scripted-v1', 'cocos-gameplay-scripted-v2', 'android-native-browsing-v1', 'android-native-browsing-v2', 'android-native-browsing-v3', 'android-native-browsing-v4', 'ios-native-browsing-v4', 'android-native-browsing-v5', 'ios-native-browsing-v5'):
        return count * 1000 / duration if numeric(count) and numeric(duration) and duration > 0 else None
    return (condition.get('config') or {}).get('rate_per_second')


def condition_label(condition):
    config = condition.get('config') or {}
    engine = condition.get('requested_engine') or {}
    label = f"{condition.get('platform')} / {condition.get('scenario')} / {workload_target(condition)} samples/s"
    if (condition.get('workload_definition') or {}).get('implementation_id') in ('cocos-gameplay-scripted-v1', 'cocos-gameplay-scripted-v2', 'android-native-browsing-v1', 'android-native-browsing-v2', 'android-native-browsing-v3', 'android-native-browsing-v4', 'ios-native-browsing-v4', 'android-native-browsing-v5', 'ios-native-browsing-v5'):
        label += ' / scripted browsing' if condition['workload_definition'].get('tier') == 'light' else ' / mixed inputs with matched browsing'
    if condition.get('platform') == 'cocos':
        if (condition.get('workload_definition') or {}).get('implementation_id') in ('cocos-gameplay-scripted-v1', 'cocos-gameplay-scripted-v2'):
            label = label.replace('scripted browsing', 'scripted gameplay').replace('matched browsing', 'matched gameplay')
        replay = (condition.get('sdk_config') or {}).get('replay') or {}
        state = 'on' if condition.get('replay_enabled') is True and condition.get('scenario') != 'baseline' else 'off' if condition.get('replay_enabled') is False or condition.get('scenario') == 'baseline' else 'unrecorded'
        label += f" / {engine.get('scene', '?')} / game {engine.get('target_fps', '?')} FPS {engine.get('quality', '?')} / Replay {state} · {replay.get('captureFps', '?')} FPS {replay.get('imagePolicy', {}).get('quality', '?')}"
    return label


def chart_case_label(index, condition):
    """Stable short name shared by the matrix's charts and tables."""
    return f'C{index} {condition.get("scenario") or "unknown"}'


def comparison_group_references(summary):
    """Return the existing eligible baseline links without inferring new pairs."""
    groups = {group['group_id']: group for group in summary['groups']}
    run_groups = {run['run_id']: run['group_id'] for run in summary['runs']}
    references = {}
    for run in summary['runs']:
        pair = run.get('pair') or {}
        baseline = run_groups.get(pair.get('baseline_run_id')) if pair.get('eligible') else None
        if baseline and groups[baseline]['conditions'].get('scenario') == 'baseline':
            references.setdefault(run['group_id'], set()).add(baseline)
    return references


def comparison_group_order(summary):
    """Keep recorded case identities; adjacency follows verified pair links only."""
    groups = {group['group_id']: group for group in summary['groups']}
    references = comparison_group_references(summary)
    deferred = {next(iter(baselines)) for baselines in references.values() if len(baselines) == 1}
    ordered, seen = [], set()
    for group in summary['groups']:
        if group['conditions'].get('scenario') == 'baseline' and group['group_id'] in deferred:
            continue
        baselines = references.get(group['group_id'], set())
        for identifier in ([next(iter(baselines))] if len(baselines) == 1 else []) + [group['group_id']]:
            if identifier in groups and identifier not in seen:
                ordered.append(groups[identifier])
                seen.add(identifier)
    return ordered + [group for group in summary['groups'] if group['group_id'] not in seen]


def comparison_baseline_indices(summary, selected):
    """Resolve only unambiguous eligible baselines present in this chart."""
    references = comparison_group_references(summary)
    positions = {group['group_id']: index for index, group in enumerate(selected) if group}
    result = []
    for group in selected:
        baselines = references.get(group['group_id'], set()) if group else set()
        result.append(positions.get(next(iter(baselines))) if len(baselines) == 1 else None)
    return result


def comparison_bar_group_labels(summary):
    """Layout families require one unambiguous, eligible baseline group."""
    labels = {group['group_id']: chart_case_label(index, group['conditions'])
              for index, group in enumerate(summary['groups'], 1)}
    references = comparison_group_references(summary)
    anchors = {identifier: next(iter(baselines)) for identifier, baselines in references.items()
               if len(baselines) == 1}
    anchors.update({baseline: baseline for baseline in list(anchors.values())})
    return {labels[identifier]: labels[baseline] for identifier, baseline in anchors.items()}


def traffic_repetition_groups(groups, ordered=None):
    """Traffic uses the same configuration boundaries and labels as resource charts."""
    indices = {group['group_id']: index for index, group in enumerate(groups, 1)}
    return [{'group_id': group['group_id'], 'label': chart_case_label(indices[group['group_id']], group['conditions']),
             'scenario': group['conditions'].get('scenario'), 'run_ids': group['run_ids']}
            for group in (ordered or groups)]


def ios_comparison_panels(summary):
    """Keep configuration variants with their validated common baseline."""
    groups = {group['group_id']: group for group in summary['groups']
              if group['conditions'].get('platform') == 'ios'}
    labels = {group['group_id']: chart_case_label(index, group['conditions'])
              for index, group in enumerate(summary['groups'], 1)}
    run_groups = {run['run_id']: run['group_id'] for run in summary['runs']}
    references = defaultdict(set)
    for run in summary['runs']:
        pair = run.get('pair') or {}
        baseline = run_groups.get(pair.get('baseline_run_id'))
        if pair.get('eligible') and baseline in groups and run['group_id'] in groups:
            references[run['group_id']].add(baseline)
    cohorts = defaultdict(list)
    for group in comparison_group_order(summary):
        baselines = references.get(group['group_id'], set())
        if len(baselines) == 1:
            baseline = next(iter(baselines))
            if groups[baseline]['conditions'].get('scenario') == 'baseline':
                cohorts[baseline].append(group)
    panels, claimed = [], set()
    for baseline, variants in cohorts.items():
        selected = [groups[baseline], *variants]
        panels.append(([labels[group['group_id']] for group in selected], selected))
        claimed.update(group['group_id'] for group in selected)
    # Preserve legacy scenario cohorts for runs without validated pair links.
    remaining = [group for group in groups.values() if group['group_id'] not in claimed]
    for overview, selected in ios_scenario_panels(remaining):
        panels.append(([labels[group['group_id']] if group else item['scenario']
                        for item, group in zip(overview, selected)], selected))
    return panels


def replay_state(condition):
    if condition.get('scenario') == 'baseline':
        return 'off'
    if condition.get('platform') == 'cocos':
        enabled = condition.get('replay_enabled')
    else:
        modules = (condition.get('applied_config') or {}).get('modules') or {}
        enabled = modules.get('replay_initialized')
        if not isinstance(enabled, bool):
            enabled = (condition.get('config') or {}).get('enable_session_replay')
    return 'on' if enabled is True else 'off' if enabled is False else 'unrecorded'


def ios_scenario_panels(groups):
    """Display recorded scenarios without pooling baseline loads or unlike settings."""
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
    for members in cohorts.values():
        labels = [scenario for scenario in SCENARIOS
                  if any(group['conditions'].get('scenario') == scenario for _, group in members)]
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
            overview.append({'scenario': scenario, 'configuration': f'{identifier} {scenario}' if identifier else None,
                             'rate': (group['conditions'].get('config') or {}).get('rate_per_second') if group else None,
                             'scope': 'Recorded configuration' if group else 'Missing or ambiguous configuration; see exact groups below'})
        panels.append((overview, selected))
    return panels


def ios_panel_rows(overview, selected):
    rows = scenario_rows(selected, [item['scenario'] for item in overview])
    for row, item in zip(rows, overview):
        if item['configuration']:
            row['chart_id'] = item['configuration']
    return rows


def ios_scenario_charts(groups):
    return ''.join('<div class="chart-grid">' + ''.join(ios_chart(spec, ios_panel_rows(overview, selected)) for spec in IOS_CHARTS['resources'] if not any(item['key'].startswith('network_') for item in spec['series'])) + '</div>' for overview, selected in ios_scenario_panels(groups))


def ios_overhead_charts(selected, overview=None):
    rows = [row for row in (ios_panel_rows(overview, selected) if overview else scenario_rows(selected))
            if row['scenario'] != 'baseline']
    charts = []
    for spec in IOS_CHARTS['overhead']:
        if any(numeric(row.get(series['key'])) for row in rows for series in spec['series']):
            charts.append(ios_chart(spec, rows))
        else:
            charts.append('<div class="chart-card"><h4>' + display(spec['title']) + '</h4>'
                          '<p class="data-note">Comparison unavailable: no eligible paired measurements for this chart. This is not zero overhead or missing raw observations. See the baseline comparison reasons below.</p></div>')
    return '<div class="chart-grid">' + ''.join(charts) + '</div>'


def ios_resource_observations(groups):
    rows = []
    for index, group in enumerate(groups, 1):
        condition = group['conditions']
        if condition.get('platform') != 'ios':
            continue
        metrics = group['metrics']
        memory = metrics.get('memory_phys_footprint_bytes', {}).get('median')
        rows.append({'configuration': chart_case_label(index, condition),
                     'rate': (condition.get('config') or {}).get('rate_per_second'),
                     'cpu': metrics.get('cpu_process_pct_total', {}).get('median'),
                     'memory': memory / 1048576 if numeric(memory) else None,
                     'threads': metrics.get('thread_count_peak', {}).get('max'),
                     'fd': metrics.get('fd_count_peak', {}).get('max')})
    if not rows:
        return ''
    return ('<h4>Observed resource values (not baseline deltas)</h4>'
            '<p class="data-note">CPU and footprint are medians of per-run duration-weighted means. Thread and FD peaks are maxima across runs. Different workloads and unverified isolation prevent attributing these differences to the SDK alone.</p>'
            + table(rows, [('configuration', 'Configuration'), ('rate', 'Target sample/s'),
                           ('cpu', 'CPU % / all cores'), ('memory', 'Footprint mean MiB'),
                           ('threads', 'Threads peak'), ('fd', 'FD peak')]))


def ios_overview_timelines(rows):
    return '<div class="chart-grid">' + ''.join(
        ios_chart(spec, rows, timeline=True) for spec in IOS_CHARTS['timelines']
        if not any(item['key'].startswith('network_workload_') for item in spec['series'])) + '</div>'


def ios_network_observations(groups):
    """Show normalized observations even when no baseline pair is eligible."""
    rows = []
    for index, group in enumerate(groups, 1):
        condition = group['conditions']
        if condition.get('platform') != 'ios':
            continue
        scenario = condition.get('scenario')
        rate = (condition.get('config') or {}).get('rate_per_second')
        row = {'chart_id': chart_case_label(index, condition)}
        for direction in ('rx', 'tx'):
            key = f'network_workload_{direction}_bytes_per_sec'
            row[key] = group['metrics'].get(key, {}).get('median')
            row[direction + '_kib_s'] = row[key] / 1024 if numeric(row[key]) else None
        rows.append(row)
    if not rows:
        return ''
    note = ('Per-configuration medians of measured-phase duration-weighted rates. Includes workload HTTP '
            'headers and encoded bodies; excludes SDK uploads and socket/TLS overhead.')
    return ('<h3>Observed Workload HTTP Network</h3>'
            '<p class="data-note">Observations remain visible without eligible baseline pairs. Different rates or configurations are not isolated SDK overhead; missing measurements remain N/A. Configuration IDs refer to the exact groups above.</p>'
            + chart_grid(bars('Observed Workload HTTP Network',
                              [row['chart_id'] for row in rows[start:start + 3]],
                              [{'label': label, 'color': color,
                                'values': [row[f'network_workload_{direction}_bytes_per_sec'] for row in rows[start:start + 3]]}
                               for direction, label, color in (('rx', 'Workload HTTP RX/s', '#0891b2'),
                                                               ('tx', 'Workload HTTP TX/s', '#be123c'))],
                              ' B/s', note, show_missing=True)
                         for start in range(0, len(rows), 3)))


def ios_network_comparison(summary, evidence):
    """Use recorded baseline links, never a single light baseline for both rates."""
    runs = {row['run_id']: row for row in summary['runs']}
    case_labels = {group['group_id']: chart_case_label(index, group['conditions'])
                   for index, group in enumerate(summary['groups'], 1) if group.get('group_id')}
    groups = [group for group in summary['groups'] if group['conditions'].get('platform') == 'ios'
              and group['conditions'].get('scenario') in ('sdk_light', 'sdk_medium')]
    if not groups:
        return ''
    out = ['<h3>同负载网络对比 / Matched Workload Network</h3>',
           '<p class="data-note">Light、Medium 分别使用记录中明确关联的同负载基线。下图仅统计业务 HTTP 请求，包含请求/响应头和编码正文，不含 SDK 上传及 socket/TLS 开销。速率是每轮采集期时长加权均值的中位数。</p>']
    spec = next(spec for spec in IOS_CHARTS['timelines'] if spec['title'] == 'Workload HTTP Network')
    for group in groups:
        scenario = group['conditions']['scenario']
        pairs = [(runs[identifier], runs[runs[identifier]['pair']['baseline_run_id']])
                 for identifier in group['run_ids'] if runs[identifier]['pair']['eligible']]
        out += [f'<h4>{display(case_labels.get(group.get("group_id"), scenario))} · {len(pairs)} matched pairs</h4>']
        rejected = [{'run_id': identifier, 'reason': '; '.join(runs[identifier]['pair']['reasons'])}
                    for identifier in group['run_ids'] if not runs[identifier]['pair']['eligible']]
        if rejected:
            out.append(table(rejected, [('run_id', 'Unavailable baseline comparison'), ('reason', 'Reason')]))
        if not pairs:
            out.append('<p class="data-note">Matched network comparison unavailable: no eligible baseline pairs. See Observed Workload HTTP Network for collected values; this does not mean zero traffic.</p>')
            continue
        rows = []
        for index, label in ((1, 'baseline'), (0, scenario)):
            identities = {case_labels.get(pair[index].get('group_id'), label) for pair in pairs}
            chart_id = next(iter(identities)) if len(identities) == 1 else label
            row = {'chart_id': chart_id, 'scenario': label}
            for direction in ('rx', 'tx'):
                key = f'network_workload_{direction}_bytes_per_sec'
                row[key] = repeated([pair[index]['metrics'].get(key) for pair in pairs])['median']
                row[direction + '_kib_s'] = row[key] / 1024 if numeric(row[key]) else None
            rows.append(row)
        out += [chart_grid([bars(f'{case_labels.get(group.get("group_id"), scenario)} vs matched baseline',
                                 [row['chart_id'] for row in rows],
                                 [{'label': label, 'color': color,
                                   'values': [row[f'network_workload_{direction}_bytes_per_sec'] for row in rows]}
                                  for direction, label, color in (('rx', 'Workload HTTP RX/s', '#0891b2'),
                                                                  ('tx', 'Workload HTTP TX/s', '#be123c'))],
                                 ' B/s', spec['note'], show_missing=True)]),
                table(rows, [('chart_id', 'Configuration'), ('tx_kib_s', 'Workload TX KiB/s'), ('rx_kib_s', 'Workload RX KiB/s')])]
        delta = repeated([pair[0]['pair']['metrics'].get('network_workload_tx_bytes_per_sec_delta') for pair in pairs])['median']
        out.append('<p>配对业务 TX 增量中位数：' + display(delta / 1024 if numeric(delta) else None)
                   + ' KiB/s。该差值不是 SDK 自身上传量；SDK 会为业务请求添加 Trace 请求头。</p>')
        for index, (sdk, baseline) in enumerate(pairs, 1):
            if sdk['run_id'] not in evidence or baseline['run_id'] not in evidence:
                continue
            samples = [(label, row['run_id'], [
                {**sample, 'case_label': case_labels.get(row.get('group_id'), label)}
                for sample in evidence[row['run_id']]['resource_samples']])
                       for label, row in (('baseline', baseline), (scenario, sdk))]
            out += [f'<details><summary>{display(scenario)} · pair {index} · workload timeline</summary>',
                    table([{'scenario': label, 'run_id': identifier} for label, identifier, _ in samples], [('scenario', 'Scenario'), ('run_id', 'Source run')]),
                    '<p>仅拼接这两个独立测试的采集期；不代表连续墙钟时间，不包含预热与排空阶段。</p>',
                    ios_chart(spec, align_samples(samples), timeline=True), '</details>']
    out += ['<h4>SDK 上传流量与业务＋SDK 总流量</h4>',
            '<p class="data-note">SDK HTTP 正文和总网络流量按原始采集结果展示，数值、统计窗口、有效轮数及缺失原因见上方流量图和流量数据证据。记录了排空边界时包含正式测量与排空；历史记录仅覆盖正式测量时保持原范围。N/A 表示无有效观测，不代表零。SDK 正文与进程总流量的统计范围不同，不能相加作等式核对，也不能用业务请求增量或数据库大小代替。</p>',
            '<details><summary>宿主/设备接口流量 · 仅环境参考，不用于 SDK 对比</summary>',
            '<p>en*/pdp_ip* 接口计数混入其他进程流量，且不包含本地回环业务请求。此处保留各轮明细；下方 Time Series 的 Device Network 按重复轮次合并展示实际采集的场景，供观察环境流量变化。</p>']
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


def comparison_run_sets(selected, evidence, labels):
    """Keep recorded repetition identities when a condition splits into cohorts."""
    sets = defaultdict(list)
    for label, group in zip(labels, selected):
        for index, identifier in enumerate(group['run_ids'] if group else []):
            if identifier not in evidence:
                continue
            data = evidence[identifier]
            match = re.search(r'(?:^|-)r([0-9]+)(?:-|$)', str(data['run'].get('matrix_case_id') or ''))
            key = ('repetition', int(match[1])) if match else ('independent', index + 1)
            sets[key].append((label, data))
    return [(('Repetition ' if kind == 'repetition' else 'Independent run set ') + str(index), runs)
            for (kind, index), runs in sorted(sets.items())]


def ios_timeline_panels(selected, evidence, renderer=None, sample_source='resource_samples', transform=None, labels=None):
    repetitions = defaultdict(list)
    single = all(not g or len(g['run_ids']) <= 1 for g in selected)
    for scenario_index, (scenario, group) in enumerate(zip(SCENARIOS, selected)):
        for identifier in group['run_ids'] if group else []:
            if identifier not in evidence:
                continue
            data = evidence[identifier]
            case = str(data['run'].get('matrix_case_id') or '')
            match = re.search(r'(?:^|-)r([0-9]+)(?:-|$)', case)
            repetition = ('Repetition ' + match[1]) if match else 'Repetition 1' if single else 'Unassigned repetition: ' + identifier
            samples = transform(data[sample_source]) if transform else data[sample_source]
            if labels and labels[scenario_index]:
                samples = [{**sample, 'case_label': labels[scenario_index]} for sample in samples]
            repetitions[repetition].append((scenario, identifier, samples))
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
    from report_assets.svg_charts import cocos_bar_layout, comparison_bar_groups
    with cocos_bar_layout(False), comparison_bar_groups(comparison_bar_group_labels(summary)):
        return _render(summary, paths, lang)


def _render(summary, paths=(), lang="en"):
    localization = ReportTranslations(lang)
    if not summary['runs']:
        raise ValueError('No completed runs with usable measurements')
    # Only accepted run identities can supply presentation evidence. Raw samples
    # remain outside the statistical JSON schema and each timeline has its own clock.
    accepted = {row['run_id'] for row in summary['runs']}
    chart_groups = comparison_group_order(summary)
    chart_labels = {group['group_id']: chart_case_label(index, group['conditions'])
                    for index, group in enumerate(summary['groups'], 1)}
    evidence = {}
    evidence_paths = {}
    for path in paths:
        try:
            data = load_run(path)
        except (ValueError, OSError):
            continue
        if data['run']['run_id'] in accepted:
            evidence[data['run']['run_id']] = data
            evidence_paths[data['run']['run_id']] = path
    overview = []
    for index, group in enumerate(summary['groups'], 1):
        condition = group['conditions']
        config = condition.get('config') or {}
        case_ids = [str(evidence[identifier]['run']['matrix_case_id'])
                    for identifier in group['run_ids']
                    if identifier in evidence and evidence[identifier]['run'].get('matrix_case_id')]
        overview.append({'id': chart_case_label(index, condition), 'condition': condition_label(condition),
                         'source_case_ids': ', '.join(case_ids) or None,
                         'rate': workload_target(condition), 'threads': config.get('thread_count'),
                         'measured_seconds': config.get('duration_seconds'),
                         'warmup_seconds': config.get('warmup_seconds'),
                         'replay': replay_state(condition), 'runs': group['valid_repetitions'],
                         'status': group['status'].replace('_', ' ')})
    platforms = ' / '.join(sorted({str(g['conditions'].get('platform', 'unknown')).upper() for g in summary['groups']})) or 'No valid platform evidence'
    groups = {key: [] for key in ('summary', 'environment', 'cases', 'performance',
                                  'comparisons', 'specialized', 'correctness', 'evidence')}
    sections = groups['summary']
    from pending_uploads import CARRYOVER_REASON
    if any(row['status_dimensions'].get('sources', {}).get('measurement') == CARRYOVER_REASON for row in summary['runs']):
        sections.append('<p class="notice">' + display(CARRYOVER_REASON) + '</p>')
    sections += [f'<p class="muted">{display(platforms)} · <span>Repeated-run comparison</span></p>',
                '<div class="data-note">Values are medians of independent runs with identical recorded conditions, not pooled samples. Automatic assessment covers workload achievement and report evidence validity. Resource performance is left to user judgment. Missing measurements are N/A; API returns and workload HTTP success do not prove SDK ingestion.</div>',
                cards([('Valid runs', len(summary['runs']), 'Completed workloads with usable measurements'),
                       ('Configurations', len(summary['groups']), 'Each chart label maps to an exact configuration below'),
                       ('Analytical workload pairs', sum(g['paired_repetitions'] for g in summary['groups']), 'Matched workload; exploratory deltas'),
                       ('Strict delivery pairs', sum(g.get('strict_paired_repetitions', 0) for g in summary['groups']), 'Requires verified whole-round delivery')]),
                assessment_card(summary['report_status'], evidence_href='#evidence-metrics', case_labels={
                    group['group_id']: chart_case_label(index, group['conditions'])
                    for index, group in enumerate(summary['groups'], 1)}),
                '<p class="reading-guide">Read the charts for trends; open data evidence for exact values, ranges and source records.</p>']
    sections += ['<h3>Verdict diagnostics</h3>',
                 table(verdict_diagnostics(summary), [('scope', 'Run / scope'),
                       ('source', 'Diagnostic source'), ('evidence', 'Recorded evidence / reason')])]
    if summary.get('fixture_only') or any(group['conditions'].get('evidence_kind') == 'synthetic_report_fixture' for group in summary['groups']):
        sections.insert(1, '<p class="notice">Synthetic report fixtures only. These values are not device measurements.</p>')
    if any(group['conditions'].get('platform') == 'android' and
           (group['conditions'].get('config') or {}).get('compress') is False for group in summary['groups']):
        sections.append('<p class="data-note">Android SDK intake compression is disabled in these runs. Results apply to this configuration.</p>')
    if summary['runs']:
        sections.append('<p class="data-note">Delivery status is reported separately from workload completion. Exploratory observations do not establish whole-round ingestion or strict isolation.</p>')
    if any(row.get('workflow_status') == 'failed' for row in summary['runs']):
        sections.append('<p class="notice">Measured workloads completed, but upload settlement failed for some runs. Measurements are retained as exploratory evidence; upload completion remains unverified.</p>')
    groups['environment'].extend(matrix_environment_cards(summary['groups']))
    sections = groups['cases']
    sections += ['<h3 id="overview">Configuration Overview</h3>', table(overview, [
        ('id', 'Case'), ('source_case_ids', 'Source case ID'),
        ('condition', 'Configuration'), ('rate', 'Target sample/s'),
        ('threads', 'Threads'), ('measured_seconds', 'Measured seconds'),
        ('warmup_seconds', 'Warmup seconds'), ('replay', 'Replay state'),
        ('runs', 'Runs'), ('status', 'Evidence scope')]),
                 '<p class="muted">Case labels identify the configurations above. Compare only matched workloads on the same device. Footprint, RSS and PSS are distinct memory measures; adjacent cases alone do not establish comparability.</p>']
    overview_rows = [{**group['metrics'], 'label': chart_case_label(index, group['conditions']),
                      'uploaded_events': [row.get('uploaded_events', {}) for row in summary['runs']
                                          if row['group_id'] == group['group_id']],
                      'target': workload_target(group['conditions']),
                      'runs': group['valid_repetitions']} for index, group in enumerate(summary['groups'], 1)]
    traffic_labels = {}
    for index, group in enumerate(summary['groups'], 1):
        base_label = chart_case_label(index, group['conditions'])
        run_ids = group['run_ids']
        for repetition, identifier in enumerate(run_ids, 1):
            traffic_labels[identifier] = base_label + (f' [r{repetition}]' if len(run_ids) > 1 else '')
    completed_traffic = [item for item in summary.get('sdk_traffic', []) if item['run_id'] in accepted]
    traffic_pairs = {row['run_id']: row['pair'] for row in summary['runs']}
    traffic_chart = localization.html(lambda language: sdk_traffic_matrix_report(completed_traffic,
                                              language, summary.get('traffic_case_order'), part='chart',
                                              case_labels=traffic_labels, baseline_pairs=traffic_pairs,
                                              repetition_groups=traffic_repetition_groups(summary['groups'],chart_groups)))
    traffic_summary = localization.html(lambda language: sdk_traffic_matrix_report(completed_traffic,
                                              language, summary.get('traffic_case_order'), part='table',
                                              case_labels=traffic_labels, baseline_pairs=traffic_pairs,
                                              repetition_groups=traffic_repetition_groups(summary['groups'],chart_groups)))
    traffic_table = localization.html(lambda language: sdk_traffic_matrix_report(completed_traffic,
                                              language, summary.get('traffic_case_order'), part='table',
                                              case_labels=traffic_labels, baseline_pairs=traffic_pairs).replace(
                                                  'id="sdk-traffic-matrix-evidence"', 'id="sdk-traffic-matrix-per-run"'))
    groups['evidence'].append(evidence_details('evidence-traffic', 'Total traffic and bandwidth values',
        traffic_summary + '<details><summary>Per-run traffic values</summary>'
        + traffic_table + '</details>'))
    groups['evidence'].append(evidence_details('evidence-phases', 'Resource costs by phase',
        '<p class="muted">' + PHASE_NOTE + '</p>' + table(phase_resource_rows(summary['runs']), PHASE_COLUMNS)
        + '<h4>CPU peak window evidence</h4>' + table(cpu_peak_rows(summary['runs']), CPU_PEAK_COLUMNS)))
    # Provenance supplements plotted rates without interrupting the chart sequence.
    groups['evidence'].append(evidence_details('evidence-throughput', 'Per-run throughput provenance',
                 '<p class="muted">Completed sample count is the numerator when recorded. Older runs fall back to attempted workload counts and retain that limitation.</p>'
                 + table([{'run_id': row['run_id'], **throughput_availability(row['throughput_provenance'], row['metrics'])}
                        for row in summary['runs']],
                       [('run_id', 'Run'), ('count_source', 'Count source'),
                        ('rate_availability', 'Rate availability'),
                        ('ratio_availability', 'Ratio availability')])))
    panels = ios_comparison_panels(summary)
    cocos = cocos_panels(chart_groups, chart_labels)
    def cocos_heading(panel):
        return '<h3>' + display(' / '.join(panel['labels'])) + '</h3>'
    comparison_panels = []
    for labels, selected in panels:
        comparison_panels.append((labels, selected, '<h3>' + display(' / '.join(
            label for label, group in zip(labels, selected) if group) or 'No matching cases') + '</h3>'))
    for panel in cocos:
        comparison_panels.append((panel['labels'], panel['selected'], cocos_heading(panel)))
    other = [(chart_labels[group['group_id']], group)
             for group in chart_groups
             if group['conditions'].get('platform') not in ('ios', 'cocos')]
    batches = [other[start:start + 8] for start in range(0, len(other), 8)]
    for batch in batches:
        comparison_panels.append(([label for label, _ in batch], [group for _, group in batch], ''))
    workload_charts = []
    for labels, selected, heading in comparison_panels:
        metrics = [{key: value.get('median') for key, value in group['metrics'].items()} if group else {}
                   for group in selected]
        targets = [workload_target(group['conditions']) if group else None
                   for group in selected]
        scenarios = [group['conditions'].get('scenario') if group else label.split(' ', 1)[-1]
                     for label, group in zip(labels, selected)]
        workload_charts.append(heading + stress_charts(labels, metrics, targets, scenarios))
    sections = ['<p class="muted">Mean and peak bars show medians of per-run duration-weighted means and measured peaks, respectively. Exact values, ranges, sample counts and coverage remain in data evidence.</p>',
                '<p class="muted">PSS, Java heap, Native heap and private dirty memory have different accounting scopes; do not add them together.</p>']
    delta_note = 'Orange Δ labels show each SDK bar value minus its linked baseline bar value, separately for means and peaks, before display rounding. Per-run paired difference medians are listed separately in data evidence. Missing or ambiguous baseline comparisons have no Δ label.'
    sections.append('<p class="muted">' + delta_note + '</p>')
    for panel_index, (labels, selected, heading) in enumerate(comparison_panels):
        metrics = [{key: value.get('median') for key, value in group['metrics'].items()} if group else {}
                   for group in selected]
        paired = [{key: value.get('median') for key, value in group['paired_deltas'].items()} if group else {}
                  for group in selected]
        native_platforms = {group['conditions'].get('native_platform') or group['conditions'].get('platform')
                            for group in selected if group}
        native_platform = next(iter(native_platforms)) if len(native_platforms) == 1 else None
        sections.append(heading + resource_charts(labels, metrics, paired_metrics=paired,
            baseline_indices=comparison_baseline_indices(summary, selected),
            prepend_charts=[traffic_chart] if panel_index == 0 and traffic_chart else None,
            cpu_wide=False, native_platform=native_platform, include_peaks=True,
            include_frames=not any(group and group['conditions'].get('platform') == 'cocos' for group in selected)))
    if traffic_chart and not comparison_panels:
        sections.append(chart_grid([traffic_chart]))
    sections.append('<div class="evidence-links">' + evidence_link('evidence-traffic', 'Total traffic and bandwidth values')
                    + evidence_link('evidence-phases', 'Resource costs by phase') + '</div>')
    groups['performance'].append(report_block('resources', 'Scenario Comparison', ''.join(sections), evidence_id='evidence-metrics'))
    groups['performance'].append(report_block('stress', 'Throughput and Duration', ''.join(workload_charts), evidence_id='evidence-metrics'))
    sections = groups['comparisons']
    sections += ['<h3>Estimated Overhead vs Baseline</h3>',
                 '<p class="muted">Deltas require explicitly linked, comparable baseline runs. CPU absolute deltas use percentage points. Same-process cache isolation cannot supply accepted overhead.</p>']
    if any(g['conditions'].get('cache_isolation') == 'preserved' and g['paired_repetitions'] for g in summary['groups']):
        sections.append('<p class="data-note">Preserved-storage pairs show exploratory differences after queue settlement and fresh-process launch. SDK caches remain on disk; these differences do not establish strict isolated overhead or confirmed backend delivery.</p>')
    sections.append('<p class="muted">Core Performance shows measured values and differences between bar values. Per-run paired difference medians are listed separately in data evidence.</p>')
    pairing_rows = []
    for index, group in enumerate(summary['groups'], 1):
        if group['conditions'].get('scenario') == 'baseline':
            continue
        references = sorted({row['pair']['baseline_run_id'] for row in summary['runs']
                             if row['group_id'] == group['group_id'] and row['pair']['eligible']})
        pairing_rows.append({'case': chart_case_label(index, group['conditions']),
                             'baselines': ', '.join(references) or None,
                             'pairs': group['paired_repetitions'],
                             'strict_pairs': group.get('strict_paired_repetitions', 0)})
    sections.append(table(pairing_rows, [('case', 'Case'), ('baselines', 'Linked baseline runs'),
                                         ('pairs', 'Analytical workload pairs'), ('strict_pairs', 'Strict delivery pairs')]))
    sections.append(evidence_link('evidence-metrics', 'Exact values, ranges and paired differences'))
    baseline_group_ids = {group['group_id'] for group in summary['groups']
                          if group['conditions'].get('scenario') == 'baseline'}
    rejected = [{'run_id': row['run_id'], 'reason': '; '.join(row['pair']['reasons'])}
                for row in summary['runs']
                if not row['pair']['eligible'] and row['group_id'] not in baseline_group_ids]
    if rejected:
        sections.append(table(rejected, [('run_id', 'Unavailable baseline comparison'), ('reason', 'Reason')]))
    sections = groups['specialized']
    if any(g['conditions'].get('platform') == 'cocos' for g in summary['groups']):
        sections.append('<h3>Cocos Frame Quality</h3>')
        sections.append('<p class="data-note">Cocos update callbacks and scene operations supplement the native collectors. Callback FPS is not GPU or display presentation FPS. Replay comparisons use the recorded same-load no-Replay control; they are configuration differences unless independent switching is verified.</p>')
        for panel in cocos:
            sections += [cocos_heading(panel), render_specs(frame_specs(panel))]
        overview_by_group = {group['group_id']: row
                             for group, row in zip(summary['groups'], overview_rows)}
        # Scene evidence follows the plotted panels, retaining the stable IDs
        # from the configuration overview rather than assigning new labels.
        cocos_overview_rows = [overview_by_group[group['group_id']]
                               for panel in cocos for group in panel['selected']]
        sections.append(cocos_scene_table(cocos_overview_rows,
                        [group['conditions'] for panel in cocos for group in panel['selected']]))
        sections.append(replay_table(cocos_overview_rows))
        for panel in cocos:
            for repetition, runs in comparison_run_sets(panel['selected'], evidence, panel['labels']):
                sections += ['<h3>Cocos Frame and Scene Timelines</h3>', cocos_heading(panel),
                             '<h4>' + display(repetition) + '</h4>',
                             table([{'case': label, 'run_id': data['run']['run_id']} for label, data in runs],
                                   [('case', 'Case'), ('run_id', 'Source run')]),
                             frame_comparison_timelines(runs)]
    sections = groups['correctness']
    sections.append(browsing_budget_table(overview_rows))
    for item in completed_traffic:
        def settlement_notes(language):
            notes = evidence_presentation({'upload_settlement': item.get('upload_settlement')}, language)['notes']
            return ''.join('<p class="data-note">' + display(note) + '</p>' for note in notes)
        notes_html = localization.html(settlement_notes)
        if notes_html:
            sections.append('<h4>' + display(traffic_labels.get(item['run_id'], item['run_id'])) + '</h4>')
            sections.append(notes_html)
    sections += ['<h3>Per-run status dimensions</h3>',
                 '<p class="data-note">' + UPLOAD_ACCEPTANCE_NOTE + '</p>', table([
        {'run_id': row['run_id'], 'workflow_status': row.get('workflow_status'),
         'upload_status': row.get('upload_status'),
         'recovery_status': (row['upload_recovery_attempts'][-1].get('status')
                             if row.get('upload_recovery_attempts') else 'No recovery attempted'),
         **row['status_dimensions']} for row in summary['runs']
    ], [('run_id', 'Run'), ('execution', 'Execution'), ('measurement', 'Measurement'),
        ('delivery', 'Delivery'), ('workflow_status', 'Workflow status'),
        ('upload_status', 'Original upload settlement'), ('recovery_status', 'Later recovery')] +
        ([('verdict', 'Verdict')] if summary['report_status'].get('assessment_scope') != 'workload' else []))]
    sections += ['<h3>Workload Completion</h3>',
                 grid(overview_rows, [('label', 'Case'), ('sample_target_count', 'Planned', 1),
                    ('sample_completed_count', 'Completed', 1), ('sample_failed_count', 'Failed', 1),
                    ('sample_not_started_count', 'Not started', 1), ('sample_inflight_count', 'In flight', 1)]),
                 evidence_link('evidence-throughput', 'Per-run throughput provenance'),
                 '<h3>Request and delivery status</h3>', network_table(overview_rows)]
    sections = ['<p class="muted">Measured phase only. CPU windows align to each run’s first measured interval start; other metrics align to the first measured sample. Runs are independent; curves never join across runs. CPU legends show duration-weighted means; other legends show the last sample.</p>']
    for labels, selected, heading in comparison_panels:
        run_sets = comparison_run_sets(selected, evidence, labels)
        for repetition, runs in run_sets:
            identities = [{'case': label, 'run_id': data['run']['run_id']} for label, data in runs]
            if runs:
                sections.append(heading + ('<h4>' + display(repetition) + '</h4>' if len(run_sets) > 1 else '')
                                + table(identities, [('case', 'Case'), ('run_id', 'Run ID')])
                                + comparison_timelines(runs, include_frames=not any(data['run'].get('platform') == 'cocos' for _, data in runs)))
    if not evidence:
        sections.append('<p class="muted">N/A — raw run inputs were not supplied for time series.</p>')
    groups['performance'].append(report_block('timelines', 'Time Series', ''.join(sections)))
    groups['performance'].append(report_block('disk', 'Disk Evidence', disk_table(overview_rows)))
    sections = groups['evidence']
    log_section = ['<h3>SDK Inner Log Signals</h3>',
                   '<p class="muted">SDK log signals count text matches across the exported log, not unique delivered events. Sync success, queue activity and Replay activity have different scopes; zero matches in a recorded log are not proof of absence.</p>']
    android_runs = [(identifier, data) for identifier, data in evidence.items()
                    if data['run'].get('platform') == 'android']
    if android_runs:
        log_rows = []
        for identifier, _ in android_runs:
            log_path = evidence_paths[identifier] / 'sdk-inner.log'
            if not log_path.is_file() or log_path.stat().st_size == 0:
                log_rows.append({'run_id': identifier, 'log_status':
                                 'Missing file' if not log_path.is_file() else 'Empty file',
                                 'signal': 'N/A', 'count': 'N/A'})
                continue
            signals = count_log_signals(evidence_paths[identifier], identifier)
            log_rows.extend({'run_id': identifier, 'log_status': 'Recorded',
                             'signal': key, 'count': signals[key]} for key in SIGNAL_KEYS)
        log_section += [table(log_rows, [('run_id', 'Run'), ('log_status', 'Log file'),
                                        ('signal', 'Signal'), ('count', 'Count')])]
    elif any(group['conditions'].get('platform') == 'android' for group in summary['groups']):
        log_section += ['<p class="muted">N/A — raw Android run directories were not supplied for SDK inner-log signals.</p>']
    else:
        log_section += ['<p class="muted">N/A — no Android-style structured SDK log signal summary is recorded by these native adapters. Raw logs, when present, remain in the exported run directory.</p>']
    if any(data['run'].get('platform') != 'android' for data in evidence.values()) and android_runs:
        log_section += ['<p class="muted">iOS and Cocos adapters do not record structured SDK inner-log signals.</p>']
    groups['correctness'].append(evidence_details('evidence-logs', 'SDK Inner Log Signals', ''.join(log_section)))
    metric_evidence = []
    for index, group in enumerate(summary['groups'], 1):
        c = group['conditions']
        case_evidence = [
                     f'<p>Status: {display(group["status"])} · runs: {group["valid_repetitions"]} · analytical pairs: {group["paired_repetitions"]} · strict pairs: {group.get("strict_paired_repetitions", 0)} · independent baselines: {group["independent_baselines"]}</p>',
                     f'<p>{display("; ".join(group["concerns"]))}</p>',
                     '<details><summary>Exact configuration and environment</summary><pre>' + display(c) + '</pre></details>',
                     table([{'metric': key, **value} for key, value in group['metrics'].items()
                            if not key.startswith('network_') and key not in ('http_response_body_bytes', 'replay_upload_bytes')], [('metric', 'Per-run metric'), ('median', 'Median'), ('min', 'Minimum'), ('max', 'Maximum'), ('count', 'Valid runs')]),
                     '<h3>Matched baseline deltas</h3>',
                     '<p class="muted">These medians are calculated after subtracting each run\'s linked baseline. They can differ from the differences between bar values in Core Performance.</p>',
                     table([{'metric': key, **value} for key, value in group['paired_deltas'].items() if not key.startswith('network_')], [('metric', 'Metric (CPU absolute = pp)'), ('median', 'Median'), ('min', 'Minimum'), ('max', 'Maximum'), ('count', 'Pairs')]),
                     table(group['review_flags'], [('metric', 'Review metric'), ('median', 'Median'), ('threshold', 'Review line'), ('reason', 'Reason')]),
                     '<details><summary>Run identities</summary><pre>' + display(group['run_ids']) + '</pre></details>']
        if c['platform'] == 'cocos':
            engine = c.get('requested_engine') or {}; replay = (c.get('sdk_config') or {}).get('replay', {})
            case_evidence.append(table([{
                'game_fps': engine.get('target_fps'), 'game_quality': engine.get('quality'), 'scene': engine.get('scene'),
                'replay_fps': replay.get('captureFps'), 'image_quality': replay.get('imagePolicy', {}).get('quality'),
                'image_dimension': replay.get('maxImageDimension'), 'frame_byte_limit': replay.get('imagePolicy', {}).get('maxFrameBytes'),
                'sdk_active': c.get('scenario') != 'baseline', 'replay_enabled': c.get('replay_enabled'),
            }], [('game_fps', 'Game target FPS'), ('game_quality', 'Game quality'), ('scene', 'Scene'),
                 ('replay_fps', 'Replay target FPS'), ('image_quality', 'Replay image quality'),
                 ('image_dimension', 'Longest edge px'), ('frame_byte_limit', 'Frame byte cap'),
                 ('sdk_active', 'SDK active'), ('replay_enabled', 'Replay switch')]))
            if c.get('replay_enabled') is True and c['scenario'] != 'baseline':
                groups['comparisons'] += ['<h3>Replay increment relative to SDK without Replay</h3>',
                             f'<p>{group["replay_paired_repetitions"]} valid pairs · {group["independent_replay_controls"]} independent controls</p>',
                             table([{'metric': key, **value} for key, value in group['replay_paired_deltas'].items()],
                                   [('metric', 'Replay increment (CPU absolute = pp)'), ('median', 'Median'), ('min', 'Minimum'), ('max', 'Maximum'), ('count', 'Pairs')])]
                rejected = [{'run_id': row['run_id'], 'reason': '; '.join(row['replay_pair']['reasons'])}
                            for row in summary['runs'] if row['group_id'] == group['group_id'] and not row['replay_pair']['eligible']]
                if rejected:
                    groups['comparisons'].append(table(rejected, [('run_id', 'Replay pair excluded'), ('reason', 'Reason')]))
        metric_evidence.append(evidence_details(f'evidence-case-{index}', chart_case_label(index, c), ''.join(case_evidence)))
    sections.insert(0, '<p class="muted">Open an evidence group to verify chart values. Raw metric keys retain their original units; missing observations remain N/A.</p>')
    sections.insert(1, evidence_details('evidence-metrics', 'Exact values, ranges and paired differences', ''.join(metric_evidence)))
    sections.append(evidence_details('evidence-review', 'Review lines', table(
        [{'parameter': key, 'value': value} for key, value in summary['thresholds'].items()],
        [('parameter', 'Parameter'), ('value', 'Value')])))
    compatibility = summary.get('compatibility')
    if compatibility is None:  # Keep earlier companion JSON files readable.
        compatibility = collect_compatibility([(data, evidence_paths[identifier]) for identifier, data in evidence.items()])
    stress = [{'source_run': identifier, **row} for identifier, data in evidence.items() for row in data['stress']]
    groups['specialized'] += ['<h3 id="compatibility">Compatibility</h3>',
                              compatibility_html(compatibility)]
    sections += ['<h3 id="raw">Raw Tables</h3>', '<details><summary>Stress raw rows</summary>',
                 stress_evidence_table(stress), '</details>',
                 '<h3 id="json">Raw JSON</h3>', '<p><a href="matrix_summary.json">Download complete report data</a></p>',
                 '<details><summary>Run configuration and environment</summary><pre>' + display([data['run'] for data in evidence.values()]) + '</pre></details>']
    for key, blocks in review_html(summary.get('review_context'), 'en').items():
        if blocks:
            groups[key].append(localization.html(lambda language: '\n'.join(
                review_html(summary.get('review_context'), language)[key])))
    navigation = '<nav class="report-nav" aria-label="Report sections">' + ''.join(
        f'<a href="#section-{key}"><span class="nav-number">{index:02}</span><span>{display(en)}</span></a>'
        for index, (key, en, _) in enumerate(SECTIONS, 1)) + '</nav>'
    return document('SDK Performance Report', ['<div class="matrix-report"><header class="report-header"><h1>SDK Performance Report</h1>'
        '<p class="muted">Repeated-run comparison</p></header>', navigation,
        *assemble_sections(groups), '</div>'], lang=lang,
        fragment_translations=localization.fragments)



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
                planned.append({'path': str(manifest_path), 'matrix_case_id': case.get('matrix_case_id'),
                                'matrix_order': len(paths) + len(planned),
                                'case_status': case.get('status'),
                                'scenario': case.get('scenario'), 'replay_enabled': case.get('replay_enabled'),
                                'rate': case.get('rate'), 'repetition': case.get('repetition'),
                                'platform': case.get('platform') or manifest.get('platform'),
                                'native_platform': case.get('native_platform'),
                                'reason': 'No run output: ' + str(case.get('matrix_case_id', 'unknown')) + ' (' + str(case.get('status', 'unknown')) + ')'})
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
                    planned.append({'path': str(path), 'run_id': case.get('run_id'),
                                    'matrix_order': len(paths) + len(planned), 'reason': str(error)})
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
    parser.add_argument('--compatibility-run', nargs='+', action='extend', type=Path, default=[],
                        help='Raw functional run directories to attach without changing performance statistics')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--review-context', type=Path, help='Hash-verified review annotations bound to these run IDs; never override metrics or verdicts')
    parser.add_argument('--lang', choices=('en', 'zh'), default='en')
    parser.add_argument('--acceptance-profile', type=Path,
                        help='Explicit versioned acceptance rules; review lines are separate')
    parser.add_argument('--acceptance-policy', choices=('default', 'none'),
                        help='Use project defaults automatically (default), or disable acceptance evaluation')
    parser.add_argument('--assessment-scope', choices=('workload', 'engineering', 'acceptance'), default='workload',
                        help='Workload achievement and report validity (default); legacy threshold views are explicit opt-ins')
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
    profile = None
    if args.acceptance_profile:
        if not args.acceptance_profile.is_file():
            parser.error('Acceptance profile file does not exist')
        profile = read_json(args.acceptance_profile)
        if not isinstance(profile, dict) or profile.get('schema_version') != 1:
            parser.error('Acceptance profile must be a schema_version 1 object')
    policy = select_acceptance_policy(profile, args.acceptance_policy)
    summary = summarize(paths, links, thresholds,
                        acceptance_profile=profile, acceptance_policy=policy, assessment_scope=args.assessment_scope,
                        compatibility_paths=args.compatibility_run, review_context=args.review_context)
    if not summary['runs']:
        print('No completed runs with usable measurements; no comparison report generated')
        return 1
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'matrix_summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n')
    if summary['acceptance_input']:
        (args.output / 'resolved_acceptance_profile.json').write_text(
            json.dumps(summary['acceptance_input']['profile'], indent=2, ensure_ascii=False) + '\n')
    (args.output / 'matrix_report.html').write_text(render(summary, paths, args.lang))
    print(f"{len(summary['groups'])} groups; {args.output / 'matrix_report.html'}")
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f'Matrix report failed: {error}', file=sys.stderr)
        sys.exit(1)
