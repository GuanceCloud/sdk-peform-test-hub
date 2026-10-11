#!/usr/bin/env python3
"""Prepare Cocos profiles and stage one case. Never launch or measure a device."""
import argparse
import copy
import hashlib
import itertools
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/perf'))
from validate_configs import validate

PRESETS = ROOT / 'cocos/configs/replay-presets.json'
SUITES = ('core', 'replay', 'engine', 'cocos', 'extended')


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def bounded_json(path):
    with Path(path).open('rb') as stream:
        data = stream.read(65537)
    if not data or len(data) > 65536:
        raise ValueError('Profile must be 1–65536 bytes')
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def variants(profile, suite):
    """Keep game settings fixed for Replay scans, and vice versa."""
    presets = bounded_json(PRESETS)
    if suite == 'full':
        edits = [
            (f'{source_suite}-{name}', value)
            for source_suite in SUITES
            for name, value in variants(profile, source_suite).items()
        ]
        return dict(edits)
    if suite == 'core':
        edits = [('core', {}, {})]
    elif suite == 'replay':
        edits = [(f'capture-{fps}-image-{quality}', {}, dict(captureFps=fps, **presets[quality]))
                 for fps, quality in itertools.product((1, 2, 3, 5), ('low', 'medium', 'high'))]
    elif suite == 'engine':
        edits = [(f'game-{fps}-{quality}', dict(target_fps=fps, quality=quality), {})
                 for fps, quality in itertools.product((30, 60), ('low', 'medium', 'high'))]
    elif suite == 'cocos':
        edits = [(f'{scene}-game-{fps}', dict(scene=scene, target_fps=fps), {})
                 for scene, fps in itertools.product(('static_ui', 'moving_2d', 'node_churn'), (30, 60))]
    elif suite == 'extended':
        edits = [(f'{scene}-game-{fps}-{quality}', dict(scene=scene, target_fps=fps, quality=quality), {})
                 for scene, fps, quality in itertools.product(('static_ui', 'moving_2d'), (90, 120), ('low', 'medium', 'high'))]
    else:
        raise ValueError('Unknown matrix suite')
    result = {}
    for name, engine, replay in edits:
        value = copy.deepcopy(profile)
        value.pop('execution', None)
        value['engine'].update(engine)
        value['sdk_config']['replay'].update(copy.deepcopy(replay))
        validate(value)
        if value['engine']['scene'] == 'battle_3d':
            raise ValueError('battle_3d requires the unimplemented 3D scene adapter')
        result[name] = value
    return result


def build_plan(profile, suite='core', platforms=('ios', 'android'), tiers=None, repetitions=None,
               upload_drain=None):
    validate(profile)
    if profile.get('scenario_workload', {}).get('kind') == 'gameplay_scripted_v1':
        raise ValueError('Scripted gameplay supports single and compare only; matrix planning requires an explicit retained legacy profile')
    from drain_policy import validate as validate_drain_policy, DEFAULT as DRAIN_DEFAULT
    upload_drain = validate_drain_policy(upload_drain or DRAIN_DEFAULT)
    if tiers is None:
        tiers = ('light', 'medium') if suite == 'full' else ('light',)
    if not platforms or len(set(platforms)) != len(platforms) or not set(platforms) <= {'ios', 'android'}:
        raise ValueError('Select distinct native platforms: ios, android')
    if not tiers or len(set(tiers)) != len(tiers) or not set(tiers) <= {'light', 'medium'}:
        raise ValueError('Select distinct workload tiers: light, medium')
    repeats = profile['workload']['repetitions'] if repetitions is None else repetitions
    if type(repeats) is not int or not 1 <= repeats <= 20:
        raise ValueError('Repetitions must be 1–20')
    profiles, cases = {}, []
    for platform, (variant, base), tier, repeat in itertools.product(
            platforms, variants(profile, suite).items(), tiers, range(1, repeats + 1)):
        rate = base['workload'][f'{tier}_rate_per_second']
        prefix = f'{platform}-{suite}-{variant}-{tier}-r{repeat}'
        baseline_id = prefix + '-baseline'
        control_id = prefix + '-sdk'
        for kind in ('baseline', 'sdk', 'replay'):
            identifier = prefix + '-' + kind
            value = copy.deepcopy(base)
            value['workload']['repetitions'] = repeats
            execution = dict(scenario='baseline' if kind == 'baseline' else f'sdk_{tier}',
                             replay_enabled=kind == 'replay', baseline_rate_per_second=rate,
                             matrix_case_id=identifier, native_platform=platform)
            if kind != 'baseline':
                execution['baseline_case_id'] = baseline_id
            value['execution'] = execution
            value['execution']['upload_drain'] = upload_drain
            validate(value)
            relative = f'profiles/{identifier}.json'
            contents = encode(value)
            if len(contents) > 65536:
                raise ValueError('Generated profile exceeds native import limit')
            profiles[relative] = contents
            case = dict(execution, profile=relative, profile_sha256=hashlib.sha256(contents).hexdigest(),
                        variant=variant, rate=rate, repetition=repeat, status='pending',
                        cache_isolation_required='fresh_install', process_restart_required=True)
            if kind == 'replay':
                case['replay_control_case_id'] = control_id
            cases.append(case)
    work = profile['workload']
    per_run = work['warmup_seconds'] + work['duration_seconds'] + upload_drain['hard_seconds']
    count = len(cases)
    matrix = dict(schema_version=1, platform='cocos', suite=suite, status='planned',
                  required_gate='G1_ios_native_verified', configuration_only=True,
                  performance_eligible=False, native_platforms=list(platforms), workload_tiers=list(tiers),
                  repetitions=repeats, cooldown_seconds=work['cooldown_seconds'],
                  upload_drain_timeout_seconds=upload_drain['hard_seconds'], upload_drain=upload_drain,
                  estimate_scope='including_maximum_native_upload_drain_per_case',
                  estimated_serial_seconds=count * per_run + max(0, count-1) * work['cooldown_seconds'],
                  estimate_excludes=['build', 'install', 'export', 'device thermal recovery', 'manual interaction', 'in-flight HTTP tails'],
                  cases=cases)
    return matrix, profiles


