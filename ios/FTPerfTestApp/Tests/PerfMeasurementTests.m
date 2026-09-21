#import <XCTest/XCTest.h>
#import "PerfDurationStats.h"
#import "PerfMetrics.h"
#import "PerfComparison.h"
#import "RunStore.h"
#import "SDKAdapter.h"

@interface PerfRunner (UploadBoundaryTests)
- (void)finish:(NSString *)status;
@end
@interface PerfUploadFixtureAdapter : SDKAdapter
@property BOOL shutDownCalled, flushed;
@end
@implementation PerfUploadFixtureAdapter
- (BOOL)started { return YES; }
- (void)flush { self.flushed = YES; }
- (void)shutdown { self.shutDownCalled = YES; }
@end

@interface PerfUploadBoundaryTests : XCTestCase
@end
@implementation PerfUploadBoundaryTests
- (void)testCompletedWorkloadRetainsUploaderAndNeverClaimsDelivery {
    NSURL *parent = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
    RunStore *store = [[RunStore alloc] initWithRunID:@"fixture" parentDirectory:parent];
    PerfRunner *runner = [PerfRunner new];
    PerfUploadFixtureAdapter *adapter = [PerfUploadFixtureAdapter new];
    [runner setValue:store forKey:@"store"]; [runner setValue:adapter forKey:@"adapter"];
    [runner setValue:@YES forKey:@"hasStartedSDK"];
    [runner setValue:[@{@"start_time_ms":@1,@"performance_eligible":@NO} mutableCopy] forKey:@"metadata"];
    [runner finish:@"completed"];
    NSDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[store.directory URLByAppendingPathComponent:@"summary.json"]] options:0 error:nil];
    XCTAssertEqualObjects(summary[@"workload_status"], @"completed");
    XCTAssertEqualObjects(summary[@"status"], @"upload_pending");
    XCTAssertEqualObjects(summary[@"upload_completion"][@"status"], @"unverified");
    XCTAssertEqualObjects(summary[@"upload_completion"][@"pending_event_count"], NSNull.null);
    XCTAssertEqualObjects(summary[@"upload_completion"][@"safe_to_clear_sdk_storage"], @NO);
    XCTAssertTrue(adapter.flushed); XCTAssertFalse(adapter.shutDownCalled);
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
@end

