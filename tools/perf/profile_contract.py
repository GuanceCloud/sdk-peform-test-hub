"""Versioned shared inputs and explicit adapters for legacy iOS/Cocos profiles.

This module resolves requests, not runtime evidence. Native hosts still consume
their v1 profiles; a resolved request must never be labeled verified applied data.
"""
import copy
import json
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
VERSION = 2
WORKLOAD_DEFAULTS = dict(duration_seconds=60, warmup_seconds=10, cooldown_seconds=15,
                         repetitions=3, baseline_rate_per_second=20,
                         light_rate_per_second=20, medium_rate_per_second=80, thread_count=2)
WORKLOAD_RANGES = dict(duration_seconds=(1, 1800), warmup_seconds=(0, 60),
                       cooldown_seconds=(0, 120), repetitions=(1, 20),
                       baseline_rate_per_second=(1, 500), light_rate_per_second=(1, 500),
                       medium_rate_per_second=(1, 500), thread_count=(1, 8))
WORKLOAD_OPTIONS = dict(seconds='duration_seconds', warmup_seconds='warmup_seconds',
                        cooldown='cooldown_seconds', repetitions='repetitions',
                        baseline_rate='baseline_rate_per_second', light_rate='light_rate_per_second',
                        medium_rate='medium_rate_per_second', threads='thread_count')


def validate_native_connection(profile, environment):
    datakit, dataway = environment.get('FT_PERF_DATAKIT_URL', ''), environment.get('FT_PERF_DATAWAY_URL', '')
    if datakit and dataway:
        raise ValueError('Choose Datakit or Dataway, not both')
    if dataway and not environment.get('FT_PERF_CLIENT_TOKEN'):
        raise ValueError('Dataway requires FT_PERF_CLIENT_TOKEN')
    http = environment.get('FT_PERF_HTTP_URL', 'https://example.com/')
    if not http:
        raise ValueError('A workload HTTP URL is required')
    for value in (datakit, dataway, http):
        if value:
            url = urlsplit(value)
            if url.scheme.lower() not in ('http', 'https') or not url.hostname:
                raise ValueError('Runtime URLs must use HTTP(S) with a host')
    if profile['modules']['rum'] and not environment.get('FT_PERF_RUM_APP_ID', 'perf_offline_rum_app'):
        raise ValueError('RUM app ID is required')


