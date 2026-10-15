#!/usr/bin/env python3
"""Render platform-aware evidence reports through the shared single-run model."""
import argparse
import html
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys

from report_presentation import throughput_availability, UPLOAD_ACCEPTANCE_NOTE, sdk_versions_text, ReportTranslations
from report_details import PHASE_NOTE, PHASE_COLUMNS, phase_resource_rows
from report_presentation import assessment_card, bars, byte_field, cards, chart_grid, document, format_bytes, status_cards, stress_charts, timelines
from report_sections import SECTIONS, assemble_sections
from replay_evidence import replay_statistics, replay_table
from sdk_traffic import traffic_record, render_report as sdk_traffic_report

from measurement_contract import (GENERATOR_VERSION, contract, duration_statistics, duration_metrics,
                                  pairing_reasons, report_identity, status_dimensions, workload_validity_reasons, uid_rates)
from portable_report_core import (weighted_metrics, paired_deltas, strict_pair_prerequisites,
                                  pair_identity_reasons, pair_workload_reasons, pair_context_reasons,
                                  replay_pair_reasons, frame_timings, report_status,
                                  workload_throughput)

from report_details import (extra_metrics, observation_summary, event_cache_evidence, scenario_table, timing_table,
                            events_table, disk_table, network_table, timing_details, cocos_scene_statistics, cocos_scene_table)

ROOT = Path(__file__).resolve().parents[2]
METRICS = {
    'cpu_process_pct_total': ('Process CPU / all active cores', '%'),
    'cpu_process_pct_single_core': ('Process CPU / one core', '%'),
    'memory_phys_footprint_bytes': ('Physical footprint', 'bytes'),
    'memory_resident_bytes': ('Resident memory', 'bytes'),
    'memory_pss_kb': ('Android PSS', 'KiB'),
    'memory_java_heap_used_bytes': ('Java heap used', 'bytes'),
    'memory_native_heap_allocated_bytes': ('Native heap allocated', 'bytes'),
    'memory_private_dirty_kb': ('Private dirty memory', 'KiB'),
    'thread_count': ('Threads', 'count'),
    'fd_count': ('File descriptors', 'count'),
    'disk_sdk_event_cache_bytes': ('SDK event cache occupancy', 'bytes'),
    'disk_sdk_database_bytes': ('SDK SQLite + sidecars', 'bytes'),
    'disk_sdk_file_datastore_bytes': ('Android FileDataStore occupancy', 'bytes'),
    'network_workload_body_bytes_per_sec': ('Workload HTTP encoded body RX + TX', 'B/s'),
    'network_workload_rx_body_bytes_per_sec': ('Workload HTTP encoded body RX', 'B/s'),
    'network_workload_tx_body_bytes_per_sec': ('Workload HTTP encoded body TX', 'B/s'),
    'network_workload_bytes_per_sec': ('Workload HTTP RX + TX', 'B/s'),
    'network_workload_rx_bytes_per_sec': ('Workload HTTP RX', 'B/s'),
    'network_workload_tx_bytes_per_sec': ('Workload HTTP TX', 'B/s'),
    'network_total_rx_bytes_per_sec': ('Device physical interfaces RX', 'B/s'),
    'network_total_tx_bytes_per_sec': ('Device physical interfaces TX', 'B/s'),
    'collector_duration_ms': ('Resource collector duration', 'ms'),
    'network_process_rx_bytes': ('Process RX', 'bytes'),
    'network_process_tx_bytes': ('Process TX', 'bytes'),
    'network_uid_rx_bytes_per_sec': ('App UID RX', 'B/s'),
    'network_uid_tx_bytes_per_sec': ('App UID TX', 'B/s'),
    'network_uid_total_bytes_per_sec': ('App UID RX + TX', 'B/s'),
}


def read_json(path, fallback=None):
    return json.loads(path.read_text()) if path.exists() else fallback


def read_lines(path):
    if not path.exists():
        return []
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f'{path.name}:{number}: malformed JSON; report aborted') from error
        if not isinstance(row, dict):
            raise ValueError(f'{path.name}:{number}: expected an object')
        rows.append(row)
    return rows


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def target_rate_for_event(run, event):
    """Resolve the event's target, including Android multi-scenario runs."""
    recorded = event.get('target_rate_per_second')
    if numeric(recorded) and recorded > 0:
        return recorded
    config = run.get('config') or {}
    if run.get('platform') == 'android':
        key = {'baseline': 'baseline_rate_per_second',
               'sdk_light': 'light_rate_per_second',
               'sdk_medium': 'medium_rate_per_second'}.get(event.get('scenario'))
        value = config.get(key) if key else None
        if numeric(value) and value > 0:
            return value
    value = config.get('rate_per_second')
    return value if numeric(value) and value > 0 else None


def summarize_resources(rows):
    return weighted_metrics(rows, METRICS)


def summarize_resource_phases(rows):
    return {phase: summarize_resources([dict(row, phase='measured') for row in rows
                                       if row.get('phase') == phase])
            for phase in ('warmup', 'measured', 'drain')}


def summarize_frames(rows):
    return frame_timings({'run': rows})['run']


