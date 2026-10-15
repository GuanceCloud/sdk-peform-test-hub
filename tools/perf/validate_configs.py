#!/usr/bin/env python3
"""Validate design profiles, without initializing SDKs or claiming device support.

No third-party dependencies. Validation covers the configuration contract used by
the checked-in examples, not every option exposed by the underlying SDKs.
"""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value, low, high, name, integer=False):
    require(type(value) in ((int,) if integer else (int, float)), name + ': invalid numeric type')
    require(low <= value <= high, f'{name}: expected {low}..{high}')


def validate_replay(replay):
    allowed = {'captureFps', 'maxImageDimension', 'imagePolicy', 'touchPrivacy',
               'sampleRate', 'sessionOnErrorSampleRate'}
    require(not set(replay) - allowed, 'unknown replay option (legacy budgets are unsupported)')
    number(replay['captureFps'], 1, 5, 'captureFps', True)
    number(replay['maxImageDimension'], 1, 2048, 'maxImageDimension', True)
    policy = replay['imagePolicy']
    require(set(policy) == {'quality', 'maxFrameBytes'}, 'imagePolicy requires quality and maxFrameBytes')
    require(policy['quality'] in ('low', 'medium', 'high'), 'invalid replay quality')
    number(policy['maxFrameBytes'], 1024, 1048576, 'maxFrameBytes', True)
    require(replay['touchPrivacy'] in ('hide', 'show'), 'invalid touchPrivacy')
    for key in ('sampleRate', 'sessionOnErrorSampleRate'):
        number(replay[key], 0, 1, key)


