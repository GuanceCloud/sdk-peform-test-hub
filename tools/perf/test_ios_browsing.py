"""Execute the native input plan and check Android/iOS parity without a VM."""
import json
import importlib.util
import io
import http.client
import re
import selectors
import signal
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
from urllib.parse import urlsplit

from profile_contract import ROOT, resolve_profile
from test_profile_contract import arguments
from portable_report_core import workload_throughput, workload_validity
from test_browsing_workload import event


class IOSBrowsingProfileTests(unittest.TestCase):
    def test_native_profiles_have_identical_business_inputs(self):
        resolved = []
        for platform in ('android', 'ios'):
            path = ROOT / platform / 'configs/native-browsing.json'
            host, evidence = resolve_profile(arguments(platform, ['--profile', str(path)], platform))
            self.assertEqual(host['scenario_workload'], {'kind': 'browsing_v5'})
            resolved.append(evidence['resolved_config'])
        self.assertEqual(resolved[0]['workload'], resolved[1]['workload'])
        self.assertEqual(resolved[0]['sampling'], resolved[1]['sampling'])
        self.assertEqual(resolved[1]['extensions']['ios']['sdk_config']['FTSessionReplayConfig']['imagePrivacy'],
                         'FTImagePrivacyLevelMaskNone')

    def test_invalid_browsing_inputs_fail_before_device_operations(self):
        path = ROOT / 'ios/configs/native-browsing.json'
        for extra in (['--light-rate', '1'], ['--duration-seconds', '61'],
                      ['--warmup-seconds', '10'], ['--medium-rate', '1'],
                      ['--scenario', 'baseline', '--baseline-rate', '3']):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                resolve_profile(arguments('ios', ['--profile', str(path), *extra]))

    def test_ios_report_uses_the_plan_and_requires_displayed_images(self):
        from generate_matrix_report import workload_target
        from default_acceptance import metric_definition
        condition = {'workload_definition': {'implementation_id': 'ios-native-browsing-v4',
                     'planned_sample_count': 30, 'planned_duration_ms': 60000}}
        self.assertEqual(workload_target(condition), .5)
        self.assertEqual(metric_definition('throughput_ratio', condition),
                         metric_definition('throughput_ratio', {'workload_definition': {
                             'implementation_id': 'android-native-browsing-v4'}}))
        source = event()
        self.assertEqual(workload_throughput({'ios': {'event': source, 'target_rate_per_second': 1}})
                         ['ios']['throughput_ratio'], 1)
        source['workload_budgets']['images']['completed'] = 1
        self.assertEqual(workload_throughput({'ios': {'event': source}})['ios']['throughput_ratio'], .5)

    def test_v5_requires_error_budget_without_misclassifying_synthetic_errors_as_failures(self):
        for platform in ('ios', 'android'):
            source = event(); source['workload_revision'] = f'{platform}-native-browsing-v5'
            source['workload_budgets']['errors'] = {'planned': 30, 'completed': 30}
            result = workload_throughput({'run': {'event': source}})['run']
            self.assertEqual(result['throughput_ratio'], 1)
            source['workload_budgets']['errors']['completed'] = 29
            self.assertAlmostEqual(workload_throughput({'run': {'event': source}})['run']['throughput_ratio'], 29 / 30)
            del source['workload_budgets']['errors']
            self.assertIsNone(workload_throughput({'run': {'event': source}})['run']['throughput_ratio'])
            source['workload_budgets']['errors'] = {'planned': 0, 'completed': 0}
            self.assertEqual(workload_throughput({'run': {'event': source}})['run']['throughput_ratio'], 1)
        case = dict(summary_status='completed', target_duration_seconds=60,
                    complete_event_count=1, compatibility_failed=False,
                    event=dict(duration_ms=60000, value=3000, error_count=0,
                               http_failure_count=0, rum_error_count=30, synthetic_error_count=30))
        self.assertTrue(workload_validity({'run': case})['run']['eligible'])
        case['event']['error_count'] = 1
        self.assertFalse(workload_validity({'run': case})['run']['eligible'])

    def runner(self):
        adapter_path = str(ROOT / 'ios/tools')
        if adapter_path not in sys.path:
            sys.path.insert(0, adapter_path)
            self.addCleanup(sys.path.remove, adapter_path)
        spec = importlib.util.spec_from_file_location('browsing_ios_runner', ROOT / 'ios/tools/run.py')
        runner = importlib.util.module_from_spec(spec); spec.loader.exec_module(runner)
        return runner

    def test_unsupported_browsing_plans_never_open_a_fixture_or_touch_a_simulator(self):
        runner = self.runner()
        import simulator_runner
        with tempfile.TemporaryDirectory() as directory, patch.object(runner, 'executor') as executor, \
                patch.object(simulator_runner, 'validate_app') as validate_app, \
                patch('http_fixture.workload_fixture') as fixture, \
                patch('sys.stderr', new_callable=io.StringIO):
            for mode in ('single', 'matrix'):
                with self.subTest(mode=mode), self.assertRaises(SystemExit):
                    runner.main(['--target', 'simulator', '--mode', mode, '--plan-only', '--profile',
                                 str(ROOT / 'ios/configs/native-browsing.json'), '--output', directory])
            validate_app.assert_not_called(); fixture.assert_not_called()
            executor.assert_not_called()

    def test_single_simulator_launch_receives_v4_fixture_environment(self):
        runner = self.runner()
        import simulator_runner
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(simulator_runner, 'validate_app'), \
                patch.object(simulator_runner, 'resolve_device', return_value='existing-simulator'), \
                patch.object(simulator_runner, 'device_lock', return_value=nullcontext()), \
                patch.object(simulator_runner, 'run_case', return_value=0) as run_case:
            self.assertEqual(runner.main(['--target', 'simulator', '--profile',
                             str(ROOT / 'ios/configs/native-browsing.json'), '--output', directory]), 0)
            environment = run_case.call_args.kwargs['source_environment']
            self.assertEqual(environment['FT_PERF_HTTP_WORKLOAD_ID'], 'local-browsing-4k-16k-images-v4')
            self.assertTrue(environment['FT_PERF_HTTP_URL'].startswith('http://127.0.0.1:'))

    def test_compare_uses_v4_fixture_and_keeps_legacy_comparisons_unchanged(self):
        self.runner()
        import simulator_matrix, simulator_runner, preserved_compare
        from types import SimpleNamespace
        for kind in ('browsing_v4', 'browsing_v5', 'legacy'):
            with patch.object(simulator_runner, 'validate_app'), \
                    patch.object(simulator_runner, 'resolve_device', return_value='existing-simulator'), \
                    patch.object(simulator_runner, 'device_lock', return_value=nullcontext()), \
                    patch.object(preserved_compare, 'execute_compare', return_value=0) as shared:
                self.assertEqual(simulator_matrix.execute_compare(SimpleNamespace(app=Path('app'), device='test'),
                                                                  {'scenario_workload': {'kind': kind}}), 0)
                if kind in ('browsing_v4', 'browsing_v5'):
                    with tempfile.TemporaryDirectory() as directory:
                        with shared.call_args.kwargs['fixture_context'](Path(directory) / 'http.jsonl') as environment:
                            self.assertEqual(environment['FT_PERF_HTTP_WORKLOAD_ID'], 'local-browsing-4k-16k-images-v4')
                else:
                    self.assertNotIn('fixture_context', shared.call_args.kwargs)

    def test_manual_fixture_cli_serves_v4_images_and_closes_on_interrupt(self):
        with tempfile.TemporaryDirectory() as directory:
            process = subprocess.Popen([sys.executable, str(ROOT / 'tools/perf/http_fixture.py'),
                        '--kind', 'browsing_v4', '--host', '127.0.0.1', '--port', '0',
                        '--output', str(Path(directory) / 'http.jsonl')],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            connection = None
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=5), 'Fixture did not become ready')
                    environment = json.loads(process.stdout.readline(4096))
                self.assertEqual(environment['FT_PERF_HTTP_WORKLOAD_ID'], 'local-browsing-4k-16k-images-v4')
                url = urlsplit(environment['FT_PERF_HTTP_URL'])
                connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
                connection.request('GET', '/workload')
                self.assertEqual(len(connection.getresponse().read()), 4096)
                connection.request('GET', '/workload?image=0&identity=test&phase=measured&cycle=0')
                response = connection.getresponse()
                self.assertEqual(response.getheader('Content-Type'), 'image/png')
                self.assertEqual(len(response.read()), 16384)
                connection.request('POST', '/v1/write/log', b'synthetic')
                response = connection.getresponse(); self.assertEqual(response.status, 405); response.read()
            finally:
                if connection: connection.close()
                if process.poll() is None: process.send_signal(signal.SIGINT)
                try:
                    _, errors = process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill(); process.communicate(); raise
            self.assertEqual(process.returncode, 0, errors[:4000])


