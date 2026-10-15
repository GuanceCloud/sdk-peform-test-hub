"""Versioned shared inputs and explicit adapters for legacy host profiles.

This module resolves requests, not runtime evidence. Native hosts still consume
their v1 profiles; a resolved request must never be labeled verified applied data.
"""
import copy
import json
import re
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from drain_policy import DEFAULT as DRAIN_DEFAULT, resolve as resolve_drain_policy

ROOT = Path(__file__).resolve().parents[2]
VERSION = 2
REGISTRY = json.loads((Path(__file__).parent / 'parameter_registry.json').read_text())
if REGISTRY['schema_version'] != 1 or REGISTRY['profile_schema_version'] != VERSION:
    raise ValueError('Unsupported parameter registry version')
WORKLOAD_DEFAULTS = {key: field['default'] for key, field in REGISTRY['workload'].items()}
WORKLOAD_RANGES = {key: (field['minimum'], field['maximum'])
                   for key, field in REGISTRY['workload'].items()}
WORKLOAD_OPTIONS = {field['cli_dest']: key for key, field in REGISTRY['workload'].items()}
SAMPLING_DEFAULTS = {key: field['default'] for key, field in REGISTRY['sampling'].items()}
SAMPLING_RANGES = {key: (field['minimum'], field['maximum'])
                   for key, field in REGISTRY['sampling'].items()}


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
    fixture = environment.get('FT_PERF_HTTP_WORKLOAD_ID', '')
    if fixture and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', fixture):
        raise ValueError('FT_PERF_HTTP_WORKLOAD_ID must be a 1–128 character fixture identifier')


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
    if framework == 'native' and platform in ('ios', 'android'):
        return platform
    raise ValueError(f'No profile adapter for {platform}/{framework}')


def validate_capability(args):
    project = project_name(args.platform, args.framework)
    registry = read_object(ROOT / project / 'configs/capabilities.json')
    capability = registry['adapters'][args.platform]
    if args.target not in capability['targets']:
        raise ValueError(f'Adapter not implemented: {args.platform}/{args.framework}/{args.target}')
    allowed = capability['plan_modes'] if args.plan_only else capability['execution_modes']
    if args.mode != 'recover-uploads' and args.mode not in allowed:
        raise ValueError(f'{args.platform}/{args.framework}: {args.mode} execution is not implemented; '
                         'matrix planning is available with --mode matrix --plan-only')
    if args.suite and args.suite not in capability['suites']:
        raise ValueError('Unsupported suite; choose ' + ', '.join(capability['suites']))
    if args.fresh_install and not capability['fresh_install']:
        raise ValueError('Fresh installation is unavailable: SDK upload preservation is unverified')
    if getattr(args, 'compare_replay', False):
        if registry['sdk'].get('replay') is not True:
            raise ValueError('Replay comparison requires Replay capability')
        # Cocos compares complete SDK configurations through its existing adapter.
        if project != 'cocos' and registry['sdk'].get('independent_module_switches') is not True:
            raise ValueError('Replay comparison requires independently switchable Replay capability')
    preserved_execution = (project == 'android' and args.mode in ('compare', 'matrix')
                           or project == 'ios' and args.mode == 'compare') and not args.fresh_install
    if (project in ('ios', 'android') and args.mode in ('compare', 'matrix') and not args.plan_only and not preserved_execution
            and not getattr(args, 'resume', None)
            and registry['sdk']['whole_run_delivery_confirmation'] is not True):
        raise ValueError(f'{project} independent repetitions require whole-round SDK delivery confirmation; '
                         'the pinned SDK has no verified completion barrier. '
                         'Collect one partial-evidence run with --mode single'
                         + (' or plan with --mode matrix --plan-only' if project == 'ios' else ''))
    return capability


def legacy_default(project):
    name = 'gameplay-scripted-creator3.json' if project == 'cocos' else 'native-default.json'
    return read_object(ROOT / project / 'configs' / name)


def sampling_groups(project):
    if project == 'ios':
        return 'FTLoggerConfig', 'FTTraceConfig', 1
    if project == 'android':
        return 'log_sample_rate', 'trace_sample_rate', 1
    return 'logger', 'trace', 100


