#!/usr/bin/env python3
"""Audit iOS run artifacts and a human evidence review before Cocos measurements.

This is an evidence workflow, not a cryptographic attestation of device behavior.
The reviewer must inspect the referenced compatibility/transport artifacts.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from generate_report import comparison, load_run, read_json, summarize_frames, summarize_resources

REVIEW_CHECKS = (
    'release_build_and_dependency_lock', 'module_combinations_and_sampling',
    'uikit_and_wkwebview', 'trace_resource_association',
    'replay_on_off_context_and_privacy', 'network_online_ingestion',
    'network_offline_buffer_and_recovery', 'manual_flush_and_sync_configuration',
    'background_lock_stop_and_interruption', 'raw_artifact_report_reconciliation',
)
CORE_CASES = (('baseline', 20), ('baseline', 80), ('sdk_light', 20), ('sdk_medium', 80))


def inside(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError('Evidence paths must be relative to the manifest directory')
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Evidence path escapes the manifest directory')
    return path


def verify(manifest_path):
    manifest = read_json(manifest_path, {})
    root = manifest_path.parent
    reasons, hashes, runs, core = [], {}, [], []

    def record(path):
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f'Missing or empty evidence: {path.name}')
        key = str(path.relative_to(root.resolve()))
        hashes[key] = hashlib.sha256(path.read_bytes()).hexdigest()

    if manifest.get('schema_version') != 1:
        reasons.append('Expected acceptance manifest schema_version 1')
    review = manifest.get('review', {})
    if not isinstance(review.get('reviewer'), str) or not review['reviewer'].strip() or not review.get('reviewed_at'):
        reasons.append('Named reviewer and review timestamp required for non-automated checks')
    for check in REVIEW_CHECKS:
        item = review.get('checks', {}).get(check, {})
        paths = item.get('artifacts', [])
        if item.get('status') != 'passed' or not item.get('notes') or not isinstance(paths, list) or not paths:
            reasons.append(f'Review evidence pending: {check}')
            continue
        for relative in paths:
            try:
                record(inside(root, relative))
            except (ValueError, OSError) as error:
                reasons.append(f'{check}: {error}')

    seen = set()
    paths = manifest.get('runs', [])
    if not isinstance(paths, list):
        paths = []; reasons.append('runs must list relative run directories')
    for relative in paths:
        try:
            directory = inside(root, relative)
            data = load_run(directory); run = data['run']; run_id = run['run_id']
            if run_id in seen:
                raise ValueError('Duplicate run_id cannot count as another repetition')
            seen.add(run_id); runs.append(data)
            for name in ('run.json', 'summary.json', 'resource_samples.jsonl', 'stress.jsonl', 'compatibility.jsonl', 'report.html', 'report_summary.json'):
                record(directory / name)
            device = run.get('device', {})
            if run.get('platform') != 'ios' or run.get('native_platform') != 'ios':
                raise ValueError('Requires native iOS runs')
            if run.get('build_type') != 'release' or device.get('simulator') is not False:
                raise ValueError('Simulator/debug/missing device metadata cannot satisfy G1')
            if not device.get('model') or not device.get('os_version') or not run.get('sdk_version'):
                raise ValueError('Device, OS and SDK versions must be recorded')
            report = read_json(directory / 'report_summary.json')
            if (report.get('run_id') != run_id or report.get('resource_statistics') != summarize_resources(data['resource_samples'])
                    or report.get('frame_statistics') != summarize_frames(data['frame_samples'])):
                raise ValueError('Report statistics do not match raw samples')
            if any(row.get('status') == 'failed' for row in data['compatibility']):
                raise ValueError('Failed compatibility case requires resolution')
            if data['summary'].get('status') in ('stopped', 'interrupted'):
                continue  # lifecycle evidence, never a performance repetition
            if data['summary'].get('status') != 'completed':
                raise ValueError('Unfinished or failed run')
            config = run.get('config', {})
            case = (run.get('scenario'), config.get('rate_per_second'))
            if case not in CORE_CASES:
                continue  # additional compatibility/parameter scans
            if not all(config.get(key) is True for key in ('enable_log', 'enable_rum', 'enable_trace', 'enable_session_replay')):
                continue  # module scans reviewed separately; core uses full workload
            if config.get('duration_seconds', 0) < 60 or run.get('cache_isolation') != 'fresh_install':
                raise ValueError('Core runs require >=60 measured seconds and fresh installation')
            if not run.get('effective_config'):
                raise ValueError('Effective SDK configuration missing')
            complete = [row for row in data['stress'] if row.get('phase') == 'complete']
            if len(complete) != 1 or complete[0].get('duration_ms', 0) < config['duration_seconds'] * 1000:
                raise ValueError('Measured workload did not complete its requested duration')
            if complete[0].get('error_count', 0) or complete[0].get('http_failure_count', 0):
                raise ValueError('Core workload has SDK/HTTP errors')
            resources = summarize_resources(data['resource_samples'])
            for metric in ('cpu_process_pct_total', 'memory_phys_footprint_bytes'):
                if resources[metric]['coverage_ms'] < config['duration_seconds'] * 900:
                    raise ValueError('Insufficient measured CPU/memory coverage')
            if run['scenario'] != 'baseline':
                passed = {row.get('case_id') for row in data['compatibility'] if row.get('status') == 'passed'}
                if not {'sdk.init', 'replay.rum_context'}.issubset(passed):
                    raise ValueError('SDK init and Replay/RUM context proof required for core SDK runs')
            core.append(data)
        except (ValueError, OSError, TypeError, KeyError) as error:
            reasons.append(f'{relative}: {error}')

    counts = Counter((data['run']['scenario'], data['run']['config']['rate_per_second']) for data in core)
    identities = {json.dumps(data['run']['device'], sort_keys=True) for data in core}
    if len(identities) > 1:
        reasons.append('Core repetitions must use one physical-device/OS configuration')
    for case in CORE_CASES:
        if counts[case] < 3:
            reasons.append(f'Need three valid independent {case[0]} runs at {case[1]}/s; found {counts[case]}')
    baselines = [data for data in core if data['run']['scenario'] == 'baseline']
    for data in core:
        if data['run']['scenario'] != 'baseline' and not any(comparison(data, baseline)['eligible'] for baseline in baselines):
            reasons.append(f"{data['run']['run_id']}: no matching fresh-install baseline")
    digest_payload = {'artifacts': hashes, 'review': review}
    digest = hashlib.sha256(json.dumps(digest_payload, sort_keys=True).encode()).hexdigest()
    return {'schema_version': 1, 'platform': 'ios', 'verifier': 'ft-perf-ios-gate-v1',
            'status': 'pending' if reasons else 'verified', 'run_ids': sorted(seen),
            'evidence_digest': digest, 'artifact_sha256': hashes,
            'reviewer': review.get('reviewer'), 'reviewed_at': review.get('reviewed_at'),
            'review_scope': 'Automated artifact checks plus explicitly documented human review; not device attestation',
            'reasons': reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.manifest.resolve())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
        print(f"iOS gate: {result['status']} ({len(result['reasons'])} outstanding checks)")
        for reason in result['reasons']:
            print(f'- {reason}')
        return 0 if result['status'] == 'verified' else 1
    except (ValueError, OSError, TypeError) as error:
        print(f'Gate audit failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
