"""Shared functional evidence for single, matrix and Word reports.

Supplemental runs are traceable observations, never performance repetitions or
an implicit acceptance gate. This module is consumed by the report generators.
"""
from collections import Counter
from datetime import datetime, timezone
import hashlib

from measurement_contract import report_identity
from report_presentation import sdk_versions_text

STATUSES = ('passed', 'failed', 'unsupported', 'skipped', 'observed', 'pending', 'unknown')
SCOPE_NOTE = ('Compatibility cases describe the recorded probes only. Module presence and API returns do not prove end-to-end delivery. '
              'Supplemental runs do not enter performance statistics or change performance acceptance.')
ENVIRONMENT_NOTE = ('Environment matching compares recorded OS, device model, build and SDK versions; it does not verify the same physical device or identical runtime configuration.')
MISSING_NOTE = 'Not run / no compatibility evidence supplied. Attach a functional run with --compatibility-run.'
CASE_COLUMNS = [('case_id', 'Case'), ('name', 'Probe'), ('status', 'Status'),
                ('duration_ms', 'Duration ms'), ('reason', 'Evidence / limitation'),
                ('common_case_id', 'Common probe'), ('evidence_scope', 'Evidence scope'),
                ('pass_criterion', 'Pass criterion'), ('delivery_status', 'Delivery status')]


def environment_signature(run):
    device = run.get('device') or {}
    identity = report_identity(run)
    return {**{key: identity.get(key) for key in ('platform', 'framework')},
            **{key: run.get(key) for key in ('build_identity', 'build_type')},
            **{key: device.get(key) for key in ('model', 'release', 'abi', 'simulator')},
            'sdk_versions': sdk_versions_text(run)}


def environment_relation(run, references):
    signature = environment_signature(run)
    matches, comparisons = [], []
    for reference in references:
        other = environment_signature(reference)
        missing = any(value in (None, '', 'N/A') or (key == 'sdk_versions' and 'N/A' in str(value))
                      for item in (signature, other) for key, value in item.items())
        mismatch = any(signature[key] is not None and other[key] is not None and
                       signature[key] != other[key] for key in signature)
        comparisons.append('different' if mismatch else 'unverified' if missing else 'matching')
        if not mismatch and not missing:
            matches.append(reference['run_id'])
    relation = ('Matching recorded environment' if matches else
                'Different recorded environment' if comparisons and all(value == 'different' for value in comparisons)
                else 'Environment match unverified')
    return relation, matches


def compatibility_record(data, path=None, references=(), source='Embedded functional evidence'):
    from generate_report import numeric, redact
    run = data['run']
    from portable_report_core import compatibility_cases
    cases = compatibility_cases(redact(data['compatibility']))['cases']
    counts = Counter(row.get('status') if row.get('status') in STATUSES else 'unknown' for row in cases)
    relation, matches = environment_relation(run, references)
    started = run.get('start_time_ms')
    try:
        started_utc = datetime.fromtimestamp(started / 1000, timezone.utc).isoformat() if numeric(started) else None
    except (ValueError, OSError, OverflowError):
        started_utc = None
    files = []
    if path is not None:
        for name in ('run.json', 'summary.json', 'compatibility.jsonl'):
            file = path / name
            if file.is_file():
                files.append({'file': name, 'sha256': hashlib.sha256(file.read_bytes()).hexdigest()})
    return {'run_id': run['run_id'], 'source': source, 'started_at_utc': started_utc,
            'execution': data['summary'].get('status'), 'total': len(cases),
            'counts': {key: counts[key] for key in STATUSES}, 'cases': cases,
            'environment': environment_signature(run), 'environment_relation': relation,
            'matching_run_ids': matches,
            'configuration': redact({key: run.get(key) for key in ('mode', 'run_kind', 'config', 'applied_config')}),
            'source_directory': str(path) if path is not None else None, 'source_files': files}


def collect_compatibility(records, supplemental_paths=()):
    """Load raw identity-checked cases without including them in performance groups."""
    from generate_report import load_run
    references = [data['run'] for data, _ in records]
    identifiers = {run['run_id'] for run in references}
    result = [compatibility_record(data, path, references) for data, path in records if data['compatibility']]
    for path in supplemental_paths:
        data = load_run(path)
        identifier = data['run']['run_id']
        if identifier in identifiers:
            raise ValueError('Duplicate compatibility run_id: ' + identifier)
        if not data['compatibility']:
            raise ValueError('No compatibility cases in supplied run: ' + identifier)
        identifiers.add(identifier)
        result.append(compatibility_record(data, path, references, 'Supplemental functional run'))
    return result


def compatibility_html(records):
    from generate_report import display, table
    from report_presentation import cards
    if not records:
        return '<p class="data-note">' + MISSING_NOTE + '</p>'
    parts = ['<p class="muted">' + SCOPE_NOTE + '</p>', '<p class="muted">' + ENVIRONMENT_NOTE + '</p>']
    for record in records:
        parts += ['<article class="compatibility-run"><h4 data-no-i18n>' + display(record['run_id']) + '</h4>',
                  '<p><span>' + display(record['source']) + '</span> · <span>' + display(record['environment_relation']) + '</span></p>',
                  '<p><span>Started UTC</span>: ' + display(record['started_at_utc']) +
                  ' · <span>Execution</span>: <span>' + display(record['execution']) + '</span></p>',
                  cards([(key.capitalize(), record['counts'][key], '') for key in STATUSES if key != 'unknown' or record['counts'][key]]),
                  table(record['cases'], CASE_COLUMNS),
                  '<details><summary>Compatibility source and observed values</summary>',
                  table(record['cases'], [('case_id', 'Case'), ('details', 'Observed values')]),
                  '<pre>' + display({key: value for key, value in record.items() if key not in ('cases', 'counts')}) + '</pre></details></article>']
    return ''.join(parts)
