#import <XCTest/XCTest.h>
#import "PerfConfig.h"
#import "RunStore.h"
#import "SDKAdapter.h"
#import "PerfRunner.h"
#import "NetworkProbeRun.h"

@interface PerfRunner (UploadBoundaryTest)
- (NSDictionary *)uploadBoundary;
@end

@interface PerfConfigTests : XCTestCase
@end
@implementation PerfConfigTests
- (void)testUploadBoundaryExportsCanonicalBlockedBoolean {
    NSURL *parent = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
    RunStore *store = [[RunStore alloc] initWithRunID:@"test-upload-boundary" parentDirectory:parent];
    PerfRunner *runner = [PerfRunner new];
    [runner setValue:store forKey:@"store"];
    [runner setValue:@{@"isolation_evidence":@{}} forKey:@"metadata"];
    for (NSDictionary *state in @[@{@"sdk":@NO,@"drained":@NO,@"rejected":@0,@"blocked":@NO},
                                   @{@"sdk":@YES,@"drained":@NO,@"rejected":@0,@"blocked":@YES},
                                   @{@"sdk":@YES,@"drained":@YES,@"rejected":@0,@"blocked":@NO},
                                   @{@"sdk":@YES,@"drained":@YES,@"rejected":@1,@"blocked":@YES}]) {
        [runner setValue:state[@"sdk"] forKey:@"hasStartedSDK"];
        [runner setValue:state[@"drained"] forKey:@"queueDrained"];
        [runner setValue:@{@"upload_rejected_count":state[@"rejected"],@"http_400_count":@0} forKey:@"drainSnapshot"];
        NSData *data = [NSJSONSerialization dataWithJSONObject:runner.uploadBoundary options:0 error:nil];
        NSDictionary *decoded = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSNumber *flag = decoded[@"next_round_blocked"];
        XCTAssertEqual(CFGetTypeID((__bridge CFTypeRef)flag), CFBooleanGetTypeID());
        XCTAssertEqualObjects(flag, state[@"blocked"]);
    }
    [NSFileManager.defaultManager removeItemAtURL:parent error:nil];
}
- (void)testRUMNetworkProbeRequiresManualSamplingAndSafeWorkloadBase {
    NSMutableDictionary *profile = self.profile;
    profile[@"modules"] = [@{@"log":@NO, @"rum":@YES, @"trace":@YES, @"replay":@NO} mutableCopy];
    NetworkProbeRun *run = [NetworkProbeRun new]; __block NSString *message;
    run.progress = ^(NSString *value) { message = value; };
    PerfConfig *config = [PerfConfig fromDictionary:profile error:nil]; config.datakitURL = @"http://127.0.0.1:1";
    [run start:config]; XCTAssertFalse(run.running); XCTAssertNil(run.store); XCTAssertTrue([message containsString:@"autoSync=false"]);
    profile[@"sdk_config"][@"FTSDKConfig"][@"autoSync"] = @NO;
    config = [PerfConfig fromDictionary:profile error:nil]; config.datakitURL = @"http://127.0.0.1:1";
    config.requestURL = @"https://fixture.invalid/?token=synthetic";
    [run start:config]; XCTAssertFalse(run.running); XCTAssertNil(run.store); XCTAssertTrue([message containsString:@"without credentials"]);
}
- (void)testNetworkProbeRejectsUnrelatedModulesAndMissingCollector {
    NetworkProbeRun *run = [NetworkProbeRun new];
    __block NSString *message;
    run.progress = ^(NSString *value) { message = value; };
    [run start:[PerfConfig fromDictionary:PerfConfig.defaultProfile error:nil]];
    XCTAssertFalse(run.running); XCTAssertNil(run.store); XCTAssertTrue([message containsString:@"Log-only"]);
    NSMutableDictionary *profile = self.profile;
    profile[@"modules"] = [@{@"log":@YES, @"rum":@NO, @"trace":@NO, @"replay":@NO} mutableCopy];
    [run start:[PerfConfig fromDictionary:profile error:nil]];
    XCTAssertFalse(run.running); XCTAssertNil(run.store); XCTAssertTrue([message containsString:@"collector URL"]);
    profile[@"sdk_config"][@"FTLoggerConfig"][@"sampleRate"] = @50;
    PerfConfig *config = [PerfConfig fromDictionary:profile error:nil]; config.datakitURL = @"http://127.0.0.1:1";
    [run start:config];
    XCTAssertFalse(run.running); XCTAssertNil(run.store); XCTAssertTrue([message containsString:@"sampleRate=100"]);
}
- (void)testBaselineRefusesAnyEarlierSDKInitialization {
    PerfConfig *config = [PerfConfig fromDictionary:PerfConfig.defaultProfile error:nil];
    config.rumAppID = @"synthetic-offline-test";
    SDKAdapter *adapter = [SDKAdapter new];
    [adapter start:config]; [adapter shutdown];
    XCTAssertTrue(SDKAdapter.hasInitializedInProcess);
    PerfRunner *freshRunner = [PerfRunner new];
    [freshRunner start:config scenario:@"baseline" baselineRate:20];
    XCTAssertFalse(freshRunner.running);
    XCTAssertNil(freshRunner.store);
}
- (NSMutableDictionary *)profile {
    NSData *data = [NSJSONSerialization dataWithJSONObject:PerfConfig.defaultProfile options:0 error:nil];
    return [NSJSONSerialization JSONObjectWithData:data options:NSJSONReadingMutableContainers error:nil];
}
- (void)testDefaultAndCredentialRedaction {
    NSError *error; PerfConfig *config = [PerfConfig fromDictionary:self.profile error:&error];
    XCTAssertNotNil(config); XCTAssertNil(error);
    config.clientToken = @"secret-sentinel"; config.datawayURL = @"https://private.invalid/path"; config.rumAppID = @"private-app-id";
    NSString *json = [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:config.redacted options:0 error:nil] encoding:NSUTF8StringEncoding];
    XCTAssertFalse([json containsString:@"secret-sentinel"]); XCTAssertFalse([json containsString:@"private.invalid"]); XCTAssertFalse([json containsString:@"private-app-id"]);
}
- (void)testSamplingAndNativeMinimum {
    NSMutableDictionary *profile = self.profile; profile[@"sdk_config"][@"FTLoggerConfig"][@"sampleRate"] = @0.5;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
    profile = self.profile; profile[@"sdk_config"][@"FTSDKConfig"][@"syncPageSize"] = @1;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
    profile = self.profile; profile[@"workload"][@"duration_seconds"] = @25.0;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
    profile = self.profile; profile[@"sdk_config"][@"FTLoggerConfig"][@"sampleRate"] = @25.0;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
}
- (void)testLogAndTraceSamplingAcceptZero25And100Percent {
    for (NSNumber *percent in @[@0, @25, @100]) {
        NSMutableDictionary *profile = self.profile;
        profile[@"sdk_config"][@"FTLoggerConfig"][@"sampleRate"] = percent;
        profile[@"sdk_config"][@"FTTraceConfig"][@"sampleRate"] = percent;
        PerfConfig *config = [PerfConfig fromDictionary:profile error:nil];
        XCTAssertNotNil(config);
        XCTAssertEqualObjects(config.sdk[@"FTLoggerConfig"][@"sampleRate"], percent);
        XCTAssertEqualObjects(config.sdk[@"FTTraceConfig"][@"sampleRate"], percent);
    }
}
- (void)testRejectsDestructiveAndUnknownFields {
    NSMutableDictionary *profile = self.profile; profile[@"workload"][@"allow_destructive"] = @YES;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
    profile = self.profile; profile[@"sdk_config"][@"FTSessionReplayConfig"][@"captureFps"] = @3;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
}
- (void)testReplayRequiresRumAndConnectionIsUnambiguous {
    NSMutableDictionary *profile = self.profile; profile[@"modules"][@"rum"] = @NO;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
    PerfConfig *config = [PerfConfig fromDictionary:self.profile error:nil];
    config.datakitURL = @"http://localhost:9529"; config.datawayURL = @"https://example.com"; config.clientToken = @"test";
    XCTAssertFalse([config validateConnection:nil]);
}
- (void)testRunStoreJSONLinesAndInterruptedRecovery {
    NSString *runID = [@"test-" stringByAppendingString:NSUUID.UUID.UUIDString];
    RunStore *store = [[RunStore alloc] initWithRunID:runID];
    XCTAssertTrue([store write:@"summary.json" object:@{@"status":@"running"}]);
    XCTAssertTrue([store append:@"stress.jsonl" object:@{@"value":@1}]);
    XCTAssertTrue([store append:@"stress.jsonl" object:@{@"value":@2}]);
    NSString *lines = [NSString stringWithContentsOfURL:[store.directory URLByAppendingPathComponent:@"stress.jsonl"] encoding:NSUTF8StringEncoding error:nil];
    XCTAssertEqual([lines componentsSeparatedByString:@"\n"].count, 3);
    [RunStore recoverInterruptedRuns];
    NSDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[store.directory URLByAppendingPathComponent:@"summary.json"]] options:0 error:nil];
    XCTAssertEqualObjects(summary[@"status"], @"interrupted");
    [NSFileManager.defaultManager removeItemAtURL:store.directory error:nil];
}
- (void)testLaunchStatusUsesItsOwnIdentityAndRecoversInterruptedRun {
    NSString *launchID = NSUUID.UUID.UUIDString.lowercaseString;
    NSString *runID = [@"test-" stringByAppendingString:NSUUID.UUID.UUIDString];
    RunStore *store = [[RunStore alloc] initWithRunID:runID launchID:launchID];
    XCTAssertTrue(([store write:@"summary.json" object:@{@"status":@"running", @"private":@"DO-NOT-PUBLISH"}]));
    NSURL *url = [RunStore launchStatusURL:launchID];
    NSDictionary *(^readStatus)(void) = ^{ return [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:url] options:0 error:nil]; };
    XCTAssertEqualObjects(readStatus()[@"launch_id"], launchID);
    XCTAssertEqualObjects(readStatus()[@"run_id"], runID);
    XCTAssertNil(readStatus()[@"private"]);
    [RunStore recoverInterruptedRuns];
    XCTAssertEqualObjects(readStatus()[@"status"], @"interrupted");
    XCTAssertTrue([store write:@"summary.json" object:@{@"status":@"completed"}]);
    XCTAssertEqualObjects(readStatus()[@"status"], @"completed");
    [NSFileManager.defaultManager removeItemAtURL:store.directory error:nil];
    [NSFileManager.defaultManager removeItemAtURL:url error:nil];
}
- (void)testLaunchStatusRejectsNoncanonicalOrUnsafeIdentifiers {
    for (id value in @[@"../escape", @"not-a-uuid", @"", @"AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA", NSNull.null]) {
        XCTAssertNil([RunStore launchStatusURL:value]);
    }
    XCTAssertNil([RunStore launchStatusURL:nil]);
}
- (void)testLegacyProfileFillsOnlyNewOptionalCacheSettings {
    NSMutableDictionary *profile = self.profile;
    for (NSString *key in @[@"enableLimitWithDbSize", @"dbCacheLimit", @"dbDiscardType"]) [profile[@"sdk_config"][@"FTSDKConfig"] removeObjectForKey:key];
    for (NSString *key in @[@"logCacheLimitCount", @"discardType"]) [profile[@"sdk_config"][@"FTLoggerConfig"] removeObjectForKey:key];
    for (NSString *key in @[@"rumCacheLimitCount", @"rumDiscardType"]) [profile[@"sdk_config"][@"FTRumConfig"] removeObjectForKey:key];
    PerfConfig *config = [PerfConfig fromDictionary:profile error:nil];
    XCTAssertNotNil(config);
    XCTAssertEqualObjects(config.sdk[@"FTSDKConfig"][@"dbCacheLimit"], @104857600);
    XCTAssertEqualObjects(config.sdk[@"FTRumConfig"][@"rumCacheLimitCount"], @100000);
    [profile[@"sdk_config"][@"FTSDKConfig"] removeObjectForKey:@"syncPageSize"];
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
}
- (void)testCacheLimitsAndPrivacyEnums {
    for (NSArray *invalid in @[@[@"FTSDKConfig", @"dbCacheLimit", @20971520],
                               @[@"FTLoggerConfig", @"logCacheLimitCount", @999],
                               @[@"FTRumConfig", @"rumCacheLimitCount", @1000]]) {
        NSMutableDictionary *profile = self.profile; profile[@"sdk_config"][invalid[0]][invalid[1]] = invalid[2];
        XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
    }
    NSMutableDictionary *profile = self.profile;
    profile[@"sdk_config"][@"FTSessionReplayConfig"][@"touchPrivacy"] = @"FTTouchPrivacyLevelShow";
    profile[@"sdk_config"][@"FTSessionReplayConfig"][@"textAndInputPrivacy"] = @"FTTextAndInputPrivacyLevelMaskSensitiveInputs";
    profile[@"sdk_config"][@"FTSessionReplayConfig"][@"imagePrivacy"] = @"FTImagePrivacyLevelMaskNone";
    XCTAssertNotNil([PerfConfig fromDictionary:profile error:nil]);
    profile[@"sdk_config"][@"FTSessionReplayConfig"][@"imagePrivacy"] = @"MaskEverythingMaybe";
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
}
- (void)testAdapterReportsAppliedCacheSettingsAndOmitsDisabledModules {
    NSMutableDictionary *profile = self.profile;
    profile[@"modules"][@"rum"] = @NO; profile[@"modules"][@"replay"] = @NO; profile[@"modules"][@"trace"] = @NO;
    profile[@"sdk_config"][@"FTSDKConfig"][@"enableLimitWithDbSize"] = @YES;
    profile[@"sdk_config"][@"FTSDKConfig"][@"dbCacheLimit"] = @52428800;
    profile[@"sdk_config"][@"FTSDKConfig"][@"dbDiscardType"] = @"FTDBDiscardOldest";
    profile[@"sdk_config"][@"FTLoggerConfig"][@"logCacheLimitCount"] = @1000;
    profile[@"sdk_config"][@"FTLoggerConfig"][@"discardType"] = @"FTDiscardOldest";
    SDKAdapter *adapter = [SDKAdapter new];
    @try {
        [adapter start:[PerfConfig fromDictionary:profile error:nil]];
        XCTAssertEqualObjects(adapter.effective[@"FTSDKConfig"][@"dbCacheLimit"], @52428800);
        XCTAssertEqualObjects(adapter.effective[@"FTSDKConfig"][@"dbDiscardType"], @"FTDBDiscardOldest");
        XCTAssertEqualObjects(adapter.effective[@"FTLoggerConfig"][@"logCacheLimitCount"], @1000);
        XCTAssertEqualObjects(adapter.effective[@"FTLoggerConfig"][@"discardType"], @"FTDiscardOldest");
        XCTAssertNil(adapter.effective[@"FTRumConfig"]);
        XCTAssertNil(adapter.effective[@"FTTraceConfig"]);
        XCTAssertNil(adapter.effective[@"FTSessionReplayConfig"]);
    } @finally { [adapter shutdown]; }
}
@end

