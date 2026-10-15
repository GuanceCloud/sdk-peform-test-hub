"""Cocos report regression fixtures are synthetic and never device evidence."""
import copy
import importlib.util
import json
import re
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from generate_report import generate, load_run, summarize_resources
from generate_matrix_report import summarize, render
from report_details import cocos_scene_statistics, cocos_pool_availability, POOL_METRICS
from test_report_details import write_fixture
from measurement_contract import pairing_reasons

class CocosReportTests(unittest.TestCase):
    def test_business_admission_and_game_budgets_share_html_word_metrics(self):
        from report_details import browsing_budget_table, workload_budget_keys, ADMISSION_COLUMNS, extra_metrics
        from generate_word_report import metric_info
        event = dict(sample_expired_count=1, sample_backpressure_count=123,
                     business_late_count=1, business_expired_count=0, business_backpressure_count=0,
                     business_delay_max_ms=300, pressure_backpressure_count=123,
                     workload_budgets={key: dict(planned=planned, completed=completed)
                         for key, planned, completed in [('steps',9000,8877),('moves',18,17),('fires',15,15),('rounds',6,6)]})
        metrics = extra_metrics(event, {}, [], 'cocos')
        metrics.update(label='C1', completed_throughput_ratio=.9861, budget_completion_ratio=17/18, throughput_ratio=17/18)
        markup = browsing_budget_table([metrics])
        self.assertIn('Scripted gameplay budgets',markup)
        for key in ('moves','fires','rounds'):
            self.assertIn(key,workload_budget_keys([metrics]))
            self.assertRegex(markup, r'<td[^>]*>'+key+r'</td>')
            self.assertNotEqual(metric_info('budget_'+key+'_completed','zh')[0],'budget_'+key+'_completed')
        self.assertIn('98.61',markup)
        self.assertIn('94.44',markup)
        self.assertIn('Expired input slots',markup)
        for key, label, _ in ADMISSION_COLUMNS:
            if key in event:
                self.assertEqual(metrics[key],event[key])
                self.assertNotEqual(metric_info(key,'zh')[0],key)

    def test_pool_availability_requires_recorded_scope_and_preserves_zero(self):
        identity = {'engine': {'scene': 'moving_2d', 'pool_activity_scope': 'not_applicable'}}
        self.assertEqual(cocos_pool_availability(identity, {})['status'], 'not_applicable')
        self.assertEqual(cocos_pool_availability({'applied_config': identity}, {})['status'], 'not_applicable')
        self.assertEqual(cocos_pool_availability({'engine': {'scene': 'moving_2d'}}, {})['status'], 'unavailable')
        self.assertEqual(cocos_pool_availability({'requested_engine': identity['engine']}, {})['status'], 'unavailable')
        conflicting = {**identity, 'applied_config': {'engine': {'pool_activity_scope': 'projectile_and_hit_effect_slots'}}}
        self.assertEqual(cocos_pool_availability(conflicting, {})['status'], 'unavailable')
        for values in ({POOL_METRICS[0]: 0}, {POOL_METRICS[0]: {'median': 0}}):
            self.assertEqual(cocos_pool_availability(identity, values)['status'], 'observed')

    def test_pool_empty_and_mixed_charts_explain_each_case_without_inventing_data(self):
        from cocos_report_presentation import frame_specs, render_specs, frame_comparison_timelines
        def group(scope=None, values=None):
            return {'conditions': {'engine': {'pool_activity_scope': scope}},
                    'metrics': {key: {'median': value} for key, value in (values or {}).items()}}
        selected = [group('not_applicable'), group()]
        panel = {'selected': selected, 'labels': ['C1 baseline', 'C2 sdk_medium']}
        def pool_chart():
            return render_specs([spec for spec in frame_specs(panel) if spec['title'] == 'Scene Pool Activity'])
        missing = pool_chart()
        self.assertNotIn('<svg', missing)
        self.assertIn('Not applicable:', missing)
        self.assertIn('N/A: no measured pool counters', missing)
        selected.append(group('projectile_and_hit_effect_slots', dict.fromkeys(POOL_METRICS, 0)))
        panel['labels'].append('C3 sdk_medium')
        original = copy.deepcopy(panel)
        mixed = pool_chart()
        chart = ET.fromstring(re.search(r'<svg.*?</svg>', mixed, re.S)[0])
        bars = [node for node in chart.findall('rect') if 'data-case' in node.attrib]
        self.assertEqual(len(bars), 3)
        self.assertEqual({node.attrib['data-case'] for node in bars}, {'C3 sdk_medium'})
        self.assertIn('Not applicable:', mixed)
        self.assertIn('N/A: no measured pool counters', mixed)
        self.assertEqual(panel, original)
        runs = [(label, {'run': {'run_id': label, **item['conditions']}, 'frame_samples': []})
                for label, item in zip(panel['labels'][:2], selected[:2])]
        timeline = frame_comparison_timelines(runs)
        pool = timeline.split('<h4>Scene Pool Activity</h4>')[1].split('</div>')[0]
        self.assertNotIn('<svg', pool)
        self.assertIn('Not applicable:', pool)
        self.assertIn('N/A: no measured pool counters', pool)

    def test_pool_availability_matches_single_matrix_and_word_reports(self):
        from generate_word_report import render_docx, reason_text
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = write_fixture(root, 'no-pools')
            run_path = directory / 'run.json'
            run = json.loads(run_path.read_text())
            run.update(platform='cocos', engine={'scene': 'moving_2d', 'pool_activity_scope': 'not_applicable'})
            run_path.write_text(json.dumps(run))
            (directory / 'frame_samples.jsonl').write_text(json.dumps({
                'run_id': run['run_id'], 'phase': 'measured', 'elapsed_ms': 1000,
                'frame_count': 60, 'foreground_duration_ms': 1000, 'slow_frame_count': 0}) + '\n')
            raw = {path.name: path.read_bytes() for path in directory.iterdir()}
            result = summarize([directory])
            original = copy.deepcopy(result)
            reason = cocos_pool_availability(run, {})['reason']
            for lang in ('en', 'zh'):
                expected = reason_text(reason, lang)
                markup = render(result, [directory], lang=lang)
                self.assertIn(expected, markup)
                generate(directory, lang=lang)
                self.assertIn(expected, (directory / 'report.html').read_text())
                if importlib.util.find_spec('docx'):
                    from docx import Document
                    output = root / (lang + '.docx')
                    render_docx(result, output, lang)
                    self.assertIn(expected, [p.text for p in Document(output).paragraphs])
            self.assertEqual(result, original)
            self.assertTrue(all(result['groups'][0]['metrics'][key]['median'] is None for key in POOL_METRICS))
            self.assertEqual(raw, {name: (directory / name).read_bytes() for name in raw})

    def test_scene_evidence_matches_chart_order_and_case_values(self):
        from test_svg_charts import large_panels
        # Distinct values expose a row/label swap that equal real pool counts
        # would hide. IDs retain input order; eligible pairs change adjacency.
        with tempfile.TemporaryDirectory() as temporary:
            paths = []
            for index, (scenario, rate, replay) in enumerate([
                    ('baseline', 3, False), ('baseline', 50, False),
                    ('sdk_light', 3, True), ('sdk_light', 3, False),
                    ('sdk_medium', 50, True)], 1):
                directory = write_fixture(Path(temporary), f'scene-{index}', scenario, rate)
                run_path = directory / 'run.json'
                run = json.loads(run_path.read_text())
                run.update(platform='cocos', replay_enabled=replay)
                run['config']['enable_session_replay'] = replay
                run_path.write_text(json.dumps(run))
                frame = dict(run_id=run['run_id'], phase='measured', frame_count=60,
                             foreground_duration_ms=1000, slow_frame_count=0,
                             active_nodes=100 + index, created_nodes=index,
                             destroyed_nodes=index + 10, pool_acquire_count=200 + index,
                             pool_release_count=300 + index, pool_miss_count=0)
                (directory / 'frame_samples.jsonl').write_text(json.dumps(frame) + '\n')
                paths.append(directory)
            result = summarize(paths)
            for row in result['runs']:
                identifier = row['run_id']
                if identifier in ('scene-3', 'scene-4', 'scene-5'):
                    row['pair'].update(eligible=True, baseline_run_id=
                                       'scene-2' if identifier == 'scene-5' else 'scene-1')
            original = copy.deepcopy(result)
            markup = render(result, paths)
            scene = markup.split('<h3>Cocos Scene Evidence</h3>', 1)[1].split('</table>', 1)[0]
            rows = [re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S)
                    for row in re.findall(r'<tr>(.*?)</tr>', scene, re.S)]
            rows = [row for row in rows if row]
            expected = ['C1 baseline', 'C3 sdk_light', 'C4 sdk_light', 'C2 baseline', 'C5 sdk_medium']
            self.assertEqual([row[0] for row in rows], expected)
            for title, columns in [('Scene Node Activity', [('Active nodes peak', 1), ('Nodes created', 2), ('Nodes destroyed', 3)]),
                                   ('Scene Pool Activity', [('Pool acquisitions', 5), ('Pool returns', 6), ('Pool misses', 7)])]:
                charts = [ET.fromstring(svg) for svg in re.findall(r'<svg.*?</svg>', large_panels(markup), re.S)
                          if ET.fromstring(svg).attrib.get('aria-label') == title]
                bars = [rect for chart in charts for rect in chart.findall('rect') if 'data-case' in rect.attrib]
                self.assertEqual(list(dict.fromkeys(rect.attrib['data-case'] for rect in bars)), expected)
                for row in rows:
                    for series, column in columns:
                        rect = next(rect for rect in bars if rect.attrib['data-case'] == row[0]
                                    and rect.attrib['data-series'] == series)
                        value = float(re.sub('<[^>]*>', '', row[column].split('<small', 1)[0]).replace(',', '').strip())
                        self.assertIn(f': {value:.2f}', rect.find('title').text)
            replay = markup.split('<h3>Replay capture outcomes</h3>', 1)[1].split('</table>', 1)[0]
            replay_cases = re.findall(r'<tr><td\b[^>]*>(C\d+ [^<]+)</td>', replay)
            self.assertEqual(replay_cases, expected)
            self.assertEqual(result, original)

    def test_pool_reuse_is_measured_only_and_missing_is_not_zero(self):
        from cocos_report_presentation import frame_specs
        from generate_word_report import METRIC_LABELS
        rows = [dict(phase='warmup', pool_acquire_count=999),
                dict(phase='measured', pool_acquire_count=5, pool_release_count=4, pool_miss_count=0),
                dict(phase='measured', pool_acquire_count=3, pool_release_count=4, pool_miss_count=0)]
        result = cocos_scene_statistics(rows)
        self.assertEqual(result['cocos_pool_acquire_count'], 8)
        self.assertEqual(result['cocos_pool_release_count'], 8)
        self.assertEqual(result['cocos_pool_miss_count'], 0)
        self.assertIsNone(cocos_scene_statistics([{'phase': 'measured'}])['cocos_pool_miss_count'])
        specs = frame_specs({'selected': [{'conditions': {}, 'metrics': {k: {'median': v} for k, v in result.items()}}]})
        pool = next(item for item in specs if item['title'] == 'Scene Pool Activity')
        self.assertEqual([series['values'] for series in pool['series']], [[8], [8], [0]])
        for key in ('cocos_pool_acquire_count', 'cocos_pool_release_count', 'cocos_pool_miss_count'):
            self.assertIn(key, METRIC_LABELS)

    def test_ios_cpu_peaks_use_recorded_windows_without_rewriting_cocos_samples(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = write_fixture(Path(temporary), 'cocos-cpu-windows')
            run_path = directory / 'run.json'
            run = json.loads(run_path.read_text())
            run.update(platform='cocos', native_platform='ios')
            run_path.write_text(json.dumps(run))
            rows = [dict(run_id=run['run_id'], phase='measured', elapsed_ms=end,
                         sample_interval_ms=interval, cpu_process_pct_total=cpu,
                         cpu_process_pct_single_core=cpu * 10,
                         memory_phys_footprint_bytes=cpu)
                    for end, interval, cpu in ((10995, 995, 5), (11995, 1000, 10),
                                               (12005, 10, 1000))]
            sample_path = directory / 'resource_samples.jsonl'
            sample_path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            original = sample_path.read_bytes()
            data = load_run(directory)
            resources = summarize_resources(data['resource_samples'])
            cpu = resources['cpu_process_pct_total']
            self.assertEqual(cpu['peak_aggregation'], 'fixed_duration_windows_v1')
            self.assertAlmostEqual(cpu['max'], 14.95)
            self.assertAlmostEqual(cpu['avg'], 24975 / 2005)
            self.assertEqual(cpu['raw_interval_max'], 1000)
            self.assertEqual(cpu['peak_sample_count'], 2)
            self.assertEqual(cpu['peak_incomplete_duration_ms'], 5)
            self.assertAlmostEqual(resources['cpu_process_pct_single_core']['max'], 149.5)
            self.assertEqual(resources['memory_phys_footprint_bytes']['max'], 1000)
            generate(directory)
            single = json.loads((directory / 'report_summary.json').read_text())
            self.assertAlmostEqual(single['resource_statistics']['cpu_process_pct_total']['max'], 14.95)
            matrix = summarize([directory])
            self.assertAlmostEqual(matrix['groups'][0]['metrics']['cpu_process_pct_total_max']['median'], 14.95)
            self.assertEqual(sample_path.read_bytes(), original)
            run['native_platform'] = 'android'
            run_path.write_text(json.dumps(run))
            android = summarize_resources(load_run(directory)['resource_samples'])
            self.assertEqual(android['cpu_process_pct_total']['peak_aggregation'], 'legacy_interval_max')

    def test_timeline_repetitions_survive_fresh_and_preserved_cohort_split(self):
        from generate_matrix_report import comparison_run_sets
        groups = [{'run_ids': ['fresh-r1']}, {'run_ids': ['preserved-r2', 'preserved-r3']},
                  {'run_ids': ['sdk-r1', 'sdk-r2', 'sdk-r3']}]
        evidence = {identifier: {'run': {'run_id': identifier,
                     'matrix_case_id': 'light-' + identifier}} for group in groups for identifier in group['run_ids']}
        original = copy.deepcopy(evidence)
        sets = comparison_run_sets(groups,evidence,['C1 baseline','C2 baseline','C3 sdk_light'])
        self.assertEqual([heading for heading, _ in sets], ['Repetition 1','Repetition 2','Repetition 3'])
        self.assertEqual([[data['run']['run_id'] for _,data in runs] for _,runs in sets],
                         [['fresh-r1','sdk-r1'],['preserved-r2','sdk-r2'],['preserved-r3','sdk-r3']])
        self.assertEqual(evidence,original)

    def test_all_load_baselines_and_replay_configs_share_native_chart_geometry(self):
        from cocos_report_presentation import configuration_panels, frame_specs, render_specs
        from report_presentation import resource_charts
        helper = CocosTripletTests()
        groups = [helper.group('baseline', 20), helper.group('sdk_light', 20),
                  helper.group('sdk_light', 20, True), helper.group('baseline', 80),
                  helper.group('sdk_medium', 80), helper.group('sdk_medium', 80, True)]
        labels = {}
        for index, group in enumerate(groups, 1):
            group['group_id'] = str(index)
            labels[str(index)] = f'C{index} ' + group['conditions']['scenario']
        original = copy.deepcopy(groups)
        panels = configuration_panels(groups, labels)
        self.assertEqual(len(panels), 1)
        self.assertEqual(panels[0]['selected'], groups)
        self.assertEqual(panels[0]['labels'], list(labels.values()))
        rendered = render_specs(frame_specs(panels[0]))
        for label in labels.values():
            self.assertIn(label, rendered)
        self.assertNotIn('min-width:', rendered)
        self.assertIn('data-bar-groups="6"', rendered)
        charts = resource_charts(['C1 baseline', 'C2 sdk_light'],
                    [{'cpu_process_pct_total_max': 10}, {'cpu_process_pct_total_max': 13}],
                    paired_metrics=[{}, {'cpu_process_pct_total_max_delta': -2}],
                    include_peaks=True, native_platform='ios', include_frames=False,
                    baseline_indices=[None, 0])
        self.assertIn('Δ +3.00 pp', charts)
        self.assertNotIn('Render FPS</h4>', charts)
        self.assertEqual(groups, original)

    def test_frame_overlay_uses_each_run_clock_and_preserves_zero_and_gaps(self):
        from cocos_report_presentation import frame_comparison_timelines
        runs = []
        for label, offset in [('C1 baseline', 10000), ('C2 sdk_light', 50000)]:
            rows = [{'phase': 'warmup', 'elapsed_ms': 1, 'active_nodes': 999},
                    {'phase': 'measured', 'elapsed_ms': offset, 'active_nodes': 0},
                    {'phase': 'measured', 'elapsed_ms': offset + 1000, 'active_nodes': None},
                    {'phase': 'measured', 'elapsed_ms': offset + 2000, 'active_nodes': 5}]
            runs.append((label, {'run': {'run_id': label}, 'frame_samples': rows}))
        original = copy.deepcopy(runs)
        rendered = frame_comparison_timelines(runs)
        self.assertIn('Time since first measured frame sample (s)', rendered)
        self.assertIn('C1 baseline · Active nodes', rendered)
        self.assertIn('C2 sdk_light · Active nodes', rendered)
        self.assertNotIn('999', rendered)
        self.assertIn('N/A — no recorded measured frame windows', rendered)
        self.assertEqual(runs, original)

    def test_scene_operation_aggregation_has_no_preset_inference(self):
        self.assertTrue(all(v is None for v in cocos_scene_statistics([]).values()))
        rows=[dict(phase='warmup',created_nodes=999),dict(phase='measured',created_nodes=8,destroyed_nodes=8,
            active_nodes=80,transform_updates=4800,scene_update_duration_count=60,
            scene_update_duration_avg_ns=1e6,scene_update_duration_p99_ns=2e6),
            dict(phase='measured',created_nodes=16,scene_update_duration_count=30,scene_update_duration_avg_ns=4e6,
            scene_update_duration_p99_ns=7e6)]
        stats=cocos_scene_statistics(rows)
        self.assertEqual(stats['cocos_created_nodes'],24)
        self.assertEqual(stats['cocos_scene_update_mean_ms'],2)
        self.assertEqual(stats['cocos_scene_update_window_p99_max_ms'],7)

    def test_failed_cocos_run_preserves_failure_counts_in_single_and_matrix_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=write_fixture(Path(tmp),'failed',scenario='sdk_medium',rate=80)
            file=directory/'run.json'; run=json.loads(file.read_text());run['platform']='cocos';file.write_text(json.dumps(run))
            file=directory/'stress.jsonl'; event=json.loads(file.read_text())
            event.update(sample_target_count=80,sample_attempted_count=80,sample_completed_count=0,sample_failed_count=80,
                sample_inflight_count=0,sample_not_started_count=0,completed_rate_per_second=0,issued_rate_per_second=80,
                http_failure_count=80)
            file.write_text(json.dumps(event)+'\n')
            generate(directory)
            html=(directory/'report.html').read_text()
            self.assertIn('Cocos Scene Evidence',html)
            self.assertIn('Completed sample/s',html)
            result=summarize([directory]);self.assertFalse(result['groups'])
            self.assertEqual(result['excluded'][0]['metrics']['actual_rate_per_second'],0)
            self.assertEqual(result['excluded'][0]['metrics']['sample_failed_count'],80)
            with self.assertRaisesRegex(ValueError, 'No completed runs'):
                render(result)

    def test_cocos_concurrency_and_collector_identity_cannot_mix(self):
        run={'platform':'cocos','measurement_contract':{'version':1,'scheduler':'cocos-js',
            'producer_count':8,'max_inflight_samples':256,'collector_version':'v2','execution_model':'logical','http_fixture':'fixture'}}
        for key in ('producer_count','max_inflight_samples','collector_version','execution_model','http_fixture','scheduler','workload_revision'):
            other=copy.deepcopy(run);other['measurement_contract'][key]='changed'
            self.assertTrue(any(key in reason for reason in pairing_reasons(run,other)))

    def test_business_admission_revisions_cannot_share_a_baseline(self):
        from portable_report_core import strict_pair_prerequisites
        current = {'run': {'workload_definition': {'schema_version': 1, 'implementation_id': 'cocos-gameplay-scripted-v2'}}}
        reference = copy.deepcopy(current)
        pair = {'kind': 'sdk_total', 'current': current, 'reference': reference}
        reason = 'Versioned workload definitions differ'
        self.assertNotIn(reason, strict_pair_prerequisites({'pair': pair})['pair']['reasons'])
        reference['run']['workload_definition']['implementation_id'] = 'cocos-gameplay-scripted-v1'
        self.assertIn(reason, strict_pair_prerequisites({'pair': pair})['pair']['reasons'])

class CocosTripletTests(unittest.TestCase):
    def test_unmeasured_sdk_timing_has_explanation_without_a_fake_axis(self):
        from cocos_report_presentation import scenario_panels, panel_specs, render_specs
        groups=[self.group('baseline',20),self.group('sdk_light',20),self.group('sdk_medium',80)]
        for g in groups:
            g['conditions']['synthetic_fixture']={'sdk_call_duration':'not_modeled'}
        panel=scenario_panels(groups)[0]
        spec=panel_specs(panel,'stress')[3]
        result=render_specs([spec])
        self.assertIn('N/A', result)
        self.assertNotIn('>SDK off</text>',result)
        self.assertNotIn('baseline\\n',result)
        self.assertIn('mock SDK calls do not advance',result)
        self.assertNotIn('moving_2d',result)
        self.assertNotIn('<rect',result)
        self.assertIn('data-bar-groups="2"',result)

    def test_incomplete_triplet_explains_missing_scenarios_on_each_chart(self):
        from cocos_report_presentation import scenario_panels, panel_specs, render_specs
        panel=scenario_panels([self.group('sdk_light',20,scene='node_churn')])[0]
        result=render_specs(panel_specs(panel,'stress'))
        self.assertEqual(result.count('Missing or ambiguous matching runs: baseline, sdk_medium.'),4)
        self.assertEqual(result.count('Missing or ambiguous matching runs: sdk_medium.'),2)
        self.assertNotIn('class="chart-context muted"',result)

    def group(self, scenario, rate, replay=False, scene='moving_2d', native='ios'):
        return {'conditions': {'platform':'cocos','native_platform':native,'scenario':scenario,
            'requested_engine':{'scene':scene,'target_fps':60,'quality':'medium'},
            'effective_config':{'engine':{'scene':scene},'sdk':{'enabled':scenario!='baseline'}},
            'replay_enabled':replay, 'config':{'rate_per_second':rate,'enable_session_replay':replay},
            'workload':{'light_rate_per_second':20,'medium_rate_per_second':80}},
            'metrics': {'actual_rate_per_second':{'median':rate},
                        'memory_phys_footprint_bytes':{'median':1024},
                        'memory_phys_footprint_bytes_max':{'median':1024,'max':2048}},
            'paired_deltas':{},'run_ids':[]}

    def test_three_slots_separate_scene_platform_replay_and_medium_baseline(self):
        from cocos_report_presentation import scenario_panels, panel_specs, render_specs
        groups=[self.group('baseline',20),self.group('baseline',80),self.group('sdk_light',20),
                self.group('sdk_medium',80),self.group('sdk_light',20,True),self.group('sdk_medium',80,True),
                self.group('sdk_light',20,scene='node_churn'),self.group('sdk_light',20,native='android')]
        panels=scenario_panels(groups)
        self.assertEqual(len(panels),4)
        self.assertEqual(panels[0]['identifiers'],['C1','C3','C4'])
        self.assertEqual(panels[1]['identifiers'],['C1','C5','C6'])
        self.assertEqual(panels[2]['identifiers'],[None,'C7',None])
        self.assertEqual(panels[3]['identifiers'],[None,'C8',None])
        spec=panel_specs(panels[0],'stress')[0]
        self.assertEqual(spec['labels'],['C1 baseline','C3 sdk_light','C4 sdk_medium'])
        self.assertEqual(spec['series'][0]['values'],[20,20,80])
        memory=panel_specs(panels[0],'resources')[1]
        self.assertEqual(memory['series'][1]['values'],[1024/1048576]*3)
        network=panel_specs(panels[0],'resources')[2]
        html=render_specs([network])
        for label in ('baseline','sdk_light','sdk_medium','N/A'):
            self.assertIn(label,html)
        self.assertNotIn('<rect',html)
        self.assertIn('1.00 KiB',render_specs([memory]))

    def test_network_chart_formats_each_case_with_adaptive_byte_units(self):
        from cocos_report_presentation import scenario_panels, panel_specs, render_specs
        baseline, sdk = self.group('baseline', 20), self.group('sdk_light', 20)
        baseline['metrics']['network_workload_bytes_per_sec'] = {'median': 512}
        sdk['metrics']['network_workload_bytes_per_sec'] = {'median': 1_000_000}
        panel = scenario_panels([baseline, sdk])[0]
        network = next(spec for spec in panel_specs(panel, 'resources')
                       if spec['title'] == 'Scenario Workload HTTP Network')
        html = render_specs([network])
        self.assertIn('512.00 B/s', html)
        self.assertIn('1.00 MB/s', html)
        self.assertIn('C1 baseline', html)
        self.assertIn('C2 sdk_light', html)

    def test_ambiguous_variant_never_silently_selected(self):
        from cocos_report_presentation import scenario_panels
        a=self.group('sdk_light',20); b=copy.deepcopy(a)
        b['conditions']['effective_config']['sdk']={'changed':True}
        panel=scenario_panels([self.group('baseline',20),a,b])[0]
        self.assertIsNone(panel['selected'][1])

    def test_applied_sdk_evidence_does_not_split_triplets_but_engine_changes_do(self):
        from cocos_report_presentation import scenario_panels, panel_specs
        groups=[self.group('baseline',20),self.group('baseline',80),self.group('sdk_light',20),
                self.group('sdk_medium',80),self.group('sdk_light',20,True),self.group('sdk_medium',80,True)]
        for g in groups:
            c=g['conditions']; initialized=c['scenario']!='baseline'
            c['applied_config']={'schema_version':1,'engine':{'revision':'v2','target_fps':60},
                'sdk_initialized':initialized,'evidence_level':'initialized' if initialized else 'sdk_off',
                'sdk':{'replay':c['replay_enabled']} if initialized else {'sdk_initialized':False}}
        original=copy.deepcopy(groups)
        panels=scenario_panels(groups)
        self.assertEqual([p['identifiers'] for p in panels],[['C1','C3','C4'],['C1','C5','C6']])
        self.assertIn('game quality: medium',panels[0]['title'])
        for p in panels:
            self.assertNotIn('Missing or ambiguous',panel_specs(p,'stress')[4]['note'])
        self.assertEqual(groups,original)
        groups[-1]['conditions']['applied_config']['engine']['revision']='different'
        panels=scenario_panels(groups)
        self.assertEqual(len(panels),3)
        self.assertIsNone(panels[1]['selected'][2])

    def test_uid_rates_are_intervals_not_lifetime_totals(self):
        from cocos_report_presentation import uid_rates
        rows=[dict(phase='warmup',elapsed_ms=1000,sample_interval_ms=1000,network_uid_rx_bytes=1000,network_uid_tx_bytes=2000),
              dict(phase='measured',elapsed_ms=2000,sample_interval_ms=1000,network_uid_rx_bytes=3048,network_uid_tx_bytes=2512),
              dict(phase='measured',elapsed_ms=3000,sample_interval_ms=1000,network_uid_rx_bytes=10),
              dict(phase='measured',elapsed_ms=5000,sample_interval_ms=1000,network_uid_rx_bytes=5010)]
        original=copy.deepcopy(rows); result=uid_rates(rows)
        self.assertIsNone(result[0]['network_uid_rx_bytes_per_sec'])
        self.assertEqual(result[1]['network_uid_rx_bytes_per_sec'],2048)
        self.assertEqual(result[1]['network_uid_tx_bytes_per_sec'],512)
        self.assertIsNone(result[2]['network_uid_rx_bytes_per_sec'])
        self.assertIsNone(result[2]['network_uid_tx_bytes_per_sec'])
        self.assertIsNone(result[3]['network_uid_rx_bytes_per_sec'])
        self.assertEqual(rows,original)

    def test_android_uid_counters_reach_three_scenario_network_chart(self):
        from cocos_report_presentation import scenario_panels, panel_specs
        with tempfile.TemporaryDirectory() as tmp:
            paths=[]
            for name,scenario,rate,multiplier in [('base','baseline',20,1),('light','sdk_light',20,2),('medium','sdk_medium',80,4)]:
                path=write_fixture(Path(tmp),name,scenario= scenario,rate=rate)
                file=path/'run.json'; run=json.loads(file.read_text())
                run.update(platform='cocos',native_platform='android')
                run['requested_config'].update(replay_enabled=False,workload={'light_rate_per_second':20,'medium_rate_per_second':80})
                file.write_text(json.dumps(run))
                rows=[dict(run_id=name,phase='warmup' if ms==0 else 'measured',elapsed_ms=ms,sample_interval_ms=500,
                           network_uid_rx_bytes=100000+ms*multiplier*2,network_uid_tx_bytes=200000+ms*multiplier)
                      for ms in (0,500,1000)]
                (path/'resource_samples.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
                paths.append(path)
            original=(paths[0]/'resource_samples.jsonl').read_bytes()
            summary=summarize(paths); panels=scenario_panels(summary['groups'])
            self.assertEqual(len(panels),1)
            network=panel_specs(panels[0],'resources')[2]
            self.assertEqual(network['title'],'Scenario App UID Network')
            self.assertEqual(network['series'][0]['values'],[3000,6000,12000])
            self.assertEqual(network['series'][1]['values'],[3000,6000,12000])
            self.assertEqual((paths[0]/'resource_samples.jsonl').read_bytes(),original)

class CocosFrameEvidenceTests(unittest.TestCase):
    def test_missing_or_invalid_frame_counts_do_not_imply_smooth_rendering(self):
        from generate_report import summarize_frames
        from cocos_report_presentation import frame_rows
        rows = [dict(phase='warmup', frame_count=900, foreground_duration_ms=1000, slow_frame_count=900),
                dict(phase='measured', frame_count=60, foreground_duration_ms=1000,
                     frame_times_ms=[10, 20, 30]),
                dict(phase='measured', foreground_duration_ms=1000)]
        original = copy.deepcopy(rows)
        result = summarize_frames(rows)
        self.assertEqual(result['render_fps'], 60)
        self.assertEqual(result['foreground_duration_ms'], 1000)
        self.assertIsNone(result['slow_frame_ratio'])
        transformed = frame_rows(rows)
        self.assertIsNone(transformed[0]['render_fps'])
        self.assertIsNone(transformed[0]['frame_time_p99_ms'])
        self.assertIsNone(transformed[1]['slow_frame_ratio_pct'])
        self.assertIsNone(transformed[2]['render_fps'])
        self.assertEqual(transformed[1]['frame_time_p99_ms'], 30)
        self.assertEqual(rows, original)
        for slow in (-1, 61, True):
            rows[1]['slow_frame_count'] = slow
            self.assertIsNone(summarize_frames(rows)['slow_frame_ratio'])
        rows[1]['slow_frame_count'] = 0
        self.assertEqual(summarize_frames(rows)['slow_frame_ratio'], 0)

    def test_frame_timelines_keep_warmup_and_run_boundaries_separate(self):
        from cocos_report_presentation import frame_rows, frame_timeline_grid
        from ios_report_presentation import align_samples
        samples = [dict(phase='warmup', elapsed_ms=1000, sample_interval_ms=1000, frame_count=1, foreground_duration_ms=1000),
                   dict(phase='measured', elapsed_ms=2000, sample_interval_ms=1000, frame_count=60,
                        foreground_duration_ms=1000, slow_frame_count=6, frame_times_ms=[16, 40]),
                   dict(phase='measured', elapsed_ms=3000, sample_interval_ms=1000, frame_count=30,
                        foreground_duration_ms=1000, slow_frame_count=0, frame_times_ms=[33])]
        aligned = align_samples([(name, name, frame_rows(samples)) for name in ('baseline', 'sdk_light')])
        self.assertEqual(len(aligned), 4)
        self.assertEqual([r['elapsed_ms'] for r in aligned], [1000, 2000, 3000, 4000])
        self.assertEqual(aligned[0]['slow_frame_ratio_pct'], 10)
        html = frame_timeline_grid(aligned)
        self.assertIn('Effective target FPS', html)
        self.assertIn('N/A', html)
        # FPS, P99, slow ratio: one polyline for each run, never one bridging runs.
        self.assertEqual(html.count('<polyline'), 6)

    def test_android_single_report_uses_pss_and_frame_timelines(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = write_fixture(Path(tmp), 'cocos-android')
            path = directory / 'run.json'
            run = json.loads(path.read_text()); run.update(platform='cocos', native_platform='android')
            path.write_text(json.dumps(run))
            path = directory / 'resource_samples.jsonl'
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            for row in rows:
                row.pop('memory_phys_footprint_bytes'); row['memory_pss_kb'] = 2048
            path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
            generate(directory)
            html = (directory/'report.html').read_text()
            self.assertIn('2,097,152 bytes (2 MiB)', html)
            self.assertIn('Process CPU / all active cores</h4>', html)
            self.assertIn('Android PSS</h4>', html)
            self.assertNotIn('App UID Network</h4>', html)
            self.assertIn('Cocos Frame and Scene Timelines</h3>', html)
            self.assertIn('Frame Interval Tail</h4>', html)
            self.assertNotIn('Physical footprint</div>', html)

    def test_frame_comparison_preserves_three_slots_and_missing_values(self):
        from cocos_report_presentation import scenario_panels, panel_specs, render_specs
        group = CocosTripletTests().group('sdk_light',20)
        group['metrics'].update(frame_time_p95_ms={'median': 17}, frame_time_p99_ms={'median': 42},
                                slow_frame_ratio={'median': .1})
        specs = panel_specs(scenario_panels([group])[0], 'frames')
        self.assertEqual(specs[1]['series'][0]['values'], [None, 10, None])
        self.assertEqual(specs[0]['series'][1]['values'], [None, 42, None])
        self.assertIn('Missing or ambiguous matching runs: baseline, sdk_medium.', render_specs(specs))

class ReplayPayloadTests(unittest.TestCase):
    def test_payload_rates_and_drain_have_separate_denominators(self):
        from replay_evidence import replay_statistics
        rows = [dict(phase='warmup', image_payload_bytes=999999),
                dict(phase='measured', image_saved_count=2, image_payload_bytes=1048576,
                     segment_payload_bytes=524288, observation_window_ms=30000),
                dict(phase='measured', image_saved_count=0, image_payload_bytes=0,
                     segment_payload_bytes=0, observation_window_ms=30000),
                dict(phase='drain', image_payload_bytes=100, segment_payload_bytes=200,
                     observation_window_ms=3000)]
        stats = replay_statistics(rows)
        self.assertEqual(stats['replay_generated_observed_mib_per_min'], 1.5)
        self.assertEqual(stats['replay_image_payload_bytes'], 1048576)
        self.assertEqual(stats['replay_segment_payload_bytes'], 524288)
        self.assertEqual(stats['replay_drain_image_payload_bytes'], 100)
        self.assertEqual(stats['replay_drain_segment_payload_bytes'], 200)
        self.assertIsNone(stats['replay_image_mib_per_min'])
        self.assertIsNone(stats['replay_upload_bytes'])
        self.assertAlmostEqual(stats['replay_observed_saved_fps'], 2/60)

    def test_missing_or_invalid_payload_does_not_become_zero(self):
        from replay_evidence import replay_statistics
        for value in (None, -1, True, float('nan'), float('inf')):
            stats = replay_statistics([dict(phase='measured', image_payload_bytes=100,
                segment_payload_bytes=value, observation_window_ms=1000)])
            self.assertIsNone(stats['replay_generated_payload_bytes'])
            self.assertIsNone(stats['replay_generated_observed_mib_per_min'])
            self.assertIsNotNone(stats['replay_image_observed_mib_per_min'])
        stats = replay_statistics([dict(phase='measured', image_payload_bytes=0,
            segment_payload_bytes=0, observation_window_ms=1000, image_saved_count=0)])
        self.assertEqual(stats['replay_generated_observed_mib_per_min'], 0)
        self.assertIsNone(replay_statistics([])['replay_generated_observed_mib_per_min'])

    def test_single_and_matrix_reports_expose_same_replay_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_fixture(Path(tmp), 'replay-payload')
            f = path/'run.json'; run=json.loads(f.read_text());run['platform']='cocos';f.write_text(json.dumps(run))
            row=dict(run_id='replay-payload',phase='measured',image_saved_count=2,
                     image_payload_bytes=1048576,segment_payload_bytes=524288,observation_window_ms=60000)
            (path/'replay_samples.jsonl').write_text(json.dumps(row)+'\n')
            single=generate(path); matrix=summarize([path])
            self.assertEqual(single['replay_statistics']['replay_generated_observed_mib_per_min'],1.5)
            self.assertEqual(matrix['groups'][0]['metrics']['replay_generated_observed_mib_per_min']['median'],1.5)
            for html in ((path/'report.html').read_text(),render(matrix,[path])):
                self.assertIn('Replay Payload and Upload Evidence',html)
                self.assertIn('not upload traffic',html)
                self.assertIn('Replay segment bytes',html)
