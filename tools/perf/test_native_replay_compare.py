"""Native three-variant scheduling and shared report regressions; synthetic runs only."""
from contextlib import nullcontext, redirect_stdout
import copy
import io
import json
from pathlib import Path
import argparse
import unittest
from unittest.mock import patch

from profile_contract import resolve_profile
from runner_cli import add_common_arguments, normalize
from preserved_compare import execute_compare
import test_ios_compare
import test_matrix_report


class NativeReplayCompareTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_matrix_report.MatrixReportTests()
        self.fixture.setUp()
        self.calls = []
        self.fail_at = None
        self.break_control = False
        self.profiles = []

    def tearDown(self):
        self.fixture.tearDown()

    def fake_case(self, args, profile, source_environment):
        self.profiles.append(copy.deepcopy(profile))
        self.assertEqual(profile['modules']['replay'], args.replay)
        self.assertEqual(args.resolution['resolved_config']['extensions'][args.platform]['modules']['replay'], args.replay)
        capture = io.StringIO()
        with redirect_stdout(capture):
            code = test_ios_compare.PreservedCompareTests.fake_case(self, args, profile, source_environment)
        result = json.loads(capture.getvalue())
        directory = Path(result['run_dir'])
        run = json.loads((directory / 'run.json').read_text())
        run.update(platform=args.platform, native_platform=args.platform,
                   replay_control_run_id=source_environment.get('FT_PERF_REPLAY_CONTROL_RUN_ID'))
        run['config'].update(enable_session_replay=profile['modules']['replay'], scenario=args.scenario,
                             baseline_rate_per_second=args.baseline_rate,
                             light_rate_per_second=20, medium_rate_per_second=80)
        run['requested_config'] = {'measurement': {'sample_interval_ms': 1000},
                                   'modules': copy.deepcopy(profile['modules'])}
        module_key = 'modules' if args.platform == 'android' else 'module_enabled'
        replay_key = 'replay_initialized' if args.platform == 'android' else 'replay'
        applied = {'FTSDKConfig': {'compressIntakeRequests': True},
                   module_key: {replay_key: profile['modules']['replay'], 'rum': True}}
        if profile['modules']['replay']:
            applied['FTSessionReplayConfig'] = {'sampleRate': 100}
        if args.platform == 'android':
            applied.update(schema_version=1, run_id=run['run_id'])
            (directory / 'sdk_applied_config.json').write_text(json.dumps(applied))
            summary = json.loads((directory / 'summary.json').read_text())
            summary['upload_completion']['queue_snapshot'].update(
                storage_record_count=0, pending_worker_count=0, discard_count=0)
            (directory / 'summary.json').write_text(json.dumps(summary))
        else:
            run['effective_config'] = applied
        if self.break_control and source_environment.get('FT_PERF_REPLAY_CONTROL_RUN_ID'):
            run['replay_control_run_id'] = 'another-round-control'
        (directory / 'run.json').write_text(json.dumps(run))
        print(json.dumps(result))
        return code

    def execute(self, platform, tiers=('light',), repetitions=3):
        self.output = self.fixture.root / platform
        parser = argparse.ArgumentParser()
        add_common_arguments(parser, default_platform=platform)
        args = normalize(parser, parser.parse_args([
            '--target', 'simulator', '--device', 'fixture-device', '--mode', 'compare',
            '--compare-replay', '--tiers', *tiers, '--repetitions', str(repetitions),
            '--duration-seconds', '1', '--warmup-seconds', '0', '--cooldown-seconds', '0',
            '--output', str(self.output)]))
        profile, args.resolution = resolve_profile(args)
        original = copy.deepcopy(profile)
        with redirect_stdout(io.StringIO()), patch('sys.stderr', new_callable=io.StringIO):
            result = execute_compare(args, profile, self.fake_case,
                                     fixture_context=lambda path: nullcontext({}))
        self.assertEqual(profile, original)
        return result

    def test_three_rounds_link_baselines_controls_and_keep_three_report_groups(self):
        for platform in ('android', 'ios'):
            with self.subTest(platform=platform):
                self.calls = []
                self.profiles = []
                self.assertEqual(self.execute(platform), 0)
                matrix = json.loads((self.output / 'matrix.json').read_text())
                self.assertEqual(len(matrix['cases']), 9)
                for index in range(0, 9, 3):
                    baseline, control, replay = matrix['cases'][index:index + 3]
                    self.assertEqual([c['variant_id'] for c in (baseline, control, replay)],
                                     ['baseline', 'replay-off', 'replay-on'])
                    self.assertEqual(control['baseline_run_id'], baseline['run_id'])
                    self.assertEqual(replay['baseline_run_id'], baseline['run_id'])
                    self.assertEqual(replay['replay_control_run_id'], control['run_id'])
                summary = json.loads((self.output / 'matrix_summary.json').read_text())
                self.assertEqual(len(summary['groups']), 3)
                self.assertEqual([g['valid_repetitions'] for g in summary['groups']], [3, 3, 3])
                self.assertEqual(sum(r['pair']['eligible'] for r in summary['runs']), 6)
                self.assertEqual(sum(r['replay_pair']['eligible'] for r in summary['runs']), 3)
                replay = next(g for g in summary['groups'] if g['replay_paired_repetitions'])
                self.assertEqual(replay['independent_replay_controls'], 3)
                self.assertEqual(summary['report_status']['verdict'], 'inconclusive')
                self.assertTrue((self.output / 'matrix_report.html').is_file())
                from generate_word_report import build_analysis
                paths = [Path(case['run_dir']) for case in matrix['cases']]
                links = {case['run_id']: {key: case[key] for key in ('baseline_run_id', 'replay_control_run_id') if case.get(key)}
                         for case in matrix['cases'] if case.get('baseline_run_id')}
                word = build_analysis(paths, links, acceptance_policy='default')
                self.assertEqual(summary['runs'], word['runs'])
                self.assertEqual(summary['groups'], word['groups'])

    def test_each_tier_has_its_own_baseline_and_replay_control(self):
        self.assertEqual(self.execute('ios', ('light', 'medium'), 1), 0)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual([c['rate'] for c in matrix['cases']], [20, 20, 20, 80, 80, 80])
        self.assertNotEqual(matrix['cases'][2]['baseline_run_id'], matrix['cases'][5]['baseline_run_id'])

    def test_wrong_replay_control_stops_and_preserves_partial_evidence(self):
        self.break_control = True
        self.assertEqual(self.execute('android'), 1)
        matrix = json.loads((self.output / 'matrix.json').read_text())
        self.assertEqual(matrix['status'], 'failed')
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(matrix['cases'][3]['status'], 'pending')
        self.assertTrue((self.output / 'matrix_report.html').is_file())


if __name__ == '__main__':
    unittest.main()
