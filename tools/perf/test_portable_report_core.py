import unittest
import json
import copy
from pathlib import Path
from unittest.mock import patch

from portable_report_core import (weighted_metrics, frame_timings, duration_statistics,
                                  repeated_metrics, paired_deltas,
                                  status_dimensions, report_status, evaluate_acceptance,
                                  workload_validity, workload_throughput,
                                  contract_pair_reasons, strict_pair_prerequisites,
                                  pair_identity_reasons, pair_workload_reasons, pair_context_reasons,
                                  replay_pair_reasons)
from portable_report_core import cpu_timeline


class PortableReportCoreTests(unittest.TestCase):
    def test_cpu_timeline_matches_peak_windows_and_keeps_incomplete_tail_missing(self):
        rows = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': dt,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': value}
                for end, dt, value in ((10995, 995, 5), (11995, 1000, 10), (12005, 10, 1000))]
        original = json.dumps(rows)
        view = cpu_timeline(rows, ['cpu_process_pct_total'])['cpu_process_pct_total']
        stats = weighted_metrics(rows, ['cpu_process_pct_total'])['cpu_process_pct_total']
        self.assertEqual(view['window_origin_ms'], 10000)
        self.assertEqual([point['value'] for point in view['samples']], [5.025, 14.95, None])
        self.assertEqual({key: value for key, value in view.items() if key not in ('samples', 'window_origin_ms')}, stats)
        self.assertEqual(json.dumps(rows), original)

    def test_cpu_timeline_preserves_gaps_and_legacy_timing(self):
        rows = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': 1000,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': value}
                for end, value in ((1000, 1), (2000, None), (3000, 3))]
        view = cpu_timeline(rows, ['cpu_process_pct_total'])['cpu_process_pct_total']
        self.assertEqual([point['value'] for point in view['samples']], [1, None, 3])
        rows = [dict(row) for row in rows]
        for row in rows:
            row.pop('cpu_peak_window_ms')
        view = cpu_timeline(rows, ['cpu_process_pct_total'])['cpu_process_pct_total']
        self.assertEqual(view['peak_aggregation'], 'legacy_interval_max')
        self.assertIsNone(view['window_origin_ms'])
        self.assertEqual([point['value'] for point in view['samples']], [1, None, 3])

    def test_cpu_timeline_does_not_fall_back_on_invalid_recorded_windows(self):
        rows = [{'phase': 'measured', 'elapsed_ms': 500, 'sample_interval_ms': 500,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': 80}]
        view = cpu_timeline(rows, ['cpu_process_pct_total'])['cpu_process_pct_total']
        self.assertEqual([point['value'] for point in view['samples']], [None])
        rows[0]['elapsed_ms'] = None
        view = cpu_timeline(rows, ['cpu_process_pct_total'])['cpu_process_pct_total']
        self.assertEqual(view['samples'], [])
        self.assertEqual(view['peak_aggregation'], 'fixed_duration_windows_v1')

    def test_constant_weighted_byte_counter_is_exact_and_small_changes_survive(self):
        rows = [{'phase': 'measured', 'sample_interval_ms': interval,
                 'disk_sdk_database_bytes': 12951552}
                for interval in (997.331, 1000.773, 1001.119, 2.177) * 15]
        actual = weighted_metrics(rows, ('disk_sdk_database_bytes',))
        self.assertEqual(actual['disk_sdk_database_bytes']['avg'], 12951552)
        rows[-1]['disk_sdk_database_bytes'] += 1
        changed = weighted_metrics(rows, ('disk_sdk_database_bytes',))
        expected = 12951552 + 2.177 / sum(row['sample_interval_ms'] for row in rows)
        self.assertEqual(changed['disk_sdk_database_bytes']['avg'], expected)
        self.assertGreater(changed['disk_sdk_database_bytes']['avg'], 12951552)

    def test_cpu_peaks_integrate_boundary_samples_into_equal_duration_windows(self):
        rows = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': dt,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': value,
                 'cpu_process_pct_single_core': value * 10, 'memory_phys_footprint_bytes': value}
                for end, dt, value in ((10995, 995, 5), (11995, 1000, 10), (12005, 10, 1000))]
        actual = weighted_metrics(rows, ('cpu_process_pct_total', 'cpu_process_pct_single_core',
                                        'memory_phys_footprint_bytes'))
        cpu = actual['cpu_process_pct_total']
        self.assertAlmostEqual(cpu['max'], 14.95)
        self.assertEqual(cpu['raw_interval_max'], 1000)
        self.assertEqual(cpu['peak_window_ms'], 1000)
        self.assertEqual(cpu['peak_sample_count'], 2)
        self.assertEqual(cpu['peak_coverage_ms'], 2000)
        self.assertEqual(cpu['peak_incomplete_duration_ms'], 5)
        self.assertAlmostEqual(cpu['avg'], 24975 / 2005)
        self.assertAlmostEqual(actual['cpu_process_pct_single_core']['max'], 149.5)
        self.assertEqual(actual['memory_phys_footprint_bytes']['max'], 1000)

    def test_cpu_peaks_keep_valid_high_windows_and_do_not_fill_gaps(self):
        rows = [{'phase': 'measured', 'elapsed_ms': end, 'sample_interval_ms': dt,
                 'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': value}
                for end, dt, value in ((1000, 1000, 80), (2000, 1000, None), (3000, 1000, 20),
                                       (3010, 10, 999))]
        cpu = weighted_metrics(rows, ('cpu_process_pct_total',))['cpu_process_pct_total']
        self.assertEqual(cpu['max'], 80)
        self.assertEqual(cpu['peak_sample_count'], 2)
        self.assertEqual(cpu['raw_interval_max'], 999)
        self.assertEqual(cpu['coverage_ms'], 2010)
        rows[-1]['elapsed_ms'] = 3005
        cpu = weighted_metrics(rows, ('cpu_process_pct_total',))['cpu_process_pct_total']
        self.assertIsNone(cpu['max'])
        self.assertIn('Overlapping', cpu['peak_availability_reason'])

    def test_cpu_partial_window_has_no_peak_and_untimed_history_stays_explicit(self):
        row = {'phase': 'measured', 'elapsed_ms': 10, 'sample_interval_ms': 10,
               'cpu_peak_window_ms': 1000, 'cpu_process_pct_total': 70}
        cpu = weighted_metrics([row], ('cpu_process_pct_total',))['cpu_process_pct_total']
        self.assertIsNone(cpu['max'])
        self.assertEqual(cpu['avg'], 70)
        self.assertEqual(cpu['raw_interval_max'], 70)
        self.assertIn('No complete', cpu['peak_availability_reason'])
        del row['cpu_peak_window_ms']
        cpu = weighted_metrics([row], ('cpu_process_pct_total',))['cpu_process_pct_total']
        self.assertEqual(cpu['max'], 70)
        self.assertEqual(cpu['peak_aggregation'], 'legacy_interval_max')

    def test_weighted_resources_preserve_missing_zero_and_phase(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/resource_weighted.json').read_text())
        result = weighted_metrics(fixture['rows'], fixture['keys'])
        for key, expected in fixture['expected'].items():
            for field, value in expected.items():
                self.assertEqual(result[key][field], value)

    def test_frame_windows_use_merged_nearest_rank_quantiles(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/frame_timing.json').read_text())
        result = frame_timings(fixture['cases'])
        for case_id, expected in fixture['expected'].items():
            for field, value in expected.items():
                self.assertEqual(result[case_id][field], value)
        self.assertAlmostEqual(result['merged_windows']['render_fps'], 20000 / 290)
        self.assertEqual(result['missing_intervals']['render_fps'], 0)

    def test_frame_adapter_sends_no_unrelated_metadata(self):
        rows = [{'phase': 'measured', 'frame_times_ms': [16], 'device_serial': 'private-frame-marker',
                 'frame_count': 1, 'foreground_duration_ms': 16}]
        with patch('portable_report_core.invoke', return_value={'run': {}}) as invoke:
            frame_timings({'run': rows})
        self.assertNotIn('private-frame-marker', json.dumps(invoke.call_args.args[0]))

    def test_duration_scope_and_legacy_fallback_use_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/duration_scopes.json').read_text())
        result = duration_statistics(fixture['cases'])
        for case_id, durations in fixture['expected'].items():
            for prefix, expected in durations.items():
                for field, value in expected.items():
                    self.assertEqual(result[case_id][prefix][field], value)

    def test_duration_adapter_sends_no_unrelated_metadata(self):
        event = {'platform': 'ios', 'row': {'sdk_api_duration_p95_ns': 2_000_000,
                 'private_token': 'private-duration-marker'}}
        with patch('portable_report_core.invoke', return_value={'run': {}}) as invoke:
            duration_statistics({'run': event})
        self.assertNotIn('private-duration-marker', json.dumps(invoke.call_args.args[0]))

    def test_booleans_and_negative_values_are_not_numeric_samples(self):
        rows = [{'phase': 'measured', 'sample_interval_ms': 1000, 'value': True},
                {'phase': 'measured', 'sample_interval_ms': 1000, 'value': -1},
                {'phase': 'measured', 'sample_interval_ms': 1000, 'value': 0}]
        self.assertEqual(weighted_metrics(rows, ('value',))['value']['sample_count'], 1)

    def test_repeated_statistics_use_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/repeated_stats.json').read_text())
        self.assertEqual(repeated_metrics(fixture['series']), fixture['expected'])

    def test_paired_differences_use_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/paired_deltas.json').read_text())
        actual = paired_deltas(fixture['pairs'])
        for key, expected in fixture['expected'].items():
            for field, value in expected.items():
                if key == 'near_zero' and field == 'absolute':
                    self.assertAlmostEqual(actual[key][field], value)
                else:
                    self.assertEqual(actual[key][field], value)

    def test_status_dimensions_use_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/status_dimensions.json').read_text())
        actual = status_dimensions(fixture['cases'])
        for case_id, expected in fixture['expected'].items():
            self.assertEqual({key: actual[case_id][key] for key in expected}, expected)
        self.assertIn('verified SDK upload and queue evidence missing',
                      actual['unproved_pass']['sources']['delivery'])
        self.assertIn('threshold version alone', actual['baseline_pass']['sources']['verdict'])

    def test_parent_report_status_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/report_status.json').read_text())
        for case_id, item in fixture['inputs'].items():
            actual = report_status(item['cases'], **{key: value for key, value in item.items()
                                                    if key != 'cases'})
            for field, value in fixture['expected'][case_id].items():
                self.assertEqual(actual[field], value, (case_id, field))
        self.assertIn('No versioned acceptance thresholds configured',
                      report_status(fixture['inputs']['complete_without_thresholds']['cases'])['reasons'])
        with self.assertRaises(RuntimeError):
            report_status(fixture['inputs']['complete_without_thresholds']['cases'],
                          planned_count=2, excluded_count=1, analysis_ready=True)

    def test_transport_acceptance_requires_complete_matching_evidence(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/status_dimensions.json').read_text())
        source = fixture['cases']['transport_confirmed']
        cases = {'valid': copy.deepcopy(source)}
        changes = [
            ('run', 'run_id', 'other'), ('summary', 'run_id', 'other'),
            ('boundary', 'run_id', 'other'), ('boundary', 'status', 'timeout'),
            ('boundary', 'next_round_blocked', True), ('boundary', 'producer_closed', False),
            ('boundary', 'consecutive_empty_samples', 2), ('boundary', 'version', 99),
            ('boundary', 'queue_coverage', ['aggregate_sdk_database']),
            ('policy', 'empty_samples', 4), ('policy', 'hard_seconds', 1),
        ]
        changes += [('queues', key, value) for key, value in (
            ('readable', False), ('empty', False), ('storage_record_count', 1),
            ('pending_worker_count', 1), ('inflight_request_count', 1),
            ('replay_pending_file_count', 1), ('discard_count', 1),
            ('upload_rejected_count', 1), ('http_400_count', 1),
            ('upload_success_count', None), ('upload_success_count', 0),
            ('upload_success_count', True), ('upload_success_count', '441'),
            ('upload_success_count', 0.5))]
        for index, (scope, field, value) in enumerate(changes):
            item = copy.deepcopy(source)
            boundary = item['summary']['upload_completion']
            {'run': item['run'], 'summary': item['summary'], 'boundary': boundary,
             'policy': boundary['drain_policy'], 'queues': boundary['queue_snapshot']}[scope][field] = value
            cases[str(index)] = item
        retried = copy.deepcopy(source)
        retried['summary']['upload_completion']['queue_snapshot']['upload_failure_count'] = 3
        cases['retried'] = retried
        baseline = copy.deepcopy(source)
        baseline['run']['scenario'] = 'baseline'
        baseline['summary']['delivery_status'] = 'not_required'
        cases['baseline'] = baseline
        for name, status in status_dimensions(cases).items():
            expected = 'confirmed' if name in ('valid', 'retried') else 'not_required' if name == 'baseline' else 'unknown'
            self.assertEqual(status['delivery'], expected, name)
            self.assertEqual(status['verdict'], 'inconclusive', name)

    def test_transport_boundary_v3_and_native_js_use_same_evidence(self):
        from portable_report_core import invoke
        fixture = json.loads((Path(__file__).parent / 'fixtures/status_dimensions.json').read_text())
        cases = {}
        for platform in ('android', 'ios', 'cocos'):
            for version in (3, 4):
                item = copy.deepcopy(fixture['cases']['transport_confirmed'])
                item['run'].update(platform=platform, native_platform='ios')
                boundary = item['summary']['upload_completion']
                queues = boundary['queue_snapshot']
                if platform != 'android':
                    queues['database_record_count'] = queues.pop('storage_record_count')
                    queues['http_400_count'] = 0
                if version == 3:
                    boundary.update(version=3, policy='preserved_storage_queue_drain_v1')
                    queues['upload_failure_count'] = 0
                cases[f'{platform}-{version}'] = item
        portable = status_dimensions(cases)
        native = invoke({'operation': 'status_dimensions', 'cases': cases}, cases)
        self.assertEqual(portable, native)
        self.assertTrue(all(item['delivery'] == 'confirmed' for item in portable.values()))

    def test_status_boundary_adapter_omits_private_fields(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/status_dimensions.json').read_text())
        item = fixture['cases']['transport_confirmed']
        boundary = item['summary']['upload_completion']
        for row in (item['run'], item['summary'], boundary, boundary['queue_snapshot']):
            row['private_token'] = 'private-status-marker'
        with patch('portable_report_core.invoke', return_value={'run': {}}) as invoke:
            status_dimensions({'run': item})
        self.assertNotIn('private-status-marker', json.dumps(invoke.call_args.args[0]))

    def test_known_ios_boxed_false_matches_native_core_without_upgrading_acceptance(self):
        from portable_report_core import invoke
        fixture = json.loads((Path(__file__).parent / 'fixtures/status_dimensions.json').read_text())
        source = copy.deepcopy(fixture['cases']['transport_confirmed'])
        source['run'].update(platform='ios', schema_version=3, sdk_version='1.6.8-alpha.8')
        boundary = source['summary']['upload_completion']
        boundary['next_round_blocked'] = 0
        queues = boundary['queue_snapshot']
        queues['database_record_count'] = queues.pop('storage_record_count')
        queues['http_400_count'] = 0
        cases = {'known': source}
        for key, value in (('platform', 'android'), ('schema_version', 2), ('sdk_version', 'unknown')):
            item = copy.deepcopy(source); item['run'][key] = value
            cases[key] = item
        for key, value in (('inflight_request_count', 1), ('upload_rejected_count', 1),
                           ('http_400_count', 1), ('upload_success_count', 0)):
            item = copy.deepcopy(source); item['summary']['upload_completion']['queue_snapshot'][key] = value
            cases[key] = item
        original = copy.deepcopy(cases)
        statuses = status_dimensions(cases)
        self.assertEqual(statuses, invoke({'operation': 'status_dimensions', 'cases': cases}, cases))
        self.assertEqual(cases, original)
        self.assertEqual(statuses['known']['delivery'], 'confirmed')
        self.assertTrue(all(row['delivery'] == 'unknown' for name, row in statuses.items() if name != 'known'))
        self.assertTrue(all(row['verdict'] == 'inconclusive' for row in statuses.values()))

    def test_parent_status_adapter_sends_only_normalized_statuses(self):
        case = {'execution': 'completed', 'measurement': 'valid', 'delivery': 'not_required',
                'private_token': 'private-status-marker'}
        with patch('portable_report_core.invoke', return_value={'report': {}}) as invoke:
            report_status({'case': case})
        self.assertNotIn('private-status-marker', json.dumps(invoke.call_args.args[0]))

    def test_workload_validity_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/workload_validity.json').read_text())
        self.assertTrue(fixture['fixture_only'])
        self.assertEqual(workload_validity(fixture['cases']), fixture['expected'])

    def test_workload_validity_adapter_omits_private_metadata(self):
        item = {'summary_status': 'completed', 'target_duration_seconds': 60,
                'complete_event_count': 1, 'compatibility_failed': False,
                'private_token': 'private-workload-marker',
                'event': {'duration_ms': 60000, 'value': 100,
                          'private_url': 'private-workload-marker'}}
        with patch('portable_report_core.invoke', return_value={'case': {}}) as invoke:
            workload_validity({'case': item})
        self.assertNotIn('private-workload-marker', json.dumps(invoke.call_args.args[0]))

    def test_workload_throughput_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/workload_throughput.json').read_text())
        self.assertTrue(fixture['fixture_only'])
        self.assertEqual(workload_throughput(fixture['cases']), fixture['expected'])

    def test_workload_throughput_adapter_ignores_recorder_rate_and_private_metadata(self):
        item = {'target_rate_per_second': 20, 'private_token': 'private-rate-marker',
                'event': {'duration_ms': 4000, 'sample_completed_count': 64,
                          'completed_rate_per_second': 999, 'private_url': 'private-rate-marker'}}
        with patch('portable_report_core.invoke', return_value={'case': {}}) as invoke:
            workload_throughput({'case': item})
        request = json.dumps(invoke.call_args.args[0])
        self.assertNotIn('private-rate-marker', request)
        self.assertNotIn('completed_rate_per_second', request)

    def test_versioned_acceptance_requires_exact_target_definition_and_repeat_range(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/acceptance_rules.json').read_text())
        self.assertTrue(fixture['fixture_only'])
        source = fixture['input']
        self.assertEqual(evaluate_acceptance(source)['verdict'], 'pass')
        metric = source['cases']['sdk_light']['metrics']['throughput_ratio']
        for lower, upper, verdict in ((.88, .92, 'fail'), (.94, .97, 'inconclusive')):
            changed = copy.deepcopy(source)
            changed['cases']['sdk_light']['metrics']['throughput_ratio'].update(
                min=lower, median=(lower + upper) / 2, max=upper)
            self.assertEqual(evaluate_acceptance(changed)['verdict'], verdict)
        for change in ('pending', 'simulator', 'wrong_tier', 'wrong_model', 'wrong_definition',
                       'too_few_repeats', 'duplicate_round', 'short_coverage', 'not_isolated'):
            changed = copy.deepcopy(source)
            fact = changed['cases']['sdk_light']['metrics']['throughput_ratio']
            if change == 'pending':
                changed['cases']['sdk_light']['status']['delivery'] = 'pending'
            elif change == 'simulator':
                changed['target']['simulator'] = True
            elif change == 'wrong_tier':
                changed['target']['device_tier'] = 'tier-b'
            elif change == 'wrong_model':
                changed['target']['device_model'] = 'Another Phone'
            elif change == 'wrong_definition':
                fact['definition']['scope'] = 'sdk_http_bytes'
            elif change == 'too_few_repeats':
                fact['count'] = 2
            elif change == 'duplicate_round':
                fact['round_ids'][2] = fact['round_ids'][0]
            elif change == 'short_coverage':
                fact['minimum_run_coverage_ms'] = 1000
            else:
                changed['target']['isolation'] = 'same_process'
            self.assertEqual(evaluate_acceptance(changed)['verdict'], 'inconclusive', change)
        self.assertEqual(metric['min'], .96)

    def test_parent_status_uses_shared_acceptance_only_with_matching_case_evidence(self):
        source = json.loads((Path(__file__).parent / 'fixtures/acceptance_rules.json').read_text())['input']
        case_status = {**source['cases']['sdk_light']['status'], 'verdict': 'inconclusive'}
        self.assertEqual(report_status({'sdk_light': case_status}, acceptance=source)['verdict'], 'pass')
        self.assertEqual(report_status({'sdk_light': case_status},
                                       threshold_version='fixture-v1')['verdict'], 'inconclusive')
        mismatch = copy.deepcopy(case_status); mismatch['delivery'] = 'pending'
        self.assertEqual(report_status({'sdk_light': mismatch}, acceptance=source)['verdict'], 'inconclusive')
        self.assertEqual(report_status({'sdk_light': case_status}, acceptance=source,
                                       excluded_count=1)['verdict'], 'inconclusive')
        self.assertEqual(report_status({'sdk_light': case_status}, acceptance=source,
                                       comparison_eligible=False)['verdict'], 'inconclusive')

    def test_acceptance_adapter_omits_unrelated_private_metadata(self):
        source = json.loads((Path(__file__).parent / 'fixtures/acceptance_rules.json').read_text())['input']
        source['target']['private_token'] = 'private-acceptance-marker'
        source['cases']['sdk_light']['metrics']['throughput_ratio']['private_data'] = 'private-acceptance-marker'
        source['cases']['sdk_light']['metrics']['throughput_ratio']['round_ids'][0] = 'private-acceptance-marker'
        with patch('portable_report_core.invoke', return_value={'report': {}}) as invoke:
            evaluate_acceptance(source)
        self.assertNotIn('private-acceptance-marker', json.dumps(invoke.call_args.args[0]))

    def test_acceptance_profile_rejects_less_than_three_repetitions(self):
        source = json.loads((Path(__file__).parent / 'fixtures/acceptance_rules.json').read_text())['input']
        source['profile']['cases']['sdk_light']['rules'][0]['min_valid_count'] = 1
        with self.assertRaises(RuntimeError):
            evaluate_acceptance(source)

    def test_contract_pair_reasons_use_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/contract_pairs.json').read_text())
        actual = contract_pair_reasons(fixture['pairs'])
        self.assertEqual(actual['matching']['reasons'], fixture['expected']['matching'])
        self.assertEqual(actual['different_workload']['reasons'], fixture['expected']['different_workload'])
        for reason in fixture['expected']['legacy_unidentified_contains']:
            self.assertTrue(any(reason in item for item in actual['legacy_unidentified']['reasons']), reason)

    def test_contract_pair_adapter_does_not_send_private_workload_values_to_node(self):
        run = {'platform': 'ios', 'measurement_contract': {'http_fixture': 'https://private.example/path'},
               'requested_config': {'workload': {'payload': 'private-payload-marker'}},
               'device': {'serial': 'private-device-marker'}}
        with patch('portable_report_core.invoke', return_value={'pair': {'reasons': []}}) as invoke:
            contract_pair_reasons({'pair': {'current': run, 'reference': run}})
        request = json.dumps(invoke.call_args.args[0])
        for private in ('private.example', 'private-payload-marker', 'private-device-marker'):
            self.assertNotIn(private, request)

    def test_matching_invalid_contract_numbers_do_not_become_eligible(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/contract_pairs.json').read_text())
        pair = copy.deepcopy(fixture['pairs']['matching'])
        for side in ('current', 'reference'):
            pair[side]['measurement_contract']['warmup_seconds'] = float('nan')
        reasons = contract_pair_reasons({'pair': pair})['pair']['reasons']
        self.assertIn('Different or missing measurement contract warmup_seconds', reasons)

    def test_strict_pair_prerequisites_use_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/strict_pairs.json').read_text())
        actual = strict_pair_prerequisites(fixture['pairs'])
        for case_id, reasons in fixture['expected'].items():
            self.assertEqual(actual[case_id]['reasons'], reasons)

    def test_strict_pair_adapter_hashes_workload_definition(self):
        side = {'run': {'scenario': 'sdk_light', 'workload_definition':
                        {'schema_version': 1, 'secret_payload': 'private-definition-marker'}},
                'summary': {'status': 'completed'}}
        with patch('portable_report_core.invoke', return_value={'pair': {'reasons': []}}) as invoke:
            strict_pair_prerequisites({'pair': {'kind': 'sdk_total', 'current': side, 'reference': side}})
        self.assertNotIn('private-definition-marker', json.dumps(invoke.call_args.args[0]))

    def test_pair_identity_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_identity.json').read_text())
        actual = pair_identity_reasons(fixture['pairs'])
        for case_id, reasons in fixture['expected'].items():
            self.assertEqual(actual[case_id]['reasons'], reasons)

    def test_pair_identity_adapter_hashes_run_and_case_ids(self):
        current = {'run': {'run_id': 'private-run-marker', 'baseline_run_id': 'private-base-marker',
                           'baseline_case_id': 'private-case-marker', 'scenario': 'sdk_light',
                           'platform': 'ios', 'cache_isolation': 'fresh_install'}}
        reference = {'run': {'run_id': 'private-base-marker', 'matrix_case_id': 'private-case-marker',
                             'scenario': 'baseline', 'platform': 'ios', 'cache_isolation': 'fresh_install'}}
        with patch('portable_report_core.invoke', return_value={'pair': {'reasons': []}}) as invoke:
            pair_identity_reasons({'pair': {'kind': 'sdk_total', 'current': current, 'reference': reference}})
        request = json.dumps(invoke.call_args.args[0])
        for private in ('private-run-marker', 'private-base-marker', 'private-case-marker'):
            self.assertNotIn(private, request)

    def test_pair_workload_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_workload.json').read_text())
        actual = pair_workload_reasons(fixture['pairs'])
        for case_id, expected in fixture['expected'].items():
            self.assertEqual(actual[case_id], expected)

    def test_pair_workload_matches_sample_timing_instrumentation(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_workload.json').read_text())
        for current, reference, expected in [
                (True, False, ['Different Android diagnostic sample timing flag']),
                (False, True, ['Different Android diagnostic sample timing flag']),
                (True, None, ['Different Android diagnostic sample timing flag']),
                (False, None, []), (True, True, []), (False, False, []),
                ('false', False, ['Invalid Android diagnostic sample timing flag']),
                (0, False, ['Invalid Android diagnostic sample timing flag'])]:
            with self.subTest(current=current, reference=reference):
                pair = copy.deepcopy(fixture['pairs']['matching'])
                for side, value in [('current', current), ('reference', reference)]:
                    if value is not None:
                        pair[side]['run']['config']['android_diagnostics'] = {'sample_timings': value}
                self.assertEqual(pair_workload_reasons({'pair': pair})['pair']['reasons'], expected)

    def test_pair_workload_adapter_omits_other_diagnostic_fields(self):
        pair = {'kind': 'sdk_total', 'current': {'run': {'config': {'android_diagnostics': {
            'sample_timings': True, 'private': 'private-diagnostic-marker'}}}}, 'reference': {}}
        with patch('portable_report_core.invoke', return_value={'pair': {'reasons': []}}) as invoke:
            pair_workload_reasons({'pair': pair})
        request = invoke.call_args.args[0]
        self.assertEqual(request['pairs']['pair']['current']['run']['config']['android_diagnostics'],
                         {'sample_timings': True})
        self.assertNotIn('private-diagnostic-marker', json.dumps(request))

    def test_pair_workload_adapter_hides_http_identity_and_rejects_nonfinite(self):
        pair = {'kind': 'sdk_total', 'current': {'run': {'config': {'rate_per_second': float('nan'),
                'enable_rum': True}, 'http_workload_id': 'https://private.example/path',
                'workload_definition': {'http_fixture_id': 'private-fixture-marker'}}},
                'reference': {'run': {'config': {'rate_per_second': float('nan'),
                'enable_rum': True}, 'http_workload_id': 'https://private.example/path'}}}
        with patch('portable_report_core.invoke', wraps=__import__('portable_report_core').invoke) as invoke:
            reasons = pair_workload_reasons({'pair': pair})['pair']
        request = json.dumps(invoke.call_args.args[0])
        for private in ('private.example', 'private-fixture-marker'):
            self.assertNotIn(private, request)
        self.assertIn('Different or missing workload rate_per_second', reasons['reasons'])
        self.assertIn('Current workload fixture definition does not match its run identity',
                      reasons['strict_reasons'])

    def test_pair_context_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/pair_context.json').read_text())
        actual = pair_context_reasons(fixture['pairs'])
        for case_id, reasons in fixture['expected'].items():
            self.assertEqual(actual[case_id]['reasons'], reasons)

    def test_pair_context_adapter_hashes_private_detail_and_rejects_nonfinite(self):
        side = {'run': {'platform': 'ios', 'native_platform': 'ios',
                'device': {'serial': 'private-device-marker'},
                'engine': {'fps': float('nan')},
                'http_workload_id': 'https://private.example/path',
                'environment': {'thermal_state': 0, 'low_power_mode': False}}}
        with patch('portable_report_core.invoke', wraps=__import__('portable_report_core').invoke) as invoke:
            reasons = pair_context_reasons({'pair': {'kind': 'sdk_total', 'current': side,
                                                     'reference': side}})['pair']['reasons']
        request = json.dumps(invoke.call_args.args[0])
        for private in ('private-device-marker', 'private.example'):
            self.assertNotIn(private, request)
        self.assertIn('Different engine', reasons)

    def test_replay_pair_uses_shared_fixture(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/replay_pair.json').read_text())
        actual = replay_pair_reasons(fixture['pairs'])
        for case_id, reasons in fixture['expected'].items():
            self.assertEqual(actual[case_id]['reasons'], reasons)

    def test_native_replay_pair_matches_raw_shared_core_and_rejects_configuration_drift(self):
        from portable_report_core import invoke
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replay_pair.json').read_text())['pairs']
        for platform in ('android', 'ios'):
            with self.subTest(platform=platform):
                pair = copy.deepcopy(fixtures[platform + '_matching'])
                portable = replay_pair_reasons({'pair': pair})
                raw = invoke({'operation': 'replay_pair_reasons', 'pairs': {'pair': pair}}, ['pair'])
                self.assertEqual(portable, raw)
                self.assertEqual(portable['pair']['reasons'], [])
                pair['current']['run']['config']['log_sampling_rate'] = 0.25
                self.assertIn('Requested native settings differ beyond Replay',
                              replay_pair_reasons({'pair': pair})['pair']['reasons'])
                pair = copy.deepcopy(fixtures[platform + '_matching'])
                key = 'applied_config' if platform == 'android' else 'effective_config'
                pair['current']['run'][key].pop('FTSessionReplayConfig')
                self.assertIn('Applied Replay configuration does not prove on/off control',
                              replay_pair_reasons({'pair': pair})['pair']['reasons'])
                pair = copy.deepcopy(fixtures[platform + '_matching'])
                pair['reference']['run'][key]['FTSDKConfig']['compressIntakeRequests'] = False
                self.assertIn('Applied SDK settings differ beyond Replay',
                              replay_pair_reasons({'pair': pair})['pair']['reasons'])

    def test_native_replay_identity_requires_same_round_control_and_baseline(self):
        for platform in ('android', 'ios'):
            def side(identifier, previous, scenario):
                return {'run': {'run_id': identifier, 'platform': platform, 'scenario': scenario,
                    'cache_isolation': 'preserved',
                    'process_boundary': {'version': 1, 'policy': 'settled_preserved_process_v1',
                        'history_settled': True, 'sdk_storage_retained': True, 'launch_id': identifier,
                        'previous_run_id': previous},
                    'isolation_evidence': {'version': 1, 'launch_id': identifier,
                        'sdk_initialized_before_run': False, 'performance_runs_in_process': 1}}}
            baseline = side('baseline', None, 'baseline')
            control = side('control', 'baseline', 'sdk_light')
            control['run']['baseline_run_id'] = 'baseline'
            replay = side('replay', 'control', 'sdk_light')
            replay['run'].update(baseline_run_id='baseline', replay_control_run_id='control')
            for kind, reference in (('sdk_total', baseline), ('replay_increment', control)):
                self.assertEqual(pair_identity_reasons({'pair': {'kind': kind, 'current': replay,
                                                                'reference': reference}})['pair']['reasons'], [])
            control['run']['baseline_run_id'] = 'other-round'
            reasons = pair_identity_reasons({'pair': {'kind': 'replay_increment', 'current': replay,
                                                      'reference': control}})['pair']['reasons']
            self.assertIn('Replay control belongs to another baseline run or repetition', reasons)

    def test_cocos_exploratory_replay_pairs_require_matching_explicit_gate_policy(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/replay_pair.json').read_text())['pairs']['matching']
        for side in ('current', 'reference'):
            run = fixture[side]['run']
            run.pop('ios_gate_evidence_digest')
            run.update(execution_policy='exploratory_preserved_storage_v1', acceptance_gate='pending')
        self.assertEqual(replay_pair_reasons({'pair': fixture})['pair']['reasons'], [])
        fixture['reference']['run']['acceptance_gate'] = 'verified'
        self.assertIn('Different or missing Replay control ios_gate_evidence_digest',
                      replay_pair_reasons({'pair': fixture})['pair']['reasons'])
        fixture['reference']['run']['acceptance_gate'] = 'pending'
        fixture['reference']['run'].pop('execution_policy')
        self.assertIn('Different or missing Replay control ios_gate_evidence_digest',
                      replay_pair_reasons({'pair': fixture})['pair']['reasons'])

    def test_cocos_preserved_process_pairs_keep_explicit_links_and_remain_exploratory(self):
        def side(identifier, previous, scenario):
            return {'run': {'run_id': identifier, 'platform': 'cocos', 'scenario': scenario,
                    'cache_isolation': 'preserved', 'execution_policy': 'exploratory_preserved_storage_v1',
                    'process_boundary': {'version': 1, 'policy': 'settled_preserved_process_v1',
                        'history_settled': True, 'sdk_storage_retained': True, 'launch_id': identifier,
                        'previous_run_id': previous},
                    'isolation_evidence': {'version': 1, 'launch_id': identifier,
                        'sdk_initialized_before_run': False, 'performance_runs_in_process': 1}}}
        baseline = side('baseline', None, 'baseline')
        control = side('control', 'baseline', 'sdk_light')
        replay = side('replay', 'control', 'sdk_light')
        replay['run'].update(baseline_run_id='baseline', replay_control_run_id='control')
        for kind, reference in (('sdk_total', baseline), ('replay_increment', control)):
            pair = {'pair': {'kind': kind, 'current': replay, 'reference': reference}}
            self.assertEqual(pair_identity_reasons(pair)['pair']['reasons'], [])
            self.assertIn('Preserved SDK storage permits exploratory differences only; strict cache isolation is unverified',
                          strict_pair_prerequisites(pair)['pair']['reasons'])
        baseline['run']['cache_isolation'] = 'fresh_install'
        self.assertIn('Preserved SDK storage permits exploratory differences only; strict cache isolation is unverified',
                      strict_pair_prerequisites({'pair': {'kind': 'sdk_total', 'current': baseline,
                                                         'reference': baseline}})['pair']['reasons'])
        self.assertEqual(pair_identity_reasons({'pair': {'kind': 'sdk_total', 'current': replay,
                                                         'reference': baseline}})['pair']['reasons'], [])
        baseline['run']['process_boundary'].pop('previous_run_id')
        self.assertTrue(pair_identity_reasons({'pair': {'kind': 'sdk_total', 'current': replay,
                                                       'reference': baseline}})['pair']['reasons'])
        baseline['run']['process_boundary']['previous_run_id'] = None
        replay['run']['process_boundary']['previous_run_id'] = 'unrelated'
        self.assertTrue(pair_identity_reasons({'pair': {'kind': 'replay_increment', 'current': replay,
                                                       'reference': control}})['pair']['reasons'])
        replay['run']['isolation_evidence']['performance_runs_in_process'] = 2
        self.assertTrue(pair_identity_reasons({'pair': {'kind': 'sdk_total', 'current': replay,
                                                       'reference': baseline}})['pair']['reasons'])

    def test_replay_adapter_hides_sdk_settings_and_rejects_nonfinite(self):
        side = {'run': {'platform': 'cocos', 'scenario': 'sdk_light',
                'requested_config': {'replay_enabled': True,
                                     'sdk_config': {'endpoint': 'private-endpoint-marker'}},
                'config': {'enable_session_replay': True},
                'effective_config': {'sdk': {'rum': {'sampleRate': float('nan')},
                                             'replay': {'captureFps': 1}}}}}
        with patch('portable_report_core.invoke', wraps=__import__('portable_report_core').invoke) as invoke:
            reasons = replay_pair_reasons({'pair': {'kind': 'replay_increment', 'current': side,
                                                    'reference': side}})['pair']['reasons']
        request = json.dumps(invoke.call_args.args[0])
        self.assertNotIn('private-endpoint-marker', request)
        self.assertIn('Applied SDK settings differ beyond Replay', reasons)


if __name__ == '__main__':
    unittest.main()
