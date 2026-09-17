#import "PerfRunner.h"
#import "SDKAdapter.h"
#import "PerfMetrics.h"
#import "PerfDurationStats.h"
#import <sys/utsname.h>
#import <TargetConditionals.h>
#import <CommonCrypto/CommonDigest.h>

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

@interface PerfRunner ()
@property(atomic) BOOL running, stopRequested;
@property(nonatomic) BOOL hasStartedSDK;
@property(atomic) NSString *phase;
@property(atomic) double measurementStarted;
@property RunStore *store;
@property SDKAdapter *adapter;
@property PerfConfig *config;
@property PerfMetrics *metrics;
@property NSURLSession *session;
@property PerfHTTPMetrics *httpMetrics;
@property NSString *scenario;
@property NSMutableDictionary *metadata;
@property PerfDurationStats *sampleDuration, *sdkDuration, *httpDuration;
@property NSMutableArray *compatibility;
@property double runStarted, measureStarted;
@property NSUInteger generated, errors, logs, actions, resources, rumErrors, httpSuccess, httpFailures, httpBytes, traceHeaderRequests;
@property NSUInteger completedSamples, failedSamples;
@end
@implementation PerfRunner
- (void)notify:(NSString *)message { dispatch_async(dispatch_get_main_queue(), ^{ if (self.progress) self.progress(message); }); }
- (void)recordAPI:(void (^)(void))call {
    double started = PerfNow();
    @try { call(); } @finally { [self.sdkDuration addNanoseconds:(PerfNow()-started)*1e9]; }
}
- (void)compat:(NSString *)caseID status:(NSString *)status reason:(NSString *)reason {
    NSDictionary *row = @{@"run_id":self.store.runID, @"case_id":caseID, @"name":caseID, @"status":status, @"reason":reason,
                          @"start_time_ms":PerfWallTime(), @"duration_ms":@0, @"details":@{}};
    [self.compatibility addObject:row]; [self.store append:@"compatibility.jsonl" object:row];
}
- (void)start:(PerfConfig *)config scenario:(NSString *)scenario baselineRate:(NSInteger)baselineRate {
    NSAssert(NSThread.isMainThread, @"Runner start must be on main thread");
    if (self.running) return;
    if (![@[@"baseline", @"sdk_light", @"sdk_medium"] containsObject:scenario]) { [self notify:@"Invalid scenario"]; return; }
    if ([scenario isEqual:@"baseline"] && SDKAdapter.hasInitializedInProcess) { [self notify:@"Relaunch the app before a clean SDK-off baseline"]; return; }
    NSError *connectionError;
    if (![config validateConnection:&connectionError]) { [self notify:connectionError.localizedDescription]; return; }
    self.running = YES; self.stopRequested = NO; self.config = config; self.scenario = scenario;
    self.phase = @"warmup"; self.measurementStarted = 0;
    self.generated = self.errors = self.logs = self.actions = self.resources = self.rumErrors = self.httpSuccess = self.httpFailures = self.httpBytes = self.traceHeaderRequests = 0;
    self.sampleDuration = [PerfDurationStats new]; self.sdkDuration = [PerfDurationStats new]; self.httpDuration = [PerfDurationStats new]; self.compatibility = [NSMutableArray new];
    self.completedSamples = self.failedSamples = 0;
    NSString *runID = [NSString stringWithFormat:@"%@-%@", PerfWallTime(), NSUUID.UUID.UUIDString.lowercaseString];
    self.store = self.runParentDirectory ? [[RunStore alloc] initWithRunID:runID parentDirectory:self.runParentDirectory] : [[RunStore alloc] initWithRunID:runID]; self.runStarted = PerfNow();
    struct utsname system; uname(&system);
    NSInteger rate = [scenario isEqual:@"sdk_medium"] ? [config.workload[@"medium_rate_per_second"] integerValue] : [config.workload[@"light_rate_per_second"] integerValue];
    if ([scenario isEqual:@"baseline"] && baselineRate > 0) rate = baselineRate;
    UIDevice.currentDevice.batteryMonitoringEnabled = YES;
#if DEBUG
    NSString *buildType = @"debug";
#else
    NSString *buildType = @"release";
#endif
    NSString *workloadID = NSProcessInfo.processInfo.environment[@"FT_PERF_HTTP_WORKLOAD_ID"];
    if (!workloadID.length && [config.requestURL isEqual:@"https://example.com/"]) workloadID = @"example_com_uncontrolled_public_response";
    self.metadata = [@{@"schema_version":@3, @"run_id":runID, @"platform":@"ios", @"native_platform":@"ios", @"scenario":scenario,
        @"start_time_ms":PerfWallTime(), @"package":NSBundle.mainBundle.bundleIdentifier, @"sdk_version":@"1.6.8-alpha.5",
        @"session_replay_version":@"1.6.8-alpha.5", @"requested_config":config.redacted,
        @"device":@{@"model":[NSString stringWithUTF8String:system.machine], @"os_version":UIDevice.currentDevice.systemVersion,
                     @"cpu_core_count":@(NSProcessInfo.processInfo.activeProcessorCount), @"simulator":TARGET_OS_SIMULATOR ? @YES : @NO,
                     @"display_maximum_fps":@(UIScreen.mainScreen.maximumFramesPerSecond)},
        @"environment":@{@"thermal_state":@(NSProcessInfo.processInfo.thermalState), @"low_power_mode":@(NSProcessInfo.processInfo.lowPowerModeEnabled),
                          @"battery_level":@(UIDevice.currentDevice.batteryLevel)},
        @"build_identity":PerfBuildIdentity(), @"build_type":buildType, @"http_workload_id":workloadID ?: NSNull.null,
        @"matrix_case_id":NSProcessInfo.processInfo.environment[@"FT_PERF_MATRIX_CASE_ID"] ?: NSNull.null,
        @"baseline_run_id":NSProcessInfo.processInfo.environment[@"FT_PERF_BASELINE_RUN_ID"] ?: NSNull.null,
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
    self.metadata[@"measurement_contract"] = @{
        @"version":@1, @"collector_version":@"ios-p0-v1",
        @"cpu_total_denominator":@"cpu_core_count", @"resource_phase":@"measured",
        @"resource_aggregation":@"duration_weighted", @"scheduler":@"skip_missed_slots_wait_one_step",
        @"sample_unit":@"producer_iteration_attempt", @"event_count_scope":@"generated_calls_not_delivery",
        @"throughput_window":@"measured_including_inflight_completion",
        @"warmup_seconds":config.workload[@"warmup_seconds"], @"drain_seconds":@3,
        @"workload_revision":@"ios-native-v1", @"http_fixture":workloadID ?: @"unverified"};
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
    self.adapter = [SDKAdapter new];
    @try {
        if (sdkOn) {
            self.hasStartedSDK = YES; [self.adapter start:config];
            self.metadata[@"effective_config"] = self.adapter.effective;
            [self compat:@"sdk.init" status:@"passed" reason:@"Public initialization returned; ingestion not inferred"];
            if ([config.modules[@"rum"] boolValue]) [self.adapter startView:scenario runID:runID];
        } else { self.metadata[@"effective_config"] = @{@"sdk_initialized":@NO}; [self compat:@"sdk.init" status:@"skipped" reason:@"Clean SDK-off baseline"]; }
    } @catch (NSException *exception) {
        [self compat:@"sdk.init" status:@"failed" reason:exception.name];
        self.stopRequested = YES; [self finish:@"failed"]; return;
    }
    [self.store write:@"run.json" object:self.metadata];
    [self compat:@"destructive.crash_anr" status:@"skipped" reason:@"Configuration only; no crash, ANR or freeze triggered"];
    [self compat:@"storage.file_datastore" status:@"unsupported" reason:@"No iOS Android FileDataStore equivalent"];
    [self compat:@"network.upload" status:@"skipped" reason:config.datakitURL.length || config.datawayURL.length ? @"Upload requires independent server evidence; API returns are not proof" : @"Offline connection"];
    self.metrics = [[PerfMetrics alloc] initWithStore:self.store scenario:scenario interval:[config.profile[@"measurement"][@"sample_interval_ms"] doubleValue]/1000];
    self.httpMetrics = [PerfHTTPMetrics new]; self.metrics.httpMetrics = self.httpMetrics;
    [self.metrics start];
    NSURLSessionConfiguration *sessionConfig = NSURLSessionConfiguration.ephemeralSessionConfiguration;
    sessionConfig.timeoutIntervalForRequest = 5; sessionConfig.timeoutIntervalForResource = 5;
    sessionConfig.URLCache = nil; sessionConfig.requestCachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
    NSOperationQueue *delegateQueue = [NSOperationQueue new]; delegateQueue.maxConcurrentOperationCount = 1;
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
        dispatch_sync(dispatch_get_main_queue(), ^{ self.metrics.phase = @"drain"; self.phase = @"drain"; });
        dispatch_async(dispatch_get_main_queue(), ^{
            [self.adapter flush];
            [self notify:@"Drain · 3s observation window (upload completion requires separate evidence)"];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3*NSEC_PER_SEC), dispatch_get_main_queue(), ^{
                [self finish:self.stopRequested ? @"stopped" : @"completed"];
            });
        });
    });
}
- (void)resetCounters {
    @synchronized (self) { self.generated = self.errors = self.logs = self.actions = self.resources = self.rumErrors = self.httpSuccess = self.httpFailures = self.httpBytes = self.traceHeaderRequests = 0;
        self.completedSamples = self.failedSamples = 0; self.sampleDuration = [PerfDurationStats new]; self.sdkDuration = [PerfDurationStats new]; self.httpDuration = [PerfDurationStats new]; }
}
- (NSDictionary *)event:(NSString *)phase rate:(NSInteger)rate elapsed:(double)elapsed {
    @synchronized (self) {
        NSMutableDictionary *event = [@{@"run_id":self.store.runID, @"scenario":self.scenario, @"phase":phase, @"time_ms":PerfWallTime(),
                 @"measurement_phase":@"measured", @"measurement_contract_version":@1,
                 @"scheduler":@"skip_missed_slots_wait_one_step", @"sample_count":@(self.generated),
                 @"event_count_scope":@"generated_calls_not_delivery",
                 @"metric":@"sample.generated", @"value":@(self.generated), @"duration_ms":@(elapsed*1000),
                 @"sample_attempted_count":@(self.generated), @"sample_completed_count":@(self.completedSamples), @"sample_failed_count":@(self.failedSamples),
                 @"completed_rate_per_second":elapsed > 0 ? @(self.completedSamples/elapsed) : @0,
                 @"actual_rate_per_second":elapsed > 0 ? @(self.generated/elapsed) : @0,
                 @"error_count":@(self.errors), @"log_count":@(self.logs), @"rum_action_count":@(self.actions),
                 @"rum_resource_count":@(self.resources), @"rum_error_count":@(self.rumErrors),
                 @"http_success_count":@(self.httpSuccess), @"http_failure_count":@(self.httpFailures), @"http_response_body_bytes":@(self.httpBytes),
                 @"trace_header_request_count":@(self.traceHeaderRequests),
                 @"uploaded_count":NSNull.null, @"accepted_count":NSNull.null,
                 @"tags":@{@"rate_per_sec":[@(rate) stringValue], @"thread_count":[self.config.workload[@"thread_count"] stringValue]}} mutableCopy];
        [event addEntriesFromDictionary:[self.sampleDuration fields:@"sample_duration" scope:@"producer_iteration_including_http"]];
        [event addEntriesFromDictionary:[self.sdkDuration fields:@"sdk_api_duration" scope:@"ios_adapter_call_groups_excluding_http_wait"]];
        [event addEntriesFromDictionary:[self.httpDuration fields:@"http_duration" scope:@"request_execution_through_response_body"]];
        // Deprecated alias keeps the historical iOS adapter-group scope.
        [event addEntriesFromDictionary:[self.sdkDuration fields:@"api_call" scope:@"ios_adapter_call_groups_excluding_http_wait"]];
        event[@"api_quantile_method"] = @"log histogram upper edge, <=5% bin width; excludes HTTP wait";
        return event;
    }
}
- (void)producePhase:(NSString *)phase seconds:(double)seconds rate:(NSInteger)rate sdk:(BOOL)sdk {
    if (seconds <= 0 || self.stopRequested) return;
    [self notify:[NSString stringWithFormat:@"%@ · %@ · %ld sample/s", self.scenario, phase, (long)rate]];
    double start = PerfNow(), deadline = start+seconds; NSInteger threads = [self.config.workload[@"thread_count"] integerValue];
    BOOL measured = [phase isEqual:@"measured"];
    if (measured) [self.store append:@"stress.jsonl" object:[self event:@"start" rate:rate elapsed:0]];
    dispatch_group_t group = dispatch_group_create();
    for (NSInteger producer = 0; producer < threads; producer++) {
        dispatch_group_async(group, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            double step = (double)threads/rate, next = start+(double)producer/rate;
            while (!self.stopRequested && PerfNow() < deadline) {
                @autoreleasepool {
                    double now = PerfNow();
                    if (now < next) { [NSThread sleepForTimeInterval:MIN(0.02, MIN(deadline,next)-now)]; continue; }
                    NSUInteger index; @synchronized (self) { index = ++self.generated; }
                    double sampleStarted = PerfNow();
                    @try { BOOL success = [self produceSample:index producer:producer sdk:sdk]; @synchronized (self) { if (success) self.completedSamples++; else self.failedSamples++; } }
                    @catch (NSException *exception) { @synchronized (self) { self.errors++; self.failedSamples++; } }
                    @finally { [self.sampleDuration addNanoseconds:(PerfNow()-sampleStarted)*1e9]; }
                    next += step;
                    double after = PerfNow();
                    if (next < after) next = after+step; // Skip missed slots; do not create catch-up bursts.
                }
            }
        });
    }
    while (dispatch_group_wait(group, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC)) != 0) {
        if (measured) [self.store append:@"stress.jsonl" object:[self event:@"sample" rate:rate elapsed:PerfNow()-start]];
    }
    if (measured) [self.store append:@"stress.jsonl" object:[self event:@"complete" rate:rate elapsed:PerfNow()-start]];
}
- (BOOL)produceSample:(NSUInteger)index producer:(NSInteger)producer sdk:(BOOL)sdk {
    NSDictionary *tags = @{@"run_id":self.store.runID, @"producer":@(producer), @"index":@(index), @"perf_phase":self.phase};
    if ([self.config.modules[@"log"] boolValue]) {
        if (sdk) { [self recordAPI:^{ [self.adapter log:tags]; }]; @synchronized (self) { self.logs++; } }
        else { __unused NSString *payload = [NSString stringWithFormat:@"Synthetic performance event %@", tags]; }
    }
    if (![self.config.modules[@"rum"] boolValue]) return YES;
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
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    NSString *taskPhase = self.phase;
    __block NSData *responseData; __block NSURLResponse *response; __block NSError *requestError;
    NSURLSessionDataTask *task = [self.session dataTaskWithRequest:request completionHandler:^(NSData *data, NSURLResponse *result, NSError *error) {
        [self.httpMetrics recordCompletionForPhase:taskPhase];
        responseData = data; response = result; requestError = error; dispatch_semaphore_signal(done);
    }];
    task.taskDescription = taskPhase;
    [task resume];
    dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER); // NSURLSession resource timeout is 5s; stop cancels the session.
    [self.httpDuration addNanoseconds:(PerfNow()-httpStarted)*1e9];
    NSInteger status = [response isKindOfClass:NSHTTPURLResponse.class] ? [(NSHTTPURLResponse *)response statusCode] : 0;
    @synchronized (self) { if (!requestError && status >= 200 && status < 400) self.httpSuccess++; else self.httpFailures++; self.httpBytes += responseData.length; }
    if (sdk) {
        [self recordAPI:^{ [self.adapter finishResource:key request:request response:response data:responseData error:requestError start:started end:NSDate.date.timeIntervalSince1970]; }];
        @synchronized (self) { self.resources++; }
        if (index%50 == 0) { [self recordAPI:^{ [self.adapter error:tags]; }]; @synchronized (self) { self.rumErrors++; } }
    }
    return !requestError && status >= 200 && status < 400;
}
- (void)stop { if (self.running) { self.stopRequested = YES; [self.session invalidateAndCancel]; [self notify:@"Stopping; waiting for producers to finish…"]; } }
- (void)finish:(NSString *)status {
    NSDictionary *resources = self.metrics ? [self.metrics stop] : @{};
    [self.session finishTasksAndInvalidate]; self.session = nil;
    if (self.adapter.started) { if ([self.config.modules[@"rum"] boolValue]) [self.adapter stopView]; [self.adapter flush]; [self.adapter shutdown]; }
    NSMutableDictionary *summary = [@{@"run_id":self.store.runID, @"status":self.store.writeError ? @"failed" : status,
        @"start_time_ms":self.metadata[@"start_time_ms"], @"end_time_ms":PerfWallTime(), @"duration_ms":@((PerfNow()-self.runStarted)*1000),
        @"stress_generated_count":@(self.generated), @"resource_summary":resources,
        @"performance_eligible":self.metadata[@"performance_eligible"], @"write_error":self.store.writeError ?: NSNull.null,
        @"upload_evidence":@"unavailable", @"compatibility_total":@(self.compatibility.count)} mutableCopy];
    for (NSString *state in @[@"passed", @"failed", @"unsupported", @"skipped"]) {
        NSUInteger count = 0; for (NSDictionary *row in self.compatibility) if ([row[@"status"] isEqual:state]) count++;
        summary[[@"compatibility_" stringByAppendingString:state]] = @(count);
    }
    [self.store write:@"summary.json" object:summary]; self.phase = self.store.writeError ? @"failed" : summary[@"status"]; self.running = NO;
    [self notify:[NSString stringWithFormat:@"%@ · %@ · %lu samples", summary[@"status"], self.store.runID, (unsigned long)self.generated]];
}
@end