def validate(config):
    require(config['schema_version'] == 1, 'unsupported schema version')
    require(config['configuration_only'] is True, 'profile must identify itself as configuration only')
    require(config['connection'] == {'mode': 'offline', 'credential_source': 'runtime_only'},
            'checked-in profiles must be offline without credentials')
    workload = config['workload']
    require(workload['allow_destructive'] is False, 'destructive triggers are disabled in design profiles')
    require(workload['scenarios'] == ['baseline', 'sdk_light', 'sdk_medium'], 'unexpected default scenarios')
    for key in ('duration_seconds', 'light_rate_per_second', 'medium_rate_per_second', 'repetitions'):
        number(workload[key], 1, 86400, key, True)
    number(workload['thread_count'], 1, 8, 'thread_count', True)
    for key in ('warmup_seconds', 'cooldown_seconds'):
        number(workload[key], 0, 3600, key, True)
    number(config['measurement']['sample_interval_ms'], 1000, 5000, 'sample_interval_ms', True)
    require(config['measurement']['build_type'] == 'release', 'performance profile requires release')
    require(config['measurement']['physical_device_required'] is True, 'physical device required')
    sdk = config['sdk_config']
    if config['platform'] == 'ios':
        scenario = config.get('scenario_workload', {'kind': 'legacy'})
        require(scenario in ({'kind': 'legacy'}, {'kind': 'browsing_v4'}, {'kind': 'browsing_v5'}), 'unsupported iOS workload')
        if scenario['kind'] in ('browsing_v4', 'browsing_v5'):
            require(workload['light_rate_per_second'] == 1 and workload['medium_rate_per_second'] >= 2,
                    'Browsing light reserves rate=1; medium must be at least 2')
            require(workload['duration_seconds'] % 60 == 0 and workload['warmup_seconds'] in (0, 60),
                    'Browsing requires complete cycles and warmup 0 or 60')
        reference = json.loads((ROOT / 'ios/configs/native-default.json').read_text())
        require(config['sdk_reference_version'] == reference['sdk_reference_version'],
                'profile SDK version must match the pinned native build')
        require(set(sdk) == {'FTSDKConfig', 'FTLoggerConfig', 'FTRumConfig', 'FTTraceConfig',
                             'FTSessionReplayConfig'}, 'unexpected iOS config group')
        for group in ('FTLoggerConfig', 'FTRumConfig', 'FTTraceConfig', 'FTSessionReplayConfig'):
            number(sdk[group]['sampleRate'], 0, 100, group + '.sampleRate', True)
        number(sdk['FTRumConfig']['sessionOnErrorSampleRate'], 0, 100, 'RUM error sample', True)
        number(sdk['FTSessionReplayConfig']['sessionReplayOnErrorSampleRate'], 0, 100, 'Replay error sample', True)
        number(sdk['FTSDKConfig']['syncPageSize'], 5, 10000, 'syncPageSize', True)
        number(sdk['FTSDKConfig']['syncSleepTime'], 0, 5000, 'syncSleepTime', True)
        require('useFileDataStore' not in sdk['FTSDKConfig'], 'iOS has no Android FileDataStore switch')
        require(config['modules']['rum'] or not config['modules']['replay'], 'Replay requires RUM')
        for group, key in (('FTSDKConfig', 'remoteConfiguration'), ('FTSDKConfig', 'enableSDKDebugLog'),
                           ('FTSessionReplayConfig', 'externalRecorderMode'),
                           ('FTRumConfig', 'enableTraceUserResource'), ('FTTraceConfig', 'enableAutoTrace')):
            require(sdk[group][key] is False, f'{group}.{key} must remain off for the native host')
        require(sdk['FTTraceConfig']['networkTraceType'] == reference['sdk_config']['FTTraceConfig']['networkTraceType'],
                'native host does not implement the requested trace type')
        require(not {'captureFps', 'imagePolicy'} & set(sdk['FTSessionReplayConfig']),
                'native iOS Replay does not expose Cocos image policy')
        number(sdk['FTSDKConfig'].get('dbCacheLimit', 104857600), 30*1024*1024, 1024*1024*1024, 'dbCacheLimit', True)
        number(sdk['FTLoggerConfig'].get('logCacheLimitCount', 5000), 1000, 2147483647, 'logCacheLimitCount', True)
        number(sdk['FTRumConfig'].get('rumCacheLimitCount', 100000), 10000, 2147483647, 'rumCacheLimitCount', True)
        for group, key, choices in (
            ('FTSDKConfig', 'dbDiscardType', ('FTDBDiscard', 'FTDBDiscardOldest')),
            ('FTLoggerConfig', 'discardType', ('FTDiscard', 'FTDiscardOldest')),
            ('FTRumConfig', 'rumDiscardType', ('FTRUMDiscard', 'FTRUMDiscardOldest')),
            ('FTSessionReplayConfig', 'touchPrivacy', ('FTTouchPrivacyLevelHide', 'FTTouchPrivacyLevelShow')),
            ('FTSessionReplayConfig', 'textAndInputPrivacy', ('FTTextAndInputPrivacyLevelMaskAll', 'FTTextAndInputPrivacyLevelMaskAllInputs', 'FTTextAndInputPrivacyLevelMaskSensitiveInputs')),
            ('FTSessionReplayConfig', 'imagePrivacy', ('FTImagePrivacyLevelMaskAll', 'FTImagePrivacyLevelMaskNonBundledOnly', 'FTImagePrivacyLevelMaskNone')),
        ):
            require(sdk[group].get(key, choices[0]) in choices, f'unsupported {group}.{key}')
    elif config['platform'] == 'cocos':
        kind = config.get('scenario_workload', {'kind': 'legacy'})
        require(isinstance(kind, dict) and set(kind) <= {'kind', 'admission_policy'}
                and kind.get('kind') in ('legacy', 'gameplay_scripted_v1'), 'unsupported Cocos workload')
        admission = kind.get('admission_policy', 'shared_v1')
        require(admission in ('shared_v1', 'business_reserved_v2'), 'unsupported Cocos admission policy')
        require(admission != 'business_reserved_v2' or (kind['kind'] == 'gameplay_scripted_v1'
                and workload.get('max_inflight_samples', 256) > 8),
                'reserved business admission requires scripted gameplay and at least 9 in-flight slots')
        if kind['kind'] == 'gameplay_scripted_v1':
            require(config['engine']['scene'] == 'gameplay_2d', 'scripted gameplay requires gameplay_2d')
            require(workload['light_rate_per_second'] == 1 and workload['medium_rate_per_second'] >= 2,
                    'Scripted Light reserves selector 1; Medium must be at least 2')
            require(workload['duration_seconds'] % 60 == 0 and workload['warmup_seconds'] in (0, 60),
                    'Scripted gameplay requires full cycles and warmup 0 or 60')
            execution = config.get('execution', {})
            require(execution.get('baseline_rate_per_second', 1) in (1, workload['medium_rate_per_second']),
                    'Scripted baseline must match Light or Medium')
        lifecycle = config['engine'].get('node_lifecycle', 'none')
        require(lifecycle in ('none', 'supply_wave_v1'), 'unsupported node lifecycle preset')
        require(lifecycle == 'none' or (kind['kind'] == 'gameplay_scripted_v1'
                and config['engine']['scene'] == 'gameplay_2d'),
                'node lifecycle requires scripted gameplay')
        require(config['mode'] == 'standalone', 'example validator supports standalone profiles')
        require(config['required_gate'] == 'G1_ios_native_verified', 'missing iOS prerequisite')
        dependencies = config['dependencies']
        require(set(dependencies) == {'@cloudcare/cocos-sdk', '@cloudcare/cocos-session-replay'},
                'both official packages required')
        versions = list(dependencies.values())
        require(versions[0] == versions[1] and re.fullmatch(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', versions[0]),
                'packages must have the same exact version')
        require(versions[0] == '0.1.0-alpha.7' and config['creator_version'] in ('3.8.8', '2.4.9'),
                'profile must match the pinned packages and Creator version')
        require(set(sdk) == {'sdk', 'rum', 'logger', 'trace', 'autoTrack', 'replay'}, 'unexpected Cocos config group')
        require(not set(sdk['sdk']) - {'env', 'serviceName', 'debug', 'globalContext'},
                'standalone sdk contains unsupported native tuning or private connection values')
        for group in ('rum', 'logger', 'trace'):
            number(sdk[group]['sampleRate'], 0, 1, group + '.sampleRate')
        if 'logCacheLimitCount' in sdk['logger']:
            number(sdk['logger']['logCacheLimitCount'], 1000, 2147483647, 'logger.logCacheLimitCount', True)
        number(sdk['rum']['sessionOnErrorSampleRate'], 0, 1, 'RUM error sample')
        require(sdk['rum']['sampleRate'] > 0 or sdk['replay']['sampleRate'] == 0,
                'normal Replay recording requires a sampled RUM session')
        number(workload.get('producer_count', 8), 1, 32, 'producer_count', True)
        number(workload.get('max_inflight_samples', 256), 1, 4096, 'max_inflight_samples', True)
        require(workload['thread_count'] == 1, 'Cocos JS producer runs on one engine thread')
        for key, low, high in (('duration_seconds', 1, 1800), ('warmup_seconds', 0, 60),
                               ('cooldown_seconds', 0, 120), ('repetitions', 1, 20),
                               ('light_rate_per_second', 1, 500), ('medium_rate_per_second', 1, 500)):
            number(workload[key], low, high, key, True)
        require(config['engine']['scene'] in ('static_ui', 'moving_2d', 'node_churn', 'gameplay_2d', 'battle_3d'), 'invalid engine scene')
        require(config['engine']['dynamic_resolution'] is False, 'adaptive resolution must be off')
        number(config['engine']['seed'], 0, 2147483647, 'seed', True)
        require(sdk['sdk']['debug'] is False, 'debug logging must remain off')
        require(not sdk['autoTrack'].get('network') and not sdk['autoTrack'].get('console')
                and not sdk['rum'].get('enableNativeUserResource') and not sdk['trace'].get('enableNativeAutoTrace'),
                'manual stress requires automatic network/console/resource tracking off')
        for group in ('sdk', 'rum', 'logger'):
            require(not sdk[group].get('globalContext'), 'global context must remain outside benchmark profiles')
        require(not {'iosAppId', 'androidAppId'} & set(sdk['rum']), 'RUM app IDs are runtime-only')
        require(type(config['engine']['target_fps']) is int and config['engine']['target_fps'] in (30, 60, 90, 120),
                'target_fps must be one of the design matrix values')
        require(config['engine']['quality'] in ('low', 'medium', 'high'), 'invalid engine quality')
        require(config['native_targets'] == ['ios', 'android'], 'native target matrix required')
        if 'execution' in config:
            execution = config['execution']
            require(isinstance(execution, dict), 'execution must be an object')
            require(not set(execution) - {'scenario', 'replay_enabled', 'baseline_rate_per_second', 'matrix_case_id', 'baseline_case_id', 'native_platform', 'baseline_run_id', 'replay_control_run_id', 'process_boundary', 'upload_drain'},
                    'unsupported execution field')
            if execution.get('upload_drain') is not None:
                from drain_policy import validate as validate_drain_policy
                validate_drain_policy(execution['upload_drain'])
            boundary = execution.get('process_boundary')
            if boundary is not None:
                require(isinstance(boundary, dict) and boundary.get('version') == 1
                    and ((boundary.get('policy') == 'settled_preserved_process_v1' and boundary.get('history_settled') is True)
                         or (boundary.get('policy') == 'forced_preserved_process_v1' and boundary.get('history_settled') is False
                             and boundary.get('pending_upload_policy') == 'force'
                             and isinstance(boundary.get('carryover_run_ids'), list) and bool(boundary['carryover_run_ids'])
                             and all(isinstance(identifier, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,159}', identifier)
                                     for identifier in boundary['carryover_run_ids'])))
                    and isinstance(boundary.get('launch_id'), str)
                    and boundary.get('sdk_storage_retained') is True, 'invalid process settlement evidence')
            if 'native_platform' in execution:
                require(execution['native_platform'] in ('ios', 'android'), 'invalid native platform')
            require(execution.get('scenario') in ('baseline', 'sdk_light', 'sdk_medium'), 'invalid execution scenario')
            require(type(execution.get('replay_enabled')) is bool, 'Replay switch must be boolean')
            baseline_rate = execution.get('baseline_rate_per_second')
            require(type(baseline_rate) is int and 1 <= baseline_rate <= 500, 'invalid baseline rate')
            for key in ('matrix_case_id', 'baseline_case_id', 'baseline_run_id', 'replay_control_run_id'):
                if key in execution:
                    require(isinstance(execution[key], str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,159}', execution[key]),
                            'invalid matrix case identity')
            if execution['scenario'] == 'baseline':
                require(not execution['replay_enabled'] and not {'baseline_case_id', 'baseline_run_id', 'replay_control_run_id'} & set(execution),
                        'baseline cannot enable Replay or reference another baseline')
        validate_replay(sdk['replay'])
    else:
        raise ValueError('unsupported platform')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profiles', nargs='*', type=Path)
    args = parser.parse_args()
    paths = args.profiles or [ROOT / 'android/configs/native-default.json',
                             ROOT / 'ios/configs/native-default.json', ROOT / 'ios/configs/native-compatibility.json', ROOT / 'ios/configs/native-network.json', ROOT / 'ios/configs/native-rum-network.json',
                             ROOT / 'cocos/configs/gameplay-scripted-creator3.json',
                             ROOT / 'cocos/configs/gameplay-scripted-creator2.json',
                             ROOT / 'ios/configs/runner-default.json']
    for path in paths:
        try:
            from profile_contract import read_object, resolve_profile
            value = read_object(path)
            if value.get('schema_version') == 2 or value.get('platform') == 'android':
                from runner_cli import add_common_arguments, normalize
                common = argparse.ArgumentParser()
                add_common_arguments(common)
                request = normalize(common, common.parse_args([
                    '--platform', value['platform'], '--framework', value.get('framework', 'native'),
                    '--target', 'device', '--profile', str(path)]))
                resolve_profile(request)
            else:
                validate(value)
        except (ValueError, KeyError, TypeError, OSError) as error:
            print(f'INVALID {path}: {error}', file=sys.stderr)
            return 1
        print(f'VALID {path.name} (configuration only; no device acceptance)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