#import "PerfSettingsViewController.h"
@interface PerfSettingsViewController (FormTests)
- (PerfConfig *)validatedForm;
- (BOOL)applyJSON:(NSString *)text;
- (void)showError:(NSString *)message;
@end
@interface PerfSettingsTestController : PerfSettingsViewController
@property NSString *validationError;
@end
@implementation PerfSettingsTestController
- (void)showError:(NSString *)message { self.validationError = message; }
@end
@interface PerfSettingsTests : XCTestCase
@end
@implementation PerfSettingsTests
- (PerfSettingsTestController *)controller:(PerfConfig *)config {
    return [[PerfSettingsTestController alloc] initWithConfig:config completion:^(PerfConfig *saved) {}];
}
- (void)testFormMapsAndroidStyleParametersAndPreservesAdvancedFields {
    NSMutableDictionary *profile = [NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:PerfConfig.defaultProfile options:0 error:nil] options:NSJSONReadingMutableContainers error:nil];
    profile[@"sdk_config"][@"FTRumConfig"][@"sessionOnErrorSampleRate"] = @25;
    PerfSettingsTestController *controller = [self controller:[PerfConfig fromDictionary:profile error:nil]];
    NSDictionary *fields = [controller valueForKey:@"controls"];
    ((UITextField *)fields[@"workload.duration_seconds"]).text = @"300";
    ((UITextField *)fields[@"sdk_config.FTSDKConfig.syncPageSize"]).text = @"50";
    ((UITextField *)fields[@"sdk_config.FTLoggerConfig.sampleRate"]).text = @"10";
    ((UISwitch *)fields[@"sdk_config.FTSDKConfig.compressIntakeRequests"]).on = NO;
    PerfConfig *saved = [controller validatedForm]; XCTAssertNotNil(saved);
    XCTAssertEqualObjects(saved.workload[@"duration_seconds"],@300);
    XCTAssertEqualObjects(saved.sdk[@"FTSDKConfig"][@"syncPageSize"],@50);
    XCTAssertEqualObjects(saved.sdk[@"FTSDKConfig"][@"compressIntakeRequests"],@NO);
    XCTAssertEqualObjects(saved.sdk[@"FTLoggerConfig"][@"sampleRate"],@10);
    XCTAssertEqualObjects(saved.sdk[@"FTRumConfig"][@"sessionOnErrorSampleRate"],@25);
}
- (void)testImportSynchronizesFormWithoutMutatingOriginalOrPrivateValues {
    PerfConfig *original = [PerfConfig fromDictionary:PerfConfig.defaultProfile error:nil]; original.clientToken = @"original-fixture";
    PerfSettingsTestController *controller = [self controller:original];
    ((UITextField *)[controller valueForKey:@"controls"][@"connection.token"]).text = @"draft-fixture";
    NSMutableDictionary *profile = [NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:original.profile options:0 error:nil] options:NSJSONReadingMutableContainers error:nil]; profile[@"workload"][@"duration_seconds"] = @90;
    NSString *json = [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:profile options:0 error:nil] encoding:NSUTF8StringEncoding];
    XCTAssertTrue([controller applyJSON:json]); PerfConfig *saved = [controller validatedForm];
    XCTAssertEqualObjects(saved.workload[@"duration_seconds"],@90); XCTAssertEqualObjects(saved.clientToken,@"draft-fixture");
    XCTAssertEqualObjects(original.clientToken,@"original-fixture"); XCTAssertEqualObjects(original.workload[@"duration_seconds"],@60);
    XCTAssertFalse([[saved.profile description] containsString:@"fixture"]);
}
- (void)testInvalidNumericOrJSONInputDoesNotSilentlyResetToDefaults {
    PerfSettingsTestController *controller = [self controller:[PerfConfig fromDictionary:PerfConfig.defaultProfile error:nil]];
    UITextField *field = [controller valueForKey:@"controls"][@"workload.duration_seconds"]; field.text = @"1.5";
    XCTAssertNil([controller validatedForm]); XCTAssertNotNil(controller.validationError);
    field.text = @"0"; XCTAssertNil([controller validatedForm]); field.text = @"120";
    XCTAssertFalse([controller applyJSON:@"[]"]); XCTAssertEqualObjects(field.text,@"120");
    XCTAssertEqualObjects([controller validatedForm].workload[@"duration_seconds"],@120);
}
- (void)testReplaySwitchMaintainsRUMDependency {
    PerfSettingsTestController *controller = [self controller:[PerfConfig fromDictionary:PerfConfig.defaultProfile error:nil]];
    NSDictionary *fields = [controller valueForKey:@"controls"]; UISwitch *rum = fields[@"modules.rum"], *replay = fields[@"modules.replay"];
    rum.on = NO; [rum sendActionsForControlEvents:UIControlEventValueChanged]; XCTAssertFalse(replay.on);
    replay.on = YES; [replay sendActionsForControlEvents:UIControlEventValueChanged]; XCTAssertTrue(rum.on);
    XCTAssertNotNil([controller validatedForm]);
}
@end

