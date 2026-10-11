"""Boundary checks for the cross-platform profile contract."""
import copy
import json
from pathlib import Path
import unittest

from validate_configs import validate, validate_replay

ROOT = Path(__file__).resolve().parents[2]


class ProfileContractTests(unittest.TestCase):
    def setUp(self):
        self.ios = json.loads((ROOT / 'ios/configs/native-default.json').read_text())
        self.cocos = json.loads((ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json').read_text())

    def test_checked_in_profiles(self):
        validate(self.ios)
        validate(self.cocos)

    def test_cocos_execution_baseline_and_identity(self):
        self.cocos['execution'] = dict(scenario='baseline', replay_enabled=False,
                                       baseline_rate_per_second=80, matrix_case_id='medium-base-1')
        validate(self.cocos)
        for patch in ({'replay_enabled': True}, {'baseline_case_id': 'another'},
                      {'matrix_case_id': 123}, {'baseline_rate_per_second': 0}):
            invalid = copy.deepcopy(self.cocos)
            invalid['execution'].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate(invalid)
        for value in (None, False, [], 'baseline'):
            invalid = copy.deepcopy(self.cocos)
            invalid['execution'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate(invalid)

    def test_sampling_units_cannot_be_swapped(self):
        self.cocos['sdk_config']['logger']['sampleRate'] = 100
        with self.assertRaises(ValueError):
            validate(self.cocos)
        self.ios['sdk_config']['FTLoggerConfig']['sampleRate'] = 0.5
        with self.assertRaises(ValueError):
            validate(self.ios)

    def test_render_fps_is_not_capture_fps(self):
        for invalid in (0, 6, 60, 1.5, True):
            with self.subTest(invalid=invalid):
                self.cocos['sdk_config']['replay']['captureFps'] = invalid
                with self.assertRaises(ValueError):
                    validate(self.cocos)

    def test_every_preset_replaces_dimension_and_byte_limit(self):
        presets = json.loads((ROOT / 'cocos/configs/replay-presets.json').read_text())
        self.assertEqual(set(presets), {'low', 'medium', 'high'})
        for name, (dimension, byte_limit) in {
            'low': (480, 20480), 'medium': (720, 40960), 'high': (960, 81920)
        }.items():
            replay = copy.deepcopy(self.cocos['sdk_config']['replay'])
            replay.update(presets[name])
            validate_replay(replay)
            self.assertEqual(replay['maxImageDimension'], dimension)
            self.assertEqual(replay['imagePolicy'], {'quality': name, 'maxFrameBytes': byte_limit})

    def test_package_versions_must_match_and_be_exact(self):
        for version in ('0.1.0-alpha.6', '^0.1.0-alpha.7', 'latest'):
            self.cocos['dependencies']['@cloudcare/cocos-session-replay'] = version
            with self.assertRaises(ValueError):
                validate(self.cocos)

    def test_native_tuning_cannot_be_injected_into_standalone(self):
        self.cocos['sdk_config']['sdk']['syncPageSize'] = 50
        with self.assertRaises(ValueError):
            validate(self.cocos)

    def test_android_minimum_page_size_is_not_valid_on_ios(self):
        self.ios['sdk_config']['FTSDKConfig']['syncPageSize'] = 1
        with self.assertRaises(ValueError):
            validate(self.ios)

    def test_legacy_minute_quota_is_rejected(self):
        self.cocos['sdk_config']['replay']['maxBytesPerMinute'] = 1048576
        with self.assertRaises(ValueError):
            validate(self.cocos)

    def test_replay_requires_rum(self):
        self.ios['modules']['rum'] = False
        with self.assertRaises(ValueError):
            validate(self.ios)
        self.cocos['sdk_config']['rum']['sampleRate'] = 0
        with self.assertRaises(ValueError):
            validate(self.cocos)

    def test_ios_native_cache_boundaries_and_privacy_choices(self):
        for group, key, invalid in [('FTSDKConfig', 'dbCacheLimit', 20*1024*1024),
                                    ('FTLoggerConfig', 'logCacheLimitCount', 999),
                                    ('FTRumConfig', 'rumCacheLimitCount', 1000)]:
            profile = copy.deepcopy(self.ios)
            profile['sdk_config'][group][key] = invalid
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(profile)
        replay = self.ios['sdk_config']['FTSessionReplayConfig']
        replay['touchPrivacy'] = 'FTTouchPrivacyLevelShow'
        replay['imagePrivacy'] = 'FTImagePrivacyLevelMaskNone'
        replay['textAndInputPrivacy'] = 'FTTextAndInputPrivacyLevelMaskSensitiveInputs'
        validate(self.ios)
        replay['imagePrivacy'] = 'invented'
        with self.assertRaises(ValueError):
            validate(self.ios)


if __name__ == '__main__':
    unittest.main()