def write_plan(output, matrix, profiles):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'profiles').mkdir()
    for relative, contents in profiles.items():
        (output / relative).write_bytes(contents)
    (output / 'matrix.json').write_bytes(encode(matrix))
    return output / 'matrix.json'


def load_plan(manifest):
    manifest = Path(manifest).resolve()
    # Large plans are permitted, but never unbounded input.
    with manifest.open('rb') as stream:
        contents = stream.read(8 * 1024 * 1024 + 1)
    if len(contents) > 8 * 1024 * 1024:
        raise ValueError('Matrix manifest exceeds 8 MiB')
    matrix = json.loads(contents)
    if not isinstance(matrix, dict) or matrix.get('platform') != 'cocos' or matrix.get('required_gate') != 'G1_ios_native_verified':
        raise ValueError('Expected a Cocos matrix with the iOS prerequisite')
    cases = matrix.get('cases')
    if not isinstance(cases, list) or not cases or any(not isinstance(case, dict) for case in cases):
        raise ValueError('Expected nonempty matrix cases')
    identifiers = [case.get('matrix_case_id') for case in cases]
    if any(not isinstance(identifier, str) for identifier in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError('Matrix case identities must be unique strings')
    return matrix


def load_case_profile(manifest, case_id, matrix=None):
    manifest = Path(manifest).resolve()
    matrix = load_plan(manifest) if matrix is None else matrix
    cases = [case for case in matrix['cases'] if case.get('matrix_case_id') == case_id]
    if len(cases) != 1:
        raise ValueError('Expected exactly one matching matrix case')
    case = cases[0]
    source = (manifest.parent / case['profile']).resolve()
    if source.parent != (manifest.parent / 'profiles').resolve():
        raise ValueError('Profile must be inside the matrix profiles directory')
    value = bounded_json(source)
    validate(value)
    # Re-read only bounded bytes for integrity. Files changing while staging fail.
    with source.open('rb') as stream:
        data = stream.read(65537)
    if len(data) > 65536 or hashlib.sha256(data).hexdigest() != case['profile_sha256']:
        raise ValueError('Profile hash differs from the planned case')
    if json.loads(data) != value:
        raise ValueError('Profile changed while staging')
    execution = value['execution']
    for key in ('matrix_case_id', 'native_platform', 'scenario', 'replay_enabled', 'baseline_rate_per_second', 'baseline_case_id'):
        if execution.get(key) != case.get(key):
            raise ValueError('Profile execution differs from the manifest')
    if value['engine']['scene'] == 'battle_3d':
        raise ValueError('battle_3d adapter unavailable')
    return case, value, data


def stage_case(manifest, case_id, destination):
    case, value, data = load_case_profile(manifest, case_id)
    source = (Path(manifest).resolve().parent / case['profile']).resolve()
    destination = Path(destination).resolve()
    if destination.name != 'next-case.json':
        raise ValueError('Stage destination must be named next-case.json')
    if destination == source:
        raise ValueError('Cannot replace the plan source')
    # Staging is an explicit local file operation; no install, gate copy or launch.
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix='.next-case-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    plan = commands.add_parser('plan', help='Write profiles and a pending manifest; no device operations')
    plan.add_argument('--profile', type=Path, required=True,
                      help='Explicit retained legacy profile; scripted gameplay uses single/compare')
    plan.add_argument('--suite', choices=SUITES + ('full',), default='core')
    plan.add_argument('--platforms', nargs='+', choices=('ios', 'android'), default=['ios', 'android'])
    plan.add_argument('--tiers', nargs='+', choices=('light', 'medium'))
    plan.add_argument('--repetitions', type=int)
    plan.add_argument('--output', type=Path, help='New plan directory; existing directories are never overwritten')
    stage = commands.add_parser('stage', help='Validate one planned profile and copy to local next-case.json')
    stage.add_argument('--matrix', type=Path, required=True)
    stage.add_argument('--case', required=True)
    stage.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'stage':
        print(stage_case(args.matrix, args.case, args.destination))
    else:
        matrix, profiles = build_plan(bounded_json(args.profile), args.suite, args.platforms, args.tiers, args.repetitions)
        output = args.output or ROOT / 'perf-results/cocos-plans' / (time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
        manifest = write_plan(output, matrix, profiles)
        print(json.dumps(dict(manifest=str(manifest.resolve()), cases=len(matrix['cases']),
                             estimated_serial_seconds=matrix['estimated_serial_seconds'], status='planned')))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Cocos planning failed: {error}', file=sys.stderr)
        sys.exit(1)