@interface PerfUIFixtureStore : NSObject
@property NSURL *directory;
@property NSString *runID;
@end
@implementation PerfUIFixtureStore
@end
@interface PerfUIDrainingRunner : PerfRunner
@end
@implementation PerfUIDrainingRunner
- (BOOL)running { return YES; }
- (NSString *)phase { return @"drain"; }
- (double)measurementStarted { return PerfNow()-2; }
@end
@interface PerfDashboardTests : XCTestCase
@end
@implementation PerfDashboardTests
- (void)testTerminalCardsReadSavedStatusAndKeepStoppedProgressPartial {
    for (NSString *status in @[@"completed",@"stopped",@"failed"]) {
        UIViewController *controller = [NSClassFromString(@"PerfViewController") new]; [controller loadViewIfNeeded];
        PerfUIFixtureStore *store = [PerfUIFixtureStore new]; store.runID = @"ui-fixture";
        store.directory = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString]];
        [NSFileManager.defaultManager createDirectoryAtURL:store.directory withIntermediateDirectories:YES attributes:nil error:nil];
        NSDictionary *summary = @{@"run_id":store.runID,@"status":status,@"stress_generated_count":@12};
        [[NSJSONSerialization dataWithJSONObject:summary options:0 error:nil] writeToURL:[store.directory URLByAppendingPathComponent:@"summary.json"] atomically:YES];
        [controller setValue:store forKey:@"activeStore"]; [controller setValue:@YES forKey:@"active"]; [controller setValue:NSDate.date forKey:@"uiStarted"];
        UIProgressView *progress = [controller valueForKey:@"progress"]; progress.progress = .25;
        [controller performSelector:NSSelectorFromString(@"refreshRun")];
        NSString *expected = @{@"completed":@"Test completed",@"stopped":@"Test stopped",@"failed":@"Test incomplete"}[status];
        XCTAssertEqualObjects(((UILabel *)[controller valueForKey:@"stateLabel"]).text, expected);
        XCTAssertFalse(((UIButton *)[controller valueForKey:@"resultButton"]).hidden);
        XCTAssertTrue(((UIButton *)[controller valueForKey:@"stopButton"]).hidden);
        XCTAssertEqualWithAccuracy(progress.progress,[status isEqual:@"completed"] ? 1 : .25,.001);
        [[controller valueForKey:@"animation"] invalidate]; [NSFileManager.defaultManager removeItemAtURL:store.directory error:nil];
    }
}
- (void)testStoppingDuringDrainDoesNotDisplayCompletedProgress {
    UIViewController *controller = [NSClassFromString(@"PerfViewController") new]; [controller loadViewIfNeeded];
    [controller setValue:[PerfUIFixtureStore new] forKey:@"activeStore"]; [controller setValue:@YES forKey:@"active"]; [controller setValue:@YES forKey:@"stopping"];
    [controller setValue:NSDate.date forKey:@"uiStarted"]; [controller setValue:[PerfUIDrainingRunner new] forKey:@"runner"];
    UIProgressView *progress = [controller valueForKey:@"progress"]; progress.progress = .3;
    [controller performSelector:NSSelectorFromString(@"refreshRun")];
    XCTAssertEqualWithAccuracy(progress.progress,.3,.001); XCTAssertEqualObjects(((UILabel *)[controller valueForKey:@"stateLabel"]).text,@"Stopping…");
    [[controller valueForKey:@"animation"] invalidate];
}
@end

