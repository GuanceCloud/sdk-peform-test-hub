#import <XCTest/XCTest.h>
#import "PerfDurationStats.h"
#import "PerfMetrics.h"
#import "PerfReportCore.h"
#import "PerfReportPresentation.h"
#import "PerfComparison.h"
#import "RunStore.h"
#import "SDKAdapter.h"
#import "PerfSDKUploadMonitor.h"

@interface PerfReportCoreTests : XCTestCase
@end
@implementation PerfReportCoreTests
- (void)testNetworkTrendUsesMeasuredMeanAndPreservesGapsAndZero {
    NSString *key = @"network_workload_rx_bytes_per_sec";
    NSArray *rows = @[
        @{@"phase":@"warmup", @"elapsed_ms":@0, @"sample_interval_ms":@1000, key:@99999},
        @{@"phase":@"measured", @"elapsed_ms":@1000, @"sample_interval_ms":@1000, key:@1000},
        @{@"phase":@"measured", @"elapsed_ms":@2000, @"sample_interval_ms":@1000, key:NSNull.null},
        @{@"phase":@"measured", @"elapsed_ms":@3000, @"sample_interval_ms":@1000, key:@3000},
        @{@"phase":@"measured", @"elapsed_ms":@3010, @"sample_interval_ms":@10, key:@0}
    ];
    NSString *html = PerfReportTrend(@"Workload HTTP", rows, key, 1);
    XCTAssertTrue([html containsString:@"<small>Measured mean</small> <strong>1.99 KB/s</strong>"]);
    XCTAssertTrue([html containsString:@"L595.00 165.00"]);
    XCTAssertEqualObjects(rows.lastObject[key], @0);
    NSString *unweighted = PerfReportTrend(@"Workload HTTP", @[@{@"phase":@"measured", @"elapsed_ms":@1, key:@1000}], key, 1);
    XCTAssertTrue([unweighted containsString:@"<strong>N/A</strong>"]);
}
- (void)testTrafficUnitsPreserveSmallNonzeroValuesAndTrueZero {
    XCTAssertEqualObjects(PerfReportTrafficValue(.001,YES), @"0.001 B/s");
    XCTAssertEqualObjects(PerfReportTrafficValue(1280,YES), @"1.28 KB/s");
    XCTAssertEqualObjects(PerfReportTrafficValue(1280000,NO), @"1.28 MB");
    XCTAssertEqualObjects(PerfReportTrafficValue(0,YES), @"0.00 B/s");
}
- (void)testNativeCPUCurveUsesCompleteWindowsAndRetainsRawTail {
    NSArray *rows = @[
        @{@"phase":@"warmup", @"elapsed_ms":@999, @"sample_interval_ms":@999, @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@99999},
        @{@"phase":@"measured", @"elapsed_ms":@10995, @"sample_interval_ms":@995, @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@5},
        @{@"phase":@"measured", @"elapsed_ms":@11995, @"sample_interval_ms":@1000, @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@10},
        @{@"phase":@"measured", @"elapsed_ms":@12005, @"sample_interval_ms":@10, @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@1000}
    ];
    NSError *error = nil;
    NSDictionary *view = [PerfReportCore cpuTimeline:rows keys:@[@"cpu_process_pct_total"] error:&error][@"cpu_process_pct_total"];
    XCTAssertNil(error);
    XCTAssertEqualWithAccuracy([view[@"samples"][1][@"value"] doubleValue], 14.95, 1e-9);
    XCTAssertEqualObjects(view[@"samples"][2][@"value"], NSNull.null);
    XCTAssertEqualObjects(view[@"raw_interval_max"], @1000);
    BOOL legacy = YES;
    NSArray *projected = PerfReportCPUWindows(rows, @[@"cpu_process_pct_total"], &legacy);
    XCTAssertFalse(legacy); XCTAssertEqual(projected.count, 3);
    NSString *html = PerfReportTrend(@"CPU", rows, @"cpu_process_pct_total", 1);
    XCTAssertTrue([html containsString:@"14.95"]);
    XCTAssertFalse([html containsString:@"1000.00"]);
    XCTAssertEqualObjects(rows.lastObject[@"cpu_process_pct_total"], @1000);
}
- (void)testConstantWeightedByteCounterRemainsExact {
    NSMutableArray *rows = [NSMutableArray new];
    for (int i=0; i<15; i++) for (NSNumber *interval in @[@997.331,@1000.773,@1001.119,@2.177])
        [rows addObject:@{@"phase":@"measured", @"sample_interval_ms":interval, @"disk_sdk_database_bytes":@12951552}];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore weightedMetrics:rows keys:@[@"disk_sdk_database_bytes"] error:&error];
    XCTAssertNil(error);
    XCTAssertEqualObjects(result[@"disk_sdk_database_bytes"][@"avg"], @12951552);
}
- (void)testCPUWindowPeaksIntegrateShortBoundaryIntervals {
    NSArray *rows = @[
        @{@"phase":@"measured", @"elapsed_ms":@10995, @"sample_interval_ms":@995,
          @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@5, @"cpu_process_pct_single_core":@50},
        @{@"phase":@"measured", @"elapsed_ms":@11995, @"sample_interval_ms":@1000,
          @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@10, @"cpu_process_pct_single_core":@100},
        @{@"phase":@"measured", @"elapsed_ms":@12005, @"sample_interval_ms":@10,
          @"cpu_peak_window_ms":@1000, @"cpu_process_pct_total":@1000, @"cpu_process_pct_single_core":@10000}
    ];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore weightedMetrics:rows
        keys:@[@"cpu_process_pct_total", @"cpu_process_pct_single_core"] error:&error];
    XCTAssertNil(error);
    NSDictionary *cpu = result[@"cpu_process_pct_total"];
    XCTAssertEqualWithAccuracy([cpu[@"max"] doubleValue], 14.95, 1e-9);
    XCTAssertEqualWithAccuracy([cpu[@"avg"] doubleValue], 24975.0/2005, 1e-9);
    XCTAssertEqualObjects(cpu[@"raw_interval_max"], @1000);
    XCTAssertEqualObjects(cpu[@"peak_sample_count"], @2);
    XCTAssertEqualObjects(cpu[@"peak_coverage_ms"], @2000);
    XCTAssertEqualObjects(cpu[@"peak_incomplete_duration_ms"], @5);
    XCTAssertEqualWithAccuracy([result[@"cpu_process_pct_single_core"][@"max"] doubleValue], 149.5, 1e-9);
}
- (void)testBundledCoreCalculatesWeightedResourcesOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"resource_weighted" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore weightedMetrics:fixture[@"rows"] keys:fixture[@"keys"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"]) {
        NSDictionary *expected = fixture[@"expected"][key];
        for (NSString *field in expected) XCTAssertEqualObjects(result[key][field], expected[field]);
    }
}
- (void)testBundledCoreCalculatesMergedFrameTimingOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"frame_timing" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore frameTimings:fixture[@"cases"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"]) {
        NSDictionary *expected = fixture[@"expected"][key];
        for (NSString *field in expected) XCTAssertEqualObjects(result[key][field], expected[field]);
    }
    XCTAssertEqualWithAccuracy([result[@"merged_windows"][@"render_fps"] doubleValue], 20000.0/290.0, 0.0000001);
    XCTAssertEqualObjects(result[@"missing_intervals"][@"render_fps"], @0);
}
- (void)testBundledCoreInterpretsDurationScopesOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"duration_scopes" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore durationStatistics:fixture[@"cases"] error:&error];
    XCTAssertNil(error);
    for (NSString *caseID in fixture[@"expected"]) {
        NSDictionary *durations=fixture[@"expected"][caseID];
        for (NSString *prefix in durations) {
            NSDictionary *expected=durations[prefix];
            for (NSString *field in expected) XCTAssertEqualObjects(result[caseID][prefix][field], expected[field]);
        }
    }
}
- (void)testBundledCoreSummarizesReportStatusOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"report_status" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    for (NSString *caseID in fixture[@"expected"]) {
        NSError *error=nil;
        NSDictionary *result=[PerfReportCore reportStatus:fixture[@"inputs"][caseID] error:&error];
        XCTAssertNil(error);
        for (NSString *field in fixture[@"expected"][caseID])
            XCTAssertEqualObjects(result[field], fixture[@"expected"][caseID][field]);
    }
}
- (void)testBundledCoreEvaluatesWorkloadValidityOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"workload_validity" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore workloadValidity:fixture[@"cases"] error:&error];
    XCTAssertNil(error);
    for (NSString *caseID in fixture[@"expected"]) {
        XCTAssertEqualObjects(result[caseID][@"eligible"], fixture[@"expected"][caseID][@"eligible"]);
        XCTAssertEqualObjects(result[caseID][@"reasons"], fixture[@"expected"][caseID][@"reasons"]);
    }
}
- (void)testBundledCoreCalculatesWorkloadThroughputOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"workload_throughput" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore workloadThroughput:fixture[@"cases"] error:&error];
    XCTAssertNil(error);
    for (NSString *caseID in fixture[@"expected"])
        XCTAssertEqualObjects(result[caseID], fixture[@"expected"][caseID]);
}
- (void)testBundledCoreEvaluatesVersionedAcceptanceOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"acceptance_rules" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSDictionary *input = fixture[@"input"];
    NSError *error = nil;
    NSDictionary *evaluation = [PerfReportCore evaluateAcceptance:input error:&error];
    XCTAssertNil(error);
    XCTAssertEqualObjects(evaluation[@"verdict"], @"pass");
    XCTAssertEqualObjects(evaluation[@"threshold_version"], @"fixture-v1");
    NSMutableDictionary *virtualInput = [input mutableCopy];
    NSMutableDictionary *virtualTarget = [input[@"target"] mutableCopy];
    virtualTarget[@"simulator"] = @YES;
    virtualInput[@"target"] = virtualTarget;
    NSDictionary *virtualResult = [PerfReportCore evaluateAcceptance:virtualInput error:&error];
    XCTAssertNil(error);
    XCTAssertEqualObjects(virtualResult[@"verdict"], @"inconclusive");
    NSDictionary *status = @{@"execution":@"completed", @"measurement":@"valid",
                             @"delivery":@"confirmed", @"verdict":@"inconclusive"};
    NSDictionary *report = [PerfReportCore reportStatus:@{@"cases":@{@"sdk_light":status},
                                                        @"acceptance":input,
                                                        @"analysis_ready":@YES} error:&error];
    XCTAssertNil(error);
    XCTAssertEqualObjects(report[@"verdict"], @"pass");
}
- (void)testBundledCoreCalculatesRepeatedMediansOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"repeated_stats" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore repeatedMetrics:fixture[@"series"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"]) {
        NSDictionary *expected = fixture[@"expected"][key];
        for (NSString *field in expected) XCTAssertEqualObjects(result[key][field], expected[field]);
    }
}
- (void)testBundledCoreCalculatesPairedDifferencesOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"paired_deltas" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore pairedDeltas:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"]) {
        NSDictionary *expected = fixture[@"expected"][key];
        for (NSString *field in expected) {
            if ([key isEqual:@"near_zero"] && [field isEqual:@"absolute"])
                XCTAssertEqualWithAccuracy([result[key][field] doubleValue], [expected[field] doubleValue], 0.0000001);
            else XCTAssertEqualObjects(result[key][field], expected[field]);
        }
    }
}
- (void)testBundledCoreNormalizesStatusDimensionsOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"status_dimensions" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore statusDimensions:fixture[@"cases"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"]) {
        NSDictionary *expected = fixture[@"expected"][key];
        for (NSString *field in expected) XCTAssertEqualObjects(result[key][field], expected[field]);
    }
    XCTAssertTrue([result[@"unproved_pass"][@"sources"][@"delivery"] containsString:@"verified SDK upload and queue evidence missing"]);
}
- (void)testBundledCoreChecksPairContractsOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"contract_pairs" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore contractPairReasons:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    XCTAssertEqualObjects(result[@"matching"][@"reasons"], fixture[@"expected"][@"matching"]);
    XCTAssertEqualObjects(result[@"different_workload"][@"reasons"], fixture[@"expected"][@"different_workload"]);
    for (NSString *reason in fixture[@"expected"][@"legacy_unidentified_contains"])
        XCTAssertTrue([[result[@"legacy_unidentified"][@"reasons"] componentsJoinedByString:@"; "] containsString:reason]);
}
- (void)testBundledCoreChecksStrictPairPrerequisitesOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"strict_pairs" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore strictPairPrerequisites:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"])
        XCTAssertEqualObjects(result[key][@"reasons"], fixture[@"expected"][key]);
}
- (void)testBundledCoreChecksPairIdentityOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"pair_identity" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore pairIdentityReasons:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"])
        XCTAssertEqualObjects(result[key][@"reasons"], fixture[@"expected"][key]);
}
- (void)testBundledCoreChecksPairWorkloadOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"pair_workload" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore pairWorkloadReasons:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"])
        XCTAssertEqualObjects(result[key], fixture[@"expected"][key]);
}
- (void)testBundledCoreChecksPairContextOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"pair_context" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore pairContextReasons:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"])
        XCTAssertEqualObjects(result[key][@"reasons"], fixture[@"expected"][key]);
}
- (void)testBundledCoreChecksReplayPairOffline {
    NSURL *fixtureURL = [[NSBundle bundleForClass:self.class] URLForResource:@"replay_pair" withExtension:@"json"];
    XCTAssertNotNil(fixtureURL);
    NSDictionary *fixture = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:fixtureURL]
        options:0 error:nil];
    NSError *error = nil;
    NSDictionary *result = [PerfReportCore replayPairReasons:fixture[@"pairs"] error:&error];
    XCTAssertNil(error);
    for (NSString *key in fixture[@"expected"])
        XCTAssertEqualObjects(result[key][@"reasons"], fixture[@"expected"][key]);
}
@end