def read_object(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(65537)
    if not raw or len(raw) > 65536:
        raise ValueError('Profile must be 1–65536 bytes')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Profile must be a JSON object')
    return value


def merge_known(base, overrides, path='profile'):
    """Merge partial input without accepting typos, credentials or type coercion."""
    if not isinstance(overrides, dict):
        raise ValueError(f'{path}: expected object')
    unknown = set(overrides) - set(base)
    if unknown:
        raise ValueError(f'{path}: unknown fields: {", ".join(sorted(unknown))}')
    result = copy.deepcopy(base)
    for key, value in overrides.items():
        expected = base[key]
        if isinstance(expected, dict):
            result[key] = merge_known(expected, value, path + '.' + key)
        else:
            numeric = type(expected) in (int, float) and type(value) in (int, float)
            if not numeric and type(value) is not type(expected):
                raise ValueError(f'{path}.{key}: incompatible type')
            result[key] = copy.deepcopy(value)
    return result


def project_name(platform, framework):
    if framework == 'cocos' and platform in ('ios', 'android'):
        return 'cocos'
    if (platform, framework) == ('ios', 'native'):
        return 'ios'
    raise ValueError(f'No profile adapter for {platform}/{framework}')


def capability_for(platform, framework):
    project = project_name(platform, framework)
    registry = read_object(ROOT / project / 'configs/capabilities.json')
    return registry['adapters'][platform]


def validate_capability(args):
    capability = capability_for(args.platform, args.framework)
    if args.target not in capability['targets']:
        raise ValueError(f'Adapter not implemented: {args.platform}/{args.framework}/{args.target}')
    allowed = capability['plan_modes'] if args.plan_only else capability['execution_modes']
    if args.mode not in allowed:
        raise ValueError(f'{args.platform}/{args.framework}: {args.mode} execution is not implemented; '
                         'matrix planning is available with --mode matrix --plan-only')
    if args.suite and args.suite not in capability['suites']:
        raise ValueError('Unsupported suite; choose ' + ', '.join(capability['suites']))
    if args.fresh_install and not capability['fresh_install']:
        raise ValueError('Fresh installation is unavailable: SDK upload preservation is unverified')
    return capability


def legacy_default(project):
    name = 'native-default.json' if project == 'ios' else 'standalone-default.json'
    return read_object(ROOT / project / 'configs' / name)


def sampling_groups(project):
    return ('FTLoggerConfig', 'FTTraceConfig', 1) if project == 'ios' else ('logger', 'trace', 100)


def canonical_from_legacy(profile, platform, framework):
    project = project_name(platform, framework)
    extension = copy.deepcopy(profile)
    for key in ('schema_version', 'platform'):
        extension.pop(key)
    workload = dict(WORKLOAD_DEFAULTS)
    for key in WORKLOAD_DEFAULTS:
        if key in extension['workload']:
            workload[key] = extension['workload'].pop(key)
    log, trace, scale = sampling_groups(project)
    sampling = {}
    for key, group in (('log_percent', log), ('trace_percent', trace)):
        percent = Decimal(str(extension['sdk_config'][group].pop('sampleRate'))) * scale
        if percent != percent.to_integral_value():
            raise ValueError(f'{key}: legacy sampling cannot be represented as an integer percentage')
        sampling[key] = int(percent)
    return dict(schema_version=VERSION, platform=platform, framework=framework,
                workload=workload, sampling=sampling, extensions={project: extension})


def legacy_from_canonical(profile):
    project = project_name(profile['platform'], profile['framework'])
    legacy = copy.deepcopy(profile['extensions'][project])
    legacy.update(schema_version=1, platform='cocos' if project == 'cocos' else 'ios')
    legacy['workload'].update({key: value for key, value in profile['workload'].items()
                               if key != 'baseline_rate_per_second'})
    log, trace, scale = sampling_groups(project)
    for key, group in (('log_percent', log), ('trace_percent', trace)):
        value = profile['sampling'][key]
        legacy['sdk_config'][group]['sampleRate'] = value if scale == 1 else value / scale
    return legacy


def leaves(value, prefix=''):
    result = {}
    for key, item in value.items():
        name = f'{prefix}.{key}' if prefix else key
        if isinstance(item, dict):
            result.update(leaves(item, name))
        else:
            result[name] = item
    return result


def resolve_profile(args):
    project = project_name(args.platform, args.framework)
    legacy_template = legacy_default(project)
    template = canonical_from_legacy(legacy_template, args.platform, args.framework)
    requested = read_object(args.profile) if args.profile else {}
    if 'schema_version' in requested and (type(requested['schema_version']) is not int
                                          or requested['schema_version'] not in (1, VERSION)):
        raise ValueError('Profile schema_version must be integer 1 or 2')
    legacy_input = bool(requested) and requested.get('schema_version') != VERSION
    if legacy_input:
        merged = merge_known(legacy_template, requested)
        if merged['platform'] != legacy_template['platform']:
            raise ValueError('Profile platform does not match the selected adapter')
        # Validate the legacy request as well as the translated values.
        from validate_configs import validate
        validate(merged)
        resolved = canonical_from_legacy(merged, args.platform, args.framework)
        supplied = set()
        log, trace, _ = sampling_groups(project)
        for key in leaves(requested):
            if key.startswith('workload.') and key.split('.')[1] in WORKLOAD_DEFAULTS:
                supplied.add(key)
            elif key in (f'sdk_config.{log}.sampleRate', f'sdk_config.{trace}.sampleRate'):
                supplied.add('sampling.log_percent' if f'.{log}.' in key else 'sampling.trace_percent')
            elif key not in ('platform', 'schema_version'):
                supplied.add(f'extensions.{project}.{key}')
    else:
        resolved = merge_known(template, requested)
        supplied = set(leaves(requested))
    if type(resolved['schema_version']) is not int or (resolved['schema_version'], resolved['platform'], resolved['framework']) != (VERSION, args.platform, args.framework):
        raise ValueError('Profile schema/platform/framework does not match the selected adapter')
    sources = {key: 'profile' if key in supplied else 'project_default' for key in leaves(resolved)}
    for key, value in WORKLOAD_DEFAULTS.items():
        if 'workload.' + key not in supplied and resolved['workload'][key] == value:
            sources['workload.' + key] = 'shared_default'
    for option, key in WORKLOAD_OPTIONS.items():
        value = getattr(args, option, None)
        # normalize() retains the old baseline default for native Android.
        if option == 'baseline_rate' and not getattr(args, 'baseline_rate_explicit', value is not None):
            continue
        if value is not None:
            resolved['workload'][key] = value
            sources['workload.' + key] = 'cli'
    for option, key in (('log_sample_rate', 'log_percent'), ('trace_sample_rate', 'trace_percent')):
        value = getattr(args, option, None)
        if value is not None:
            resolved['sampling'][key] = value
            sources['sampling.' + key] = 'cli'
    for key, (low, high) in WORKLOAD_RANGES.items():
        value = resolved['workload'][key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'workload.{key}: expected integer {low}–{high}')
    for key, value in resolved['sampling'].items():
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError(f'sampling.{key}: expected integer percentage 0–100')
    if project == 'cocos' and resolved['workload']['thread_count'] != 1:
        raise ValueError('Cocos requires --threads 1; logical lanes are extensions.cocos.workload.producer_count')
    legacy = legacy_from_canonical(resolved)
    from validate_configs import validate
    validate(legacy)
    if project == 'cocos' and legacy['engine']['scene'] == 'battle_3d':
        raise ValueError('battle_3d scene adapter is not implemented')
    args.baseline_rate = resolved['workload']['baseline_rate_per_second']
    evidence = dict(schema_version=VERSION, requested_config=requested, resolved_config=resolved,
                    requested_cli={option: getattr(args, option) for option in
                                   (*WORKLOAD_OPTIONS, 'log_sample_rate', 'trace_sample_rate')
                                   if getattr(args, option, None) is not None and
                                   (option != 'baseline_rate' or getattr(args, 'baseline_rate_explicit', False))},
                    config_sources=sources, applied_config=None,
                    applied_evidence='unknown_until_host_observation',
                    adapter_profile_schema_version=1,
                    invocation=dict(platform=args.platform, framework=args.framework, target=args.target,
                                    mode=args.mode, scenario=args.scenario or 'sdk_light', suite=args.suite,
                                    replay=getattr(args, 'replay', None)))
    return legacy, evidence


def write_resolution(directory, evidence):
    path = Path(directory) / 'resolved-config.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence, indent=2) + '\n')
    return path
