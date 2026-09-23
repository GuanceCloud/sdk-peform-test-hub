#!/usr/bin/env python3
"""Register completed physical Cocos outputs without modifying raw run artifacts."""
import argparse
import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from plan_matrix import encode, load_case_profile, load_plan
from generate_report import comparison, load_run
from generate_matrix_report import run_statistics
from verify_ios_gate import verify

ARTIFACTS = ('run.json', 'summary.json', 'stress.jsonl', 'compatibility.jsonl',
             'resource_samples.jsonl', 'frame_samples.jsonl', 'replay_samples.jsonl')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(directory):
    result = {}
    for name in ARTIFACTS:
        path = directory / name
        if not path.is_file():
            if name == 'replay_samples.jsonl':
                continue  # Some recorder diagnostics are unavailable, never zero.
            raise ValueError(f'Required raw artifact missing: {name}')
        with path.open('rb') as stream:
            result[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result


def validate_run(directory, case, profile, gate_digest):
    before = fingerprint(directory)
    data = load_run(directory)
    run = data['run']
    if run.get('evidence_kind') == 'synthetic_report_fixture':
        raise ValueError('Synthetic report fixtures cannot be registered as device results')
    if run.get('platform') != 'cocos' or run.get('native_platform') != case['native_platform']:
        raise ValueError('Run platform differs from the planned case')
    if run.get('device', {}).get('simulator') is not False or run.get('build_type') != 'release':
        raise ValueError('Registration requires verified physical-device Release metadata')
    for key in ('matrix_case_id', 'scenario', 'baseline_case_id'):
        if run.get(key) != case.get(key):
            raise ValueError(f'Run {key} differs from the planned case')
    if run.get('ios_gate_evidence_digest') != gate_digest:
        raise ValueError('Run does not reference the current verified iOS evidence')
    expected = copy.deepcopy(profile)
    expected.update(configuration_only=False, replay_enabled=case['replay_enabled'])
    if canonical(run.get('requested_config')) != canonical(expected):
        raise ValueError('Recorded requested configuration differs from the immutable planned profile')
    if run.get('sdk_versions') != profile['dependencies'] or run.get('creator_version') != profile['creator_version']:
        raise ValueError('Recorded dependencies differ from the planned profile')
    if run.get('cache_isolation') != 'fresh_install':
        raise ValueError('Each registered case requires a fresh installation')
    if profile['workload']['duration_seconds'] < 60:
        raise ValueError('Physical matrix registration requires at least 60 measured seconds')
    config = run.get('config', {})
    rate = profile['execution']['baseline_rate_per_second'] if case['scenario'] == 'baseline' else profile['workload']['medium_rate_per_second' if case['scenario'] == 'sdk_medium' else 'light_rate_per_second']
    if config.get('rate_per_second') != rate or case['rate'] != rate:
        raise ValueError('Recorded workload rate differs from the plan')
    expected_config = dict(duration_seconds=profile['workload']['duration_seconds'], rate_per_second=rate,
                           thread_count=1, enable_log=bool(profile['sdk_config'].get('logger')),
                           enable_rum=bool(profile['sdk_config'].get('rum')), enable_trace=bool(profile['sdk_config'].get('trace')),
                           enable_session_replay=case['replay_enabled'])
    contract = run.get('measurement_contract', {})
    if 'producer_count' in profile['workload'] or 'max_inflight_samples' in profile['workload'] or contract.get('workload_revision') == 'cocos-async-scenes-v2':
        expected_config.update(producer_count=profile['workload'].get('producer_count', 8),
                               max_inflight_samples=profile['workload'].get('max_inflight_samples', 256))
        expected_contract = dict(version=1, scheduler='cocos_js_logical_lanes_bounded_no_extra_wait_v1',
            collector_version='cocos-p1-v2', workload_revision='cocos-async-scenes-v2',
            execution_model='single_engine_thread_logical_lanes_async_http',
            producer_count=expected_config['producer_count'], max_inflight_samples=expected_config['max_inflight_samples'],
            http_fixture=run.get('http_workload_id'))
        if not run.get('build_identity') or run['build_identity'] == 'FT_PERF_BUILD_ID_UNRECORDED' or not run.get('http_workload_id') or any(contract.get(k) != v for k,v in expected_contract.items()):
            raise ValueError('Missing or mismatched Cocos scheduler/build/HTTP measurement identity')
        events = [r for r in data['stress'] if r.get('phase') == 'complete']
        if len(events) != 1:
            raise ValueError('Expected converged Cocos load evidence')
        event = events[0]
        fields = ('sample_target_count', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count',
                  'sample_not_started_count', 'sample_backpressure_count', 'sample_inflight_count', 'sample_inflight_peak')
        if any(type(event.get(k)) is not int or event[k] < 0 for k in fields):
            raise ValueError('Missing or invalid Cocos load counts')
        if (event['sample_target_count'] != profile['workload']['duration_seconds']*rate
                or event['sample_target_count'] != event['sample_attempted_count']+event['sample_not_started_count']
                or event['sample_attempted_count'] != event['sample_completed_count']+event['sample_failed_count']
                or event['sample_inflight_count'] != 0
                or event['sample_backpressure_count'] > event['sample_not_started_count']
                or event['sample_inflight_peak'] > expected_config['max_inflight_samples']):
            raise ValueError('Cocos load counts do not conserve or exceed capacity')
    if canonical(config) != canonical(expected_config):
        raise ValueError('Effective workload switches differ from the plan')
    effective = copy.deepcopy(profile['sdk_config'])
    if not case['replay_enabled']:
        effective.pop('replay', None)
    if case['scenario'] == 'baseline':
        effective = {'sdk_initialized': False}
    if canonical(run.get('effective_config', {}).get('sdk')) != canonical(effective):
        raise ValueError('Effective SDK initialization differs from the planned case')
    engine = run.get('engine', {})
    for key in ('target_fps', 'quality', 'scene', 'seed'):
        if engine.get(key) != profile['engine'][key]:
            raise ValueError('Effective engine identity differs from the plan')
    stats = run_statistics(data)
    if not stats['valid']:
        raise ValueError('Raw measurement is invalid: ' + '; '.join(stats['reasons']))
    if stats['metrics'].get('cpu_process_pct_total') is None or stats['metrics'].get('render_fps') is None:
        raise ValueError('CPU and frame samples require at least 90% measured coverage')
    if fingerprint(directory) != before:
        raise ValueError('Run artifacts changed while being inspected')
    return data, before


def linked_result(manifest, matrix, case, reference_key, gate_digest):
    reference_id = case.get(reference_key)
    if not reference_id:
        raise ValueError(f'Missing planned {reference_key}')
    reference, profile, _ = load_case_profile(manifest, reference_id, matrix)
    for key in ('native_platform', 'variant', 'rate', 'repetition'):
        if reference.get(key) != case.get(key):
            raise ValueError('Control belongs to a different matrix condition or repetition')
    if reference.get('status') != 'completed' or not reference.get('run_dir'):
        raise ValueError('Register the planned reference run first')
    directory = (manifest.parent / reference['run_dir']).resolve()
    data, hashes = validate_run(directory, reference, profile, gate_digest)
    if hashes != reference.get('registration', {}).get('artifact_sha256'):
        raise ValueError('Previously registered reference artifacts have changed')
    if data['run']['run_id'] != reference.get('run_id'):
        raise ValueError('Registered reference run identity has changed')
    return data


def register(manifest, case_id, directory, ios_acceptance):
    manifest, directory = Path(manifest).resolve(), Path(directory).resolve()
    # Re-audit raw iOS evidence. A hand-edited status file is not enough.
    gate = verify(Path(ios_acceptance).resolve())
    if gate['status'] != 'verified':
        raise ValueError('iOS acceptance remains pending; cannot register Cocos performance results')
    with manifest.with_suffix('.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Another process is updating this matrix') from error
        matrix = load_plan(manifest)
        case, profile, _ = load_case_profile(manifest, case_id, matrix)
        data, hashes = validate_run(directory, case, profile, gate['evidence_digest'])
        run_id = data['run']['run_id']
        for other in matrix['cases']:
            if other['matrix_case_id'] != case_id and other.get('run_id') == run_id:
                raise ValueError('One run cannot count as two independent matrix cases')
        if case.get('status') == 'completed':
            if case.get('run_id') != run_id or case.get('registration', {}).get('artifact_sha256') != hashes:
                raise ValueError('A completed case cannot be replaced by another or modified run')
        links = {}
        if case['scenario'] != 'baseline':
            baseline = linked_result(manifest, matrix, case, 'baseline_case_id', gate['evidence_digest'])
            result = comparison(data, baseline)
            if not result['eligible']:
                raise ValueError('SDK-off baseline mismatch: ' + '; '.join(result['reasons']))
            links['baseline_run_id'] = baseline['run']['run_id']
        if case['replay_enabled']:
            control = linked_result(manifest, matrix, case, 'replay_control_case_id', gate['evidence_digest'])
            result = comparison(data, control, 'replay_increment')
            if not result['eligible']:
                raise ValueError('Replay control mismatch: ' + '; '.join(result['reasons']))
            links['replay_control_run_id'] = control['run']['run_id']
        for key, value in links.items():
            if data['run'].get(key) not in (None, value):
                raise ValueError('Raw run references conflict with planned references')
        if case.get('status') == 'completed':
            if any(case.get(key) != value for key, value in links.items()):
                raise ValueError('Previously registered pairing links have changed')
            return case  # Idempotent: do not rewrite an already verified entry.
        case.update(status='completed', run_id=run_id, run_dir=os.path.relpath(directory, manifest.parent), **links)
        case['registration'] = dict(artifact_sha256=hashes, ios_gate_evidence_digest=gate['evidence_digest'],
                                    registered_at=datetime.now(timezone.utc).isoformat(), method='ft-perf-cocos-registration-v1')
        matrix['status'] = 'collected' if all(row.get('status') == 'completed' for row in matrix['cases']) else 'collecting'
        # Registration does not award G1 or an overall performance acceptance.
        with tempfile.NamedTemporaryFile(dir=manifest.parent, prefix='.matrix-', delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(encode(matrix)); stream.flush(); os.fsync(stream.fileno())
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            temporary.replace(manifest)
        finally:
            temporary.unlink(missing_ok=True)
        return case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix', type=Path, required=True)
    parser.add_argument('--case', required=True)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--ios-acceptance', type=Path, required=True, help='Original iOS acceptance manifest and raw evidence')
    args = parser.parse_args()
    case = register(args.matrix, args.case, args.run, args.ios_acceptance)
    print(json.dumps({key: case[key] for key in ('matrix_case_id', 'run_id', 'status')}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f'Cocos result registration failed: {error}', file=sys.stderr)
        sys.exit(1)