@interface PerfRunner (UploadBoundaryTests)
- (void)finish:(NSString *)status;
@end
@interface PerfSDKUploadMonitor (UploadObserverTests)
+ (BOOL)observesUploadPath:(NSString *)path;
- (void)observeUploadResponse:(NSHTTPURLResponse *)response data:(NSData *)data error:(NSError *)error;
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
    XCTAssertEqualObjects(summary[@"status"], @"failed");
    XCTAssertEqualObjects(summary[@"upload_completion"][@"status"], @"unverified");
    XCTAssertEqualObjects(summary[@"upload_completion"][@"pending_event_count"], NSNull.null);
    XCTAssertEqualObjects(summary[@"upload_completion"][@"safe_to_clear_sdk_storage"], @NO);
    // This fixture calls finish directly; flushing belongs to the preceding
    // drain phase and must not be inferred from finalization.
    XCTAssertFalse(adapter.flushed); XCTAssertFalse(adapter.shutDownCalled);
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
- (void)testObservedEmptyQueuesStillRetainSDKStorage {
    NSURL *parent = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
    RunStore *store = [[RunStore alloc] initWithRunID:@"fixture-empty" parentDirectory:parent];
    PerfRunner *runner = [PerfRunner new];
    PerfUploadFixtureAdapter *adapter = [PerfUploadFixtureAdapter new];
    [runner setValue:store forKey:@"store"]; [runner setValue:adapter forKey:@"adapter"];
    [runner setValue:@YES forKey:@"hasStartedSDK"];
    [runner setValue:@YES forKey:@"queueDrained"];
    [runner setValue:@{@"readable":@YES, @"empty":@YES, @"database_record_count":@0,
                       @"replay_pending_file_count":@0, @"inflight_request_count":@0, @"upload_failure_count":@3, @"upload_rejected_count":@0, @"http_400_count":@0} forKey:@"drainSnapshot"];
    [runner setValue:@3 forKey:@"emptySamples"];
    [runner setValue:[@{@"start_time_ms":@1, @"performance_eligible":@NO} mutableCopy] forKey:@"metadata"];
    [runner finish:@"completed"];
    NSDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[store.directory URLByAppendingPathComponent:@"summary.json"]] options:0 error:nil];
    XCTAssertEqualObjects(summary[@"workload_status"], @"completed");
    XCTAssertEqualObjects(summary[@"status"], @"completed");
    XCTAssertEqualObjects(summary[@"delivery_status"], @"unknown");
    XCTAssertEqualObjects(summary[@"upload_completion"][@"next_round_blocked"], @NO);
    XCTAssertEqualObjects(summary[@"upload_completion"][@"status"], @"queue_empty");
    XCTAssertEqualObjects(summary[@"upload_completion"][@"safe_to_clear_sdk_storage"], @NO);
    XCTAssertEqualObjects(summary[@"upload_completion"][@"sdk_storage_retained"], @YES);
    XCTAssertFalse(adapter.shutDownCalled);
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
- (void)testUploadObserverExcludesConfigurationFetches {
    XCTAssertFalse([PerfSDKUploadMonitor observesUploadPath:@"/v1/datakit/pull"]);
    XCTAssertFalse([PerfSDKUploadMonitor observesUploadPath:@"/v1/env_variable"]);
    for (NSString *path in @[@"/v1/write/logging", @"/v1/write/rum", @"/v1/write/rum/replay", @"/v1/write/rum/replay_assets", @"/v1/check/rum/replay_assets"])
        XCTAssertTrue([PerfSDKUploadMonitor observesUploadPath:path]);
    XCTAssertTrue([PerfSDKUploadMonitor observesUploadPath:nil]);
}
- (void)testUploadObserverSeparatesRecoveredRetriesFromDiscardedResponses {
    PerfSDKUploadMonitor *adapter = [PerfSDKUploadMonitor new];
    NSURL *url = [NSURL URLWithString:@"http://localhost/v1/write/logging"];
    [adapter observeUploadResponse:nil data:nil error:[NSError errorWithDomain:NSURLErrorDomain code:NSURLErrorTimedOut userInfo:nil]];
    for (NSNumber *code in @[@403, @429, @503, @200]) {
        NSHTTPURLResponse *response = [[NSHTTPURLResponse alloc] initWithURL:url statusCode:code.integerValue HTTPVersion:@"HTTP/1.1" headerFields:nil];
        [adapter observeUploadResponse:response data:nil error:nil];
    }
    XCTAssertEqualObjects([adapter valueForKey:@"uploadFailureCount"], @4);
    XCTAssertEqualObjects([adapter valueForKey:@"uploadRejectedCount"], @0);
    XCTAssertEqualObjects([adapter valueForKey:@"uploadSuccessCount"], @1);
    for (NSNumber *code in @[@400, @404]) {
        NSHTTPURLResponse *response = [[NSHTTPURLResponse alloc] initWithURL:url statusCode:code.integerValue HTTPVersion:@"HTTP/1.1" headerFields:nil];
        [adapter observeUploadResponse:response data:nil error:nil];
    }
    XCTAssertEqualObjects([adapter valueForKey:@"uploadRejectedCount"], @2);
    XCTAssertEqualObjects([adapter valueForKey:@"http400Count"], @1);
}
- (void)testTimeoutAndDiscardedBatchesNeverBecomeSuccessfulDrain {
    for (NSString *state in @[@"timeout", @"failed"]) {
        NSURL *parent = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
        RunStore *store = [[RunStore alloc] initWithRunID:@"fixture-error" parentDirectory:parent];
        PerfRunner *runner = [PerfRunner new];
        [runner setValue:store forKey:@"store"];
        [runner setValue:@YES forKey:@"hasStartedSDK"];
        BOOL failed = [state isEqual:@"failed"];
        [runner setValue:@(failed) forKey:@"queueDrained"];
        [runner setValue:@(!failed) forKey:@"drainTimedOut"];
        [runner setValue:@{@"empty":@(failed), @"database_record_count":failed ? @0 : @5,
            @"http_400_count":failed ? @1 : @0, @"upload_failure_count":failed ? @1 : @0} forKey:@"drainSnapshot"];
        [runner setValue:[@{@"start_time_ms":@1, @"performance_eligible":@NO} mutableCopy] forKey:@"metadata"];
        [runner finish:@"completed"];
        NSDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[store.directory URLByAppendingPathComponent:@"summary.json"]] options:0 error:nil];
        XCTAssertEqualObjects(summary[@"status"], @"upload_pending");
        XCTAssertEqualObjects(summary[@"workload_status"], @"completed");
        XCTAssertEqualObjects(summary[@"upload_completion"][@"status"], state);
        XCTAssertEqualObjects(summary[@"upload_completion"][@"next_round_blocked"], @YES);
        XCTAssertEqualObjects(summary[@"upload_completion"][@"safe_to_clear_sdk_storage"], @NO);
        [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
    }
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
    [comparison write:@"run.json" object:@{@"evidence_kind":@"synthetic_report_fixture",
        @"requested_config":@{@"mode":@"compatibility",@"sample_rate":@100}}];
    [comparison write:@"comparison.json" object:@{@"cases":@[
        @{@"case_id":@"off", @"path":@"runs/fixture", @"run_id":@"fixture", @"scenario":@"baseline", @"tier":@"light", @"rate":@20}
    ]}];
    NSError *error;
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error], @"%@", error);
    NSDictionary *report = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]] options:0 error:&error];
    XCTAssertEqualObjects(report[@"cases"][0][@"cpu_pct"], @25);
    XCTAssertEqualObjects(report[@"cases"][0][@"status_dimensions"][@"execution"], @"completed");
    XCTAssertEqualObjects(report[@"cases"][0][@"status_dimensions"][@"measurement"], @"exploratory");
    XCTAssertEqualObjects(report[@"cases"][0][@"status_dimensions"][@"delivery"], @"unknown");
    XCTAssertEqualObjects(report[@"cases"][0][@"status_dimensions"][@"verdict"], @"not_applicable");
    XCTAssertEqualObjects(report[@"groups"][0][@"issued_rate_per_second"], @20);
    XCTAssertEqualObjects(report[@"groups"][0][@"sample_inflight_peak"], @16);
    XCTAssertEqualObjects(report[@"cases"][0][@"api_p95_ns"], @2000000);
    NSString *html = [NSString stringWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"report.html"] encoding:NSUTF8StringEncoding error:&error];
    NSUInteger previous=0;
    for (NSString *key in @[@"summary",@"environment",@"cases",@"performance",@"comparisons",@"specialized",@"correctness",@"evidence"]) {
        NSRange position=[html rangeOfString:[NSString stringWithFormat:@"id='section-%@'",key]];
        XCTAssertNotEqual(position.location,NSNotFound);
        XCTAssertGreaterThan(position.location,previous);
        previous=position.location;
    }
    XCTAssertEqual([[html componentsSeparatedByString:@"class='report-section'"] count]-1,8);
    XCTAssertTrue([html containsString:@"&quot;sample_rate&quot; : 100"]);
    XCTAssertTrue([html containsString:@"CPU % / all active cores"]);
    XCTAssertTrue([html containsString:@"SDK call groups p95 ms"]);
    XCTAssertTrue([html containsString:@">2.00</td>"]);
    XCTAssertEqualObjects(report[@"cases"][0][@"cpu_peak"], @30);
    XCTAssertEqualObjects(report[@"cases"][0][@"threads"], @8);
    XCTAssertEqualObjects(report[@"cases"][0][@"threads_peak"], @10);
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_run_dir_bytes_growth"], @(-1048576));
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_sample_count"], @2);
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_observation_span_ms"], @3000);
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
    // Resource timestamps cannot stand in for missing disk observations.
    NSURL *samplesURL=[run.directory URLByAppendingPathComponent:@"resource_samples.jsonl"];
    NSString *samples=@"{\"phase\":\"measured\",\"elapsed_ms\":1000}\n{\"phase\":\"measured\",\"elapsed_ms\":4000,\"disk_run_dir_bytes\":0}\n";
    XCTAssertTrue([samples writeToURL:samplesURL atomically:YES encoding:NSUTF8StringEncoding error:&error]);
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error]);
    report=[NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]] options:0 error:&error];
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_sample_count"], @1);
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_observation_span_ms"], NSNull.null);
    XCTAssertEqualObjects(report[@"cases"][0][@"disk_run_dir_bytes_growth"], NSNull.null);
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
- (void)testAppReportRecordsEligiblePairedDifferenceAndMissingMetric {
    NSURL *parent=[NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
    RunStore *comparison=[[RunStore alloc] initWithRunID:@"comparison" parentDirectory:parent];
    NSMutableArray *cases=[NSMutableArray new];
    for (NSString *name in @[@"off",@"on"]) {
        RunStore *run=[[RunStore alloc] initWithRunID:name parentDirectory:[comparison.directory URLByAppendingPathComponent:@"runs"]];
        [run write:@"run.json" object:@{@"config":@{@"duration_seconds":@4}}];
        [run write:@"summary.json" object:@{@"status":@"completed",@"resource_summary":@{@"summary":@{
            @"cpu_process_pct_total_avg":[name isEqual:@"off"] ? @10 : @15,
            @"cpu_process_pct_total_coverage_ms":@4000}}}];
        NSMutableDictionary *stress=[@{@"phase":@"complete",@"scenario":[name isEqual:@"off"] ? @"baseline" : @"sdk_light",
            @"duration_ms":@4000,@"value":@80,@"scheduler":@"fixed"} mutableCopy];
        if ([name isEqual:@"on"]) [stress addEntriesFromDictionary:@{
            @"api_call_count":@12,@"api_call_p95_ns":@5000000,@"api_call_p99_ns":@8000000,
            @"sample_completed_count":@64,@"completed_rate_per_second":@999}];
        [run append:@"stress.jsonl" object:stress];
        NSMutableArray *intervals=[NSMutableArray new];
        for (NSUInteger index=0; index<19; index++) [intervals addObject:@10];
        [intervals addObject:@100];
        if ([name isEqual:@"on"]) [run append:@"frame_samples.jsonl" object:@{
            @"phase":@"measured",@"source":@"CADisplayLink",@"frame_times_ms":intervals,
            @"frame_count":@20,@"foreground_duration_ms":@4000,@"slow_frame_count":@1}];
        NSMutableDictionary *entry=[@{@"case_id":name,@"path":[@"runs/" stringByAppendingString:name],
            @"scenario":[name isEqual:@"off"] ? @"baseline" : @"sdk_light",@"tier":@"light",@"rate":@20} mutableCopy];
        if ([name isEqual:@"on"]) entry[@"baseline_case_id"]=@"off";
        [cases addObject:entry];
    }
    [comparison write:@"comparison.json" object:@{@"cases":cases}];
    NSError *error=nil;
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error],@"%@",error);
    NSDictionary *report=[NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]] options:0 error:&error];
    NSDictionary *sdk=report[@"cases"][1];
    XCTAssertEqualObjects(report[@"report_status"][@"verdict"],@"inconclusive");
    XCTAssertTrue([report[@"report_status"][@"reasons"] containsObject:@"Independent comparison eligibility is unverified"]);
    NSDictionary *baseline=report[@"cases"][0];
    XCTAssertEqualObjects(baseline[@"frame_count"],NSNull.null);
    XCTAssertEqualObjects(baseline[@"frame_coverage_ms"],NSNull.null);
    XCTAssertEqualObjects(baseline[@"frame_time_availability_reason"],@"No valid measured frame windows");
    XCTAssertEqualObjects(sdk[@"pair_eligible"],@YES);
    XCTAssertEqualObjects(sdk[@"actual_rate"],@16);
    XCTAssertEqualObjects(sdk[@"throughput_ratio"],@0.8);
    XCTAssertEqualObjects(sdk[@"throughput_count_source"],@"sample_completed_count");
    XCTAssertEqualObjects(sdk[@"strict_pair_eligible"],@NO);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Missing or unsupported measurement contract"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Current delivery is not verified as confirmed"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Versioned workload definition is unavailable"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Reference is not an SDK-off baseline"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"SDK cache isolation is unverified"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Different or missing workload rate_per_second"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Different or missing measurement sample interval"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Different or missing device"]);
    XCTAssertTrue([sdk[@"strict_pair_reason_text"] containsString:@"Same-process comparison"]);
    XCTAssertEqualObjects(sdk[@"pair_calculation_status"],@"computed");
    XCTAssertEqualObjects(sdk[@"delta_cpu_pct"],@5);
    XCTAssertEqualObjects(sdk[@"delta_cpu_pct_relative_pct"],@50);
    XCTAssertEqualObjects(sdk[@"delta_footprint_bytes"],NSNull.null);
    XCTAssertEqualObjects(sdk[@"frame_time_p95_ms"],@10);
    XCTAssertEqualObjects(sdk[@"frame_time_p99_ms"],@100);
    XCTAssertEqualObjects(sdk[@"frame_interval_count"],@20);
    XCTAssertEqualObjects(sdk[@"frame_time_quantile_method"],@"nearest_rank");
    XCTAssertEqualObjects(sdk[@"sdk_api_duration_p95_ms"],@5);
    XCTAssertEqualObjects(sdk[@"sdk_api_duration_scope"],@"legacy_adapter_groups_excluding_http_wait");
    XCTAssertEqualObjects(sdk[@"sdk_api_duration_count"],@12);
    XCTAssertEqualObjects(baseline[@"sdk_api_duration_p95_ms"],NSNull.null);
    NSString *html=[NSString stringWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"report.html"] encoding:NSUTF8StringEncoding error:&error];
    XCTAssertTrue([html containsString:@"Strict pair eligibility"]);
    XCTAssertTrue([html containsString:@"Same-process comparison does not establish independent isolation"]);
    XCTAssertTrue([html containsString:@"Frame P95 ms"]);
    NSString *preview=[NSTemporaryDirectory() stringByAppendingPathComponent:@"ft-pair-contract-preview.html"];
    XCTAssertTrue([html writeToFile:preview atomically:YES encoding:NSUTF8StringEncoding error:&error]);
    NSLog(@"Pair contract report preview: %@",preview);
    NSURL *pendingSummary=[comparison.directory URLByAppendingPathComponent:@"runs/on/summary.json"];
    NSData *pendingData=[NSJSONSerialization dataWithJSONObject:@{@"status":@"upload_pending"}
        options:0 error:&error];
    XCTAssertTrue([pendingData writeToURL:pendingSummary options:NSDataWritingAtomic error:&error]);
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error],@"%@",error);
    NSDictionary *pendingReport=[NSJSONSerialization JSONObjectWithData:
        [NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]]
        options:0 error:&error];
    NSDictionary *pendingCase=pendingReport[@"cases"][1];
    XCTAssertEqualObjects(pendingCase[@"quality_eligible"],@NO);
    XCTAssertTrue([pendingCase[@"quality_reasons"] containsObject:@"Run is not completed"]);
    XCTAssertEqualObjects(pendingReport[@"report_status"][@"delivery"],@"pending");
    pendingData=[NSJSONSerialization dataWithJSONObject:@{@"status":@"upload_pending",@"workload_status":@"completed"}
        options:0 error:&error];
    XCTAssertTrue([pendingData writeToURL:pendingSummary options:NSDataWritingAtomic error:&error]);
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.directory error:&error],@"%@",error);
    NSDictionary *observedReport=[NSJSONSerialization JSONObjectWithData:
        [NSData dataWithContentsOfURL:[comparison.directory URLByAppendingPathComponent:@"comparison_summary.json"]]
        options:0 error:&error];
    XCTAssertEqualObjects(observedReport[@"cases"][1][@"quality_eligible"],@YES);
    XCTAssertEqualObjects(observedReport[@"report_status"][@"delivery"],@"pending");
    XCTAssertEqualObjects(observedReport[@"report_status"][@"verdict"],@"inconclusive");
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
@end
