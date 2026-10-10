#import "PerfRunner.h"
#import "SDKAdapter.h"
#import "PerfMetrics.h"
#import "PerfDurationStats.h"
#import "PerfLoadScheduler.h"
#import "PerfSystemMetrics.h"
#import "PerfSDKDiagnostics.h"
#import "PerfBrowsingWorkload.h"
#import <sys/utsname.h>
#import <TargetConditionals.h>
#import <CommonCrypto/CommonDigest.h>

static BOOL PerfPerformanceRunStarted;
static NSDictionary *PerfUploadPolicy(void) {
    NSDictionary *environment = NSProcessInfo.processInfo.environment;
    NSMutableDictionary *policy = [@{@"version":@1, @"soft_seconds":@120, @"step_seconds":@30,
        @"hard_seconds":@300, @"sample_seconds":@1, @"empty_samples":@3} mutableCopy];
    NSDictionary *names = @{@"soft_seconds":@"FT_PERF_UPLOAD_SOFT_SECONDS",
        @"step_seconds":@"FT_PERF_UPLOAD_STEP_SECONDS", @"hard_seconds":@"FT_PERF_UPLOAD_HARD_SECONDS",
        @"sample_seconds":@"FT_PERF_UPLOAD_SAMPLE_SECONDS", @"empty_samples":@"FT_PERF_UPLOAD_EMPTY_SAMPLES"};
    for (NSString *key in names) if (environment[names[key]]) policy[key] = @([environment[names[key]] integerValue]);
    return policy;
}

static id PerfBuildIdentity(void) {
    NSInputStream *stream = [NSInputStream inputStreamWithFileAtPath:NSBundle.mainBundle.executablePath];
    [stream open];
    CC_SHA256_CTX context; CC_SHA256_Init(&context);
    uint8_t buffer[65536]; NSInteger size;
    while ((size = [stream read:buffer maxLength:sizeof(buffer)]) > 0) CC_SHA256_Update(&context, buffer, (CC_LONG)size);
    [stream close];
    if (size < 0) return NSNull.null;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH]; CC_SHA256_Final(digest, &context);
    NSMutableString *identity = [NSMutableString stringWithString:@"sha256:"];
    for (NSUInteger i = 0; i < sizeof(digest); i++) [identity appendFormat:@"%02x", digest[i]];
    return identity;
}

static NSString *PerfSHA256(NSData *data) {
    if(!data) return nil;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH]; CC_SHA256(data.bytes,(CC_LONG)data.length,digest);
    NSMutableString *hash=[NSMutableString new];
    for(NSUInteger i=0;i<sizeof(digest);i++) [hash appendFormat:@"%02x",digest[i]];
    return hash;
}
static NSString *PerfImagePixels(UIImage *image) {
    CGImageRef cg=image.CGImage;
    if(!cg || CGImageGetWidth(cg)!=128 || CGImageGetHeight(cg)!=64) return nil;
    NSMutableData *rgba=[NSMutableData dataWithLength:128*64*4];
    CGColorSpaceRef color=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef context=CGBitmapContextCreate(rgba.mutableBytes,128,64,8,128*4,color,kCGImageAlphaPremultipliedLast|kCGBitmapByteOrder32Big);
    CGColorSpaceRelease(color); if(!context) return nil;
    CGContextDrawImage(context,CGRectMake(0,0,128,64),cg); CGContextRelease(context);
    NSMutableData *argb=[NSMutableData dataWithLength:rgba.length];
    const uint8_t *in=rgba.bytes; uint8_t *out=argb.mutableBytes;
    for(NSUInteger i=0;i<rgba.length;i+=4) { out[i]=in[i+3]; out[i+1]=in[i]; out[i+2]=in[i+1]; out[i+3]=in[i+2]; }
    return PerfSHA256(argb);
}