HARNESS = r'''
#import <Foundation/Foundation.h>
#import "PerfBrowsingWorkload.h"
@interface ShortPlan : NSObject <PerfLoadSchedule>
@end
@implementation ShortPlan
- (NSUInteger)count { return 4; }
- (double)offsetSeconds:(NSUInteger)index { return index*.08; }
@end
int main(int argc, const char *argv[]) {
 @autoreleasepool {
  NSMutableDictionary *output=[NSMutableDictionary new];
  for (NSNumber *seconds in @[@60,@180]) for (NSNumber *medium in @[@NO,@YES]) {
   PerfBrowsingWorkload *plan=[[PerfBrowsingWorkload alloc] initWithSeconds:seconds.unsignedIntegerValue medium:medium.boolValue rate:50];
   NSMutableArray *steps=[NSMutableArray new]; NSUInteger business=0;
   for (NSUInteger i=0;i<plan.count;i++) {
    PerfBrowsingStep *step=[plan step:i]; if (step.businessAction) business++;
    [steps addObject:@{ @"offset":@([plan offsetSeconds:i]), @"flags":@(step.flags), @"page":step.page, @"ui":@(step.ui) }];
   }
   NSMutableDictionary *row=[@{@"count":@(plan.count), @"business_actions":@(business), @"steps":steps} mutableCopy];
   NSArray *names=@[@"logs",@"actions",@"http",@"images",@"views",@"scrolls"];
   NSArray *flags=@[@1,@2,@4,@8,@16,@32];
   for (NSUInteger i=0;i<names.count;i++) row[names[i]]=@([plan planned:[flags[i] unsignedIntegerValue]]);
   row[@"log_bytes"]=@([[PerfBrowsingWorkload logMessage:10000] lengthOfBytesUsingEncoding:NSUTF8StringEncoding]);
   output[[NSString stringWithFormat:@"%@_%@",seconds,medium.boolValue ? @"medium" : @"light"]]=row;
  }
  for (NSNumber *rate in @[@2,@3,@7,@50,@101]) {
   PerfBrowsingWorkload *plan=[[PerfBrowsingWorkload alloc] initWithSeconds:60 medium:YES rate:rate.unsignedIntegerValue errors:YES];
   NSMutableArray *flags=[NSMutableArray new]; NSUInteger business=0;
   for (NSUInteger i=0;i<plan.count;i++) {
    PerfBrowsingStep *step=[plan step:i]; [flags addObject:@(step.flags)]; if(step.businessAction) business++;
   }
   output[[NSString stringWithFormat:@"v5_%@",rate]]=@{@"count":@(plan.count),@"errors":@([plan planned:PerfBrowsingError]),@"actions":@([plan planned:PerfBrowsingAction]),@"business":@(business),@"flags":flags,@"identity":plan.identity};
  }
  for (NSString *mode in @[@"normal",@"late",@"capacity"]) {
   PerfLoadScheduler *scheduler=[[PerfLoadScheduler alloc] initWithLimit:1];
   [scheduler runSeconds:.32 schedule:[ShortPlan new] threads:1 cancelled:^BOOL {return NO;}
    work:^(NSUInteger index,NSUInteger producer,void (^done)(BOOL)) {
     if ([mode isEqual:@"late"] && index==1) [NSThread sleepForTimeInterval:.18];
     if ([mode isEqual:@"capacity"]) dispatch_after(dispatch_time(DISPATCH_TIME_NOW,.18*NSEC_PER_SEC),dispatch_get_global_queue(0,0),^{done(YES);done(NO);});
     else {done(YES);done(NO);}
    } tick:nil];
   output[mode]=scheduler.snapshot;
  }
  NSData *data=[NSJSONSerialization dataWithJSONObject:output options:0 error:nil];
  fwrite(data.bytes,1,data.length,stdout);
 }
 return 0;
}
'''


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('clang'), 'Native Foundation probe requires macOS/clang')
class IOSBrowsingNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        directory = Path(cls.temporary.name)
        source = ROOT / 'ios/FTPerfTestApp/Sources'
        harness = directory / 'probe.m'; harness.write_text(HARNESS)
        binary = directory / 'probe'
        command = ['clang', '-fobjc-arc', '-fblocks', '-framework', 'Foundation',
                   '-framework', 'QuartzCore', '-I', str(source),
                   str(source / 'PerfBrowsingWorkload.m'), str(source / 'PerfLoadScheduler.m'),
                   str(harness), '-o', str(binary)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr[:4000])
        result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10, check=True)
        cls.result = json.loads(result.stdout)

    def test_per_cycle_inputs_and_network_bytes_match_android(self):
        for cycles in (1, 3):
            for tier, expected in (('light', dict(count=30, logs=23, actions=13, http=30)),
                                   ('medium', dict(count=3000, logs=3000, actions=3000, http=3000))):
                row = self.result[f'{cycles * 60}_{tier}']
                for key, value in {**expected, 'views': 3, 'scrolls': 8, 'images': 2, 'business_actions': 13}.items():
                    self.assertEqual(row[key], value * cycles, (tier, key))
                self.assertEqual(row['log_bytes'], 256)
                body_bytes = (row['http'] - row['images']) * 4096 + row['images'] * 16384
                self.assertEqual(body_bytes, (147456 if tier == 'light' else 12312576) * cycles)

    def test_v5_errors_replace_actions_and_preserve_business_actions(self):
        for rate in (2, 3, 7, 50, 101):
            row = self.result[f'v5_{rate}']
            self.assertEqual(row['count'], rate * 60)
            self.assertEqual(row['business'], 13)
            self.assertEqual(row['actions'] + row['errors'], rate * 60)
            self.assertEqual(sum(bool(flag & 64) for flag in row['flags']), row['errors'])
            for flag in row['flags']:
                self.assertTrue(flag & 1); self.assertTrue(flag & 4)
                self.assertNotEqual(bool(flag & 2), bool(flag & 64))
            self.assertLessEqual(row['errors'], rate * 60 // 100)
        self.assertEqual(self.result['v5_50']['errors'], 30)
        self.assertEqual(self.result['v5_50']['actions'], 2970)

    def test_android_and_ios_script_time_tables_match(self):
        android = (ROOT / 'android/ft-perf-test-app/perf-test-app/src/main/java/com/ft/perftest/BrowsingWorkload.java').read_text()
        ios = (ROOT / 'ios/FTPerfTestApp/Sources/PerfBrowsingWorkload.m').read_text()
        for name in ('TIMES', 'LOG_TIMES', 'ACTION_TIMES', 'VIEW_TIMES', 'SCROLL_TIMES'):
            values = []
            for text in (android, ios):
                match = re.search(r'\b' + name + r'\[\]?\s*=\s*\{([^}]+)', text)
                # Java places [] on the type, Objective-C on the variable.
                if not match: match = re.search(r'\b' + name + r'\s*=\s*\{([^}]+)', text)
                values.append([int(value) for value in match[1].split(',')])
            self.assertEqual(*values, name)
        light = self.result['60_light']['steps']; medium = self.result['60_medium']['steps']
        for step in light:
            mixed = medium[round(step['offset'] * 50)]
            self.assertEqual(step['flags'] | 3, mixed['flags'])
            self.assertEqual(step['page'], mixed['page'])
            self.assertEqual(step['ui'], mixed['ui'])

    def test_scheduler_preserves_slots_and_settles_callbacks_once(self):
        row = self.result['normal']
        self.assertEqual(row['sample_target_count'], 4)
        self.assertEqual(row['sample_completed_count'], 4)
        self.assertEqual(row['sample_failed_count'], 0)
        self.assertEqual(row['sample_inflight_count'], 0)
        self.assertGreaterEqual(row['production_duration_ms'], 319)

    def test_expired_slots_and_capacity_rejections_remain_missing(self):
        for key, counter in (('late', 'schedule_late_count'), ('capacity', 'sample_backpressure_count')):
            row = self.result[key]
            self.assertGreater(row[counter], 0)
            self.assertGreater(row['sample_not_started_count'], 0)
            self.assertLess(row['sample_completed_count'], row['sample_target_count'])
            self.assertEqual(row['sample_completed_count'], row['sample_attempted_count'])
            self.assertEqual(row['sample_failed_count'], 0)
            self.assertEqual(row['sample_inflight_count'], 0)


if __name__ == '__main__':
    unittest.main()