def redact(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            normalized = key.lower().replace('_', '')
            private = any(word in normalized for word in ('token', 'appid', 'requesturl', 'datakiturl', 'datawayurl', 'headers', 'body'))
            # Measured body byte counts and presence booleans are useful evidence.
            measured = key in METRICS or any(key == metric + suffix for metric in METRICS
                                           for suffix in ('_avg', '_max', '_coverage_ms', '_sample_count', '_delta', '_relative_pct', '_avg_delta', '_max_delta'))
            image_uniqueness = key == 'unique_body' and type(item) is bool
            result[key] = '[redacted]' if private and not measured and not image_uniqueness and not key.endswith(('_present', '_bytes')) else redact(item)
        return result
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def cocos_launch_evidence(path, run):
    """Read an identity-matched runner sidecar, including relocated archives."""
    launch_path = path.parent.parent / 'launch.json'
    if (run.get('platform') != 'cocos' or run.get('native_platform') not in ('android', 'ios')
            or not launch_path.is_file()):
        return None
    try:
        launch = read_json(launch_path)
    except (OSError, ValueError):
        return None
    launch_id = run.get('host_launch_id')
    boundary = run.get('process_boundary')
    launch_boundary = launch.get('process_boundary') if isinstance(launch, dict) else None
    if (isinstance(launch, dict) and isinstance(launch_id, str) and launch_id
            and path.parent.name == 'runs' and path.parent.parent.name == launch_id
            and path.name == run['run_id']
            and launch.get('launch_id') == launch_id
            and isinstance(boundary, dict) and boundary.get('launch_id') == launch_id
            and isinstance(launch_boundary, dict) and launch_boundary.get('launch_id') == launch_id
            and launch.get('framework') == 'cocos'
            and launch.get('platform') == run.get('native_platform')
            and launch.get('native_platform') == run.get('native_platform')
            and launch.get('scenario') == run.get('scenario')
            and launch.get('mode') == 'single'
            and isinstance(launch.get('run_dir'), str)
            and Path(launch['run_dir']).name == run['run_id']
            and launch.get('target') in ('simulator', 'device')):
        return launch
    return None


def normalize_cocos_storage_policy(run, launch):
    """Adapt the legacy first-run marker using a verified retained-storage launch.

    The old native host called an unused run-history marker 'fresh_install'.
    A matched preserved-process boundary establishes the actual comparison
    policy; it still does not establish clean SDK storage or strict acceptance.
    """
    if (launch is None or run.get('platform') != 'cocos' or run.get('schema_version') != 3
            or run.get('scenario') != 'baseline' or run.get('cache_isolation') != 'fresh_install'
            or run.get('execution_policy') != 'exploratory_preserved_storage_v1'):
        return False
    boundary = run.get('process_boundary') or {}
    recorded = launch.get('process_boundary') or {}
    isolation = run.get('isolation_evidence') or {}
    if not all(isinstance(value, dict) for value in (boundary, recorded, isolation)):
        return False
    expected = {'version': 1, 'policy': 'settled_preserved_process_v1',
                'history_settled': True, 'sdk_storage_retained': True, 'previous_run_id': None}
    if (not all(key in boundary and key in recorded
                and type(boundary[key]) is type(value) and type(recorded[key]) is type(value)
                and boundary[key] == recorded[key] == value for key, value in expected.items())
            or type(isolation.get('version')) is not int or isolation['version'] != 1
            or isolation.get('sdk_initialized_before_run') is not False
            or type(isolation.get('performance_runs_in_process')) is not int
            or isolation['performance_runs_in_process'] != 1
            or isolation.get('launch_id') != run.get('host_launch_id')):
        return False
    run['cache_isolation'] = 'preserved'
    run['cache_isolation_evidence'] = {
        'schema_version': 1, 'reported_value': 'fresh_install', 'normalized_value': 'preserved',
        'source': 'run.json:process_boundary and identity-matched ../../launch.json',
        'reason': 'Legacy Cocos first-run marker; the recorded comparison retains SDK storage',
        'clean_sdk_storage_verified': False}
    return True


def execution_provenance(run, launch, diagnostics):
    """Project recorded execution identity without certifying cache isolation.

    Creator 2 exports a source digest rather than an executable digest. A linked
    runner launch and caller-process diagnostic export can establish exploratory
    execution provenance; they cannot establish a binary hash or clean storage.
    """
    reasons, sources = [], ['run.json']
    if (run.get('synthetic') is True or run.get('synthetic_fixture') is True
            or run.get('evidence_kind') == 'synthetic_report_fixture'):
        reasons.append('Run is explicitly marked as synthetic')
    device = run.get('device')
    simulator = device.get('simulator') if isinstance(device, dict) else None
    if launch is not None and type(simulator) is bool and simulator != (launch['target'] == 'simulator'):
        reasons.append('Recorded device target conflicts with runner launch')
    isolation = run.get('isolation_evidence')
    isolation = isolation if isinstance(isolation, dict) else {}
    launch_id = isolation.get('launch_id')
    if (isolation.get('version') != 1 or not isinstance(launch_id, str) or not launch_id
            or (run.get('host_launch_id') is not None and run['host_launch_id'] != launch_id)):
        reasons.append('Recorded launch identity is missing or inconsistent')
    pid = isolation.get('process_id')
    diagnostic = diagnostics.get('summary', {})
    linked_diagnostic = (launch is not None and diagnostics.get('schema_version') == 1
                         and diagnostics.get('run_id') == run['run_id']
                         and diagnostic.get('schema_version') == 1
                         and diagnostic.get('platform') == run.get('native_platform')
                         and diagnostic.get('process_scope') == 'caller_process'
                         and type(diagnostic.get('process_id')) is int and diagnostic['process_id'] > 0)
    if linked_diagnostic:
        sources.extend(['../../launch.json', 'sdk_diagnostics.json:summary.process_id'])
        if pid is None:
            pid = diagnostic['process_id']
        elif pid != diagnostic['process_id']:
            reasons.append('Recorded process ID conflicts with caller-process diagnostics')
    if type(pid) is not int or pid <= 0:
        reasons.append('Recorded process ID is missing or invalid')
    build = str(run.get('build_identity', ''))
    build_scope = None
    if re.fullmatch(r'sha256:[0-9a-f]{64}', build):
        build_scope = 'executable'
    elif (run.get('platform') == 'cocos' and run.get('creator_version') == '2.4.9'
          and re.fullmatch(r'cocos2-source-sha256:[0-9a-f]{64}', build)):
        build_scope = 'creator2_source'
        if launch is None:
            reasons.append('Creator 2 source identity requires a matching runner launch')
        elif '../../launch.json' not in sources:
            sources.append('../../launch.json')
    else:
        reasons.append('Recorded build identity is missing or unsupported')
    return {'recorded': not reasons, 'launch_id': launch_id, 'process_id': pid,
            'build_identity_scope': build_scope, 'sources': sources, 'reasons': reasons}


def load_run(path):
    run = read_json(path / 'run.json')
    if not isinstance(run, dict) or not isinstance(run.get('run_id'), str) or not run['run_id']:
        raise ValueError('run.json must contain a run_id')
    if run.get('platform') == 'android':
        # Android v3 keeps these values in the recorded app config. Adapt that
        # layout for shared analysis without rewriting the raw artifact or
        # inventing requested/applied settings that were never recorded.
        config = run.get('config')
        if isinstance(config, dict):
            scenario = run.get('scenario') or config.get('scenario')
            run['scenario'] = scenario
            rate_key = {'baseline': 'baseline_rate_per_second',
                        'sdk_light': 'light_rate_per_second',
                        'sdk_medium': 'medium_rate_per_second'}.get(scenario)
            run['config'] = {**config, 'rate_per_second': config.get(rate_key) if rate_key else None}
        applied = read_json(path / 'sdk_applied_config.json')
        if applied is not None:
            if not isinstance(applied, dict) or applied.get('run_id') != run['run_id']:
                raise ValueError('sdk_applied_config.json: artifact belongs to another run')
            if applied.get('schema_version') != 1:
                raise ValueError('sdk_applied_config.json: unsupported schema_version')
            run['applied_config'] = applied
    # Early native hosts boxed the C macro as NSNumber(int), yielding JSON 0/1.
    # Normalize only these known boolean fields; unknown values remain unknown.
    for obj, key in ((run.get('device', {}), 'simulator'), (run, 'performance_eligible')):
        if isinstance(obj, dict) and type(obj.get(key)) is int and obj[key] in (0, 1):
            obj[key] = bool(obj[key])
    normalization_sources = []
    # Early Cocos Android probes omitted the target kind. The owned runner
    # records its validated device target beside the collection; use it only
    # when the raw run, directory, process boundary and sidecar identities agree.
    launch = cocos_launch_evidence(path, run)
    if normalize_cocos_storage_policy(run, launch):
        normalization_sources.append('run.json:cache_isolation (legacy Cocos first-run marker; verified preserved-process launch)')
    device = run.get('device')
    if launch is not None and isinstance(device, dict) and device.get('simulator') is None:
        device['simulator'] = launch['target'] == 'simulator'
        device['simulator_source'] = 'runner_verified_target'
        device['simulator_source_artifact'] = '../../launch.json'
        normalization_sources.append('../../launch.json')
    artifact_rows = {name: read_lines(path / (name + '.jsonl')) for name in
                     ('stress', 'resource_samples', 'frame_samples', 'replay_samples', 'compatibility', 'network-images')}
    for name, rows in artifact_rows.items():
        if any(row.get('run_id') != run['run_id'] for row in rows):
            raise ValueError(f'{name}: rows from another run are not comparable')
    # iOS native collectors, including Cocos, record cadence in run.json but
    # force short extra samples at phase changes. Add the recorded cadence only
    # to this in-memory projection, keeping the source samples unchanged.
    interval = run.get('requested_config', {}).get('measurement', {}).get('sample_interval_ms')
    samples = artifact_rows['resource_samples']
    ios_collector = (run.get('platform') == 'ios' or
                     (run.get('platform') == 'cocos' and run.get('native_platform') == 'ios'))
    if (ios_collector and contract(run).get('version') == 1
            and numeric(interval) and interval > 0
            and samples and all(numeric(row.get('elapsed_ms')) for row in samples)):
        artifact_rows['resource_samples'] = [dict({'cpu_peak_window_ms': interval}, **row) for row in samples]
        normalization_sources.append('run.json:requested_config.measurement.sample_interval_ms (CPU peak windows)')
    summary = read_json(path / 'summary.json', {'status': 'missing'})
    if not isinstance(summary, dict):
        raise ValueError('summary.json must contain an object')
    if summary.get('run_id', run['run_id']) != run['run_id']:
        raise ValueError('summary.json: artifact belongs to another run')
    # Native Android reports a failed drain as an overall failure even when
    # measurement completed. Adapt only this documented boundary, in memory;
    # preserve the workflow failure and leave raw artifacts and scheduling gates
    # unchanged. Workload validation still checks the exported samples below.
    boundary = summary.get('upload_completion') or {}
    if (run.get('platform') == 'android' and run.get('schema_version') == 3
            and summary.get('status') == 'failed'
            and summary.get('workload_status') == 'completed'
            and isinstance(boundary, dict) and boundary.get('version') in (3, 4)
            and boundary.get('run_id') == run['run_id']
            and boundary.get('policy') in ('preserved_storage_queue_drain_v1', 'progress_aware_queue_drain_v1')
            and boundary.get('next_round_blocked') is True
            and boundary.get('status') in ('timeout', 'unverified', 'failed')):
        summary = {**summary, 'workflow_status': 'failed', 'status': 'upload_pending'}
    from upload_settlement import read_recovery_attempts, latest_valid_recovery
    recovery_attempts = read_recovery_attempts(path)
    if recovery_attempts:
        summary = {**summary, 'upload_recovery_attempts': recovery_attempts}
    recovery = latest_valid_recovery(run['run_id'], recovery_attempts)
    if recovery and summary.get('workload_status') == 'completed':
        # Normalize only in memory; the original timeout remains in summary.json
        # and upload_completion. The shared core checks transport success as well
        # as queue settlement; recovery never revises measured performance.
        summary = {**summary, 'delivery_status': 'unknown',
                   'local_upload_settlement': 'recovered',
                   'latest_upload_recovery': recovery,
                   'latest_upload_recovery_attempt_id': recovery['attempt_id']}
        normalization_sources.append('upload-recovery.jsonl')
    if report_identity(run)['platform'] == 'android':
        artifact_rows['resource_samples'] = uid_rates(artifact_rows['resource_samples'])
    from portable_report_core import uploaded_events
    diagnostic_error = None
    try:
        diagnostic_export = read_json(path / 'sdk_diagnostics.json', {})
        diagnostic_events = read_lines(path / 'sdk-diagnostics/events.jsonl')
        if not isinstance(diagnostic_export, dict) or not isinstance(diagnostic_export.get('summary', {}), dict):
            raise ValueError('Invalid diagnostic export')
        if not all(isinstance(row, dict) for row in diagnostic_events):
            raise ValueError('Invalid diagnostic events')
    except (OSError, ValueError, TypeError):
        diagnostic_export, diagnostic_events = {}, []
        diagnostic_error = 'Invalid diagnostic artifacts'
    uploads = uploaded_events(run, diagnostic_export, diagnostic_events,
                              sum(row.get('phase') == 'complete' for row in artifact_rows['stress']),
                              diagnostic_error, next((row.get('uploaded_count') for row in artifact_rows['stress']
                                                      if row.get('phase') == 'complete'), None))
    process_rows, process_reason = [], None
    if report_identity(run)['platform'] == 'ios':
        from process_network_evidence import load_process_network, process_network_timeline
        evidence = load_process_network(path, run)
        if evidence is not None:
            process_rows, process_reason = process_network_timeline(
                evidence, artifact_rows['stress'], run, artifact_rows['resource_samples'])
            normalization_sources.extend(['process-network/metadata.json', 'process-network/samples.jsonl'])
    return {'run': run, 'identity': report_identity(run), 'summary': summary,
            'execution_provenance': execution_provenance(run, launch, diagnostic_export),
            'process_network_samples': process_rows, 'process_network_unavailable_reason': process_reason,
            'uploaded_events': uploads, 'normalization_sources': normalization_sources, **artifact_rows}


def comparison(current, baseline, kind='sdk_total'):
    a, b = current['run'], baseline['run']
    reasons = pairing_reasons(a, b)
    if kind not in ('sdk_total', 'replay_increment'):
        raise ValueError('Unknown comparison kind')
    pair = {'pair': {'kind': kind, 'current': current, 'reference': baseline}}
    reasons.extend(pair_identity_reasons(pair)['pair']['reasons'])
    strict_reasons = strict_pair_prerequisites(pair)['pair']['reasons']
    workload_reasons = pair_workload_reasons(pair)['pair']
    reasons.extend(workload_reasons['reasons'])
    strict_reasons.extend(workload_reasons['strict_reasons'])
    if kind == 'replay_increment':
        reasons.extend(replay_pair_reasons(pair)['pair']['reasons'])
    reasons.extend(pair_context_reasons(pair)['pair']['reasons'])
    if reasons:
        return {'eligible': False, 'reasons': reasons, 'deltas': {},
                'strict_eligible': False, 'strict_reasons': reasons + strict_reasons}
    left = summarize_resources(current['resource_samples']); right = summarize_resources(baseline['resource_samples'])
    calculated = paired_deltas({key: {'current': left[key]['avg'], 'reference': right[key]['avg']}
                                for key in METRICS})
    deltas = {key: {'unit': 'pp' if key.startswith('cpu_') else METRICS[key][1], **calculated[key]}
              for key in METRICS}
    reference_key = 'baseline_run_id' if kind == 'sdk_total' else 'replay_control_run_id'
    return {'eligible': True, reference_key: b['run_id'], 'comparison_kind': kind, 'reasons': [], 'deltas': deltas,
            'strict_eligible': not strict_reasons, 'strict_reasons': strict_reasons}


def display(value):
    if value is None:
        return 'N/A'
    if isinstance(value, (dict, list)):
        return html.escape(json.dumps(redact(value), ensure_ascii=False, sort_keys=True))
    if isinstance(value, float):
        return f'{value:,.3f}'
    return html.escape(str(value))


def flatten(value, prefix=''):
    result = {}
    for key, item in value.items():
        name = f'{prefix}.{key}' if prefix else key
        if isinstance(item, dict):
            result.update(flatten(item, name))
        else:
            result[name] = item
    return result


def configuration_table(run):
    requested = flatten(redact(run.get('requested_config', {}).get('sdk_config', {})))
    applied = run.get('applied_config') or run.get('effective_config', {})
    effective = flatten(redact(applied.get('sdk', {}) if run.get('platform') == 'cocos' else applied))
    rows = [{'parameter': key, 'requested': requested.get(key), 'effective': effective.get(key)}
            for key in sorted(requested.keys() | effective.keys())]
    host = run.get('requested_config', {}).get('workload', {})
    definition = run.get('workload_definition')
    workload_definition = ('<details><summary>Versioned workload definition</summary>'
                           + table([{'field': key, 'value': value} for key, value in sorted(redact(definition).items())],
                                   [('field', 'Field'), ('value', 'Value')]) + '</details>'
                           if isinstance(definition, dict) else
                           '<p class="muted">Versioned workload definition unavailable for this run.</p>')
    engine = ''
    if run.get('platform') == 'cocos':
        engine = '<h3>Game rendering configuration</h3>' + table([
            {'stage': 'Requested', 'configuration': run.get('requested_config', {}).get('engine')},
            {'stage': 'Applied / unsupported', 'configuration': run.get('engine')},
        ], [('stage', 'Stage'), ('configuration', 'Configuration')])
    return (engine + table([{'parameter': k, 'value': v} for k, v in host.items()], [('parameter', 'Workload'), ('value', 'Value')])
            + workload_definition
            + '<details><summary>SDK parameter mapping: requested → effective</summary>'
            + table(rows, [('parameter', 'Parameter'), ('requested', 'Requested'), ('effective', 'Effective')]) + '</details>')


def table(rows, columns):
    if not rows:
        return '<p class="muted">No evidence recorded.</p>'
    head = ''.join(f'<th>{html.escape(label)}</th>' for _, label in columns)
    def cell(row, key):
        metric = row.get('metric', row.get('parameter'))
        is_bytes = byte_field(key) or (byte_field(metric) and key in
                   ('avg', 'max', 'median', 'min', 'absolute', 'threshold', 'value', 'requested', 'effective'))
        value = row.get(key)
        if key == 'sdk_versions':
            return '<br>'.join(display(line) for line in str(value or 'N/A').splitlines())
        return html.escape(format_bytes(value, decimal=str(metric if byte_field(metric) else key).startswith(('disk_', 'network_', 'http_')))) if is_bytes and numeric(value) else display(value)
    body = ''.join('<tr>' + ''.join(f'<td>{cell(row, key)}</td>' for key, _ in columns) + '</tr>' for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def generate(path, baseline_path=None, lang="en"):
    from report_assets.svg_charts import cocos_bar_layout
    with cocos_bar_layout(False):
        return _generate(path, baseline_path, lang)


def _generate(path, baseline_path=None, lang="en"):
    localization = ReportTranslations(lang)
    data = load_run(path)
    run = data['run']; summary = data['summary']
    from upload_settlement import read_recovery_attempts, settled_v4
    recovery_attempts = read_recovery_attempts(path)
    resources = summarize_resources(data['resource_samples']); frames = summarize_frames(data['frame_samples'])
    baseline_data = load_run(baseline_path) if baseline_path else None
    pair = comparison(data, baseline_data) if baseline_data else {'eligible': False, 'reasons': ['No paired baseline supplied'], 'deltas': {}}
    # A single-scenario performance run uses the same workload gate as matrix
    # repetitions. Compatibility and historical multi-scenario exports have a
    # different scope, so retain their recorded status interpretation.
    validity = None
    compatibility_only = run.get('run_kind') == 'compatibility' or run.get('mode') == 'compatibility'
    if not compatibility_only and run.get('scenario') in ('baseline', 'sdk_light', 'sdk_medium'):
        validity = {'reasons': workload_validity_reasons(run, summary, data['stress'],
                                                        data['compatibility'])[2]}
    evidence = {'generator_version': GENERATOR_VERSION, 'identity': data['identity'], 'measurement_contract': contract(run),
                'execution_provenance': data['execution_provenance'],
                'duration_statistics': [{'scenario': row.get('scenario'),
                                         'case_id': row.get('case_id', row.get('scenario')),
                                         'repetition': row.get('repetition'),
                                         **duration_statistics(row, run.get('platform'))}
                                        for row in data['stress'] if row.get('phase') == 'complete'],
                'disk_statistics': observation_summary(data['resource_samples']),
                'sdk_event_cache_evidence': event_cache_evidence(data['resource_samples']),
                'cocos_scene_statistics': cocos_scene_statistics(data['frame_samples']) if run.get('platform') == 'cocos' else {},
                'aggregation': 'single_run_duration_weighted_mean_and_peak', 'run_id': run['run_id'], 'resource_statistics': resources, 'frame_statistics': frames, 'comparison': pair,
                'workload_status': summary.get('workload_status', summary.get('status')),
                'process_boundary': run.get('process_boundary'),
                'upload_completion': summary.get('upload_completion'),
                'upload_recovery_attempts': recovery_attempts,
                'local_upload_settled_after_recovery': any(
                    attempt.get('status') == 'completed' and attempt.get('identity_verified') is True
                    and attempt.get('config_verified') is True and attempt.get('storage_owner_verified') is True
                    and settled_v4(run['run_id'], attempt.get('upload_completion'))
                    for attempt in recovery_attempts),
                'status_dimensions': status_dimensions(run, summary, validity)}
    evidence['report_status'] = report_status({run['run_id']: evidence['status_dimensions']},
                                             planned_count=1, analysis_ready=True)
    evidence['throughput_provenance'] = []
    evidence['replay_statistics'] = replay_statistics(data['replay_samples'])
    evidence['resource_phases'] = summarize_resource_phases(data['resource_samples'])
    evidence['uploaded_events'] = data['uploaded_events']
    traffic = traffic_record(path, run, data['stress'], evidence['status_dimensions'])
    if traffic is not None:
        evidence['sdk_traffic'] = traffic['model']
        evidence['sdk_traffic_evidence'] = traffic
    proxy = read_json(path / 'sdk_proxy_traffic.json')
    if proxy is not None:
        if not isinstance(proxy, dict) or proxy.get('run_id') != run['run_id']:
            raise ValueError('External proxy evidence belongs to another run')
        evidence['external_proxy_traffic'] = proxy
    title = 'SDK Compatibility Evidence' if compatibility_only else 'FT Perf Data Report'
    status = summary.get('status', 'missing')
    heading = f'<h1>{display(run.get("platform", "unknown")).upper()} {"SDK Compatibility Evidence" if compatibility_only else "SDK Performance Report"}</h1>'
    groups = {key: [] for key, _, _ in SECTIONS}
    if not compatibility_only:
        groups['performance'] += ['<h3>Resource costs by phase</h3>', '<p class="muted">' + PHASE_NOTE + '</p>', table(phase_resource_rows([evidence]), PHASE_COLUMNS)]
    groups['summary'] += [f'<p class="muted"><span>Run</span>: <span data-no-i18n>{display(run["run_id"])}</span> · <span>Status</span>: <strong>{display(status)}</strong></p>',
                          status_cards(evidence['status_dimensions'], 'en', include_verdict=False),
                          assessment_card(evidence['report_status']),
                          '<div class="data-note">Simulator/debug runs are functional evidence only. Missing measurements are N/A. API returns and workload HTTP success do not prove SDK ingestion.</div>']
    if (run.get('process_boundary') or {}).get('policy') == 'forced_preserved_process_v1':
        from pending_uploads import CARRYOVER_REASON
        groups['summary'].append('<p class="notice">' + display(CARRYOVER_REASON) + '</p>')
    if run.get('evidence_kind') == 'synthetic_report_fixture':
        groups['summary'].insert(0, '<p class="notice">Synthetic report fixtures only. These values are not device measurements.</p>')
    boundary = summary.get('upload_completion')
    if isinstance(boundary, dict):
        groups['correctness'] += ['<h3>Upload boundary</h3>',
                     '<p class="data-note">' + UPLOAD_ACCEPTANCE_NOTE + '</p>',
                     table([{'workload_status': summary.get('workload_status'), **boundary}],
                           [('workload_status', 'Workload status'), ('status', 'Delivery status'),
                            ('workload_end_time_ms', 'Workload ended (epoch ms)'), ('pending_event_count', 'Pending events'),
                            ('acknowledged_event_count', 'Acknowledged events'), ('http_400_count', 'SDK HTTP 400 responses'), ('safe_to_clear_sdk_storage', 'Safe to clear SDK storage'),
                            ('reason', 'Evidence / limitation')]),
                     '<p class="data-note">Workload end is not upload completion. Drain traffic belongs to this run and is excluded from measured-phase performance statistics. A verified whole-run queue boundary permits exploratory continuation with preserved SDK storage; queue emptiness does not prove server ingestion. Unsettled uploads retain the uploader and block continuation.</p>']
    if recovery_attempts:
        groups['correctness'] += ['<h3>Upload recovery attempts</h3>',
            table([{'attempt_id': row.get('attempt_id'), 'status': row.get('status'),
                    'queue_status': (row.get('upload_completion') or {}).get('status'),
                    'process_mode': row.get('process_mode')} for row in recovery_attempts],
                  [('attempt_id', 'Attempt'), ('status', 'Recovery'),
                   ('queue_status', 'Local queue'), ('process_mode', 'Process')]),
            '<p class="data-note">The original timeout remains recorded. Verified recovery can confirm upload success and queue settlement without revising measured performance.</p>']
    upload_errors_path = path / 'sdk-upload-errors.jsonl'
    if upload_errors_path.exists():
        upload_errors = [json.loads(line) for line in upload_errors_path.read_text().splitlines() if line.strip()]
        groups['correctness'] += ['<h3>SDK HTTP 400 responses</h3>',
                     table(upload_errors, [('time_ms', 'Time (epoch ms)'), ('endpoint_path', 'Endpoint path'),
                                           ('status_code', 'HTTP status'), ('response_body', 'Response body'),
                                           ('body_encoding', 'Body encoding')])]
    if not compatibility_only:
        footprint = resources['memory_phys_footprint_bytes']['avg']
        android_memory = run.get('platform') == 'android' or (run.get('platform') == 'cocos' and run.get('native_platform') == 'android')
        pss = resources['memory_pss_kb']['avg']
        groups['summary'] += [cards([
            ('Process CPU / all active cores', display(resources['cpu_process_pct_total']['avg']) + ' %', 'Measured phase · duration-weighted mean'),
            ('Android PSS' if android_memory else 'Physical footprint',
             format_bytes(pss * 1024 if numeric(pss) else None) if android_memory else format_bytes(footprint),
             'Android PSS and iOS physical footprint are different measures; platforms are never pooled.' if android_memory else 'Distinct from resident memory and Android PSS'),
            *([] if run.get('platform') == 'cocos' else [
                ('Frame callback FPS', display(frames['render_fps']), 'Observed callback intervals; not presented frames')]),
            ('Run status', status, 'Completion does not establish performance acceptance')]),
            '<nav><a href="#overview">Scenario Overview</a><a href="#stress">Stress Evidence</a><a href="#resources">Resource Evidence</a><a href="#compatibility">Compatibility</a><a href="#raw">Raw Tables</a><a href="#json">Raw JSON</a></nav>']
        groups['performance'].append('<h3 id="stress">Stress Evidence</h3>')
        complete = [row for row in data['stress'] if row.get('phase') == 'complete']
        metrics = []
        for row in complete:
            target = target_rate_for_event(run, row)
            throughput = workload_throughput({'event': {'event': row,
                'target_rate_per_second': target}})['event']
            evidence['throughput_provenance'].append({
                'case_id': row.get('case_id', row.get('scenario')),
                'scenario': row.get('scenario'),
                'repetition': row.get('repetition'),
                **throughput})
            metrics.append({'label': f"{row.get('scenario', 'unknown')} · {target if numeric(target) else 'N/A'} sample/s",
                            'scenario': row.get('scenario'),
                            'target': target, 'runs': 1,
                            **{key: stats['avg'] for key, stats in resources.items()},
                            **extra_metrics(row, resources, data['resource_samples'], run.get('platform')),
                            'uploaded_count': data['uploaded_events']['value'],
                            'uploaded_events': data['uploaded_events'],
                            'actual_rate_per_second': throughput['actual_rate_per_second'],
                            'throughput_ratio': throughput['throughput_ratio'],
                            'completed_throughput_ratio': throughput.get('completed_throughput_ratio'),
                            'budget_completion_ratio': throughput.get('budget_completion_ratio'),
                            **duration_metrics(row, run.get('platform'))})
        overview = '<h3 id="overview">Scenario Overview</h3>' + scenario_table(metrics)
        groups['cases'].append(overview)
        groups['performance'] += [timing_table(metrics), events_table(metrics),
            '<h4>Per-case throughput provenance</h4>',
            '<p class="muted">Completed counts are preferred. Legacy attempted-count fallback does not prove completion.</p>',
            table([throughput_availability(row, row) for row in evidence['throughput_provenance']],
                  [('case_id', 'Case'), ('repetition', 'Repetition'),
                   ('count_source', 'Count source'),
                   ('rate_availability', 'Rate availability'),
                   ('ratio_availability', 'Ratio availability')]),
            stress_charts([row['label'] for row in metrics], metrics, [row['target'] for row in metrics],
                          [row['scenario'] for row in metrics])]
        groups['evidence'] += ['<h3>Measurement definitions</h3>', table([contract(run)], [(key, key) for key in contract(run)]),
            table([{'timing': name, **stats} for row in complete for name, stats in duration_statistics(row, run.get('platform')).items()], [('timing', 'Timing'), ('scope', 'Scope'), ('count', 'Count'), ('quantile_method', 'Quantile method'), ('relative_error_bound', 'Relative error bound'), ('absolute_error_floor_ns', 'Absolute error floor ns'), ('availability_reason', 'Availability / provenance')]),
            ]
        groups['performance'] += ['<h3 id="resources">Resource Evidence</h3>', '<h4>Summary</h4>',
            table([{'metric': f'{label} ({unit})', **resources[key]} for key, (label, unit) in METRICS.items() if not key.startswith('network_')], [('metric', 'Metric'), ('avg', 'Weighted mean'), ('max', 'Peak'), ('sample_count', 'Samples'), ('coverage_ms', 'Coverage ms'), ('availability_reason', 'Availability')]),
            ]
        groups['comparisons'] += ['<h3>Estimated Overhead vs Baseline</h3>', f'<p>{display(pair.get("reasons") or "Comparable workload pair. CPU absolute deltas are percentage points.")}</p>']
        delta_charts = []
        for key, label, divisor, unit in [('cpu_process_pct_total', 'Process CPU / all active cores', 1, ' pp'),
                                         ('memory_pss_kb', 'Android PSS', 1024, ' MiB') if android_memory else ('memory_phys_footprint_bytes', 'Physical footprint', 1048576, ' MiB'),
                                         ('memory_resident_bytes', 'Resident memory (RSS)', 1048576, ' MiB')]:
            value = pair['deltas'].get(key, {}).get('absolute')
            delta_charts.append(bars(label + ' delta vs baseline', [run.get('scenario', 'unknown')],
                                [{'label': 'Absolute delta', 'color': '#f97316', 'values': [value / divisor if numeric(value) else None]}], unit))
        resource_timeline = timelines(data, include_frames=run.get('platform') != 'cocos')
        groups['comparisons'] += [chart_grid(delta_charts, 'N/A — no eligible paired measurements.'),
            table([{'metric': key, **value} for key, value in pair['deltas'].items() if not key.startswith('network_')], [('metric', 'Metric'), ('absolute', 'Absolute delta'), ('relative_pct', 'Relative %')])]
        groups['performance'] += ['<h3>Disk Evidence</h3>', disk_table(metrics),
            '<h3>Request and delivery status</h3>', network_table(metrics),
            '<h3>Time Series</h3>', '<p class="muted">Measured phase only. CPU legends show duration-weighted means; other legends show the last sample.</p>', resource_timeline]
        groups['specialized' if run.get('platform') == 'cocos' else 'performance'] += [
            '<h3>Frame Timing</h3>', table([frames], [(key, key) for key in frames])]
        groups['specialized'] += ['<h3>Replay Evidence</h3>', table(data['replay_samples'], [(key, key) for key in ('phase', 'capture_target_fps', 'capture_attempt_count', 'image_saved_count', 'observed_saved_fps', 'observation_window_ms', 'image_payload_bytes', 'segment_payload_bytes', 'recorded_duration_ms', 'availability')]),
            '<p class="muted">Replay image bytes, segment bytes and process traffic have different scopes. Missing native recorder counters are not estimated from configured limits.</p>']
    if run.get('platform') == 'cocos' and not compatibility_only:
        from cocos_report_presentation import frame_rows, frame_timeline_grid
        from ios_report_presentation import align_samples
        segments = lambda rows: align_samples([(run.get('scenario'), run['run_id'], rows)])
        groups['specialized'] += ['<h3>Cocos Frame and Scene Timelines</h3>',
                     frame_timeline_grid(segments(frame_rows(data['frame_samples'])), run)]
        groups['specialized'].append(cocos_scene_table([{'label': run.get('scenario'), **evidence['cocos_scene_statistics']}], [run]))
        groups['specialized'].append(replay_table([{'label': run.get('scenario'), **evidence['replay_statistics']}]))
    if traffic is not None:
        if baseline_data and not compatibility_only:
            from sdk_traffic import render_matrix_report
            baseline_record = traffic_record(baseline_path, baseline_data['run'], baseline_data['stress'],
                                            status_dimensions(baseline_data['run'], baseline_data['summary']))
            records = ([baseline_record] if baseline_record else []) + [traffic]
            groups['performance'].append(localization.html(lambda language: render_matrix_report(records, language,
                case_labels={record['run_id']: record.get('scenario') or record['run_id'] for record in records},
                baseline_pairs={run['run_id']: pair})))
        else:
            groups['performance' if not compatibility_only else 'correctness'].append(
                localization.html(lambda language: sdk_traffic_report(traffic, language)))
    from compatibility_evidence import compatibility_record, compatibility_html
    evidence['compatibility'] = [compatibility_record(data, path)] if data['compatibility'] else []
    groups['specialized'] += ['<h3 id="compatibility">Compatibility</h3>', compatibility_html(evidence['compatibility'])]
    groups['environment'] += [table([{'name': key, 'value': run.get(key)} for key in ('device', 'environment', 'creator_version', 'build_type', 'performance_eligible')], [('name', 'Field'), ('value', 'Recorded value')])]
    groups['environment'].append(table([{'sdk_versions': sdk_versions_text(run)}], [('sdk_versions', 'SDK versions')]))
    groups['cases'] += ['<h3>Requested and Effective Configuration</h3>', configuration_table(run)]
    if compatibility_only:
        groups['summary'].append('<p class="notice">This is a functional compatibility run. Completed means the probe sequence finished, not acceptance passed. Pending transport, association and privacy evidence must be reviewed independently.</p>')
    else:
        groups['evidence'] += ['<h3 id="raw">Raw Tables</h3>', '<details><summary>Stress raw rows</summary>',
                     table(data['stress'], [(key, key) for key in ('scenario', 'phase', 'time_ms', 'value', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count', 'log_count', 'rum_action_count', 'rum_resource_count', 'rum_error_count', 'error_count', 'http_success_count', 'http_failure_count', 'sample_duration_p95_ns', 'sample_duration_p99_ns', 'sdk_api_duration_p95_ns', 'sdk_api_duration_p99_ns', 'http_duration_p95_ns', 'http_duration_p99_ns', 'api_call_scope', 'api_quantile_method')]), '</details>']
    groups['evidence'] += ['<h3 id="json">Raw JSON</h3>', '<p><a href="report_summary.json">Download complete report data</a></p>',
                 '<details><summary>Run</summary><pre>' + display(run) + '</pre></details>']
    rendered = document(title if compatibility_only else 'SDK Performance Report',
                        [heading, *assemble_sections(groups)], lang=lang,
                        fragment_translations=localization.fragments)
    (path / 'report_summary.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + '\n')
    (path / 'report.html').write_text(rendered)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--lang', choices=('en', 'zh'), default='en')
    args = parser.parse_args()
    try:
        run = read_json(args.run_dir / 'run.json', {})
        if 'platform' not in run:
            # Historical unversioned Android exports had no platform marker.
            if args.baseline:
                parser.error('An unversioned Android run needs an explicit platform marker for shared comparisons')
            return subprocess.call([sys.executable, str(ROOT / 'android/ft-perf-test-app/tools/perf/generate_perf_report.py'), str(args.run_dir), '--lang', args.lang])
        if run.get('platform') not in ('android', 'ios', 'cocos'):
            raise ValueError('Unsupported platform')
        generate(args.run_dir, args.baseline, args.lang)
        print(args.run_dir / 'report.html')
        return 0
    except (ValueError, OSError) as error:
        print(f'Report failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
