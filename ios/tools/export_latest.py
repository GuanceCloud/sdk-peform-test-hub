#!/usr/bin/env python3
"""Export the latest existing iOS test and build a report without starting a test."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from device_runner import BUNDLE, ROOT, CoreDevice, DeviceError, select_device

HISTORY = 'Library/Application Support/ft-perf'
RUN_ID = re.compile(r'\d{13}-(?:comparison-)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
TERMINAL = {'completed', 'stopped', 'failed', 'interrupted', 'upload_pending'}


def read_object(path):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise DeviceError(f'Cannot read {path.name}; finish or recover the test in the app first') from error
    if not isinstance(value, dict):
        raise DeviceError(f'{path.name} must contain a JSON object')
    return value


def command(*arguments):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('FT_PERF_', 'SIMCTL_CHILD_', 'DEVICECTL_CHILD_'))}
    result = subprocess.run(arguments, capture_output=True, text=True, env=env, timeout=60)
    if result.returncode:
        raise DeviceError(f'{arguments[1] if len(arguments) > 1 else arguments[0]} failed; check the selected device and installed test app')
    return result.stdout.strip()


def simulator_history(identifier=None):
    inventory = json.loads(command('xcrun', 'simctl', 'list', 'devices', 'booted', '--json'))
    devices = [d for values in inventory.get('devices', {}).values() for d in values
               if d.get('state') == 'Booted' and d.get('isAvailable')]
    matches = [d for d in devices if identifier in (None, 'booted', d.get('udid'))]
    if len(matches) != 1:
        raise DeviceError('Select exactly one booted simulator with --device <UDID>; no simulator is started automatically')
    identifier = matches[0]['udid']
    container = Path(command('xcrun', 'simctl', 'get_app_container', identifier, BUNDLE, 'data'))
    return identifier, container / HISTORY


def copied_history(download):
    # devicectl versions may copy the directory itself or only its contents.
    candidates = [p for p in (download, download / 'ft-perf') if p.is_dir()
                  and any(RUN_ID.fullmatch(c.name) for c in p.iterdir())]
    if len(candidates) != 1:
        raise DeviceError('No test history found, or the downloaded directory layout is ambiguous')
    return candidates[0]


def select_run(history, identifier=None):
    if identifier and not RUN_ID.fullmatch(identifier):
        raise DeviceError('Invalid run ID')
    if not history.is_dir():
        raise DeviceError('No test history found in the selected app')
    entries = [p for p in history.iterdir() if RUN_ID.fullmatch(p.name)]
    if identifier:
        entries = [p for p in entries if p.name == identifier]
    if not entries:
        raise DeviceError('No matching test data found')
    # Never silently fall back to an older completed test when the latest is active.
    selected = max(entries, key=lambda p: (int(p.name[:13]), p.name))
    validate_run(selected)
    return selected


def validate_run(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise DeviceError('Test data must be a directory, not a symbolic link')
    for name in ('run.json', 'summary.json', 'comparison.json', 'runs'):
        if (directory / name).is_symlink():
            raise DeviceError('Test data contains a symbolic link; export refused')
    run, summary = read_object(directory / 'run.json'), read_object(directory / 'summary.json')
    if run.get('run_id') != directory.name or summary.get('run_id') != directory.name:
        raise DeviceError('Run identity does not match the selected directory')
    if summary.get('status') not in TERMINAL:
        raise DeviceError('The latest test is still running or unfinished. Wait for completion, or reopen the app to recover an interrupted test')
    if (directory / 'comparison.json').exists():
        plan = read_object(directory / 'comparison.json')
        if plan.get('run_id') != directory.name or not isinstance(plan.get('cases'), list):
            raise DeviceError('Invalid comparison identity or case list')
        for case in plan['cases']:
            if not isinstance(case, dict):
                raise DeviceError('Invalid comparison case')
            path = case.get('path')
            if path is None:
                continue
            child_id = case.get('run_id')
            if not isinstance(child_id, str) or not RUN_ID.fullmatch(child_id) or path != 'runs/' + child_id:
                raise DeviceError('Invalid comparison case path')
            validate_run(directory / path)
    return run, summary


def hashes(directory):
    result = {}
    for path in sorted(directory.rglob('*')):
        if path.is_symlink():
            raise DeviceError('Test data contains a symbolic link; export refused')
        if not path.is_file():
            if not path.is_dir():
                raise DeviceError('Unsupported special file in test data')
            continue
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        result[path.relative_to(directory).as_posix()] = digest.hexdigest()
    return result


def snapshot(source, destination):
    validate_run(source)
    before = hashes(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.is_symlink() or hashes(destination) != before:
            raise DeviceError('Existing local raw data differs; use another --output directory. Nothing was overwritten')
        return before
    with tempfile.TemporaryDirectory(prefix='.export-', dir=destination.parent) as temporary:
        staged = Path(temporary) / 'raw'
        shutil.copytree(source, staged, symlinks=True)
        # Publishing under raw/ preserves bytes and the run identity inside JSON.
        if hashes(staged) != before or hashes(source) != before:
            raise DeviceError('Source data changed during export; retry after the app finishes writing')
        staged.rename(destination)
    return before


def generate(raw, output):
    output.mkdir(parents=True, exist_ok=True)
    if (raw / 'comparison.json').exists():
        plan = read_object(raw / 'comparison.json')
        cases = []
        for case in plan['cases']:
            row = {'matrix_case_id': case['case_id'], 'status': case.get('status', 'not_run')}
            if case.get('path'):
                row['run_dir'] = str((raw / case['path']).resolve())
                if case.get('baseline_run_id'):
                    row['baseline_run_id'] = case['baseline_run_id']
            cases.append(row)
        manifest = output / 'matrix-input.json'
        manifest.write_text(json.dumps({'cases': cases}, indent=2) + '\n')
        arguments = [sys.executable, str(ROOT / 'tools/perf/generate_matrix_report.py'), '--matrix', str(manifest), '--output', str(output)]
        report = output / 'matrix_report.html'
        summary = output / 'matrix_summary.json'
    else:
        # The single-run renderer writes beside its input; use a working copy so raw stays immutable.
        working = output / 'single-run'
        if working.exists():
            shutil.rmtree(working)
        shutil.copytree(raw, working)
        arguments = [sys.executable, str(ROOT / 'tools/perf/generate_report.py'), str(working)]
        report = working / 'report.html'
        summary = working / 'report_summary.json'
    report.unlink(missing_ok=True)
    summary.unlink(missing_ok=True)
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=120)
    if not report.is_file() or not summary.is_file() or result.returncode not in (0, 1):
        raise DeviceError('Raw data was exported, but report generation failed; inspect the saved artifacts')
    diagnostics = read_object(summary)
    if result.returncode and 'groups' not in diagnostics:
        raise DeviceError('Raw data was exported, but report generation failed')
    return report, diagnostics


def export(history, device_id, source_kind, output, run_id=None):
    source = select_run(history, run_id)
    # Device identifiers never become arbitrary filesystem paths.
    if not re.fullmatch(r'[A-Za-z0-9_-]+', device_id):
        raise DeviceError('Invalid device identifier')
    destination = output.resolve() / device_id / source.name
    raw = destination / 'raw'
    fingerprints = snapshot(source, raw)
    report, diagnostics = generate(raw, destination / 'reports')
    summary = read_object(raw / 'summary.json')
    manifest = {'schema_version': 1, 'source': source_kind, 'device_id': device_id, 'run_id': source.name,
                'status': summary['status'], 'raw_dir': str(raw), 'report': str(report), 'source_sha256': fingerprints}
    if 'groups' in diagnostics:
        manifest.update(groups=len(diagnostics['groups']), excluded=len(diagnostics.get('excluded', [])))
    (destination / 'export.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps({k: v for k, v in manifest.items() if k != 'source_sha256'}, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', choices=['simulator', 'device'], default='simulator')
    parser.add_argument('--device', help='Simulator UDID (default: the sole booted simulator), or CoreDevice ID for --source device')
    parser.add_argument('--run-id', help='Export a specific run instead of the latest')
    parser.add_argument('--output', type=Path, default=ROOT / 'perf-results/ios-latest')
    args = parser.parse_args()
    if args.source == 'simulator':
        identifier, history = simulator_history(args.device)
        return export(history, identifier, args.source, args.output, args.run_id)
    if not args.device:
        parser.error('--source device requires --device <CoreDevice ID>')
    core = CoreDevice()
    select_device(core.call('list', 'devices'), args.device)
    with tempfile.TemporaryDirectory(prefix='ft-perf-latest-device-') as temporary:
        download = Path(temporary) / 'history'
        core.transfer('from', args.device, HISTORY, download)
        return export(copied_history(download), args.device, args.source, args.output, args.run_id)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (DeviceError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