#import "PerfComparison.h"
@interface PerfComparison (TestAccess)
- (void)tick;
- (PerfRunner *)newRunner;
- (BOOL)sdkHasInitialized;
@end
@interface PerfComparisonFixtureRunner : PerfRunner
@property RunStore *fixtureStore;
@property BOOL fail;
@end
@implementation PerfComparisonFixtureRunner
- (RunStore *)store { return self.fixtureStore; }
- (BOOL)running { return NO; }
- (NSString *)phase { return @"completed"; }
- (void)start:(PerfConfig *)config scenario:(NSString *)scenario baselineRate:(NSInteger)rate {
    self.fixtureStore = [[RunStore alloc] initWithRunID:NSUUID.UUID.UUIDString parentDirectory:self.runParentDirectory];
    double duration = [config.workload[@"duration_seconds"] doubleValue]*1000;
    [self.fixtureStore write:@"run.json" object:@{@"config":@{@"duration_seconds":config.workload[@"duration_seconds"]}}];
    [self.fixtureStore append:@"stress.jsonl" object:@{@"phase":@"complete",@"scenario":scenario,@"duration_ms":@(duration),@"value":@3,@"error_count":@0,@"http_failure_count":@0}];
    NSMutableDictionary *metrics = [@{@"cpu_process_pct_single_core_avg": [scenario isEqual:@"baseline"] ? @10 : @15,@"cpu_process_pct_total_avg": [scenario isEqual:@"baseline"] ? @2 : @3,@"cpu_process_pct_total_max": [scenario isEqual:@"baseline"] ? @4 : @6,@"memory_phys_footprint_bytes_avg":@1048576,@"memory_phys_footprint_bytes_max":@2097152,@"fd_count_max":@20,@"network_workload_bytes_per_sec_avg":@100,@"network_workload_bytes_per_sec_max":@200} mutableCopy];
    metrics[@"thread_count_max"] = @10;
    for (NSString *key in @[@"cpu_process_pct_single_core",@"cpu_process_pct_total",@"memory_phys_footprint_bytes",@"thread_count",@"fd_count",@"network_workload_bytes_per_sec"]) metrics[[key stringByAppendingString:@"_coverage_ms"]] = @(duration);
    [self.fixtureStore write:@"summary.json" object:@{@"status":self.fail ? @"failed" : @"completed",@"stress_generated_count":@3,@"resource_summary":@{@"summary":metrics}}];
}
@end
@interface PerfComparisonFixture : PerfComparison
@property BOOL failNext, initialized;
@property PerfRunner *lastRunner;
@end
@implementation PerfComparisonFixture
- (BOOL)sdkHasInitialized { return self.initialized; }
- (PerfRunner *)newRunner { PerfComparisonFixtureRunner *runner = [PerfComparisonFixtureRunner new]; runner.fail = self.failNext; self.lastRunner = runner; return runner; }
@end
@interface PerfComparisonTests : XCTestCase
@property NSMutableArray<NSURL *> *created;
@end
@implementation PerfComparisonTests
- (void)setUp { self.created = [NSMutableArray new]; }
- (void)tearDown { for (NSURL *url in self.created) [NSFileManager.defaultManager removeItemAtURL:url error:nil]; }
- (PerfConfig *)config {
    NSMutableDictionary *profile = [NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:PerfConfig.defaultProfile options:0 error:nil] options:NSJSONReadingMutableContainers error:nil];
    profile[@"workload"][@"repetitions"] = @1; profile[@"workload"][@"cooldown_seconds"] = @0;
    PerfConfig *config = [PerfConfig fromDictionary:profile error:nil]; config.clientToken = @"private-fixture-value"; return config;
}
- (PerfComparisonFixture *)startFixture {
    PerfComparisonFixture *comparison = [PerfComparisonFixture new]; XCTAssertTrue([comparison start:self.config error:nil]); [self.created addObject:comparison.store.directory]; return comparison;
}
- (NSDictionary *)json:(NSURL *)url { return [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:url] options:0 error:nil]; }
- (void)testPlanCollectsBothCleanBaselinesBeforeSDKAndPairsRates {
    NSArray *plan = [PerfComparison plan:self.config]; XCTAssertEqual(plan.count,4);
    XCTAssertEqualObjects([plan valueForKey:@"scenario"],(@[@"baseline",@"baseline",@"sdk_light",@"sdk_medium"]));
    XCTAssertEqualObjects(plan[2][@"baseline_case_id"],plan[0][@"case_id"]); XCTAssertEqualObjects(plan[3][@"baseline_case_id"],plan[1][@"case_id"]);
    XCTAssertEqualObjects(plan[2][@"rate"],plan[0][@"rate"]); XCTAssertEqualObjects(plan[3][@"rate"],plan[1][@"rate"]);
}
- (void)testRepeatedResourcePeaksUseMedianOfRunPeaks {
    NSMutableDictionary *profile = [NSJSONSerialization JSONObjectWithData:
        [NSJSONSerialization dataWithJSONObject:self.config.profile options:0 error:nil]
        options:NSJSONReadingMutableContainers error:nil];
    profile[@"workload"][@"repetitions"] = @2;
    PerfComparisonFixture *comparison = [PerfComparisonFixture new];
    XCTAssertTrue([comparison start:[PerfConfig fromDictionary:profile error:nil] error:nil]);
    [self.created addObject:comparison.store.directory];
    for (int i=0; i<10 && comparison.running; i++) [comparison tick];
    NSDictionary *plan = [self json:[comparison.store.directory URLByAppendingPathComponent:@"comparison.json"]];
    XCTAssertEqual([plan[@"cases"] count], 8);
    BOOL changed = NO;
    for (NSDictionary *entry in plan[@"cases"]) {
        if (![entry[@"scenario"] isEqual:@"sdk_light"] || [entry[@"repetition"] integerValue] != 2) continue;
        NSURL *url = [[comparison.store.directory URLByAppendingPathComponent:entry[@"path"]] URLByAppendingPathComponent:@"summary.json"];
        NSMutableDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:url]
            options:NSJSONReadingMutableContainers error:nil];
        summary[@"resource_summary"][@"summary"][@"cpu_process_pct_total_max"] = @10;
        summary[@"resource_summary"][@"summary"][@"memory_phys_footprint_bytes_max"] = @4194304;
        summary[@"resource_summary"][@"summary"][@"fd_count_max"] = @40;
        summary[@"resource_summary"][@"summary"][@"network_workload_bytes_per_sec_max"] = @400;
        summary[@"resource_summary"][@"summary"][@"thread_count_max"] = @30;
        summary[@"resource_summary"][@"summary"][@"thread_count_coverage_ms"] = summary[@"resource_summary"][@"summary"][@"fd_count_coverage_ms"];
        [[NSJSONSerialization dataWithJSONObject:summary options:0 error:nil] writeToURL:url atomically:YES];
        changed = YES;
    }
    XCTAssertTrue(changed);
    XCTAssertTrue([PerfComparison writeReportAtURL:comparison.store.directory error:nil]);
    NSDictionary *report = [self json:[comparison.store.directory URLByAppendingPathComponent:@"comparison_summary.json"]];
    for (NSDictionary *group in report[@"groups"]) if ([group[@"scenario"] isEqual:@"sdk_light"]) {
        XCTAssertEqualObjects(group[@"cpu_total_pct_peak"], @8);
        XCTAssertEqualObjects(group[@"cpu_peak"], @8);
        XCTAssertEqualObjects(group[@"statistics"][@"cpu_total_pct_peak"][@"max"], @10);
        XCTAssertEqualObjects(group[@"footprint_peak_bytes"], @3145728);
        XCTAssertEqualObjects(group[@"fd_peak"], @30);
        XCTAssertEqualObjects(group[@"network_rate_peak"], @300);
        XCTAssertEqualObjects(group[@"thread_peak"], @20);
        XCTAssertEqualObjects(group[@"statistics"][@"footprint_peak_bytes"][@"max"], @4194304);
        XCTAssertEqualObjects(group[@"statistics"][@"fd_peak"][@"max"], @40);
    }
}
- (void)testFullRunCreatesReportWithPairedDeltasAndNoCredentials {
    PerfComparisonFixture *comparison = [self startFixture];
    for (int i=0;i<5 && comparison.running;i++) [comparison tick];
    XCTAssertFalse(comparison.running);
    NSDictionary *report = [self json:[comparison.store.directory URLByAppendingPathComponent:@"comparison_summary.json"]];
    XCTAssertEqualObjects(report[@"status"],@"completed"); XCTAssertEqual([report[@"groups"] count],4); XCTAssertEqualObjects(report[@"performance_eligible"],@NO);
    XCTAssertEqualObjects(report[@"cases"][2][@"delta_cpu_pct"],@1); XCTAssertEqualObjects(report[@"cases"][3][@"delta_cpu_pct"],@1);
    XCTAssertEqualObjects(report[@"groups"][2][@"cpu_total_pct"],@3);
    XCTAssertEqualObjects(report[@"groups"][2][@"cpu_total_pct_peak"],@6);
    XCTAssertEqualObjects(report[@"groups"][2][@"footprint_peak_bytes"],@2097152);
    XCTAssertEqualObjects(report[@"groups"][2][@"fd_peak"],@20);
    XCTAssertEqualObjects(report[@"groups"][2][@"network_rate_avg"],@100);
    XCTAssertFalse([[report description] containsString:@"private-fixture-value"]);
    NSString *html = [NSString stringWithContentsOfURL:[comparison.store.directory URLByAppendingPathComponent:@"report.html"] encoding:NSUTF8StringEncoding error:nil];
    XCTAssertTrue([html containsString:@"Comparison summary"]); XCTAssertTrue([html containsString:@"Same-process"]);
    XCTAssertTrue([html containsString:@"SDK Performance Report"]);
    for (NSString *section in @[@"Stress Evidence",@"Resource Evidence",@"Compatibility",@"Raw Tables",@"Raw JSON"])
        XCTAssertTrue([html containsString:section]);
    XCTAssertTrue([html containsString:@"<svg"]); XCTAssertTrue([html containsString:@"N/A"]);
    XCTAssertFalse([html containsString:@"private-fixture-value"]);
}
- (void)testDelayedPreviousRunnerProgressDoesNotFailTheNextCase {
    PerfComparisonFixture *comparison = [self startFixture];
    PerfRunner *previous = comparison.lastRunner;
    previous.progress(@"completed · delayed notification");
    XCTAssertTrue(comparison.running);
    [comparison tick];
    previous.progress(@"stale previous case");
    XCTAssertTrue(comparison.running);
    for (int i=0;i<5 && comparison.running;i++) [comparison tick];
    NSDictionary *summary = [self json:[comparison.store.directory URLByAppendingPathComponent:@"summary.json"]];
    XCTAssertEqualObjects(summary[@"status"], @"completed");
}
- (void)testStopDuringCooldownKeepsPartialReportAndDoesNotLaunchNextCase {
    PerfComparisonFixture *comparison = [self startFixture]; [comparison stop]; [comparison tick];
    NSDictionary *report = [self json:[comparison.store.directory URLByAppendingPathComponent:@"comparison_summary.json"]];
    XCTAssertFalse(comparison.running); XCTAssertEqualObjects(report[@"status"],@"stopped"); XCTAssertEqualObjects(report[@"cases"][1][@"status"],@"not_run");
    XCTAssertEqualWithAccuracy(comparison.fraction,.25,.001);
}
- (void)testInsufficientCoverageSuppressesMetricAndPairedDelta {
    PerfComparisonFixture *comparison = [self startFixture];
    for (int i=0;i<5 && comparison.running;i++) [comparison tick];
    NSURL *root = comparison.store.directory;
    NSDictionary *plan = [self json:[root URLByAppendingPathComponent:@"comparison.json"]];
    NSURL *run = [root URLByAppendingPathComponent:plan[@"cases"][2][@"path"]];
    NSURL *summaryURL = [run URLByAppendingPathComponent:@"summary.json"];
    NSMutableDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:summaryURL] options:NSJSONReadingMutableContainers error:nil];
    summary[@"resource_summary"][@"summary"][@"fd_count_coverage_ms"] = @0;
    [[NSJSONSerialization dataWithJSONObject:summary options:0 error:nil] writeToURL:summaryURL atomically:YES];
    XCTAssertTrue([PerfComparison writeReportAtURL:root error:nil]);
    NSDictionary *report = [self json:[root URLByAppendingPathComponent:@"comparison_summary.json"]];
    XCTAssertEqualObjects(report[@"cases"][2][@"fd_peak"],NSNull.null);
    XCTAssertEqualObjects(report[@"cases"][2][@"delta_fd_peak"],NSNull.null);
    XCTAssertEqualObjects(report[@"cases"][2][@"cpu_total_pct"],@3);
}
- (void)testFailedCaseStopsComparisonAndDoesNotProduceSDKDelta {
    PerfComparisonFixture *comparison = [self startFixture]; comparison.failNext = YES; [comparison tick];
    NSDictionary *report = [self json:[comparison.store.directory URLByAppendingPathComponent:@"comparison_summary.json"]];
    XCTAssertFalse(comparison.running); XCTAssertEqualObjects(report[@"status"],@"failed"); XCTAssertEqualObjects(report[@"cases"][2][@"delta_cpu_pct"],NSNull.null);
}
- (void)testComparisonRejectsPreviouslyInitializedProcess {
    PerfComparisonFixture *comparison = [PerfComparisonFixture new]; comparison.initialized = YES; NSError *error;
    XCTAssertFalse([comparison start:self.config error:&error]); XCTAssertNotNil(error); XCTAssertNil(comparison.store);
}
@end