def validate_android_legacy(profile):
    """Validate every Android host input before any ADB operation."""
    workload, modules, sdk = profile['workload'], profile['modules'], profile['sdk_config']
    for key, (low, high) in WORKLOAD_RANGES.items():
        if key == 'baseline_rate_per_second':
            continue  # Sent as a separate intent extra by the current host adapter.
        value = workload[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'workload.{key}: expected integer {low}–{high}')
    for key in modules:
        if type(modules[key]) is not bool:
            raise ValueError(f'modules.{key}: expected boolean')
    if modules['replay'] and not modules['rum']:
        raise ValueError('Replay requires RUM')
    for key, field in (('log_sample_rate', 'log_percent'), ('trace_sample_rate', 'trace_percent')):
        low, high = SAMPLING_RANGES[field]
        if type(sdk[key]) is not int or not low <= sdk[key] <= high:
            raise ValueError(f'sdk_config.{key}: expected integer percentage {low}–{high}')
    for key in ('auto_sync', 'enable_sdk_debug_log', 'compress', 'enable_file_datastore'):
        if type(sdk[key]) is not bool:
            raise ValueError(f'sdk_config.{key}: expected boolean')
    for key, low, high in (('page_size', 5, 10000), ('sync_sleep_time_ms', 0, 5000),
                          ('log_cache_limit_count', 1000, 2147483647)):
        if type(sdk[key]) is not int or not low <= sdk[key] <= high:
            raise ValueError(f'sdk_config.{key}: expected integer {low}–{high}')


def canonical_from_legacy(profile, platform, framework):
    project = project_name(platform, framework)
    extension = copy.deepcopy(profile)
    for key in ('schema_version', 'platform'):
        extension.pop(key, None)
    workload = dict(WORKLOAD_DEFAULTS)
    for key in WORKLOAD_DEFAULTS:
        if key in extension['workload']:
            workload[key] = extension['workload'].pop(key)
    log, trace, scale = sampling_groups(project)
    sampling = {}
    for key, group in (('log_percent', log), ('trace_percent', trace)):
        raw = (extension['sdk_config'].pop(group) if project == 'android'
               else extension['sdk_config'][group].pop('sampleRate'))
        percent = Decimal(str(raw)) * scale
        if percent != percent.to_integral_value():
            raise ValueError(f'{key}: legacy sampling cannot be represented as an integer percentage')
        sampling[key] = int(percent)
    return dict(schema_version=VERSION, platform=platform, framework=framework,
                workload=workload, sampling=sampling, upload_drain=dict(DRAIN_DEFAULT),
                pending_upload_policy='wait',
                extensions={project: extension})