@interface PerfRunner ()
@property(atomic) BOOL running, stopRequested;
@property(nonatomic) BOOL hasStartedSDK;
@property(atomic) NSString *phase;
@property(atomic) double measurementStarted;
@property RunStore *store;
@property SDKAdapter *adapter;
@property PerfSDKDiagnostics *diagnostics;
@property NSDictionary *trafficPhaseStart;
@property BOOL finishing;
@property PerfConfig *config;
@property PerfMetrics *metrics;
@property NSURLSession *session;
@property PerfHTTPMetrics *httpMetrics;
@property PerfLoadScheduler *loadScheduler;
@property NSString *scenario;
@property NSMutableDictionary *metadata;
@property PerfDurationStats *sampleDuration, *sdkDuration, *httpDuration;
@property NSMutableArray *compatibility;
@property double runStarted, measureStarted;
@property NSUInteger generated, errors, logs, actions, resources, rumErrors, httpSuccess, httpFailures, httpBytes, traceHeaderRequests;
@property NSUInteger completedSamples, failedSamples;
@property NSNumber *workloadEnded;
@property NSDictionary *drainSnapshot;
@property BOOL queueDrained;
@property BOOL drainTimedOut;
@property double drainStarted;
@property NSUInteger emptySamples;
@property NSDictionary *uploadPolicy;
@property NSTimer *recoveryTimer;
@property NSString *recoveryAttempt;
@property BOOL recoveringUploads;
@property BOOL browsingMedium;
@property PerfBrowsingWorkload *browsingPlan;
@property NSUInteger inputLogs, inputActions, inputErrors, businessActions, views, scrolls, images;
@property NSMutableSet *imageBodyHashes, *imagePixelHashes;
@end
@implementation PerfRunner
- (void)notify:(NSString *)message { dispatch_async(dispatch_get_main_queue(), ^{ if (self.progress) self.progress(message); }); }
- (void)recordAPI:(void (^)(void))call {
    double started = PerfNow();
    @try { call(); } @finally { [self.sdkDuration addNanoseconds:(PerfNow()-started)*1e9]; }
}
- (void)compat:(NSString *)caseID status:(NSString *)status reason:(NSString *)reason {
    NSDictionary *row = @{@"run_id":self.store.runID, @"case_id":caseID, @"name":caseID, @"status":status, @"reason":reason,
                          @"start_time_ms":PerfWallTime(), @"duration_ms":@0, @"compatibility_contract_version":@1, @"details":@{}};
    [self.compatibility addObject:row]; [self.store append:@"compatibility.jsonl" object:row];
}
- (void)start:(PerfConfig *)config scenario:(NSString *)scenario baselineRate:(NSInteger)baselineRate {
    NSAssert(NSThread.isMainThread, @"Runner start must be on main thread");
    if (self.running) return;
    if (![@[@"baseline", @"sdk_light", @"sdk_medium"] containsObject:scenario]) { [self notify:@"Invalid scenario"]; return; }
    NSError *connectionError;
    if (![config validateConnection:&connectionError]) { [self notify:connectionError.localizedDescription]; return; }
    if(config.browsing && [scenario isEqual:@"baseline"] && baselineRate!=1 && baselineRate!=[config.workload[@"medium_rate_per_second"] integerValue]) {
        [self notify:@"Browsing baseline must select Light (1) or the configured Medium rate"]; return;
    }
    if(config.browsing && !self.browsingStep) { [self notify:@"Browsing requires a visible native workload scene"]; return; }
    // A shutdown cannot undo SDK hooks or prove all asynchronous work ended.
    // The host verifies the previous upload boundary before replacing a process.
    // Preserved storage supports exploratory runs, never clean-cache claims.
    NSString *isolation = NSProcessInfo.processInfo.environment[@"FT_PERF_CACHE_ISOLATION"];
    if (PerfPerformanceRunStarted || SDKAdapter.hasInitializedInProcess ||
        ![@[@"fresh_install", @"preserved"] containsObject:isolation ?: @""]) {
        [self notify:@"Each performance case requires a fresh process. Start the next case with the computer-side iOS runner."]; return;
    }
    NSURL *documents = [NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    id databaseBytes = [PerfSystemMetrics databaseBytesAtURL:[documents URLByAppendingPathComponent:@"ZYFMDB.sqlite"]];
    NSURL *cache = [NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject;
    BOOL replayCachePresent = [NSFileManager.defaultManager fileExistsAtPath:[cache URLByAppendingPathComponent:@"com.ft"].path];
    if ([isolation isEqual:@"fresh_install"] && (![databaseBytes isKindOfClass:NSNumber.class] || [databaseBytes unsignedLongLongValue] != 0 || replayCachePresent)) {
        [self notify:@"SDK storage remains from an earlier run. Reinstall through the computer-side iOS runner before measuring."]; return;
    }
    PerfPerformanceRunStarted = YES;
    self.running = YES; self.stopRequested = NO; self.config = config; self.scenario = scenario;
    self.uploadPolicy = PerfUploadPolicy();
    self.phase = @"warmup"; self.measurementStarted = 0;
    self.generated = self.errors = self.logs = self.actions = self.resources = self.rumErrors = self.httpSuccess = self.httpFailures = self.httpBytes = self.traceHeaderRequests = 0;
    self.sampleDuration = [PerfDurationStats new]; self.sdkDuration = [PerfDurationStats new]; self.httpDuration = [PerfDurationStats new]; self.compatibility = [NSMutableArray new];
    self.completedSamples = self.failedSamples = 0;
    NSString *runID = [NSString stringWithFormat:@"%@-%@", PerfWallTime(), NSUUID.UUID.UUIDString.lowercaseString];
    self.store = self.runParentDirectory ? [[RunStore alloc] initWithRunID:runID parentDirectory:self.runParentDirectory] : [[RunStore alloc] initWithRunID:runID]; self.runStarted = PerfNow();
    struct utsname system; uname(&system);
    NSInteger rate = [scenario isEqual:@"sdk_medium"] ? [config.workload[@"medium_rate_per_second"] integerValue] : [config.workload[@"light_rate_per_second"] integerValue];
    if ([scenario isEqual:@"baseline"] && baselineRate > 0) rate = baselineRate;
    self.browsingMedium=[scenario isEqual:@"sdk_medium"] || ([scenario isEqual:@"baseline"] && rate==[config.workload[@"medium_rate_per_second"] integerValue]);
    self.imageBodyHashes=[NSMutableSet new]; self.imagePixelHashes=[NSMutableSet new];
    if(config.browsing) self.browsingPlan=[[PerfBrowsingWorkload alloc] initWithSeconds:[config.workload[@"duration_seconds"] unsignedIntegerValue] medium:self.browsingMedium rate:[config.workload[@"medium_rate_per_second"] unsignedIntegerValue] errors:[config.profile[@"scenario_workload"][@"kind"] isEqual:@"browsing_v5"]];
    UIDevice.currentDevice.batteryMonitoringEnabled = YES;
#if DEBUG
    NSString *buildType = @"debug";
#else
    NSString *buildType = @"release";
#endif
    NSString *workloadID = NSProcessInfo.processInfo.environment[@"FT_PERF_HTTP_WORKLOAD_ID"];
    if (!workloadID.length && [config.requestURL isEqual:@"https://example.com/"]) workloadID = @"example_com_uncontrolled_public_response";
    NSDictionary *workloadDefinition = @{
        @"schema_version":@1, @"implementation_id":@"ios-native-async-v2",
        @"sample_unit":@"producer_iteration_attempt", @"target_rate_scope":@"total_across_producers",
        @"scheduler":PerfLoadScheduler.identity, @"producer_threads":config.workload[@"thread_count"],
        @"max_inflight_samples":@256, @"http_fixture_id":workloadID ?: @"unverified",
        @"http_method":@"GET", @"http_request_body_bytes":@0, @"http_timeout_ms":@5000,
        @"http_response_body_policy":@"urlsession_data_task_count", @"sdk_error_index_modulus":@50,
        @"log_operation":@"manual_logger_when_sdk_on", @"action_operation":@"manual_rum_action_when_sdk_on",
        @"resource_operation":@"manual_start_finish_urlsession_when_sdk_on",
        @"error_operation":@"manual_rum_error_after_http_completion_when_index_multiple_of_50",
        @"phase_policy":@"separate_warmup_and_measured"};
    if(config.browsing) {
        workloadDefinition=@{@"schema_version":@1,@"implementation_id":self.browsingPlan.identity,@"input_plan_id":self.browsingPlan.mixedErrors ? @"native-browsing-v5" : @"native-browsing-v4",
            @"tier":self.browsingMedium ? @"medium" : @"light",@"sample_unit":@"planned_business_step",
            @"target_rate_scope":self.browsingMedium ? @"total_mixed_samples_across_producers" : @"fixed_script_budget",
            @"scheduler":PerfBrowsingWorkload.scheduler,@"producer_threads":config.workload[@"thread_count"],@"max_inflight_samples":@256,
            @"planned_sample_count":@(self.browsingPlan.count),@"planned_duration_ms":@([config.workload[@"duration_seconds"] doubleValue]*1000),
            @"http_fixture_id":workloadID ?: @"unverified",@"http_method":@"GET",@"http_request_body_bytes":@0,@"http_timeout_ms":@5000,
            @"http_response_body_bytes":@4096,@"image_response_body_bytes":@16384,@"log_payload_bytes":@256,
            @"image_width":@128,@"image_height":@64,@"image_identity":@"paired_run_phase_cycle_page",@"sdk_error_index_modulus":self.browsingPlan.mixedErrors && self.browsingMedium ? @100 : NSNull.null,
            @"log_operation":@"manual_256_byte_message_when_sdk_on",@"action_operation":@"business_and_synthetic_when_sdk_on",
            @"resource_operation":@"manual_urlsession_when_sdk_on",@"error_operation":self.browsingPlan.mixedErrors ? @"replace_synthetic_action_every_100_samples_preserve_business_actions" : @"no_synthetic_errors",
            @"phase_policy":@"separate_warmup_and_measured"};
    }
    self.metadata = [@{@"schema_version":@3, @"run_id":runID, @"platform":@"ios", @"native_platform":@"ios", @"scenario":scenario,
        @"start_time_ms":PerfWallTime(), @"package":NSBundle.mainBundle.bundleIdentifier, @"sdk_version":PerfSDKDiagnostics.SDKVersion,
        @"session_replay_version":PerfSDKDiagnostics.SDKVersion, @"diagnostics_version":PerfSDKDiagnostics.SDKVersion, @"requested_config":config.redacted,
        @"device":@{@"model":[NSString stringWithUTF8String:system.machine], @"os_version":UIDevice.currentDevice.systemVersion,
                     @"cpu_core_count":@(NSProcessInfo.processInfo.activeProcessorCount), @"simulator":TARGET_OS_SIMULATOR ? @YES : @NO,
                     @"display_maximum_fps":@(UIScreen.mainScreen.maximumFramesPerSecond)},
        @"environment":@{@"thermal_state":@(NSProcessInfo.processInfo.thermalState), @"low_power_mode":@(NSProcessInfo.processInfo.lowPowerModeEnabled),
                          @"battery_level":@(UIDevice.currentDevice.batteryLevel)},
        @"build_identity":PerfBuildIdentity(), @"build_type":buildType, @"http_workload_id":workloadID ?: NSNull.null,
        @"workload_definition":workloadDefinition,
        @"matrix_case_id":NSProcessInfo.processInfo.environment[@"FT_PERF_MATRIX_CASE_ID"] ?: NSNull.null,
        @"baseline_run_id":NSProcessInfo.processInfo.environment[@"FT_PERF_BASELINE_RUN_ID"] ?: NSNull.null,
        @"replay_control_run_id":NSProcessInfo.processInfo.environment[@"FT_PERF_REPLAY_CONTROL_RUN_ID"] ?: NSNull.null,
        @"cache_isolation":NSProcessInfo.processInfo.environment[@"FT_PERF_CACHE_ISOLATION"] ?: @"unverified",
        @"performance_eligible":(!TARGET_OS_SIMULATOR && [buildType isEqual:@"release"]) ? @YES : @NO,
        @"config":@{@"duration_seconds":config.workload[@"duration_seconds"], @"thread_count":config.workload[@"thread_count"],
                     @"rate_per_second":@(rate), @"enable_log":config.modules[@"log"], @"enable_rum":config.modules[@"rum"],
                     @"enable_trace":config.modules[@"trace"], @"enable_session_replay":config.modules[@"replay"],
                     @"log_sampling_rate":@([config.sdk[@"FTLoggerConfig"][@"sampleRate"] doubleValue]/100),
                     @"trace_sampling_rate":@([config.sdk[@"FTTraceConfig"][@"sampleRate"] doubleValue]/100),
                     @"page_size":config.sdk[@"FTSDKConfig"][@"syncPageSize"], @"sync_sleep_time_ms":config.sdk[@"FTSDKConfig"][@"syncSleepTime"],
                     @"compress":config.sdk[@"FTSDKConfig"][@"compressIntakeRequests"]},
        @"capabilities":@{@"sdk_inner_log":@{@"status":@"unavailable", @"reason":@"No public log-to-file callback integrated"}}
    } mutableCopy];
    if(config.browsing) self.metadata[@"workload_failure_details_file"]=@"workload-failures.jsonl";
    self.metadata[@"measurement_contract"] = @{
        @"version":@1, @"collector_version":@"ios-p0-v2", @"diagnostics_activation":@"baseline_and_sdk_on",
        @"cpu_total_denominator":@"cpu_core_count", @"resource_phase":@"measured",
        @"resource_aggregation":@"duration_weighted", @"scheduler":PerfLoadScheduler.identity,
        @"sample_unit":@"producer_iteration_attempt", @"event_count_scope":@"generated_calls_not_delivery",
        @"throughput_window":@"measured_including_inflight_completion",
        @"warmup_seconds":config.workload[@"warmup_seconds"], @"drain_seconds":@120, @"drain_policy":@"queue_empty",
        @"workload_revision":@"ios-native-async-v2", @"max_inflight_samples":@256, @"http_fixture":workloadID ?: @"unverified"};
    if(config.browsing) {
        NSMutableDictionary *contract=[self.metadata[@"measurement_contract"] mutableCopy];
        contract[@"scheduler"]=PerfBrowsingWorkload.scheduler; contract[@"workload_revision"]=self.browsingPlan.identity;
        contract[@"sample_unit"]=@"planned_business_step"; self.metadata[@"measurement_contract"]=contract;
    }
    self.metadata[@"isolation_evidence"] = @{@"version":@1, @"process_id":@(NSProcessInfo.processInfo.processIdentifier),
        @"launch_id":NSProcessInfo.processInfo.environment[@"FT_PERF_LAUNCH_ID"] ?: NSNull.null,
        @"sdk_initialized_before_run":@NO, @"sdk_database_bytes_before_init":databaseBytes,
        @"replay_cache_present_before_init":@(replayCachePresent), @"performance_runs_in_process":@1};
    NSString *boundaryJSON = NSProcessInfo.processInfo.environment[@"FT_PERF_PROCESS_BOUNDARY"];
    if (boundaryJSON.length) {
        id boundary = [NSJSONSerialization JSONObjectWithData:[boundaryJSON dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
        if ([boundary isKindOfClass:NSDictionary.class]) self.metadata[@"process_boundary"] = boundary;
    }
    if (self.comparisonID) {
        self.metadata[@"comparison_id"] = self.comparisonID;
        self.metadata[@"matrix_case_id"] = self.comparisonCaseID;
        self.metadata[@"baseline_run_id"] = self.comparisonBaselineID ?: NSNull.null;
        self.metadata[@"cache_isolation"] = @"same_process_preserved";
        self.metadata[@"performance_eligible"] = @NO;
    }
    [self.store write:@"run.json" object:self.metadata];
    [self.store write:@"summary.json" object:@{@"run_id":runID, @"status":@"running"}];
    BOOL sdkOn = ![scenario isEqual:@"baseline"];
    self.diagnostics = [PerfSDKDiagnostics new];
    [self.diagnostics startWithRunID:runID directory:self.store.directory sdkEnabled:sdkOn completion:^{
        [self beginWorkload:config scenario:scenario runID:runID rate:rate sdkOn:sdkOn];
    }];
}
- (void)beginWorkload:(PerfConfig *)config scenario:(NSString *)scenario runID:(NSString *)runID rate:(NSInteger)rate sdkOn:(BOOL)sdkOn {
    if (self.stopRequested) { [self finish:@"stopped"]; return; }
    self.adapter = [SDKAdapter new]; self.adapter.uploadStore = self.store;
    self.adapter.uploadMonitor = self.diagnostics.uploadMonitor;
    @try {
        if (sdkOn) {
            self.hasStartedSDK = YES; [self.adapter start:config];
            self.metadata[@"effective_config"] = self.adapter.effective;
            [self compat:@"sdk.init" status:@"passed" reason:@"Public initialization returned; ingestion not inferred"];
            if (!config.browsing && [config.modules[@"rum"] boolValue]) [self.adapter startView:scenario runID:runID];
        } else { self.metadata[@"effective_config"] = @{@"sdk_initialized":@NO}; [self compat:@"sdk.init" status:@"skipped" reason:@"Clean SDK-off baseline"]; }
    } @catch (NSException *exception) {
        [self compat:@"sdk.init" status:@"failed" reason:exception.name];
        self.stopRequested = YES; [self finish:@"failed"]; return;
    }
    [self.store write:@"run.json" object:self.metadata];
    [self compat:@"destructive.crash_anr" status:@"skipped" reason:@"Configuration only; no crash, ANR or freeze triggered"];
    [self compat:@"storage.file_datastore" status:@"unsupported" reason:@"No iOS Android FileDataStore equivalent"];
    self.metrics = [[PerfMetrics alloc] initWithStore:self.store scenario:scenario interval:[config.profile[@"measurement"][@"sample_interval_ms"] doubleValue]/1000];
    self.httpMetrics = [PerfHTTPMetrics new]; self.metrics.httpMetrics = self.httpMetrics;
    [self.metrics start];
    NSURLSessionConfiguration *sessionConfig = NSURLSessionConfiguration.ephemeralSessionConfiguration;
    sessionConfig.timeoutIntervalForRequest = 5; sessionConfig.timeoutIntervalForResource = 5;
    sessionConfig.HTTPMaximumConnectionsPerHost = 256;
    sessionConfig.URLCache = nil; sessionConfig.requestCachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
    NSOperationQueue *delegateQueue = [NSOperationQueue new]; delegateQueue.maxConcurrentOperationCount = [config.workload[@"thread_count"] integerValue];
    self.session = [NSURLSession sessionWithConfiguration:sessionConfig delegate:self.httpMetrics delegateQueue:delegateQueue];
    [self notify:[NSString stringWithFormat:@"Warmup · %@ · %@", scenario, runID]];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        [self producePhase:@"warmup" seconds:[config.workload[@"warmup_seconds"] doubleValue] rate:rate sdk:sdkOn];
        [self resetCounters];
        if (!self.stopRequested) {
            dispatch_sync(dispatch_get_main_queue(), ^{
                self.metrics.phase = @"measured";
                if (sdkOn && [config.modules[@"replay"] boolValue]) {
                    BOOL expected = [config.sdk[@"FTRumConfig"][@"sampleRate"] intValue] == 100 && [config.sdk[@"FTSessionReplayConfig"][@"sampleRate"] intValue] == 100;
                    [self compat:@"replay.rum_context" status:[self.adapter hasReplayContext] ? @"passed" : expected ? @"failed" : @"skipped" reason:@"Public recorder context probe; unsampled sessions have no context. This does not prove image upload."];
                }
            });
            [self resetCounters]; self.measureStarted = PerfNow(); self.measurementStarted = self.measureStarted; self.phase = @"measured";
            [self producePhase:@"measured" seconds:[config.workload[@"duration_seconds"] doubleValue] rate:rate sdk:sdkOn];
        }
        dispatch_sync(dispatch_get_main_queue(), ^{
            self.workloadEnded = PerfWallTime();
            self.metrics.phase = @"drain"; self.phase = @"drain";
            // Close producers BEFORE flushing; closing the RUM view itself emits
            // data. Replay upload must remain alive while native capture pauses.
            [self.adapter pauseReplayRecording];
            if (self.adapter.started && [self.config.modules[@"rum"] boolValue]) [self.adapter stopView];
            [self.store write:@"upload_boundary.json" object:[self uploadBoundary]];
        });
        [self notify:@"Workload ended · waiting for SDK uploads"];
        self.drainStarted = PerfNow();
        NSDictionary *drainStart = self.diagnostics.snapshot;
        if (self.hasStartedSDK) {
            NSDictionary *drain = [self.adapter drainUploadsWithPolicy:self.uploadPolicy progress:^(NSDictionary *snapshot) {
                self.drainSnapshot = snapshot;
                [self.store append:@"upload-drain.jsonl" object:@{@"time_ms":PerfWallTime(), @"queues":snapshot}];
            }];
            self.emptySamples = [drain[@"consecutive_empty_samples"] unsignedIntegerValue];
            self.queueDrained = [drain[@"queue_drained"] boolValue];
            self.drainTimedOut = [drain[@"timed_out"] boolValue];
        }
        [self.store append:@"stress.jsonl" object:@{@"run_id":self.store.runID, @"scenario":self.scenario,
            @"phase":@"drain_complete", @"measurement_phase":@"drain", @"time_ms":PerfWallTime(),
            @"sdk_traffic_window":@{@"start":drainStart, @"end":self.diagnostics.snapshot}}];
        dispatch_async(dispatch_get_main_queue(), ^{
            [self finish:self.stopRequested ? @"stopped" : @"completed"];
        });
    });
}
- (void)resetCounters {
    @synchronized (self) { self.generated = self.errors = self.logs = self.actions = self.resources = self.rumErrors = self.httpSuccess = self.httpFailures = self.httpBytes = self.traceHeaderRequests = 0;
        self.inputLogs=self.inputActions=self.inputErrors=self.businessActions=self.views=self.scrolls=self.images=0;
        self.completedSamples = self.failedSamples = 0; self.sampleDuration = [PerfDurationStats new]; self.sdkDuration = [PerfDurationStats new]; self.httpDuration = [PerfDurationStats new]; }
}
- (NSDictionary *)event:(NSString *)phase rate:(NSInteger)rate elapsed:(double)elapsed {
    NSDictionary *load = self.loadScheduler.snapshot;
    @synchronized (self) {
        self.generated = [load[@"sample_attempted_count"] unsignedIntegerValue];
        self.completedSamples = [load[@"sample_completed_count"] unsignedIntegerValue];
        self.failedSamples = [load[@"sample_failed_count"] unsignedIntegerValue];
        NSMutableDictionary *event = [@{@"run_id":self.store.runID, @"scenario":self.scenario, @"phase":phase, @"time_ms":PerfWallTime(),
                 @"measurement_phase":@"measured", @"measurement_contract_version":@1,
                 @"scheduler":PerfLoadScheduler.identity, @"sample_count":@(self.generated),
                 @"event_count_scope":@"generated_calls_not_delivery",
                 @"metric":@"sample.generated", @"value":@(self.generated), @"duration_ms":@(elapsed*1000),
                 @"sample_attempted_count":@(self.generated), @"sample_completed_count":@(self.completedSamples), @"sample_failed_count":@(self.failedSamples),
                 @"completed_rate_per_second":elapsed > 0 ? @(self.completedSamples/elapsed) : @0,
                 @"actual_rate_per_second":elapsed > 0 ? @(self.generated/elapsed) : @0,
                 @"error_count":@(self.errors), @"log_count":@(self.logs), @"rum_action_count":@(self.actions),
                 @"rum_resource_count":@(self.resources), @"rum_error_count":@(self.rumErrors),
                 @"http_success_count":@(self.httpSuccess), @"http_failure_count":@(self.httpFailures), @"http_response_body_bytes":@(self.httpBytes),
                 @"trace_header_request_count":@(self.traceHeaderRequests),
                 @"uploaded_count":NSNull.null,
                 @"tags":@{@"rate_per_sec":[@(rate) stringValue], @"thread_count":[self.config.workload[@"thread_count"] stringValue]}} mutableCopy];
        [event addEntriesFromDictionary:[self.sampleDuration fields:@"sample_duration" scope:@"producer_iteration_including_http"]];
        [event addEntriesFromDictionary:[self.sdkDuration fields:@"sdk_api_duration" scope:@"ios_adapter_call_groups_excluding_http_wait"]];
        [event addEntriesFromDictionary:[self.httpDuration fields:@"http_duration" scope:@"request_execution_through_response_body"]];
        [event addEntriesFromDictionary:load ?: @{}];
        // Deprecated alias keeps the historical iOS adapter-group scope.
        [event addEntriesFromDictionary:[self.sdkDuration fields:@"api_call" scope:@"ios_adapter_call_groups_excluding_http_wait"]];
        if ([phase isEqual:@"complete"] && self.trafficPhaseStart) {
            event[@"sdk_traffic_window"] = @{@"start":self.trafficPhaseStart, @"end":self.diagnostics.snapshot};
        }
        event[@"api_quantile_method"] = @"log histogram upper edge, <=5% bin width; excludes HTTP wait";
        if(self.config.browsing) {
            event[@"load_basis"]=@"scripted_budget_v1"; event[@"workload_revision"]=self.browsingPlan.identity;
            event[@"planned_duration_ms"]=@(self.browsingPlan.seconds*1000);
            event[@"target_rate_per_second"]=@((double)self.browsingPlan.count/self.browsingPlan.seconds);
            event[@"business_action_count"]=@(self.businessActions);
            event[@"synthetic_action_count"]=@(self.browsingMedium ? self.inputActions-self.businessActions : 0);
            event[@"network_image_displayed_count"]=@(self.images);
            event[@"synthetic_error_count"]=@(self.inputErrors);
            event[@"workload_budgets"]=@{@"steps":@{@"planned":@(self.browsingPlan.count),@"completed":@(self.completedSamples)},
                @"logs":@{@"planned":@([self.browsingPlan planned:PerfBrowsingLog]),@"completed":@(self.inputLogs)},
                @"actions":@{@"planned":@([self.browsingPlan planned:PerfBrowsingAction]),@"completed":@(self.inputActions)},
                @"views":@{@"planned":@([self.browsingPlan planned:PerfBrowsingView]),@"completed":@(self.views)},
                @"scrolls":@{@"planned":@([self.browsingPlan planned:PerfBrowsingScroll]),@"completed":@(self.scrolls)},
                @"http":@{@"planned":@([self.browsingPlan planned:PerfBrowsingHTTP]),@"completed":@(self.httpSuccess)},
                @"images":@{@"planned":@([self.browsingPlan planned:PerfBrowsingImage]),@"completed":@(self.images)}};
            if(self.browsingPlan.mixedErrors) {
                NSMutableDictionary *budgets=[event[@"workload_budgets"] mutableCopy];
                budgets[@"errors"]=@{@"planned":@([self.browsingPlan planned:PerfBrowsingError]),@"completed":@(self.inputErrors)};
                event[@"workload_budgets"]=budgets;
            }
            [event addEntriesFromDictionary:[self.sampleDuration fields:@"sample_duration" scope:@"business_step_including_ui_and_http"]];
            [event addEntriesFromDictionary:[self.httpDuration fields:@"http_duration" scope:@"request_body_decode_and_image_display"]];
        }
        return event;
    }
}
- (void)producePhase:(NSString *)phase seconds:(double)seconds rate:(NSInteger)rate sdk:(BOOL)sdk {
    if (seconds <= 0 || self.stopRequested) return;
    if(self.config.browsing) { [self produceBrowsingPhase:phase seconds:seconds sdk:sdk]; return; }
    [self notify:[NSString stringWithFormat:@"%@ · %@ · %ld sample/s", self.scenario, phase, (long)rate]];
    double start = PerfNow();
    self.trafficPhaseStart = self.diagnostics.snapshot;
    BOOL measured = [phase isEqual:@"measured"];
    self.loadScheduler = [[PerfLoadScheduler alloc] initWithLimit:256];
    if (measured) [self.store append:@"stress.jsonl" object:[self event:@"start" rate:rate elapsed:0]];
    [self.loadScheduler runSeconds:seconds rate:rate threads:[self.config.workload[@"thread_count"] unsignedIntegerValue]
        cancelled:^BOOL { return self.stopRequested; }
        work:^(NSUInteger index, NSUInteger producer, void (^done)(BOOL)) {
            double sampleStarted = PerfNow();
            void (^complete)(BOOL) = ^(BOOL success) {
                [self.sampleDuration addNanoseconds:(PerfNow()-sampleStarted)*1e9]; done(success);
            };
            @try { [self produceSample:index producer:producer sdk:sdk completion:complete]; }
            @catch (NSException *exception) { @synchronized (self) { self.errors++; } complete(NO); }
        } tick:^{
            if (measured) [self.store append:@"stress.jsonl" object:[self event:@"sample" rate:rate elapsed:PerfNow()-start]];
        }];
    if (measured) [self.store append:@"stress.jsonl" object:[self event:@"complete" rate:rate elapsed:PerfNow()-start]];
    else [self.store append:@"stress.jsonl" object:@{@"run_id":self.store.runID, @"scenario":self.scenario,
        @"phase":@"warmup_complete", @"measurement_phase":@"warmup", @"time_ms":PerfWallTime(),
        @"sdk_traffic_window":@{@"start":self.trafficPhaseStart, @"end":self.diagnostics.snapshot}}];
}
- (BOOL)applyBrowsing:(PerfBrowsingStep *)step image:(UIImage *)image {
    __block BOOL success=NO;
    dispatch_sync(dispatch_get_main_queue(),^{ if(self.browsingStep) success=self.browsingStep(step,image); });
    return success;
}
- (void)recordBrowsingFailure:(NSDictionary *)failure index:(NSUInteger)index phase:(NSString *)phase durationMS:(NSNumber *)duration {
    NSMutableDictionary *row=[failure mutableCopy];
    [row addEntriesFromDictionary:@{@"schema_version":@1,@"scope":@"workload_not_sdk_upload",
        @"run_id":self.store.runID,@"phase":phase,@"sample_index":@(index),@"time_ms":PerfWallTime(),
        @"duration_ms":duration ?: NSNull.null}];
    [self.store append:@"workload-failures.jsonl" object:row];
}
- (void)produceBrowsingPhase:(NSString *)phase seconds:(double)seconds sdk:(BOOL)sdk {
    self.browsingPlan=[[PerfBrowsingWorkload alloc] initWithSeconds:(NSUInteger)seconds medium:self.browsingMedium rate:[self.config.workload[@"medium_rate_per_second"] unsignedIntegerValue] errors:[self.config.profile[@"scenario_workload"][@"kind"] isEqual:@"browsing_v5"]];
    self.phase=phase; self.metrics.phase=phase; self.trafficPhaseStart=self.diagnostics.snapshot;
    double start=PerfNow(); BOOL measured=[phase isEqual:@"measured"];
    [self notify:[NSString stringWithFormat:@"%@ · %@ · scripted browsing",self.scenario,phase]];
    self.loadScheduler=[[PerfLoadScheduler alloc] initWithLimit:256];
    if(measured) [self.store append:@"stress.jsonl" object:[self event:@"start" rate:self.browsingPlan.rate elapsed:0]];
    [self.loadScheduler runSeconds:seconds schedule:self.browsingPlan threads:[self.config.workload[@"thread_count"] unsignedIntegerValue]
        cancelled:^BOOL { return self.stopRequested; }
        work:^(NSUInteger index,NSUInteger producer,void (^done)(BOOL)) {
            double sampleStarted=PerfNow();
            void (^complete)(BOOL)=^(BOOL success) { [self.sampleDuration addNanoseconds:(PerfNow()-sampleStarted)*1e9]; done(success); };
            @try { [self produceBrowsingSample:index producer:producer phase:phase sdk:sdk completion:complete]; }
            @catch(NSException *exception) {
                @synchronized(self) { self.errors++; }
                [self recordBrowsingFailure:@{@"kind":@"producer_exception"} index:index phase:phase durationMS:@((PerfNow()-sampleStarted)*1000)];
                complete(NO);
            }
        } tick:^{ if(measured) [self.store append:@"stress.jsonl" object:[self event:@"sample" rate:self.browsingPlan.rate elapsed:PerfNow()-start]]; }];
    NSMutableDictionary *event=[[self event:measured ? @"complete" : @"warmup_complete" rate:self.browsingPlan.rate elapsed:PerfNow()-start] mutableCopy];
    event[@"measurement_phase"]=phase;
    event[@"sdk_traffic_window"]=@{@"start":self.trafficPhaseStart,@"end":self.diagnostics.snapshot};
    [self.store append:@"stress.jsonl" object:event];
}
- (void)produceBrowsingSample:(NSUInteger)index producer:(NSUInteger)producer phase:(NSString *)phase sdk:(BOOL)sdk completion:(void (^)(BOOL))complete {
    PerfBrowsingStep *step=[self.browsingPlan step:index-1];
    NSDictionary *tags=@{@"run_id":self.store.runID,@"workload":self.browsingPlan.identity,@"producer":@(producer),@"index":@(index),@"phase":phase};
    if(step.ui) {
        if(![self applyBrowsing:step image:nil]) {
            @synchronized(self) { self.errors++; }
            [self recordBrowsingFailure:@{@"kind":@"ui_step_not_applied",@"step_second":@(step.second),@"step_cycle":@(step.cycle)} index:index phase:phase durationMS:nil];
            complete(NO); return;
        }
        @synchronized(self) { if(step.businessAction) self.businessActions++; if([step has:PerfBrowsingScroll]) self.scrolls++; }
        if([step has:PerfBrowsingView]) {
            if(sdk && [self.config.modules[@"rum"] boolValue]) [self recordAPI:^{ [self.adapter startView:[@"Browsing." stringByAppendingString:step.page] runID:self.store.runID]; }];
            @synchronized(self) { self.views++; }
        }
    }
    if([step has:PerfBrowsingLog]) {
        NSString *message=[PerfBrowsingWorkload logMessage:index];
        if(sdk && [self.config.modules[@"log"] boolValue]) {
            [self recordAPI:^{ [self.adapter logMessage:message tags:tags]; }]; @synchronized(self) { self.logs++; }
        }
        @synchronized(self) { self.inputLogs++; }
    }
    if([step has:PerfBrowsingAction]) {
        if(sdk && [self.config.modules[@"rum"] boolValue]) {
            [self recordAPI:^{ [self.adapter action:step.businessAction ? @"BrowsingClick" : @"SyntheticMixedInput" type:step.businessAction ? @"click" : @"stress" tags:tags]; }];
            @synchronized(self) { self.actions++; }
        }
        @synchronized(self) { self.inputActions++; }
    }
    if([step has:PerfBrowsingError]) {
        if(sdk && [self.config.modules[@"rum"] boolValue]) {
            [self recordAPI:^{ [self.adapter error:tags]; }]; @synchronized(self) { self.rumErrors++; }
        }
        @synchronized(self) { self.inputErrors++; }
    }
    NSURLComponents *url=[NSURLComponents componentsWithString:self.config.requestURL];
    if([step has:PerfBrowsingImage]) {
        NSString *identity=self.comparisonBaselineID ?: NSProcessInfo.processInfo.environment[@"FT_PERF_BASELINE_RUN_ID"];
        if(!identity.length) identity=self.store.runID;
        NSMutableArray *query=[(url.queryItems ?: @[]) mutableCopy];
        [query addObjectsFromArray:@[[NSURLQueryItem queryItemWithName:@"image" value:[step.page isEqual:@"detail"] ? @"1" : @"0"],
            [NSURLQueryItem queryItemWithName:@"identity" value:identity],[NSURLQueryItem queryItemWithName:@"phase" value:phase],
            [NSURLQueryItem queryItemWithName:@"cycle" value:[@(step.cycle) stringValue]]]]; url.queryItems=query;
    }
    NSMutableURLRequest *request=[NSMutableURLRequest requestWithURL:url.URL cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:5];
    [request setValue:@"no-cache" forHTTPHeaderField:@"Cache-Control"];
    [request setValue:@"true" forHTTPHeaderField:@"x-ft-perf"];
    [request setValue:[NSString stringWithFormat:@"%@-%lu",phase,(unsigned long)index] forHTTPHeaderField:@"x-ft-perf-request-id"];
    NSString *key=NSUUID.UUID.UUIDString;
    if(sdk && [self.config.modules[@"rum"] boolValue]) [self recordAPI:^{ [self.adapter startResource:key]; }];
    if(sdk && [self.config.modules[@"trace"] boolValue]) {
        __block NSDictionary *headers; [self recordAPI:^{ headers=[self.adapter traceHeaders:url.URL key:key]; }];
        for(NSString *name in headers) [request setValue:headers[name] forHTTPHeaderField:name];
        if(headers.count) @synchronized(self) { self.traceHeaderRequests++; }
    }
    double httpStarted=PerfNow(), wallStarted=NSDate.date.timeIntervalSince1970;
    NSURLSessionDataTask *task=[self.session dataTaskWithRequest:request completionHandler:^(NSData *data,NSURLResponse *response,NSError *requestError) {
        BOOL success=NO;
        NSDictionary *failure=nil;
        @try {
            [self.httpMetrics recordCompletionForPhase:phase];
            NSInteger status=[response isKindOfClass:NSHTTPURLResponse.class] ? [(NSHTTPURLResponse *)response statusCode] : 0;
            success=!requestError && status==200 && data.length==([step has:PerfBrowsingImage] ? 16384 : 4096);
            if(!success) failure=[PerfHTTPMetrics failureForResponse:response bodyBytes:data.length expectedBodyBytes:[step has:PerfBrowsingImage] ? 16384 : 4096 error:requestError];
            @synchronized(self) { self.httpBytes+=data.length; }
            if(success && [step has:PerfBrowsingImage]) {
                NSString *bodyHash=PerfSHA256(data); UIImage *image=[UIImage imageWithData:data]; NSString *pixelHash=PerfImagePixels(image);
                BOOL uniqueBody,uniquePixels;
                @synchronized(self) {
                    uniqueBody=![self.imageBodyHashes containsObject:bodyHash];
                    uniquePixels=pixelHash && ![self.imagePixelHashes containsObject:pixelHash];
                    [self.imageBodyHashes addObject:bodyHash]; if(pixelHash) [self.imagePixelHashes addObject:pixelHash];
                }
                success=pixelHash && uniqueBody && uniquePixels && [self applyBrowsing:step image:image];
                if(success) @synchronized(self) { self.images++; }
                [self.store append:@"network-images.jsonl" object:@{@"run_id":self.store.runID,@"phase":phase,@"cycle":@(step.cycle),@"page":step.page,
                    @"body_bytes":@(data.length),@"content_sha256":bodyHash,@"argb_pixels_sha256":pixelHash ?: NSNull.null,
                    @"unique_body":@(uniqueBody),@"unique_pixels":@(uniquePixels),@"decoded":@(pixelHash!=nil),@"displayed":@(success)}];
            }
            if(sdk && [self.config.modules[@"rum"] boolValue]) {
                [self recordAPI:^{ [self.adapter finishResource:key request:request response:response data:data error:requestError start:wallStarted end:NSDate.date.timeIntervalSince1970]; }];
                @synchronized(self) { self.resources++; }
            }
        } @catch(NSException *exception) { @synchronized(self) { self.errors++; } success=NO; failure=@{@"kind":@"processing_exception"}; }
        @finally {
            @synchronized(self) { if(success) self.httpSuccess++; else self.httpFailures++; }
            double duration=PerfNow()-httpStarted;
            if(!success) [self recordBrowsingFailure:failure ?: @{@"kind":@"image_validation_or_display"} index:index phase:phase durationMS:@(duration*1000)];
            [self.httpDuration addNanoseconds:duration*1e9]; complete(success);
        }
    }];
    task.taskDescription=phase; [task resume]; if(self.stopRequested) [task cancel];
}

- (void)produceSample:(NSUInteger)index producer:(NSInteger)producer sdk:(BOOL)sdk completion:(void (^)(BOOL))complete {
    NSDictionary *tags = @{@"run_id":self.store.runID, @"producer":@(producer), @"index":@(index), @"perf_phase":self.phase};
    if ([self.config.modules[@"log"] boolValue]) {
        if (sdk) { [self recordAPI:^{ [self.adapter log:tags]; }]; @synchronized (self) { self.logs++; } }
        else { __unused NSString *payload = [NSString stringWithFormat:@"Synthetic performance event %@", tags]; }
    }
    if (![self.config.modules[@"rum"] boolValue]) { complete(YES); return; }
    NSString *key = NSUUID.UUID.UUIDString;
    NSURL *url = [NSURL URLWithString:self.config.requestURL];
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:5];
    if (sdk) {
        [self recordAPI:^{ [self.adapter action:tags]; [self.adapter startResource:key]; }];
        @synchronized (self) { self.actions++; }
        if ([self.config.modules[@"trace"] boolValue]) {
            __block NSDictionary *headers;
            [self recordAPI:^{ headers = [self.adapter traceHeaders:url key:key]; }];
            for (NSString *name in headers) [request setValue:headers[name] forHTTPHeaderField:name];
            if (headers.count) @synchronized (self) { self.traceHeaderRequests++; }
        }
    }
    double httpStarted = PerfNow();
    double started = NSDate.date.timeIntervalSince1970;
    NSString *taskPhase = self.phase;
    NSURLSessionDataTask *task = [self.session dataTaskWithRequest:request completionHandler:^(NSData *data, NSURLResponse *response, NSError *requestError) {
        BOOL success = NO;
        @try {
            [self.httpMetrics recordCompletionForPhase:taskPhase];
            [self.httpDuration addNanoseconds:(PerfNow()-httpStarted)*1e9];
            NSInteger status = [response isKindOfClass:NSHTTPURLResponse.class] ? [(NSHTTPURLResponse *)response statusCode] : 0;
            success = !requestError && status >= 200 && status < 400;
            @synchronized (self) { if (success) self.httpSuccess++; else self.httpFailures++; self.httpBytes += data.length; }
            if (sdk) {
                [self recordAPI:^{ [self.adapter finishResource:key request:request response:response data:data error:requestError start:started end:NSDate.date.timeIntervalSince1970]; }];
                @synchronized (self) { self.resources++; }
                if (index%50 == 0) { [self recordAPI:^{ [self.adapter error:tags]; }]; @synchronized (self) { self.rumErrors++; } }
            }
        } @catch (NSException *exception) { @synchronized (self) { self.errors++; } success = NO; }
        @finally { complete(success); }
    }];
    task.taskDescription = taskPhase;
    [task resume];
}

- (void)stop { if (self.running) { self.stopRequested = YES; [self.session invalidateAndCancel]; [self notify:@"Stopping; waiting for producers to finish…"]; } }
- (NSDictionary *)uploadBoundary {
    // Settlement permits a preserved-storage exploratory next round. It does
    // not grant permission to delete SDK data or claim server-side ingestion.
    NSDictionary *isolation = self.metadata[@"isolation_evidence"];
    BOOL disposable = !self.hasStartedSDK && [isolation[@"sdk_database_bytes_before_init"] isEqual:@0] && [isolation[@"replay_cache_present_before_init"] isEqual:@NO];
    BOOL uploadFailed = [self.drainSnapshot[@"upload_rejected_count"] unsignedIntegerValue] > 0 || [self.drainSnapshot[@"http_400_count"] unsignedIntegerValue] > 0;
    BOOL settled = self.queueDrained && !uploadFailed;
    NSString *state = !self.hasStartedSDK ? @"not_required" : uploadFailed ? @"failed" : settled ? @"queue_empty" : self.drainTimedOut ? @"timeout" : @"unverified";
    return @{@"version":@4, @"run_id":self.store.runID,
        @"workload_end_time_ms":self.workloadEnded ?: NSNull.null,
        @"status":state, @"policy":@"progress_aware_queue_drain_v1",
        @"next_round_blocked":(self.hasStartedSDK && !settled) ? @YES : @NO,
        @"consecutive_empty_samples":@(self.emptySamples), @"required_empty_samples":self.uploadPolicy[@"empty_samples"] ?: @3,
        @"timeout_seconds":self.uploadPolicy[@"hard_seconds"] ?: @300,
        @"drain_policy":self.uploadPolicy ?: PerfUploadPolicy(),
        @"drain_duration_ms":self.drainStarted > 0 ? @((PerfNow()-self.drainStarted)*1000) : @0,
        @"queue_snapshot":self.drainSnapshot ?: @{},
        @"http_400_count":self.drainSnapshot[@"http_400_count"] ?: @0,
        @"upload_failure_count":self.drainSnapshot[@"upload_failure_count"] ?: @0,
        @"upload_rejected_count":self.drainSnapshot[@"upload_rejected_count"] ?: @0,
        @"error_details_file":@"sdk-upload-errors.jsonl",
        @"scope":@"All data from this run, including warmup, measured work, Replay and final RUM view updates",
        @"pending_event_count":self.drainSnapshot[@"database_record_count"] ?: NSNull.null, @"acknowledged_event_count":NSNull.null,
        @"safe_to_clear_sdk_storage":disposable ? @YES : @NO,
        @"sdk_storage_retained":disposable ? @NO : @YES,
        @"producer_closed":@YES,
        @"queue_coverage":@[@"aggregate_sdk_database", @"replay_resource_files", @"inflight_sdk_requests"],
        @"reason":!self.hasStartedSDK ? @"SDK was not initialized for this baseline" : uploadFailed ? @"SDK requests were rejected and discarded; inspect upload errors. Storage and uploader retained." : settled ? @"SDK queues and in-flight requests drained. Next exploratory case may use a fresh process with preserved storage; server ingestion remains unverified." : @"SDK queues did not drain within the configured deadline or could not be inspected. Storage and uploader retained; next round blocked."};
}
- (void)finish:(NSString *)status {
    if (self.finishing) return; self.finishing = YES;
    NSDictionary *resources = self.metrics ? [self.metrics stop] : @{};
    [self.session finishTasksAndInvalidate]; self.session = nil;
    if (!self.diagnostics) {
        [self finalize:status resources:resources diagnostics:@{@"status":@"unavailable", @"error":@"collector_not_started"}];
        return;
    }
    [self.diagnostics finishWithCompletion:^(NSDictionary *diagnostics) {
        [self finalize:status resources:resources diagnostics:diagnostics];
    }];
}
- (void)finalize:(NSString *)status resources:(NSDictionary *)resources diagnostics:(NSDictionary *)diagnostics {
    // Retain the uploader and storage for every SDK run until a verified
    // whole-round acknowledgement mechanism is available.
    NSDictionary *boundary = [self uploadBoundary];
    [self.store write:@"upload_boundary.json" object:boundary];
    BOOL settled = !self.hasStartedSDK || ![boundary[@"next_round_blocked"] boolValue];
    if (self.hasStartedSDK && !settled && !self.recoveryTimer) {
        self.recoveryTimer = [NSTimer scheduledTimerWithTimeInterval:1 repeats:YES block:^(__unused NSTimer *timer) {
            [self pollUploadRecovery];
        }];
    }
    NSMutableDictionary *summary = [@{@"run_id":self.store.runID, @"status":self.store.writeError ? @"failed" : (!settled && [status isEqual:@"completed"] ? @"upload_pending" : status),
        @"workload_status":status, @"upload_completion":boundary,
        @"delivery_status":self.hasStartedSDK ? (settled ? @"unknown" : @"pending") : @"not_required",
        @"measurement_status":@"exploratory", @"verdict":@"inconclusive",
        @"start_time_ms":self.metadata[@"start_time_ms"], @"end_time_ms":PerfWallTime(), @"duration_ms":@((PerfNow()-self.runStarted)*1000),
        @"stress_generated_count":@(self.generated), @"resource_summary":resources, @"sdk_diagnostics":diagnostics,
        @"performance_eligible":self.metadata[@"performance_eligible"], @"write_error":self.store.writeError ?: NSNull.null,
        @"upload_evidence":self.hasStartedSDK ? (self.queueDrained ? @"queue_empty" : @"unverified_storage_retained") : @"not_required", @"compatibility_total":@(self.compatibility.count)} mutableCopy];
    if ([self.metadata[@"process_boundary"][@"policy"] isEqual:@"forced_preserved_process_v1"]) {
        summary[@"carryover_warning"] = @"Previous SDK uploads may affect this run; excluded from isolated overhead and acceptance";
    }
    for (NSString *state in @[@"passed", @"failed", @"unsupported", @"skipped"]) {
        NSUInteger count = 0; for (NSDictionary *row in self.compatibility) if ([row[@"status"] isEqual:state]) count++;
        summary[[@"compatibility_" stringByAppendingString:state]] = @(count);
    }
    [self.store write:@"summary.json" object:summary]; self.phase = self.store.writeError ? @"failed" : summary[@"status"]; self.running = NO;
    [self notify:[NSString stringWithFormat:@"%@ · %@ · %lu samples", summary[@"status"], self.store.runID, (unsigned long)self.generated]];
}
- (void)pollUploadRecovery {
    if (self.recoveringUploads || self.running || !self.hasStartedSDK) return;
    NSURL *requestURL = [self.store.directory URLByAppendingPathComponent:@"upload-recovery-request.json"];
    NSData *raw = [NSData dataWithContentsOfURL:requestURL];
    if (!raw || raw.length > 65536) return;
    NSDictionary *request = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
    NSString *attempt = request[@"attempt_id"];
    if (![attempt isKindOfClass:NSString.class] || !attempt.length || [attempt containsString:@"/"]
            || ![request[@"run_id"] isEqual:self.store.runID] || [attempt isEqual:self.recoveryAttempt]) return;
    self.recoveryAttempt = attempt;
    self.recoveringUploads = YES;
    NSDictionary *policy = request[@"upload_drain"];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSMutableDictionary *row = [@{@"version":@1, @"run_id":self.store.runID, @"attempt_id":attempt,
            @"process_mode":@"same_process"} mutableCopy];
        @try {
            BOOL identity = [self.metadata[@"build_identity"] isEqual:PerfBuildIdentity()]
                && [self.metadata[@"sdk_version"] isEqual:PerfSDKDiagnostics.SDKVersion];
            if (!identity || ![self.uploadPolicy isKindOfClass:NSDictionary.class])
                @throw [NSException exceptionWithName:@"RecoveryIdentityMismatch" reason:@"Original process identity unavailable" userInfo:nil];
            NSDictionary *drain = [self.adapter drainUploadsWithPolicy:policy progress:^(NSDictionary *sample) {
                [self.store append:@"upload-recovery-drain.jsonl" object:@{@"attempt_id":attempt, @"sample":sample}];
            }];
            NSDictionary *queue = drain[@"queue_snapshot"] ?: @{};
            BOOL rejected = [queue[@"upload_rejected_count"] unsignedIntegerValue] > 0 || [queue[@"http_400_count"] unsignedIntegerValue] > 0;
            BOOL settled = [drain[@"queue_drained"] boolValue] && !rejected;
            row[@"status"] = settled ? @"completed" : @"pending";
            row[@"identity_verified"] = @YES; row[@"config_verified"] = @YES; row[@"storage_owner_verified"] = @YES;
            row[@"upload_completion"] = @{@"version":@4, @"run_id":self.store.runID,
                @"policy":@"progress_aware_queue_drain_v1", @"drain_policy":policy,
                @"status":settled ? @"queue_empty" : rejected ? @"failed" : @"timeout",
                @"next_round_blocked":settled ? @NO : @YES, @"producer_closed":@YES,
                @"queue_coverage":@[@"aggregate_sdk_database", @"replay_resource_files", @"inflight_sdk_requests"],
                @"consecutive_empty_samples":drain[@"consecutive_empty_samples"] ?: @0,
                @"required_empty_samples":policy[@"empty_samples"] ?: @3,
                @"queue_snapshot":queue, @"sdk_storage_retained":@YES, @"safe_to_clear_sdk_storage":@NO};
        } @catch (NSException *exception) {
            row[@"status"] = @"failed"; row[@"reason"] = exception.name;
        }
        [self.store append:@"upload-recovery.jsonl" object:row];
        self.recoveringUploads = NO;
    });
}
@end