static NSURL *PerfHistoryFixtureRoot;
@interface PerfHistoryFixtureStore : RunStore
@end
@implementation PerfHistoryFixtureStore
+ (NSURL *)root { return [PerfHistoryFixtureRoot URLByAppendingPathComponent:@"history"]; }
+ (NSURL *)exportCache { return [PerfHistoryFixtureRoot URLByAppendingPathComponent:@"exports"]; }
@end
@interface PerfHistoryTests : XCTestCase
@end
@implementation PerfHistoryTests
- (void)setUp {
    PerfHistoryFixtureRoot = [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:NSUUID.UUID.UUIDString];
    for (NSURL *url in @[PerfHistoryFixtureStore.root,PerfHistoryFixtureStore.exportCache]) [NSFileManager.defaultManager createDirectoryAtURL:url withIntermediateDirectories:YES attributes:nil error:nil];
}
- (void)tearDown { [NSFileManager.defaultManager removeItemAtURL:PerfHistoryFixtureRoot error:nil]; }
- (NSURL *)entry:(NSString *)name status:(NSString *)status {
    RunStore *store = [[RunStore alloc] initWithRunID:name parentDirectory:PerfHistoryFixtureStore.root]; [store write:@"summary.json" object:@{@"status":status}]; return store.directory;
}
- (void)testDeletionRejectsOutsideSymlinkAndRunningEntries {
    NSURL *running = [self entry:@"active" status:@"running"]; NSError *error;
    XCTAssertFalse([PerfHistoryFixtureStore deleteHistoryAtURL:running error:&error]); XCTAssertNotNil(error);
    NSURL *outside = [PerfHistoryFixtureRoot URLByAppendingPathComponent:@"keep"]; [@"keep" writeToURL:outside atomically:YES encoding:NSUTF8StringEncoding error:nil];
    XCTAssertFalse([PerfHistoryFixtureStore deleteHistoryAtURL:outside error:nil]);
    NSURL *link = [PerfHistoryFixtureStore.root URLByAppendingPathComponent:@"link"]; [NSFileManager.defaultManager createSymbolicLinkAtURL:link withDestinationURL:outside error:nil];
    XCTAssertFalse([PerfHistoryFixtureStore deleteHistoryAtURL:link error:nil]); XCTAssertTrue([NSFileManager.defaultManager fileExistsAtPath:outside.path]);
}
- (void)testDeleteComparisonOwnsNestedCasesAndOnlyItsZIP {
    NSURL *entry = [self entry:@"fixture-comparison" status:@"completed"];
    RunStore *child = [[RunStore alloc] initWithRunID:@"case" parentDirectory:[entry URLByAppendingPathComponent:@"runs"]]; [child write:@"summary.json" object:@{@"status":@"completed"}];
    NSURL *zip = [PerfHistoryFixtureStore.exportCache URLByAppendingPathComponent:@"fixture-comparison.zip"];
    [@"zip" writeToURL:zip atomically:YES encoding:NSUTF8StringEncoding error:nil];
    NSURL *kept = [self entry:@"unrelated" status:@"completed"];
    XCTAssertTrue([PerfHistoryFixtureStore deleteHistoryAtURL:entry error:nil]);
    XCTAssertFalse([NSFileManager.defaultManager fileExistsAtPath:child.directory.path]); XCTAssertFalse([NSFileManager.defaultManager fileExistsAtPath:zip.path]);
    XCTAssertTrue([NSFileManager.defaultManager fileExistsAtPath:kept.path]);
}
- (void)testClearHistoryAndExportsPreservesSettingsOutsideHistory {
    [self entry:@"done" status:@"completed"];
    NSURL *settings = [PerfHistoryFixtureRoot URLByAppendingPathComponent:@"settings.json"]; [@"keep" writeToURL:settings atomically:YES encoding:NSUTF8StringEncoding error:nil];
    NSURL *zip = [PerfHistoryFixtureStore.exportCache URLByAppendingPathComponent:@"orphan.zip"]; [@"zip" writeToURL:zip atomically:YES encoding:NSUTF8StringEncoding error:nil];
    XCTAssertGreaterThan([PerfHistoryFixtureStore bytesAtURL:PerfHistoryFixtureStore.root],0);
    XCTAssertTrue([PerfHistoryFixtureStore clearHistory:nil]); XCTAssertEqual(PerfHistoryFixtureStore.history.count,0);
    XCTAssertEqual([PerfHistoryFixtureStore bytesAtURL:PerfHistoryFixtureStore.exportCache],0); XCTAssertTrue([NSFileManager.defaultManager fileExistsAtPath:settings.path]);
}
@end
