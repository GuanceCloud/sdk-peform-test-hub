"""Node adapter for the same report calculation source bundled in the iOS app."""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess


CLI = Path(__file__).with_name('report_core_cli.js')


def json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def fingerprint(value):
    canonical = json.dumps(json_safe(value), sort_keys=True, separators=(',', ':'),
                           ensure_ascii=False, allow_nan=False)
    return 'sha256:' + hashlib.sha256(canonical.encode()).hexdigest()


def contains_nonfinite(value):
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(contains_nonfinite(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(contains_nonfinite(item) for item in value)
    return False


def invoke(request, keys):
    node = os.environ.get('FT_PERF_NODE') or shutil.which('node')
    if not node:
        raise RuntimeError('Node.js is required for shared report calculations; set FT_PERF_NODE')
    result = subprocess.run([node, str(CLI)], input=json.dumps(request, allow_nan=False), text=True,
                            capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f'Shared report calculation failed: {result.stderr.strip()}')
    response = json.loads(result.stdout)
    if response.get('version') != 1 or set(response.get('metrics', {})) != set(keys):
        raise RuntimeError('Shared report calculation returned an unsupported response')
    return response['metrics']


def compatibility_cases(rows):
    """Shared probe identities and evidence levels, also used by native iOS."""
    return invoke({'operation': 'compatibility_cases', 'rows': json_safe(rows)}, ['report'])['report']


def uploaded_events(run, envelope, events, complete_case_count, error=None, legacy_count=None):
    """Same conservative event-count calculation used by iOS JavaScriptCore."""
    run_fields = ('run_id', 'platform', 'framework', 'sdk_version', 'scenario',
                  'native_platform', 'native_sdk_versions')
    event_fields = ('schema_version', 'session_id', 'event_type', 'channel', 'time_ms',
                    'count', 'attempt_id', 'status_code', 'outcome', 'transport_error')
    summary_fields = ('schema_version', 'session_id', 'platform', 'state', 'started_ms',
                      'updated_ms', 'incomplete', 'omitted_records', 'pending_records',
                      'in_flight_uploads', 'records', 'last_error', 'counters')
    summary = envelope.get('summary') or {}
    selected = {'run': {key: run.get(key) for key in run_fields},
                'envelope': {key: envelope.get(key) for key in ('run_id', 'schema_version', 'error')},
                'events': [{key: row.get(key) for key in event_fields} for row in events],
                'complete_case_count': complete_case_count, 'error': error, 'legacy_count': legacy_count}
    selected['envelope']['summary'] = {key: summary.get(key) for key in summary_fields}
    return invoke({'operation': 'uploaded_events', 'input': json_safe(selected)}, ['report'])['report']


def _resource_request(operation, rows, keys):
    # Send only the fields this operation reads. Reports must not pass arbitrary
    # run metadata, private configuration or credentials to a child process.
    keys = list(keys)
    selected = []
    for row in rows:
        selected.append({field: json_safe(row[field])
                         for field in ('phase', 'sample_interval_ms', 'elapsed_ms', 'cpu_peak_window_ms',
                                       *keys, 'metric_availability')
                         if field in row})
    request = {'operation': operation, 'rows': selected, 'keys': keys}
    return invoke(request, keys)


def weighted_metrics(rows, keys):
    return _resource_request('weighted_metrics', rows, keys)


def cpu_timeline(rows, keys):
    """The same complete CPU windows used by peak statistics, with gap markers."""
    return _resource_request('cpu_timeline', rows, keys)


def frame_timings(cases):
    """Summarize measured frame windows and nearest-rank interval quantiles."""
    fields = ('phase', 'frame_times_ms', 'foreground_duration_ms', 'frame_count',
              'slow_frame_count', 'source')
    selected = {case_id: [{key: json_safe(row[key]) for key in fields if key in row}
                          for row in rows if isinstance(row, dict)]
                for case_id, rows in cases.items()}
    return invoke({'operation': 'frame_timings', 'cases': selected}, selected)


def duration_statistics(cases):
    """Interpret scoped duration summaries and legacy timing provenance."""
    fields = ('measurement_contract_version', 'value', 'api_call_count',
              'api_call_avg_ns', 'api_call_p95_ns', 'api_call_p99_ns', 'api_quantile_method')
    suffixes = ('count', 'avg_ns', 'p95_ns', 'p99_ns', 'scope', 'quantile_method',
                'relative_error_bound', 'absolute_error_floor_ns', 'availability_reason')
    duration_fields = tuple(f'{prefix}_{suffix}' for prefix in
                            ('sample_duration', 'sdk_api_duration', 'http_duration') for suffix in suffixes)
    selected = {}
    for case_id, event in cases.items():
        event = event if isinstance(event, dict) else {}
        row = event.get('row') if isinstance(event.get('row'), dict) else {}
        selected[case_id] = {'platform': event.get('platform'),
                             'row': {key: json_safe(row[key]) for key in (*fields, *duration_fields)
                                     if key in row}}
    return invoke({'operation': 'duration_statistics', 'cases': selected}, selected)


def repeated_metrics(series):
    request = {'operation': 'repeated_metrics', 'series': json_safe(series)}
    return invoke(request, series)


def paired_deltas(pairs):
    request = {'operation': 'paired_deltas', 'pairs': json_safe(pairs)}
    return invoke(request, pairs)


def selected_status_evidence(run, summary):
    # Status decisions need only these public evidence fields. Avoid passing
    # credentials or arbitrary run metadata into the Node adapter.
    run_keys = ('run_id', 'platform', 'native_platform', 'scenario', 'threshold_version',
                'schema_version', 'sdk_version')
    summary_keys = ('status', 'workload_status', 'measurement_status',
                    'delivery_status', 'verdict', 'threshold_version')
    run = run if isinstance(run, dict) else {}
    summary = summary if isinstance(summary, dict) else {}
    def boundary_fields(boundary):
        boundary = boundary if isinstance(boundary, dict) else {}
        result = {key: boundary[key] for key in (
            'version', 'run_id', 'policy', 'status', 'next_round_blocked',
            'producer_closed', 'consecutive_empty_samples', 'queue_coverage') if key in boundary}
        for name, keys in (
            ('drain_policy', ('version', 'soft_seconds', 'step_seconds', 'hard_seconds', 'sample_seconds', 'empty_samples')),
            ('queue_snapshot', ('readable', 'empty', 'storage_record_count', 'database_record_count',
                                'replay_pending_file_count', 'inflight_request_count', 'pending_worker_count',
                                'upload_success_count', 'upload_failure_count', 'upload_rejected_count',
                                'discard_count', 'http_400_count'))):
            value = boundary.get(name)
            result[name] = {key: value[key] for key in keys if key in value} if isinstance(value, dict) else {}
            if name == 'drain_policy' and isinstance(value, dict) and set(value) != set(keys):
                result[name] = {}  # Preserve invalid policy shape without forwarding unknown fields.
        return result

    selected_summary = {key: summary[key] for key in ('run_id', *summary_keys) if key in summary}
    selected_summary['upload_completion'] = boundary_fields(summary.get('upload_completion'))
    recovery = summary.get('latest_upload_recovery')
    if isinstance(recovery, dict):
        selected_summary['latest_upload_recovery'] = {
            **{key: recovery[key] for key in ('run_id', 'status', 'identity_verified', 'config_verified',
                                             'storage_owner_verified') if key in recovery},
            'upload_completion': boundary_fields(recovery.get('upload_completion'))}
    attempts = summary.get('upload_recovery_attempts')
    if isinstance(attempts, list):
        selected_summary['upload_recovery_attempts'] = [{
            **{key: attempt[key] for key in ('run_id', 'identity_verified', 'config_verified',
                                             'storage_owner_verified') if key in attempt},
            'upload_completion': boundary_fields(attempt.get('upload_completion'))}
            for attempt in attempts if isinstance(attempt, dict)]
    return {'run': {**{key: run[key] for key in run_keys if key in run},
                    'process_boundary': {'policy': (run.get('process_boundary') or {}).get('policy')},
                    'config': {'scenario': run['config']['scenario']}
                    if isinstance(run.get('config'), dict) and 'scenario' in run['config'] else {},
                    'effective_config': {'sdk_initialized': run['effective_config']['sdk_initialized']}
                    if isinstance(run.get('effective_config'), dict)
                    and 'sdk_initialized' in run['effective_config'] else {}},
            'summary': selected_summary}


def status_dimensions(cases):
    selected = {}
    for case_id, evidence in cases.items():
        item = selected_status_evidence(evidence.get('run'), evidence.get('summary'))
        validity = evidence.get('workload_validity')
        if isinstance(validity, dict):
            item['workload_validity'] = {'reasons': [reason for reason in validity.get('reasons', [])
                                                    if isinstance(reason, str)]}
        selected[case_id] = item
    return invoke({'operation': 'status_dimensions', 'cases': json_safe(selected)}, selected)


def workload_validity(cases):
    """Evaluate workload integrity without forwarding private run metadata."""
    fields = ('duration_ms', 'value', 'sample_count', 'error_count', 'http_failure_count')
    selected = {}
    for case_id, item in cases.items():
        item = item if isinstance(item, dict) else {}
        event = item.get('event') if isinstance(item.get('event'), dict) else {}
        selected[case_id] = {
            'summary_status': item.get('summary_status'),
            'workload_status': item.get('workload_status'),
            'target_duration_seconds': json_safe(item.get('target_duration_seconds')),
            'complete_event_count': item.get('complete_event_count'),
            'compatibility_failed': item.get('compatibility_failed') is True,
            'event': {key: json_safe(event[key]) for key in fields if key in event}}
    return invoke({'operation': 'workload_validity', 'cases': selected}, selected)


def workload_throughput(cases):
    """Reconstruct completed workload rate from selected counts and duration."""
    fields = ('sample_completed_count', 'value', 'sample_count', 'duration_ms',
              'sample_target_count', 'load_basis', 'planned_duration_ms', 'workload_revision')
    selected = {}
    for case_id, item in cases.items():
        item = item if isinstance(item, dict) else {}
        event = item.get('event') if isinstance(item.get('event'), dict) else {}
        selected[case_id] = {
            'target_rate_per_second': json_safe(item.get('target_rate_per_second')),
            'event': {key: json_safe(event[key]) for key in fields if key in event}}
        if 'workload_budgets' in event:
            budgets = event['workload_budgets']
            selected[case_id]['event']['workload_budgets'] = {
                key: {field: json_safe(fact[field]) for field in ('planned', 'completed') if field in fact}
                if isinstance(fact, dict) else None
                for key, fact in budgets.items() if key in ('steps', 'logs', 'actions', 'views', 'scrolls', 'http', 'images', 'errors', 'moves', 'fires', 'rounds')
            } if isinstance(budgets, dict) else None
    return invoke({'operation': 'workload_throughput', 'cases': selected}, selected)


def selected_metric_facts(metrics):
    """Keep public measurement evidence, excluding unrelated metadata."""
    metrics = metrics if isinstance(metrics, dict) else {}
    def select(source, fields):
        source = source if isinstance(source, dict) else {}
        return {key: json_safe(source[key]) for key in fields if key in source}
    return {metric_id: {**select(fact, ('median', 'min', 'max', 'count', 'minimum_run_coverage_ms')),
                        'round_ids': [fingerprint(identifier) if isinstance(identifier, str) and identifier else None
                                      for identifier in fact['round_ids']]
                        if isinstance(fact, dict) and isinstance(fact.get('round_ids'), list) else None,
                        'definition': select(fact.get('definition') if isinstance(fact, dict) else {},
                                             ('version', 'unit', 'scope', 'method'))}
            for metric_id, fact in metrics.items()}


def selected_acceptance_input(value):
    """Send only rule fields and normalized metric facts to the portable core."""
    if not isinstance(value, dict):
        raise ValueError('Acceptance input must be an object')
    profile = value.get('profile')
    cases = value.get('cases')
    if not isinstance(profile, dict) or not isinstance(cases, dict):
        raise ValueError('Acceptance input requires profile and cases objects')
    raw_policies = profile.get('cases')
    if not isinstance(raw_policies, dict):
        raise ValueError('Acceptance profile requires case policies')
    def select(source, fields):
        source = source if isinstance(source, dict) else {}
        return {key: json_safe(source[key]) for key in fields if key in source}
    policies = {}
    for case_id, policy in raw_policies.items():
        if not isinstance(policy, dict):
            raise ValueError('Acceptance case policy must be an object')
        rules = policy.get('rules')
        if not isinstance(rules, list):
            raise ValueError('Acceptance case policy requires rules')
        policies[case_id] = {**select(policy, ('delivery_policy', 'comparison_required')),
                             'rules': [{**select(rule, ('metric_id', 'operator', 'limit',
                                                       'min_valid_count', 'min_coverage_ms_per_run')),
                                        'definition': select(rule.get('definition'),
                                                             ('version', 'unit', 'scope', 'method'))}
                                       for rule in rules if isinstance(rule, dict)]}
        if len(policies[case_id]['rules']) != len(rules):
            raise ValueError('Acceptance metric rule must be an object')
    selected_cases = {}
    for case_id, item in cases.items():
        if not isinstance(item, dict):
            raise ValueError('Acceptance case evidence must be an object')
        selected_cases[case_id] = {
            'status': select(item.get('status'), ('execution', 'measurement', 'delivery')),
            'comparison_eligible': item.get('comparison_eligible') if type(item.get('comparison_eligible')) is bool else None,
            'analytical_comparison_eligible': item.get('analytical_comparison_eligible') if type(item.get('analytical_comparison_eligible')) is bool else None,
            'execution_provenance_reasons': [reason for reason in (item.get('execution_provenance_reasons') or [])
                                             if isinstance(reason, str) and reason],
            'delivery_evidence_reasons': [reason for reason in
                (item.get('delivery_evidence_reasons') or (item.get('status') or {}).get('delivery_evidence_reasons') or [])
                if isinstance(reason, str) and reason],
            'metrics': selected_metric_facts(item.get('metrics')),
            'data_metrics': selected_metric_facts(item.get('data_metrics'))}
    return {'profile': {**select(profile, ('schema_version', 'profile_id', 'version')),
                        'target': select(profile.get('target'), ('platform', 'device_tier', 'device_models')),
                        'cases': policies},
            'target': select(value.get('target'), ('platform', 'device_tier', 'device_model', 'target_kind',
                                                   'simulator', 'build_type', 'synthetic', 'isolation', 'recorded_device_execution')),
            'cases': selected_cases}


def report_assessment(status):
    """Describe an existing report verdict without changing its decision."""
    selected = {key: json_safe(status.get(key)) for key in
                ('execution', 'measurement', 'delivery', 'verdict', 'threshold_version', 'reasons', 'assessment_scope')}
    evaluation = status.get('acceptance_evaluation')
    if isinstance(evaluation, dict):
        selected['acceptance_evaluation'] = {key: evaluation.get(key) for key in
                                            ('profile_id', 'threshold_version')}
        selected['acceptance_evaluation']['cases'] = {
            case_id: {'engineering_eligible': case.get('engineering_eligible'),
                      'engineering_reasons': json_safe(case.get('engineering_reasons')),
                      'data_metrics': selected_metric_facts(case.get('data_metrics')),
                      'rules': [{key: json_safe(rule.get(key)) for key in
                                ('metric_id', 'verdict', 'reason', 'median', 'min', 'max', 'limit', 'operator',
                                 'observed_relation', 'valid_count', 'min_valid_count',
                                 'minimum_run_coverage_ms', 'min_coverage_ms_per_run')}
                                | {'definition': {key: (rule.get('definition') or {}).get(key) for key in
                                                  ('version', 'unit', 'scope', 'method')}}
                               for rule in case.get('rules', [])]}
            for case_id, case in (evaluation.get('cases') or {}).items()}
    return invoke({'operation': 'report_assessment', 'input': selected}, ['report'])['report']


def evaluate_acceptance(value):
    return invoke({'operation': 'evaluate_acceptance', 'input': selected_acceptance_input(value)},
                  {'report': None})['report']


def report_status(cases, *, planned_count=None, excluded_count=0, analysis_ready=True,
                  comparison_eligible=None, threshold_version=None, acceptance=None):
    selected = {'cases': {case_id: {key: status.get(key) for key in
                           ('execution', 'measurement', 'delivery', 'verdict')}
                          for case_id, status in cases.items()},
                'excluded_count': excluded_count, 'analysis_ready': analysis_ready,
                'comparison_eligible': comparison_eligible,
                'threshold_version': threshold_version}
    if planned_count is not None:
        selected['planned_count'] = planned_count
    if acceptance is not None:
        selected['acceptance'] = selected_acceptance_input(acceptance)
    return invoke({'operation': 'report_status', 'input': selected}, {'report': None})['report']


def contract_pair_reasons(pairs):
    """Compare only public pair evidence; hash structured identity fields."""
    contract_keys = ('version', 'cpu_total_denominator', 'resource_phase',
                     'resource_aggregation', 'scheduler', 'sample_unit',
                     'event_count_scope', 'throughput_window', 'warmup_seconds',
                     'drain_seconds', 'workload_revision', 'collector_version',
                     'execution_model', 'producer_count', 'max_inflight_samples',
                     'http_fixture')
    scalar_keys = ('platform', 'build_type', 'build_identity', 'sdk_version')

    def comparable(value):
        if value is None or type(value) in (str, int, float, bool):
            return json_safe(value)
        return fingerprint(value)

    def select(run):
        run = run if isinstance(run, dict) else {}
        selected = {key: comparable(run[key]) for key in scalar_keys if key in run}
        contract = run.get('measurement_contract')
        if isinstance(contract, dict):
            selected['measurement_contract'] = {key: fingerprint(contract[key]) if key == 'http_fixture'
                                                else comparable(contract[key])
                                                for key in contract_keys if key in contract}
        environment = run.get('environment') if isinstance(run.get('environment'), dict) else {}
        selected['environment'] = {key: comparable(environment[key])
                                   for key in ('thermal_state', 'low_power_mode') if key in environment}
        selected['device_present'] = isinstance(run.get('device'), dict) and bool(run['device'])
        requested = run.get('requested_config') if isinstance(run.get('requested_config'), dict) else {}
        workload = requested.get('workload') if isinstance(requested.get('workload'), dict) else {}
        selected['workload_fingerprint'] = fingerprint({key: value for key, value in workload.items()
                                                        if key not in ('scenarios', 'repetitions')})
        return selected

    selected = {case_id: {'current': select(pair.get('current')),
                          'reference': select(pair.get('reference'))}
                for case_id, pair in pairs.items()}
    return invoke({'operation': 'contract_pair_reasons', 'pairs': selected}, selected)


def strict_pair_prerequisites(pairs):
    """Select only status evidence and a workload fingerprint for strict gates."""
    def side(data):
        data = data if isinstance(data, dict) else {}
        selected = selected_status_evidence(data.get('run'), data.get('summary'))
        run = data.get('run') if isinstance(data.get('run'), dict) else {}
        selected['run']['cache_isolation'] = run.get('cache_isolation')
        selected['run']['execution_policy'] = (run.get('execution_policy')
            if run.get('execution_policy') == 'exploratory_preserved_storage_v1' else None)
        definition = run.get('workload_definition')
        selected['workload_definition'] = ({'schema_version': definition.get('schema_version')}
                                           if isinstance(definition, dict) else {})
        if isinstance(definition, dict):
            selected['workload_definition_fingerprint'] = fingerprint(definition)
        return selected

    selected = {case_id: {'kind': pair.get('kind'), 'current': side(pair.get('current')),
                          'reference': side(pair.get('reference'))}
                for case_id, pair in pairs.items()}
    return invoke({'operation': 'strict_pair_prerequisites', 'pairs': json_safe(selected)}, selected)


def pair_identity_reasons(pairs):
    """Compare pair links and isolation without exposing run/case identifiers."""
    def side(data):
        data = data if isinstance(data, dict) else {}
        run = data.get('run') if isinstance(data.get('run'), dict) else {}
        selected = {'scenario': 'baseline' if run.get('scenario') == 'baseline' else None,
                    'platform': run.get('platform') if run.get('platform') in ('ios', 'android', 'cocos') else None,
                    'execution_policy': run.get('execution_policy') if run.get('execution_policy') == 'exploratory_preserved_storage_v1' else None,
                    'cache_isolation': run.get('cache_isolation') if run.get('cache_isolation') in ('fresh_install', 'preserved') else None}
        for field, keys in (
                ('isolation_evidence', ('version', 'sdk_initialized_before_run', 'performance_runs_in_process')),
                ('process_boundary', ('version', 'policy', 'history_settled', 'sdk_storage_retained'))):
            value = run.get(field) if isinstance(run.get(field), dict) else {}
            selected[field] = {key: value.get(key) for key in keys}
            for key in ('launch_id', 'previous_run_id'):
                if value.get(key):
                    selected[field][key] = fingerprint(value[key])
                elif key == 'previous_run_id' and key in value and value[key] is None:
                    selected[field][key] = None
        for key in ('run_id', 'baseline_run_id', 'replay_control_run_id', 'baseline_case_id', 'matrix_case_id'):
            if run.get(key):
                selected[key] = fingerprint(run[key])
        return {'run': selected}

    selected = {case_id: {'kind': pair.get('kind'), 'current': side(pair.get('current')),
                          'reference': side(pair.get('reference'))}
                for case_id, pair in pairs.items()}
    return invoke({'operation': 'pair_identity_reasons', 'pairs': selected}, selected)


def pair_workload_reasons(pairs):
    """Compare workload and HTTP fixture evidence without sending private IDs."""
    config_keys = ('rate_per_second', 'thread_count', 'enable_log', 'enable_rum',
                   'enable_trace', 'duration_seconds')

    def comparable(value):
        if isinstance(value, float) and not math.isfinite(value):
            return '@invalid-nonfinite'
        if value is None or type(value) in (bool, int, float):
            return value
        return fingerprint(value)

    def identity(value):
        return fingerprint(value) if value else None

    def side(data):
        data = data if isinstance(data, dict) else {}
        run = data.get('run') if isinstance(data.get('run'), dict) else {}
        config = run.get('config') if isinstance(run.get('config'), dict) else {}
        requested = run.get('requested_config') if isinstance(run.get('requested_config'), dict) else {}
        measurement = requested.get('measurement') if isinstance(requested.get('measurement'), dict) else {}
        summary = data.get('summary') if isinstance(data.get('summary'), dict) else {}
        definition = run.get('workload_definition')
        interval = measurement.get('sample_interval_ms')
        http_id = run.get('http_workload_id')
        selected_run = {'config': {key: comparable(config[key]) for key in config_keys if key in config},
                        'requested_config': {'measurement': {'sample_interval_ms': interval
                            if type(interval) in (int, float) and math.isfinite(interval) else None}},
                        'http_workload_id': identity(http_id),
                        'http_workload_uncontrolled': http_id in ('unverified', 'unknown')
                            if isinstance(http_id, str) else False}
        if 'android_diagnostics' in config:
            diagnostics = config['android_diagnostics']
            selected_run['config']['android_diagnostics'] = (
                {key: comparable(diagnostics[key]) for key in ('sample_timings',) if key in diagnostics}
                if isinstance(diagnostics, dict) else '@invalid-diagnostics')
        if isinstance(http_id, str) and 'uncontrolled_public_response' in http_id:
            selected_run['http_workload_uncontrolled'] = True
        selected = {'run': selected_run,
                    'summary': {key: summary.get(key) if summary.get(key) in
                                ('completed', 'upload_pending', 'failed', 'stopped', 'interrupted') else None
                                for key in ('status', 'workload_status')}}
        if isinstance(definition, dict):
            selected['workload_definition'] = {'http_fixture_id': identity(definition.get('http_fixture_id'))}
        return selected

    selected = {case_id: {'kind': pair.get('kind'), 'current': side(pair.get('current')),
                          'reference': side(pair.get('reference'))}
                for case_id, pair in pairs.items()}
    return invoke({'operation': 'pair_workload_reasons', 'pairs': selected}, selected)


def pair_context_reasons(pairs):
    """Compare target, build, and environment while hashing private detail."""
    keys = ('platform', 'native_platform', 'device', 'engine', 'creator_version',
            'scene_hash', 'build_type', 'http_workload_id')

    def comparable(value):
        if value is None:
            return None
        return '@invalid-nonfinite' if contains_nonfinite(value) else fingerprint(value)

    def side(data):
        data = data if isinstance(data, dict) else {}
        run = data.get('run') if isinstance(data.get('run'), dict) else {}
        selected = {key: comparable(run[key]) for key in keys if key in run}
        environment = run.get('environment') if isinstance(run.get('environment'), dict) else {}
        ios = run.get('native_platform') == 'ios'
        if ios:
            selected['native_platform'] = 'ios'
        selected['environment'] = {key: json_safe(environment[key]) if ios and key == 'thermal_state'
                                   else comparable(environment[key])
                                   for key in ('thermal_state', 'low_power_mode') if key in environment}
        samples = [{'phase': row['phase'], 'thermal_state': json_safe(row['thermal_state'])}
                   for row in data.get('resource_samples', []) if isinstance(row, dict)
                   and row.get('phase') in ('warmup', 'measured') and 'thermal_state' in row] if ios else []
        return {'run': selected, 'resource_samples': samples}

    selected = {case_id: {'kind': pair.get('kind'), 'current': side(pair.get('current')),
                          'reference': side(pair.get('reference'))}
                for case_id, pair in pairs.items()}
    return invoke({'operation': 'pair_context_reasons', 'pairs': selected}, selected)


def replay_pair_reasons(pairs):
    """Compare Replay control evidence with SDK settings kept out of Node."""
    control_keys = ('sdk_versions', 'sdk_version', 'session_replay_version',
                    'ios_gate_evidence_digest')
    group_keys = ('sdk_config', 'engine', 'workload', 'measurement')

    def comparable(value):
        if not value:
            return None
        return '@invalid-nonfinite' if contains_nonfinite(value) else fingerprint(value)

    def switch(value):
        return value if type(value) is bool else None

    def side(data):
        data = data if isinstance(data, dict) else {}
        run = data.get('run') if isinstance(data.get('run'), dict) else {}
        requested = run.get('requested_config') if isinstance(run.get('requested_config'), dict) else {}
        config = run.get('config') if isinstance(run.get('config'), dict) else {}
        effective = run.get('effective_config') if isinstance(run.get('effective_config'), dict) else {}
        sdk = effective.get('sdk') if isinstance(effective.get('sdk'), dict) else {}
        without_replay = {key: value for key, value in sdk.items() if key != 'replay'}
        selected = {'platform': run.get('platform') if run.get('platform') in ('android', 'ios', 'cocos') else None,
                    'execution_policy': run.get('execution_policy') if run.get('execution_policy') == 'exploratory_preserved_storage_v1' else None,
                    'acceptance_gate': comparable(run.get('acceptance_gate')),
                    'scenario': run.get('scenario') if run.get('scenario') in ('sdk_light', 'sdk_medium') else None,
                    'config': {'enable_session_replay': switch(config.get('enable_session_replay'))},
                    'requested_config': {'replay_enabled': switch(requested.get('replay_enabled')),
                                         **{key: comparable(requested.get(key)) for key in group_keys}},
                    'sdk_projection': {'replay_truthy': bool(sdk.get('replay')),
                                       'replay_key_present': 'replay' in sdk,
                                       'nonempty': bool(sdk),
                                       'other_fingerprint': '@invalid-nonfinite' if contains_nonfinite(without_replay)
                                           else fingerprint(without_replay),
                                       'full_fingerprint': '@invalid-nonfinite' if contains_nonfinite(sdk)
                                           else fingerprint(sdk)}}
        if run.get('platform') in ('android', 'ios'):
            native_config = {key: value for key, value in config.items() if key != 'enable_session_replay'}
            native_requested = {key: value for key, value in requested.items() if key not in ('modules', 'replay_enabled')}
            if isinstance(requested.get('modules'), dict):
                native_requested['modules'] = {key: value for key, value in requested['modules'].items() if key != 'replay'}
            selected['native_requested_fingerprint'] = comparable(
                {'config': native_config, 'requested_config': native_requested})
            source = run.get('applied_config') if run['platform'] == 'android' else effective
            source = source if isinstance(source, dict) else {}
            module_key = 'modules' if run['platform'] == 'android' else 'module_enabled'
            modules = source.get(module_key) if isinstance(source.get(module_key), dict) else {}
            flag = modules.get('replay_initialized' if run['platform'] == 'android' else 'replay')
            other = {key: value for key, value in source.items()
                     if key not in ('FTSessionReplayConfig', 'run_id', module_key)}
            other[module_key] = {key: value for key, value in modules.items()
                                 if key not in ('replay', 'replay_initialized', 'replay_failure')}
            selected['sdk_projection'] = {
                'replay_truthy': flag is True and bool(source.get('FTSessionReplayConfig')),
                'replay_key_present': flag is not False or 'FTSessionReplayConfig' in source,
                'nonempty': bool(source.get('FTSDKConfig')) and bool(modules),
                'other_fingerprint': comparable(other), 'full_fingerprint': comparable(other)}
        for key in control_keys:
            selected[key] = comparable(run.get(key))
        return {'run': selected}

    selected = {case_id: {'kind': pair.get('kind'), 'current': side(pair.get('current')),
                          'reference': side(pair.get('reference'))}
                for case_id, pair in pairs.items()}
    return invoke({'operation': 'replay_pair_reasons', 'pairs': selected}, selected)