def legacy_from_canonical(profile):
    project = project_name(profile['platform'], profile['framework'])
    legacy = copy.deepcopy(profile['extensions'][project])
    legacy['platform'] = 'cocos' if project == 'cocos' else project
    if project != 'android':
        legacy['schema_version'] = 1
    legacy['workload'].update({key: value for key, value in profile['workload'].items()
                               if key != 'baseline_rate_per_second'})
    log, trace, scale = sampling_groups(project)
    for key, group in (('log_percent', log), ('trace_percent', trace)):
        value = profile['sampling'][key]
        if project == 'android':
            legacy['sdk_config'][group] = value
        else:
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
    if project == 'cocos':
        # Legacy host JSON can carry the shared baseline selector, which is
        # transported separately rather than copied into host workload fields.
        legacy_template['workload'].setdefault('baseline_rate_per_second', WORKLOAD_DEFAULTS['baseline_rate_per_second'])
    template = canonical_from_legacy(legacy_template, args.platform, args.framework)
    requested = read_object(args.profile) if args.profile else {}
    if 'schema_version' in requested and (type(requested['schema_version']) is not int
                                          or requested['schema_version'] not in (1, VERSION)):
        raise ValueError('Profile schema_version must be integer 1 or 2')
    legacy_input = bool(requested) and requested.get('schema_version') != VERSION
    if legacy_input:
        legacy_requested = copy.deepcopy(requested)
        if project == 'android' and legacy_requested.get('schema_version') == 1:
            legacy_requested.pop('schema_version')
        merged = merge_known(legacy_template, legacy_requested)
        if project == 'cocos':
            scenario_request = legacy_requested.get('scenario_workload', {})
            if ('scenario_workload' in legacy_requested and 'admission_policy' not in scenario_request
                    or merged['scenario_workload']['kind'] == 'legacy' and 'admission_policy' not in scenario_request):
                merged['scenario_workload']['admission_policy'] = 'shared_v1'
            engine_request = legacy_requested.get('engine', {})
            if 'node_lifecycle' not in engine_request and ('scene' in engine_request
                    or merged['scenario_workload']['kind'] == 'legacy'):
                merged['engine']['node_lifecycle'] = 'none'
        if merged['platform'] != legacy_template['platform']:
            raise ValueError('Profile platform does not match the selected adapter')
        # Validate the legacy request as well as the translated values.
        if project == 'android':
            validate_android_legacy(merged)
        else:
            from validate_configs import validate
            validate(merged)
        resolved = canonical_from_legacy(merged, args.platform, args.framework)
        supplied = set()
        log, trace, _ = sampling_groups(project)
        for key in leaves(requested):
            if key.startswith('workload.') and key.split('.')[1] in WORKLOAD_DEFAULTS:
                supplied.add(key)
            elif key in (f'sdk_config.{log}.sampleRate', f'sdk_config.{trace}.sampleRate',
                         f'sdk_config.{log}', f'sdk_config.{trace}'):
                supplied.add('sampling.log_percent' if key in (f'sdk_config.{log}.sampleRate', f'sdk_config.{log}')
                             else 'sampling.trace_percent')
            elif key not in ('platform', 'schema_version'):
                supplied.add(f'extensions.{project}.{key}')
    else:
        resolved = merge_known(template, requested)
        supplied = set(leaves(requested))
    if type(resolved['schema_version']) is not int or (resolved['schema_version'], resolved['platform'], resolved['framework']) != (VERSION, args.platform, args.framework):
        raise ValueError('Profile schema/platform/framework does not match the selected adapter')
    sources = {key: 'profile' if key in supplied else 'project_default' for key in leaves(resolved)}
    if project == 'cocos':
        kind = resolved['extensions'][project]['scenario_workload']['kind']
        scenario_request = (requested.get('scenario_workload') if legacy_input else
                            requested.get('extensions', {}).get(project, {}).get('scenario_workload'))
        if ((scenario_request is not None and 'admission_policy' not in scenario_request)
                or kind == 'legacy' and not (scenario_request or {}).get('admission_policy')):
            resolved['extensions'][project]['scenario_workload']['admission_policy'] = 'shared_v1'
            sources[f'extensions.{project}.scenario_workload.admission_policy'] = 'retained_workload_default'
        # Explicit scene snapshots made before lifecycle presets retain their
        # original scene workload; only defaults/explicit opt-ins enable waves.
        engine_request = (requested.get('engine', {}) if legacy_input else
                          requested.get('extensions', {}).get(project, {}).get('engine', {}))
        if 'node_lifecycle' not in engine_request and ('scene' in engine_request or kind == 'legacy'):
            resolved['extensions'][project]['engine']['node_lifecycle'] = 'none'
            sources[f'extensions.{project}.engine.node_lifecycle'] = 'retained_scene_default'
        if kind not in ('legacy', 'gameplay_scripted_v1'):
            raise ValueError('Unknown Cocos scenario_workload.kind')
        if kind == 'legacy' and 'workload.baseline_rate_per_second' not in supplied:
            # Retained uniform profiles predate the scripted Light selector.
            # Their implicit SDK-off baseline follows the recorded Light rate.
            resolved['workload']['baseline_rate_per_second'] = resolved['workload']['light_rate_per_second']
        if kind == 'gameplay_scripted_v1' and getattr(args, 'light_rate', None) is not None:
            raise ValueError('Scripted Light uses a fixed business script; --light-rate is unsupported')
    if project in ('android', 'ios'):
        kind = resolved['extensions'][project]['scenario_workload']['kind']
        if kind not in ('legacy', 'browsing_v4', 'browsing_v5'):
            raise ValueError('Unknown native scenario_workload.kind')
        if kind in ('browsing_v4', 'browsing_v5') and getattr(args, 'light_rate', None) is not None:
            raise ValueError('Browsing light uses a fixed business script; --light-rate is unsupported')
    for key, value in WORKLOAD_DEFAULTS.items():
        if 'workload.' + key not in supplied and resolved['workload'][key] == value:
            sources['workload.' + key] = 'shared_default'
    for key, value in SAMPLING_DEFAULTS.items():
        if 'sampling.' + key not in supplied and resolved['sampling'][key] == value:
            sources['sampling.' + key] = 'shared_default'
    for key, value in DRAIN_DEFAULT.items():
        if 'upload_drain.' + key not in supplied and resolved['upload_drain'][key] == value:
            sources['upload_drain.' + key] = 'shared_default'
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
        low, high = SAMPLING_RANGES[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'sampling.{key}: expected integer percentage {low}–{high}')
    if project == 'cocos' and resolved['workload']['thread_count'] != 1:
        raise ValueError('Cocos requires --threads 1; logical lanes are extensions.cocos.workload.producer_count')
    drain_options = {key: getattr(args, 'upload_' + option + '_' + suffix, None)
                     for option, suffix, key in (
                         ('soft', 'seconds', 'soft_seconds'), ('step', 'seconds', 'step_seconds'),
                         ('hard', 'seconds', 'hard_seconds'), ('sample', 'seconds', 'sample_seconds'),
                         ('empty', 'samples', 'empty_samples'))}
    resolved['upload_drain'] = resolve_drain_policy(resolved['upload_drain'], drain_options)
    args.upload_drain = resolved['upload_drain']
    for key, value in drain_options.items():
        if value is not None:
            sources['upload_drain.' + key] = 'cli'
    policy = getattr(args, 'pending_upload_policy', None) or resolved['pending_upload_policy']
    if policy not in ('wait', 'fail', 'force'):
        raise ValueError('pending_upload_policy must be wait, fail or force')
    if args.mode not in ('single', 'compare', 'matrix') and policy != 'wait':
        raise ValueError('pending_upload_policy applies only to performance modes')
    if policy == 'force' and args.fresh_install:
        raise ValueError('force preserves SDK storage and cannot use --fresh-install')
    sources['pending_upload_policy'] = ('cli' if getattr(args, 'pending_upload_policy', None)
        else 'profile' if 'pending_upload_policy' in supplied else 'shared_default')
    resolved['pending_upload_policy'] = args.pending_upload_policy = policy
    legacy = legacy_from_canonical(resolved)
    if getattr(args, 'compare_replay', False):
        rum_enabled = (legacy['sdk_config']['rum']['sampleRate'] > 0 if project == 'cocos'
                       else legacy['modules']['rum'] is True)
        if not rum_enabled:
            raise ValueError('Replay comparison requires RUM enabled in the selected profile')
    if project == 'android':
        validate_android_legacy(legacy)
    else:
        from validate_configs import validate
        validate(legacy)
    if project in ('android', 'ios'):
        if legacy['scenario_workload']['kind'] in ('browsing_v4', 'browsing_v5'):
            work = resolved['workload']
            if args.mode not in ('single', 'compare'):
                raise ValueError('Browsing workloads support single and compare only')
            if work['light_rate_per_second'] != 1 or work['medium_rate_per_second'] < 2:
                raise ValueError('Browsing light reserves rate=1; medium mixed rate must be at least 2')
            if (work['duration_seconds'] % 60 or work['warmup_seconds'] not in (0, 60)):
                raise ValueError('Browsing requires complete 60-second cycles and warmup of 0 or 60 seconds')
            if args.scenario == 'baseline' and args.mode == 'single' and work['baseline_rate_per_second'] not in (1, work['medium_rate_per_second']):
                raise ValueError('Browsing baseline must select light (1) or the configured medium rate')
    if project == 'cocos' and legacy['engine']['scene'] == 'battle_3d':
        raise ValueError('battle_3d scene adapter is not implemented')
    if project == 'cocos' and legacy['scenario_workload']['kind'] == 'gameplay_scripted_v1':
        if args.mode not in ('single', 'compare'):
            raise ValueError('Scripted gameplay supports single and compare only')
        if args.scenario == 'baseline' and args.mode == 'single' and resolved['workload']['baseline_rate_per_second'] not in (1, legacy['workload']['medium_rate_per_second']):
            raise ValueError('Scripted baseline must select Light (1) or the configured Medium rate')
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
    if getattr(args, 'compare_replay', False):
        evidence['requested_cli']['compare_replay'] = True
        evidence['invocation']['compare_replay'] = True
    if sources['pending_upload_policy'] == 'cli':
        evidence['requested_cli']['pending_upload_policy'] = policy
    evidence['requested_cli'].update({key: value for key, value in drain_options.items() if value is not None})
    if project == 'cocos' and getattr(args, 'tiers', None):
        evidence['invocation']['tiers'] = list(args.tiers)
    return legacy, evidence


def write_resolution(directory, evidence):
    path = Path(directory) / 'resolved-config.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evidence, indent=2) + '\n')
    return path
