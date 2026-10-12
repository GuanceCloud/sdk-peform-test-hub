"""Scripted Cocos profiles, controlled bytes and shared budget assessment."""
import http.client
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from default_acceptance import metric_definition
from generate_matrix_report import workload_target
from http_fixture import workload_fixture
from portable_report_core import workload_throughput
from profile_contract import ROOT, resolve_profile
from test_profile_contract import arguments
from validate_configs import validate


class CocosGameplayScriptTests(unittest.TestCase):
    def test_shared_runner_defaults_match_bundled_scripted_workload(self):
        for platform in ('ios', 'android'):
            host, evidence = resolve_profile(arguments('cocos', platform=platform))
            bundled = json.loads((ROOT / 'cocos/creator3/assets/resources/perf-profile.json').read_text())
            self.assertEqual(host['scenario_workload'], bundled['scenario_workload'])
            self.assertEqual(host['engine'], bundled['engine'])
            for key in ('duration_seconds', 'warmup_seconds', 'light_rate_per_second', 'medium_rate_per_second'):
                self.assertEqual(host['workload'][key], bundled['workload'][key])
                self.assertEqual(evidence['config_sources'][f'workload.{key}'], 'project_default')
            self.assertEqual(evidence['resolved_config']['workload']['baseline_rate_per_second'], 1)

    def test_retained_legacy_snapshot_keeps_its_original_workload(self):
        path = ROOT / 'tools/perf/fixtures/cocos-legacy-profile.json'
        args = arguments('cocos', ['--profile', str(path), '--scenario', 'baseline'])
        host, _ = resolve_profile(args)
        self.assertEqual(host['scenario_workload']['kind'], 'legacy')
        self.assertEqual(host['engine']['scene'], 'moving_2d')
        self.assertEqual(host['workload']['medium_rate_per_second'], 80)
        self.assertEqual(host['workload']['warmup_seconds'], 10)
        self.assertEqual(args.baseline_rate, 20)
        self.assertEqual(host['engine']['node_lifecycle'], 'none')

    def test_retained_scripted_profiles_do_not_inherit_new_lifecycle_work(self):
        profile = json.loads((ROOT / 'cocos/configs/gameplay-scripted-creator3.json').read_text())
        del profile['engine']['node_lifecycle']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'retained.json'
            for value in (profile, dict(schema_version=2, extensions={'cocos': {
                    'engine': profile['engine'], 'scenario_workload': profile['scenario_workload']}})):
                path.write_text(json.dumps(value))
                host, evidence = resolve_profile(arguments('cocos', ['--profile', str(path)]))
                self.assertEqual(host['engine']['node_lifecycle'], 'none')
                self.assertEqual(evidence['config_sources']['extensions.cocos.engine.node_lifecycle'],
                                 'retained_scene_default')

    def test_node_lifecycle_defaults_and_validation_match_both_creators_and_os_targets(self):
        for version in (2, 3):
            path = ROOT / f'cocos/configs/gameplay-scripted-creator{version}.json'
            for platform in ('ios', 'android'):
                host, _ = resolve_profile(arguments('cocos', ['--profile', str(path)], platform=platform))
                self.assertEqual(host['engine']['node_lifecycle'], 'supply_wave_v1')
                for preset in ('unknown', None, 4):
                    invalid = json.loads(path.read_text()); invalid['engine']['node_lifecycle'] = preset
                    with self.assertRaises(ValueError): validate(invalid)
                invalid = json.loads(path.read_text()); invalid['scenario_workload']['kind'] = 'legacy'
                with self.assertRaises(ValueError): validate(invalid)

    def test_defaults_reject_old_warmup_and_matrix_before_device_work(self):
        for options in (['--warmup-seconds', '10'], ['--mode', 'matrix', '--plan-only']):
            with self.subTest(options=options), self.assertRaises(ValueError):
                resolve_profile(arguments('cocos', options))

    def test_both_creators_resolve_on_both_operating_systems(self):
        for version in (2, 3):
            path = ROOT / f'cocos/configs/gameplay-scripted-creator{version}.json'
            for platform in ('ios', 'android'):
                args = arguments('cocos', ['--profile', str(path), '--scenario', 'baseline'], platform=platform)
                host, evidence = resolve_profile(args)
                validate(host)
                self.assertEqual(host['scenario_workload']['kind'], 'gameplay_scripted_v1')
                self.assertEqual(args.baseline_rate, 1)
                self.assertEqual(host['creator_version'], '2.4.9' if version == 2 else '3.8.8')
                self.assertEqual(evidence['resolved_config']['workload']['medium_rate_per_second'], 50)

    def test_invalid_requests_fail_before_device_work(self):
        path = ROOT / 'cocos/configs/gameplay-scripted-creator3.json'
        for options in (['--light-rate', '1'], ['--duration-seconds', '61'], ['--warmup-seconds', '10'],
                        ['--scenario', 'baseline', '--baseline-rate', '20'], ['--mode', 'matrix', '--plan-only']):
            with self.subTest(options=options), self.assertRaises(ValueError):
                resolve_profile(arguments('cocos', ['--profile', str(path), *options]))
        profile = json.loads(path.read_text()); profile['engine']['scene'] = 'moving_2d'
        with self.assertRaises(ValueError): validate(profile)

    def test_fixture_returns_exact_ascii_bytes_and_rejects_image_requests(self):
        with tempfile.TemporaryDirectory() as tmp, workload_fixture(Path(tmp) / 'http.jsonl', 'gameplay_scripted_v1') as env:
            url = urlsplit(env['FT_PERF_HTTP_URL']); client = http.client.HTTPConnection(url.hostname, url.port, timeout=3)
            client.request('GET', '/workload?game_op=state_sync'); response=client.getresponse()
            self.assertEqual(response.status,200); self.assertEqual(response.read(),b'x'*4096)
            client.request('GET', '/workload?image=0'); response=client.getresponse()
            self.assertEqual(response.status,400); response.read(); client.close()

    def test_shared_report_uses_script_budget_instead_of_light_selector(self):
        counts=dict(steps=30, logs=23, actions=13, errors=0, views=2, http=30, moves=6, fires=5, rounds=2)
        event=dict(workload_revision='cocos-gameplay-scripted-v1',load_basis='scripted_budget_v1',duration_ms=60000,
                   planned_duration_ms=60000,sample_target_count=30,sample_completed_count=30,
                   workload_budgets={key:dict(planned=value,completed=value) for key,value in counts.items()})
        result=workload_throughput({'light':dict(target_rate_per_second=1,event=event)})['light']
        self.assertEqual(result['target_rate_per_second'],.5); self.assertEqual(result['throughput_ratio'],1)
        event['workload_budgets']['views']['completed']=1
        self.assertEqual(workload_throughput({'light':dict(target_rate_per_second=1,event=event)})['light']['throughput_ratio'],.5)
        condition=dict(workload_definition=dict(implementation_id='cocos-gameplay-scripted-v1',planned_sample_count=30,planned_duration_ms=60000))
        self.assertEqual(workload_target(condition),.5)
        self.assertEqual(metric_definition('throughput_ratio',condition)['version'],'scripted-budget-1')
