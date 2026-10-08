"""Execute the actual Foundation collectors and verify report/receipt integration."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.request import Request, urlopen
import time

from ios_perf_transport import performance_events, sanitize_receipts, summarize
from generate_report import summarize_resources
from ios_report_presentation import scenario_rows, grid
from transport_collector import TransportCollector

ROOT = Path(__file__).resolve().parents[2]
RUN = '1720000000000-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'


class CollectionReportTests(unittest.TestCase):
    def test_http_receiver_import_and_report_preserve_only_run_scoped_evidence(self):
        from generate_report import generate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            receipt_path = root / 'receipts.jsonl'
            collector = TransportCollector(receipt_path, allow_perf=True).start()
            try:
                body = f'logging,run_id={RUN},perf_phase=measured index=1i,producer=0i,message="private-content" 1'.encode()
                request = Request(collector.url+'/v1/write/logging?token=private-query', data=body, headers={'Authorization': 'private-header'})
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 200)
                for _ in range(100):
                    if collector.snapshot(): break
                    time.sleep(.01)
                receipts = collector.snapshot()
            finally:
                collector.close()
            self.assertEqual(summarize(receipts, RUN)['received_unique_count'], 1)
            self.assertNotIn('private-', receipt_path.read_text())
            run = root / 'run'; run.mkdir()
            (run/'run.json').write_text(json.dumps({'run_id': RUN, 'platform': 'ios', 'scenario': 'sdk_light', 'config': {}}))
            (run/'summary.json').write_text(json.dumps({'status': 'completed'}))
            result = subprocess.run([sys.executable, str(ROOT/'tools/perf/ios_perf_transport.py'),
                                     '--import-receipts', str(receipt_path), '--run-dir', str(run)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            evidence = generate(run)
            self.assertTrue((run/'sdk_transport_receipts.jsonl').is_file())
            self.assertNotIn('sdk_transport', evidence)
            self.assertNotIn('SDK Transport Receipts', (run/'report.html').read_text())

    def test_network_fd_and_database_flow_into_report_with_missing_intervals(self):
        rows = [dict(phase='measured', sample_interval_ms=1000, fd_count=20,
                     network_workload_bytes_per_sec=100, disk_sdk_database_bytes=4096),
                dict(phase='measured', sample_interval_ms=3000, fd_count=24,
                     network_workload_bytes_per_sec=None, disk_sdk_database_bytes=8192)]
        stats = summarize_resources(rows)
        self.assertEqual(stats['fd_count']['avg'], 23)
        self.assertEqual(stats['network_workload_bytes_per_sec']['coverage_ms'], 1000)
        self.assertEqual(stats['disk_sdk_database_bytes']['max'], 8192)
        groups = [dict(conditions={'config': {'rate_per_second': 20}}, paired_deltas={},
                       metrics={'network_workload_bytes_per_sec': {'median': 123},
                                'network_workload_bytes_per_sec_peak': {'max': 456},
                                'fd_count_peak': {'max': 24}}), None, None]
        text = grid('resources', scenario_rows(groups))
        self.assertNotIn('Scenario Workload HTTP Network', text)
        self.assertIn('baseline · FD peak: 24.00', text)
        self.assertIn('File descriptor counts', text)

    def test_receipts_filter_phases_runs_deduplicate_and_do_not_infer_ingestion(self):
        body = (f'logging,run_id={RUN},perf_phase=measured index=1i,producer=0i,message="secret" 1\n'
                f'action,run_id={RUN},perf_phase=warmup index=1i,producer=0i 2\n'
                'logging,run_id=private index=2i,producer=0i 3').encode()
        events = performance_events(body, 'identity')
        self.assertEqual(len(events), 2)
        self.assertNotIn('secret', json.dumps(events))
        rows = [{'performance_events': events, 'time_ms': 123, 'response_status': 200, 'response_sent': True}]*2
        rows.append({'performance_events': [{**events[0], 'index': 2}], 'response_status': 500, 'response_sent': True})
        safe = sanitize_receipts(rows, RUN)
        self.assertTrue(all(e['phase'] == 'measured' for r in safe for e in r['performance_events']))
        result = summarize(safe, RUN)
        self.assertEqual(result['received_unique_count'], 1)
        self.assertEqual(result['duplicate_count'], 1)
        self.assertEqual(result['failed_response_event_count'], 1)
        self.assertNotIn('accepted_count', result)
        self.assertIsNone(summarize(rows, 'another-run')['received_unique_count'])


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'), 'Collectors require Darwin Foundation')
class NativeCollectionTests(unittest.TestCase):
    def test_native_app_disk_summary_matches_shared_missing_and_boundary_semantics(self):
        from report_details import observation_summary
        sources = ROOT / 'ios/FTPerfTestApp/Sources'
        # Execute the production Foundation calculation without starting UIKit,
        # a simulator application, or an SDK uploader.
        comparison = (sources / 'PerfComparison.m').read_text()
        calculation = comparison[comparison.index('static NSDictionary *ReportResources('):comparison.index('@interface PerfComparison ()')]
        presentation = (sources / 'PerfReportPresentation.m').read_text()
        predicate = presentation[presentation.index('BOOL PerfReportNumber('):presentation.index('NSString *PerfReportTrafficValue(')]
        fixtures = [[], [{'phase': 'measured', 'elapsed_ms': n} for n in (100, 400)],
                    [{'phase': 'measured', 'elapsed_ms': 100, 'disk_run_dir_bytes': 0}],
                    [{'phase': 'measured', 'elapsed_ms': n, 'disk_run_dir_bytes': value, 'disk_usable_bytes': 100-n}
                     for n, value in ((0, None), (10, 0), (30, 3), (40, -1))],
                    [{'phase': phase, 'elapsed_ms': n, 'disk_run_dir_bytes': value}
                     for phase, n, value in (('warmup', 0, 999), ('measured', 100, 20), ('measured', 400, 10), ('drain', 500, 999))]]
        fixtures = [list(reversed(rows)) for rows in fixtures]
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            main = folder / 'main.m'
            main.write_text('#import <Foundation/Foundation.h>\n#import <math.h>\n#import "PerfReportCore.h"\n' + predicate + calculation + r'''
int main(int argc, const char **argv) { @autoreleasepool {
    NSArray *fixtures=[NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfFile:@(argv[1])] options:0 error:nil];
    NSMutableArray *results=[NSMutableArray new];
    for (NSArray *rows in fixtures) [results addObject:ReportResources(rows,@{},@1000)];
    NSData *data=[NSJSONSerialization dataWithJSONObject:results options:0 error:nil];
    return data && [data writeToFile:@(argv[2]) atomically:YES] ? 0 : 1;
} }
''')
            shutil.copyfile(ROOT / 'tools/perf/report_core.js', folder / 'report_core.js')
            (folder / 'input.json').write_text(json.dumps(fixtures))
            binary = folder / 'test'
            result = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                                     '-framework', 'Foundation', '-framework', 'JavaScriptCore', '-I', str(sources),
                                     str(main), str(sources / 'PerfReportCore.m'), '-o', str(binary)],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
            result = subprocess.run([str(binary), str(folder / 'input.json'), str(folder / 'output.json')],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
            for rows, native in zip(fixtures, json.loads((folder / 'output.json').read_text())):
                shared = observation_summary(rows)
                self.assertEqual({key: native[key] for key in shared}, shared)

    def test_current_run_disk_metadata_excludes_other_runs_and_symlinks_and_bounds_work(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            main = folder / 'main.m'
            main.write_text(r'''#import "PerfSystemMetrics.h"
#import <sys/stat.h>
#import <unistd.h>
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "failed line %d\n", __LINE__); return 1; } } while (0)
int main(int argc, const char **argv) { @autoreleasepool {
    NSFileManager *manager = NSFileManager.defaultManager;
    NSURL *root = [NSURL fileURLWithPath:@(argv[1]) isDirectory:YES];
    NSURL *run = [root URLByAppendingPathComponent:@"run" isDirectory:YES];
    CHECK([manager createDirectoryAtURL:run withIntermediateDirectories:YES attributes:nil error:nil]);
    NSDictionary *empty = [PerfSystemMetrics diskSnapshotForDirectory:run];
    CHECK([empty[@"disk_run_dir_bytes"] isEqual:@0]);
    CHECK([empty[@"disk_usable_bytes"] isKindOfClass:NSNumber.class]);
    CHECK([empty[@"metric_availability"][@"disk_run_dir_bytes"][@"status"] isEqual:@"available"]);
    CHECK([empty[@"disk_collection"][@"snapshot_atomic"] isEqual:@NO]);
    CHECK([PerfSystemMetrics diskSnapshotForDirectory:nil][@"disk_run_dir_bytes"] == NSNull.null);
    CHECK([PerfSystemMetrics diskSnapshotForDirectory:[root URLByAppendingPathComponent:@"missing"]][@"disk_usable_bytes"] == NSNull.null);
    NSURL *outside = [root URLByAppendingPathComponent:@"other-run.json"];
    CHECK([@"not counted" writeToURL:outside atomically:YES encoding:NSUTF8StringEncoding error:nil]);
    CHECK([PerfSystemMetrics diskSnapshotForDirectory:outside][@"disk_run_dir_bytes"] == NSNull.null);
    NSURL *nested = [run URLByAppendingPathComponent:@"nested" isDirectory:YES];
    CHECK([manager createDirectoryAtURL:nested withIntermediateDirectories:YES attributes:nil error:nil]);
    NSURL *one = [run URLByAppendingPathComponent:@"one.json"];
    NSURL *two = [nested URLByAppendingPathComponent:@"two.jsonl"];
    CHECK([@"hello" writeToURL:one atomically:YES encoding:NSUTF8StringEncoding error:nil]);
    CHECK([@"abc" writeToURL:two atomically:YES encoding:NSUTF8StringEncoding error:nil]);
    CHECK(!symlink(outside.path.fileSystemRepresentation, [run URLByAppendingPathComponent:@"linked-file"].path.fileSystemRepresentation));
    CHECK(!symlink(root.path.fileSystemRepresentation, [run URLByAppendingPathComponent:@"linked-directory"].path.fileSystemRepresentation));
    CHECK([[PerfSystemMetrics diskSnapshotForDirectory:run][@"disk_run_dir_bytes"] integerValue] == 8);
    CHECK([manager removeItemAtURL:one error:nil]);
    CHECK([[PerfSystemMetrics diskSnapshotForDirectory:run][@"disk_run_dir_bytes"] integerValue] == 3);
    NSURL *alias = [root URLByAppendingPathComponent:@"alias"];
    CHECK(!symlink(run.path.fileSystemRepresentation, alias.path.fileSystemRepresentation));
    CHECK([PerfSystemMetrics diskSnapshotForDirectory:alias][@"disk_run_dir_bytes"] == NSNull.null);
    CHECK(!mkfifo([run URLByAppendingPathComponent:@"pipe"].path.fileSystemRepresentation, 0600));
    CHECK([PerfSystemMetrics diskSnapshotForDirectory:run][@"disk_run_dir_bytes"] == NSNull.null);
    CHECK([manager removeItemAtURL:[run URLByAppendingPathComponent:@"pipe"] error:nil]);
    NSURL *large = [root URLByAppendingPathComponent:@"large" isDirectory:YES];
    CHECK([manager createDirectoryAtURL:large withIntermediateDirectories:YES attributes:nil error:nil]);
    for (NSUInteger i = 0; i < 2050; i++) CHECK([manager createFileAtPath:[large.path stringByAppendingPathComponent:[@(i) stringValue]] contents:NSData.data attributes:nil]);
    NSDictionary *bounded = [PerfSystemMetrics diskSnapshotForDirectory:large];
    CHECK(bounded[@"disk_run_dir_bytes"] == NSNull.null);
    NSString *reason = bounded[@"metric_availability"][@"disk_run_dir_bytes"][@"reason"];
    CHECK(([@[@"entry_limit_exceeded", @"duration_limit_exceeded"] containsObject:reason]));
    CHECK([bounded[@"disk_usable_bytes"] isKindOfClass:NSNumber.class]);
    return 0;
} }
''')
            sources = ROOT / 'ios/FTPerfTestApp/Sources'
            binary = folder / 'test'
            result = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                                     '-framework', 'Foundation', '-I', str(sources), str(main),
                                     str(sources / 'PerfSystemMetrics.m'), '-o', str(binary)],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
            result = subprocess.run([str(binary), str(folder)], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])

    def test_actual_collectors_fd_cache_network_discontinuities_and_http_phase_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            main = folder / 'main.m'
            main.write_text(r'''#import "PerfSystemMetrics.h"
#import "PerfHTTPMetrics.h"
#import <fcntl.h>
#import <unistd.h>
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "failed line %d\n", __LINE__); return 1; } } while (0)
@interface Transaction : NSObject
@property int64_t countOfResponseHeaderBytesReceived, countOfResponseBodyBytesReceived, countOfRequestHeaderBytesSent, countOfRequestBodyBytesSent;
@end
@implementation Transaction
@end
@interface Metrics : NSObject
@property NSArray *transactionMetrics;
@end
@implementation Metrics
@end
@interface Task : NSObject
@property NSString *taskDescription;
@end
@implementation Task
@end
int main(int argc, const char **argv) { @autoreleasepool {
    NSDictionary *process = [PerfSystemMetrics processSnapshot];
    CHECK([process[@"disk_sdk_event_cache_bytes"] isEqual:process[@"disk_sdk_database_bytes"]]);
    CHECK([process[@"sdk_event_cache_files"][@"total_bytes"] isEqual:process[@"disk_sdk_event_cache_bytes"]]);
    CHECK([process[@"sdk_event_cache_files"][@"storage_types"] isEqual:@[@"sqlite"]]);
    NSNumber *before = [PerfSystemMetrics fileDescriptorCount]; CHECK([before isKindOfClass:NSNumber.class]);
    int one=open("/dev/null", O_RDONLY), two=dup(one); CHECK(one>=0 && two>=0);
    CHECK([[PerfSystemMetrics fileDescriptorCount] integerValue] == before.integerValue+2);
    close(one); close(two); CHECK([[PerfSystemMetrics fileDescriptorCount] isEqual:before]);
    NSURL *db=[NSURL fileURLWithPath:[@(argv[1]) stringByAppendingPathComponent:@"db"]];
    CHECK([[PerfSystemMetrics databaseBytesAtURL:db] integerValue]==0);
    [@"hello" writeToURL:db atomically:YES encoding:NSUTF8StringEncoding error:nil];
    [@"wal" writeToFile:[db.path stringByAppendingString:@"-wal"] atomically:YES encoding:NSUTF8StringEncoding error:nil];
    CHECK([[PerfSystemMetrics databaseBytesAtURL:db] integerValue]==8);
    symlink(db.path.fileSystemRepresentation, [db.path stringByAppendingString:@"-shm"].fileSystemRepresentation);
    CHECK([PerfSystemMetrics databaseBytesAtURL:db]==NSNull.null);
    NSDictionary *a=@{@"en0":@{@"rx":@100,@"tx":@200}}, *b=@{@"en0":@{@"rx":@300,@"tx":@260}};
    CHECK([[PerfSystemMetrics networkRates:b previous:a seconds:2][@"network_total_rx_bytes_per_sec"] integerValue]==100);
    CHECK([[PerfSystemMetrics networkRates:b previous:a seconds:2][@"network_total_tx_bytes_per_sec"] integerValue]==30);
    CHECK([PerfSystemMetrics networkRates:a previous:b seconds:2][@"network_total_rx_bytes_per_sec"]==NSNull.null);
    CHECK([PerfSystemMetrics networkRates:b previous:nil seconds:2][@"network_total_rx_bytes_per_sec"]==NSNull.null);
    CHECK([PerfSystemMetrics networkRates:b previous:a seconds:0][@"network_total_rx_bytes_per_sec"]==NSNull.null);
    CHECK([PerfSystemMetrics networkRates:@{@"en1":b[@"en0"]} previous:a seconds:2][@"network_total_rx_bytes_per_sec"]==NSNull.null);
    PerfHTTPMetrics *http=[PerfHTTPMetrics new]; Task *task=[Task new]; task.taskDescription=@"warmup";
    Transaction *t=[Transaction new]; t.countOfResponseHeaderBytesReceived=10; t.countOfResponseBodyBytesReceived=90;
    t.countOfRequestHeaderBytesSent=20; t.countOfRequestBodyBytesSent=5;
    Metrics *m=[Metrics new]; m.transactionMetrics=@[t,t];
    [http URLSession:nil task:(id)task didFinishCollectingMetrics:(id)m];
    [http recordCompletionForPhase:@"warmup"];
    CHECK([[http snapshotForPhase:@"warmup"][@"completed_tasks"] integerValue]==1);
    CHECK([[http snapshotForPhase:@"measured"][@"completed_tasks"] integerValue]==0);
    CHECK([[http snapshotForPhase:@"warmup"][@"rx"] integerValue]==200);
    CHECK([[http snapshotForPhase:@"measured"][@"rx"] integerValue]==0);
    task.taskDescription=@"measured"; [http URLSession:nil task:(id)task didFinishCollectingMetrics:(id)m];
    CHECK([[http snapshotForPhase:@"measured"][@"tx"] integerValue]==50);
    m.transactionMetrics=@[]; [http URLSession:nil task:(id)task didFinishCollectingMetrics:(id)m];
    CHECK([[http snapshotForPhase:@"measured"][@"missing_tasks"] integerValue]==1);
    CHECK([[http snapshotForPhase:@"measured"][@"rx"] integerValue]==200);
    t.countOfResponseBodyBytesReceived=-1; m.transactionMetrics=@[t];
    [http URLSession:nil task:(id)task didFinishCollectingMetrics:(id)m];
    CHECK([[http snapshotForPhase:@"measured"][@"missing_tasks"] integerValue]==2);
    return 0;
} }
''')
            sources = ROOT / 'ios/FTPerfTestApp/Sources'
            result = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                                     '-framework', 'Foundation', '-I', str(sources), str(main),
                                     str(sources / 'PerfSystemMetrics.m'), str(sources / 'PerfHTTPMetrics.m'),
                                     '-o', str(folder / 'test')], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
            result = subprocess.run([str(folder / 'test'), str(folder)], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
