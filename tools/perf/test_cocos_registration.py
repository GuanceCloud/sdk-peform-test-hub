"""Synthetic registration fixtures live only in temporary directories; no devices."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'cocos/tools'))
import plan_matrix as planner
import register_result as registration
from generate_matrix_report import collect_inputs, render, summarize
from test_measurement_contract import CONTRACT


class CocosRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        matrix, files = planner.build_plan(planner.bounded_json(planner.DEFAULT), platforms=('ios',), repetitions=3)
        self.manifest = planner.write_plan(self.root / 'plan', matrix, files)
        self.cases = matrix['cases']
        self.gate = {'status': 'verified', 'evidence_digest': 'a' * 64}
        self.audit = self.root / 'ios-acceptance.json'
        self.audit.write_text('{}')  # Real verification must reject this file.

    def tearDown(self):
        self.temporary.cleanup()

    def fixture(self, index, cpu=None):
        case = self.cases[index]
        p = json.loads((self.manifest.parent / case['profile']).read_bytes())
        identifier = f'synthetic-{index}'
        directory = self.root / identifier; directory.mkdir()
        requested = copy.deepcopy(p); requested.update(configuration_only=False, replay_enabled=case['replay_enabled'])
        effective = copy.deepcopy(p['sdk_config'])
        if not case['replay_enabled']: effective.pop('replay')
        if case['scenario'] == 'baseline': effective = {'sdk_initialized': False}
        run = {'run_id': identifier, 'platform': 'cocos', 'native_platform': 'ios',
               'measurement_contract': copy.deepcopy(CONTRACT), 'build_identity': 'synthetic-build',
               'matrix_case_id': case['matrix_case_id'], 'baseline_case_id': case.get('baseline_case_id'),
               'scenario': case['scenario'], 'ios_gate_evidence_digest': self.gate['evidence_digest'],
               'sdk_versions': p['dependencies'], 'sdk_version': '0.1.0-alpha.7', 'session_replay_version': '0.1.0-alpha.7',
               'creator_version': '3.8.8', 'build_type': 'release', 'device': {'model': 'SYNTHETIC_TEST_ONLY', 'simulator': False},
               'cache_isolation': 'fresh_install', 'environment': {'thermal_state': 0, 'low_power_mode': False},
               'requested_config': requested, 'effective_config': {'sdk': effective, 'engine': p['engine']}, 'engine': p['engine'],
               'http_workload_id': 'synthetic-controlled', 'config': {'duration_seconds': 60, 'rate_per_second': 20, 'thread_count': 1,
                    'enable_log': True, 'enable_rum': True, 'enable_trace': True, 'enable_session_replay': case['replay_enabled']}}
        run['config'].update(producer_count=8, max_inflight_samples=256)
        run['measurement_contract'].update(collector_version='cocos-p1-v2',
            scheduler='cocos_js_logical_lanes_bounded_no_extra_wait_v1', workload_revision='cocos-async-scenes-v2',
            execution_model='single_engine_thread_logical_lanes_async_http', producer_count=8, max_inflight_samples=256,
            http_fixture='synthetic-controlled')
        (directory / 'run.json').write_text(json.dumps(run))
        (directory / 'summary.json').write_text(json.dumps({'run_id': identifier, 'status': 'completed'}))
        cpu = (10, 12, 15)[index % 3] if cpu is None else cpu
        rows = {'stress': [dict(run_id=identifier, scenario=case['scenario'], phase='complete', value=1200, duration_ms=60000,
                    sample_target_count=1200, sample_attempted_count=1200, sample_completed_count=1200, sample_failed_count=0,
                    sample_not_started_count=0, sample_backpressure_count=0, sample_inflight_count=0, sample_inflight_peak=4)],
                'compatibility': [], 'resource_samples': [dict(run_id=identifier, phase='measured', sample_interval_ms=1000,
                   cpu_process_pct_total=cpu, memory_phys_footprint_bytes=1048576) for _ in range(60)],
                'frame_samples': [dict(run_id=identifier, phase='measured', source='synthetic-test', frame_count=3600,
                   foreground_duration_ms=60000, frame_times_ms=[1000/60]*3600)]}
        for name, data in rows.items():
            (directory / (name + '.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in data))
        return directory

    def attach(self, index, directory):
        # Only the audit service is mocked. All actual registration/raw parsing runs.
        with patch.object(registration, 'verify', return_value=self.gate):
            return registration.register(self.manifest, self.cases[index]['matrix_case_id'], directory, self.audit)

    def test_registration_connects_both_controls_without_modifying_raw_runs(self):
        for index in range(9):
            path = self.fixture(index)
            hashes = registration.fingerprint(path)
            self.attach(index, path)
            self.assertEqual(registration.fingerprint(path), hashes)
        paths, links, planned = collect_inputs([], [self.manifest])
        self.assertFalse(planned)
        self.assertEqual(links['synthetic-2'], {'baseline_run_id': 'synthetic-0', 'replay_control_run_id': 'synthetic-1'})
        report = summarize(paths, links)
        replay = next(group for group in report['groups'] if group['conditions']['replay_enabled'])
        self.assertEqual(replay['paired_deltas']['cpu_process_pct_total_delta']['median'], 5)
        self.assertEqual(replay['replay_paired_deltas']['cpu_process_pct_total_delta']['median'], 3)
        self.assertEqual(replay['independent_replay_controls'], 3)
        self.assertIn('Replay increment relative', render(report))
        self.assertIsNone(report['recommendation'])
        before = self.manifest.read_bytes()
        self.attach(8, self.root / 'synthetic-8')
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_async_registration_rejects_legacy_scheduler_and_nonconserving_counts(self):
        path = self.fixture(0)
        original = json.loads((path/'run.json').read_text())
        for key,value in [('scheduler','legacy_platform_specific'),('producer_count',3),('http_fixture','another')]:
            run=copy.deepcopy(original); run['measurement_contract'][key]=value
            (path/'run.json').write_text(json.dumps(run))
            with self.assertRaisesRegex(ValueError,'measurement identity'): self.attach(0,path)
        (path/'run.json').write_text(json.dumps(original))
        row=json.loads((path/'stress.jsonl').read_text()); row['sample_completed_count']=1199
        (path/'stress.jsonl').write_text(json.dumps(row)+'\n')
        with self.assertRaisesRegex(ValueError,'conserve'): self.attach(0,path)

    def test_pending_real_ios_audit_cannot_be_replaced_by_a_status_file(self):
        path = self.fixture(0)
        before = self.manifest.read_bytes()
        with self.assertRaisesRegex(ValueError, 'acceptance remains pending'):
            registration.register(self.manifest, self.cases[0]['matrix_case_id'], path, self.audit)
        self.assertEqual(self.manifest.read_bytes(), before)

    def test_reference_must_be_registered_and_unchanged(self):
        baseline, sdk = self.fixture(0), self.fixture(1)
        before = self.manifest.read_bytes()
        with self.assertRaisesRegex(ValueError, 'reference run first'):
            self.attach(1, sdk)
        self.assertEqual(self.manifest.read_bytes(), before)
        self.attach(0, baseline)
        (baseline / 'resource_samples.jsonl').write_text((baseline / 'resource_samples.jsonl').read_text().replace('10,', '11,'))
        with self.assertRaisesRegex(ValueError, 'artifacts have changed'):
            self.attach(1, sdk)

    def test_wrong_platform_config_gate_and_incomplete_measurement_are_rejected(self):
        baseline = self.fixture(0)
        original = json.loads((baseline / 'run.json').read_text())
        edits = [lambda r: r['device'].update(simulator=True), lambda r: r.update(ios_gate_evidence_digest='b'*64),
                 lambda r: r['requested_config']['engine'].update(target_fps=30), lambda r: r.update(matrix_case_id='wrong'),
                 lambda r: r['effective_config']['sdk'].update(sdk_initialized=True),
                 lambda r: r.update(evidence_kind='synthetic_report_fixture')]
        before = self.manifest.read_bytes()
        for edit in edits:
            changed = copy.deepcopy(original); edit(changed)
            (baseline / 'run.json').write_text(json.dumps(changed))
            with self.assertRaises(ValueError): self.attach(0, baseline)
            self.assertEqual(self.manifest.read_bytes(), before)
        (baseline / 'run.json').write_text(json.dumps(original))
        (baseline / 'frame_samples.jsonl').write_text('')
        with self.assertRaisesRegex(ValueError, '90% measured coverage'): self.attach(0, baseline)

    def test_replay_comparison_rejects_different_sdk_effective_switch_or_control(self):
        from generate_report import comparison, load_run
        baseline, sdk, replay = [self.fixture(i) for i in range(3)]
        data, control = load_run(replay), load_run(sdk)
        self.assertTrue(comparison(data, control, 'replay_increment')['eligible'])
        self.assertFalse(comparison(data, load_run(baseline), 'replay_increment')['eligible'])
        for edit in [lambda r: r['effective_config']['sdk'].update(replay={'captureFps': 1}),
                     lambda r: r['requested_config']['sdk_config']['logger'].update(sampleRate=.5),
                     lambda r: r.update(sdk_version='different'),
                     lambda r: r.update(baseline_case_id='another-repeat'),
                     lambda r: r['environment'].update(low_power_mode=True)]:
            changed = copy.deepcopy(control); edit(changed['run'])
            self.assertFalse(comparison(data, changed, 'replay_increment')['eligible'])

    def test_synthetic_metadata_never_receives_physical_report_classification(self):
        path = self.fixture(0)
        source = path / 'run.json'; run = json.loads(source.read_text())
        run['evidence_kind'] = 'synthetic_report_fixture'; source.write_text(json.dumps(run))
        report = summarize([path])
        self.assertEqual(report['groups'][0]['status'], 'synthetic_only')
        self.assertIn('Synthetic report fixtures only', render(report))

    def test_conflicting_replay_links_are_rejected(self):
        path = self.fixture(2)
        first, second = self.root / 'one.json', self.root / 'two.json'
        for p, control in ((first, 'control-1'), (second, 'control-2')):
            p.write_text(json.dumps({'cases': [{'run_dir': str(path), 'replay_control_run_id': control}]}))
        with self.assertRaisesRegex(ValueError, 'conflicting Replay control'):
            collect_inputs([], [first, second])

    def test_missing_control_is_visible_as_a_replay_pair_exclusion(self):
        path = self.fixture(2)
        report = summarize([path])
        self.assertFalse(report['runs'][0]['replay_pair']['eligible'])
        self.assertIn('Replay pair excluded', render(report))
        self.assertIn('Linked valid no-Replay control not supplied', render(report))

    def test_report_excludes_registered_artifacts_that_changed_later(self):
        path = self.fixture(0); self.attach(0, path)
        summary = path / 'summary.json'
        summary.write_text(summary.read_text() + ' ')
        paths, links, excluded = collect_inputs([], [self.manifest])
        self.assertEqual(paths, [])
        self.assertTrue(any('Registered raw artifact changed' in row['reason'] for row in excluded))

    @unittest.skipUnless(importlib.util.find_spec('docx'), 'python-docx unavailable')
    def test_word_keeps_sdk_total_and_replay_increment_separate(self):
        from docx import Document
        from generate_word_report import build_analysis, render_docx
        for index in range(3): self.attach(index, self.fixture(index))
        paths, links, planned = collect_inputs([], [self.manifest])
        output = self.root / 'result.docx'
        render_docx(build_analysis(paths, links, planned), output, 'zh')
        text = '\n'.join(p.text for p in Document(output).paragraphs)
        self.assertLess(text.index('SDK 关闭基线差异'), text.index('Replay 相对无录制 SDK 的增量'))
        self.assertIn('Replay 分析配对：1；独立无 Replay 对照：1；', text)
        self.assertIn('已验证执行、测量与整轮上传的严格配对：0', text)


if __name__ == '__main__':
    unittest.main()
