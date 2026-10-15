"""Resolve versioned workload requirements against recorded configurations.

Templates are maintained configuration; resolved case/device profiles are run
artifacts. This module never supplies observations or upgrades evidence status.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = json.loads((Path(__file__).parent / 'report_assets/acceptance_metric_catalog.json').read_text())['metrics']


def metric_definition(metric, condition):
    definition = CATALOG.get(metric)
    if not definition:
        return None
    if (condition.get('workload_definition') or {}).get('implementation_id') in ('cocos-gameplay-scripted-v1', 'cocos-gameplay-scripted-v2', 'android-native-browsing-v1', 'android-native-browsing-v2', 'android-native-browsing-v3', 'android-native-browsing-v4', 'ios-native-browsing-v4', 'android-native-browsing-v5', 'ios-native-browsing-v5'):
        return definition.get('variants', {}).get('scripted_budget_v1', definition)
    return definition


def resolve_default_acceptance(groups):
    if not groups:
        raise ValueError('No workload configuration is available for default acceptance')
    platforms = {group['conditions'].get('platform') for group in groups}
    models = {(group['conditions'].get('device') or {}).get('model') for group in groups}
    if len(platforms) != 1 or len(models) != 1:
        raise ValueError('Default acceptance requires one platform and one recorded device model')
    platform, model = next(iter(platforms)), next(iter(models))
    if platform not in ('android', 'ios', 'cocos') or not isinstance(model, str) or not model:
        raise ValueError('Default acceptance requires a supported platform and a recorded device model')
    native_platforms = {group['conditions'].get('native_platform') or platform for group in groups}
    if platform == 'cocos' and (len(native_platforms) != 1 or next(iter(native_platforms)) not in ('android', 'ios')):
        raise ValueError('Cocos default acceptance requires one recorded native platform')
    path = ROOT / platform / 'configs/acceptance-defaults.json'
    defaults = json.loads(path.read_text())
    cases = {}
    for group in groups:
        condition = group['conditions']
        baseline = condition.get('scenario') == 'baseline'
        native = condition.get('native_platform') or platform
        rules = []
        for item in defaults['rules']:
            if item['case_kind'] == 'sdk' and baseline:
                continue
            if item.get('native_platform') and item['native_platform'] != native:
                continue
            metric = item['metric_id']
            definition = metric_definition(metric, condition)
            if platform not in definition['platforms']:
                raise ValueError('Default acceptance metric does not support ' + platform)
            rules.append({
                'metric_id': metric, 'operator': item['operator'], 'limit': item['limit'],
                'definition': {key: definition[key] for key in ('version', 'unit', 'scope', 'method')},
                'min_valid_count': defaults['min_valid_count'],
                'min_coverage_ms_per_run': defaults['min_coverage_ms_per_run'],
            })
        cases[group['group_id']] = {'delivery_policy': 'not_required' if baseline else 'confirmed',
                                    'comparison_required': not baseline, 'rules': rules}
    profile = {'schema_version': 1, 'profile_id': defaults['policy_id'],
               'version': defaults['version'],
               'target': {'platform': platform, 'device_tier': 'recorded-device-workload-validity',
                          'device_models': [model]}, 'cases': cases}
    source = {'kind': 'project_default', 'path': str(path.relative_to(ROOT)),
              'policy_id': defaults['policy_id'], 'version': defaults['version']}
    return profile, source


def select_acceptance_policy(explicit_profile, selection):
    """An explicit custom profile takes precedence over the CLI default."""
    if selection not in (None, 'default', 'none'):
        raise ValueError('Unsupported acceptance policy')
    if explicit_profile is not None:
        if selection == 'none':
            raise ValueError('--acceptance-profile cannot be combined with --acceptance-policy none')
        return 'custom'
    return selection or 'default'