@interface PerfMeasurementTests : XCTestCase
@end
@implementation PerfMeasurementTests
- (void)testHistogramHasCountScopeAndBoundedQuantiles {
    PerfDurationStats *stats = [PerfDurationStats new];
    XCTAssertEqualObjects([stats fields:@"sample_duration" scope:@"sample"][@"sample_duration_p95_ns"], NSNull.null);
    for (NSUInteger i = 1; i <= 100; i++) [stats addNanoseconds:i * 1000];
    NSDictionary *row = [stats fields:@"sdk_api_duration" scope:@"adapter_groups"];
    XCTAssertEqualObjects(row[@"sdk_api_duration_count"], @100);
    XCTAssertEqualObjects(row[@"sdk_api_duration_scope"], @"adapter_groups");
    double p95 = [row[@"sdk_api_duration_p95_ns"] doubleValue];
    XCTAssertGreaterThanOrEqual(p95, 95000);
    XCTAssertLessThanOrEqual(p95, 95000 * 1.05);
    XCTAssertEqualWithAccuracy([row[@"sdk_api_duration_avg_ns"] doubleValue], 50500, .001);
    XCTAssertNil(row[@"sample_duration_p95_ns"]);
}
- (void)testWeightedNativeSummaryAndAppReportUseAllCoreCPUAndMilliseconds {
    NSURL *parent = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
    RunStore *comparison = [[RunStore alloc] initWithRunID:@"comparison" parentDirectory:parent];
    RunStore *run = [[RunStore alloc] initWithRunID:@"fixture" parentDirectory:[comparison.directory URLByAppendingPathComponent:@"runs"]];
    PerfMetrics *metrics = [[PerfMetrics alloc] initWithStore:run scenario:@"baseline" interval:1];
    [metrics setValue:[@[
        @{@"cpu_process_pct_total":@10, @"cpu_process_pct_single_core":@40, @"sample_interval_ms":@1000},
        @{@"cpu_process_pct_total":@30, @"cpu_process_pct_single_core":@120, @"sample_interval_ms":@3000}
    ] mutableCopy] forKey:@"measuredSamples"];
    NSDictionary *resource = [metrics stop];
    NSDictionary *summary = resource[@"summary"];
    XCTAssertEqualObjects(summary[@"cpu_process_pct_total_avg"], @25);
    XCTAssertEqualObjects(summary[@"cpu_process_pct_single_core_avg"], @100);
    XCTAssertEqualObjects(summary[@"cpu_process_pct_total_coverage_ms"], @4000);
    XCTAssertEqualObjects(summary[@"cpu_process_pct_total_sample_count"], @2);
    XCTAssertEqualObjects(summary[@"memory_phys_footprint_bytes_avg"], NSNull.null);
    [run append:@"resource_samples.jsonl" object:@{@"run_id":@"fixture",@"phase":@"measured",@"elapsed_ms":@1000,
        @"sample_interval_ms":@1000,@"cpu_process_pct_total":@10,@"thread_count":@2,@"disk_run_dir_bytes":@2097152,@"disk_usable_bytes":@10485760}];
    [run append:@"resource_samples.jsonl" object:@{@"run_id":@"fixture",@"phase":@"measured",@"elapsed_ms":@4000,
        @"sample_interval_ms":@3000,@"cpu_process_pct_total":@30,@"thread_count":@10,@"disk_run_dir_bytes":@1048576,@"disk_usable_bytes":@9437184}];
    [run write:@"run.json" object:@{@"run_id":@"fixture",@"platform":@"ios",@"scenario":@"baseline",
        @"evidence_kind":@"synthetic_report_fixture",@"config":@{@"rate_per_second":@20,@"duration_seconds":@4}}];
    [run write:@"summary.json" object:@{@"run_id":@"fixture",@"status":@"completed", @"stress_generated_count":@80, @"resource_summary":resource}];
    [run append:@"stress.jsonl" object:@{@"run_id":@"fixture",@"scenario":@"baseline",@"phase":@"complete",@"value":@80,@"duration_ms":@4000,
        @"sample_target_count":@80,@"sample_attempted_count":@80,@"sample_completed_count":@80,@"sample_failed_count":@0,
        @"issued_rate_per_second":@20,@"sample_not_started_count":@0,@"sample_backpressure_count":@0,@"sample_inflight_peak":@16,
        @"measurement_contract_version":@1,@"sdk_api_duration_p95_ns":@2000000,@"sdk_api_duration_p99_ns":@3000000,@"sdk_api_duration_scope":@"adapter_groups",
        @"sample_duration_p95_ns":@10000000,@"sample_duration_p99_ns":@15000000,@"sample_duration_scope":@"producer_iteration_including_http",
        @"http_duration_p95_ns":@8000000,@"http_duration_p99_ns":@9000000,@"http_duration_scope":@"request_execution_through_response_body",
        @"log_count":@80,@"rum_action_count":@0,@"rum_resource_count":@0,@"rum_error_count":@0}];
    [comparison write:@"run.json" object:@{@"evidence_kind":@"synthetic_report_fixture"}];
    [comparison write:@"comparison.json" object:@{@"cases":@[
        @{@"case_id":@"off", @"path":@"runs/fixture", @"run_id":@"fixture", @"scenario":@"baseline", @"tier":@"light", @"rate":@20}
    ]}];
    NSError *error;
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error], @"%@", error);
    NSDictionary *report = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]] options:0 error:&error];
    XCTAssertEqualObjects(report[@"cases"][0][@"cpu_pct"], @25);
    XCTAssertEqualObjects(report[@"groups"][0][@"issued_rate_per_second"], @20);
    XCTAssertEqualObjects(report[@"groups"][0][@"sample_inflight_peak"], @16);
    XCTAssertEqualObjects(report[@"cases"][0][@"api_p95_ns"], @2000000);
    NSString *html = [NSString stringWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"report.html"] encoding:NSUTF8StringEncoding error:&error];
    XCTAssertTrue([html containsString:@"CPU % / all active cores"]);
    XCTAssertTrue([html containsString:@"SDK call groups p95 ms"]);
    XCTAssertTrue([html containsString:@">2.00</td>"]);
    XCTAssertEqualObjects(report[@"cases"][0][@"cpu_peak"], @30);
    XCTAssertEqualObjects(report[@"cases"][0][@"threads"], @8);
    XCTAssertEqualObjects(report[@"cases"][0][@"threads_peak"], @10);
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_run_dir_bytes_growth"], @(-1048576));
    XCTAssertEqualObjects(report[@"cases"][0][@"network_process_rx_bytes_end"], NSNull.null);
    XCTAssertEqualObjects(report[@"groups"][0][@"statistics"][@"cpu_peak"][@"median"], @30);
    XCTAssertTrue([html containsString:@"data-lang='zh'"]);
    XCTAssertTrue([html containsString:@"SDK Generated Calls"]);
    NSString *preview = [NSTemporaryDirectory() stringByAppendingPathComponent:@"ft-p1-app-report.html"];
    XCTAssertTrue([html writeToFile:preview atomically:YES encoding:NSUTF8StringEncoding error:&error]);
    NSLog(@"P1 report preview: %@", preview);
    NSURL *fixtureExport = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:[@"ft-p1-fixture-" stringByAppendingString:NSUUID.UUID.UUIDString]]];
    XCTAssertTrue([NSFileManager.defaultManager copyItemAtURL:comparison.directory toURL:fixtureExport error:&error]);
    NSLog(@"P1 fixture export: %@", fixtureExport.path);
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
- (void)testRepeatedPeaksCountsAndBaselineRatesStaySeparate {
    NSURL *parent=[NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
    RunStore *comparison=[[RunStore alloc] initWithRunID:@"comparison" parentDirectory:parent];
    NSMutableArray *cases=[NSMutableArray new];
    for (NSUInteger i=0;i<4;i++) {
        NSString *name=[NSString stringWithFormat:@"case-%lu",(unsigned long)i];
        RunStore *run=[[RunStore alloc] initWithRunID:name parentDirectory:[comparison.directory URLByAppendingPathComponent:@"runs"]];
        [run write:@"run.json" object:@{@"config":@{@"duration_seconds":@4}}];
        [run write:@"summary.json" object:@{@"status":@"completed",@"resource_summary":@{@"summary":@{
            @"cpu_process_pct_total_coverage_ms":@4000,@"cpu_process_pct_total_avg":i==0 ? @10 : @30,@"cpu_process_pct_total_max":i==0 ? @40 : @100}}}];
        [run append:@"stress.jsonl" object:@{@"phase":@"complete",@"scenario":@"baseline",@"duration_ms":@4000,@"value":@80,@"log_count":i==0 ? @20 : @80,
            @"sample_duration_quantile_method":i==3 ? @"different_method" : @"nearest_rank"}];
        [cases addObject:@{@"case_id":name,@"path":[@"runs/" stringByAppendingString:name],@"scenario":@"baseline",@"tier":@"light",@"rate":i==2 ? @80 : @20}];
    }
    [comparison write:@"comparison.json" object:@{@"cases":cases}];
    NSError *error;
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error],@"%@",error);
    NSDictionary *result=[NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]] options:0 error:&error];
    XCTAssertEqual([result[@"groups"] count],3);
    NSDictionary *group=result[@"groups"][0];
    XCTAssertEqualObjects(group[@"cpu_pct"],@20);
    XCTAssertEqualObjects(group[@"cpu_peak"],@70);
    XCTAssertEqualObjects(group[@"log_count"],@50);
    XCTAssertEqualObjects(group[@"statistics"][@"cpu_peak"][@"min"],@40);
    XCTAssertEqualObjects(group[@"statistics"][@"cpu_peak"][@"max"],@100);
    XCTAssertEqualObjects(group[@"statistics"][@"cpu_peak"][@"count"],@2);
    XCTAssertEqualObjects(result[@"groups"][1][@"rate"],@80);
    XCTAssertEqualObjects(result[@"groups"][2][@"completed_runs"],@1);
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
@end
