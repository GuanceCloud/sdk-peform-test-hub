#import "PerfSDKDiagnostics.h"
#import "PerfSDKUploadMonitor.h"
#import <GuanceSDK/FTDiagnostics.h>
#import <GuanceSDK/FTSDKVersion.h>

static double PerfDiagnosticsClock(void) { return NSProcessInfo.processInfo.systemUptime * 1000; }

@interface PerfSDKDiagnostics ()
@property dispatch_queue_t worker;
@property FTDiagnostics *collector;
@property NSString *runID, *sessionID, *state, *failure;
@property NSURL *runDirectory;
@property NSURL *storageDirectory;
@property NSDictionary *lastSummary, *result;
@property double startedMS;
@property BOOL enabled;
@property(nonatomic) PerfSDKUploadMonitor *uploadMonitor;
@property NSDictionary *queueSnapshot, *uploadCompletion;
@property BOOL draining;
@property NSString *recoveryAttempt;
@property NSString *recoveryState;
@end

@implementation PerfSDKDiagnostics
+ (NSString *)SDKVersion { return SDK_VERSION; }
+ (NSString *)collectorSource { return @"GuanceSDK/Diagnostics FTDiagnostics"; }
- (instancetype)init {
    NSURL *support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask].firstObject;
    return [self initWithStorageDirectory:[support URLByAppendingPathComponent:@"ft-perf-diagnostics/main" isDirectory:YES]];
}
- (instancetype)initWithStorageDirectory:(NSURL *)directory {
    if ((self = [super init])) {
        _worker = dispatch_queue_create("com.ft.perf.sdk-diagnostics", DISPATCH_QUEUE_SERIAL);
        _state = @"idle";
        _storageDirectory = directory;
    }
    return self;
}
- (void)startWithRunID:(NSString *)runID directory:(NSURL *)directory sdkEnabled:(BOOL)enabled completion:(void (^)(void))completion {
    @synchronized (self) {
        if (![self.state isEqual:@"idle"]) {
            if (completion) dispatch_async(dispatch_get_main_queue(), completion);
            return;
        }
        self.runID = runID; self.runDirectory = directory; self.enabled = enabled;
        self.state = @"starting";
    }
    dispatch_async(self.worker, ^{
        // Dedicated private diagnostics storage is separate from SDK business
        // data and run exports. Never invoke SDK flush/delete or diagnostics cleanup.
        NSError *error = nil;
        FTDiagnostics *collector = nil; NSString *sessionID = nil;
        double started = PerfDiagnosticsClock();
        if (enabled) {
            self.uploadMonitor = [[PerfSDKUploadMonitor alloc] initWithRunID:runID directory:directory redactedValues:@[]];
            [self.uploadMonitor start];
        }
        // Match Android's observer activation in both sides of the pair. This
        // standalone collector does not initialize the business SDK in baseline.
        NSURL *root = self.storageDirectory;
        collector = [[FTDiagnostics alloc] initWithDirectory:root config:[FTDiagnosticsConfig new] error:&error];
        [root setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:nil];
        if (collector) sessionID = [collector start:&error];
        if (!sessionID) { [collector close]; collector = nil; }
        @synchronized (self) {
            self.collector = collector; self.sessionID = sessionID; self.startedMS = started;
            self.failure = !sessionID ? @"collector_start_failed" : nil;
            self.state = self.failure ? @"failed" : @"active";
        }
        if (completion) dispatch_async(dispatch_get_main_queue(), completion);
    });
}
- (NSDictionary *)snapshot {
    @synchronized (self) {
        NSDictionary *summary = self.lastSummary ?: (self.sessionID ? [self.collector status] : nil);
        return @{@"elapsed_realtime_ms":@(PerfDiagnosticsClock()), @"summary":summary ?: NSNull.null};
    }
}
- (NSDictionary *)status {
    @synchronized (self) {
        // Backlog is the last observed storage state, not a fresh cross-channel
        // queue query. Do not use diagnostics counters to declare queue drain.
        return @{@"state":self.state, @"active":@([self.state isEqual:@"active"]),
            @"run_id":self.runID ?: NSNull.null, @"snapshot":[self snapshot],
            @"collector_version":self.class.SDKVersion, @"collector_source":self.class.collectorSource,
            @"error":self.failure ?: NSNull.null, @"result":self.result ?: NSNull.null,
            @"upload_completion":self.uploadCompletion ?: NSNull.null,
            @"recovery_state":self.recoveryState ?: @"idle",
            @"recovery_attempt_id":self.recoveryAttempt ?: NSNull.null,
            @"queue":self.queueSnapshot ?: @{@"readable":@NO, @"empty":@NO,
                @"reason":@"Native upload drain has not observed the current SDK queues"}};
    }
}
- (void)recoverUploadsWithAttempt:(NSString *)attempt policy:(NSDictionary *)policy {
    @synchronized (self) {
        if ([self.recoveryState isEqual:@"draining"] || [self.recoveryAttempt isEqual:attempt]
                || !self.enabled || ![self.state isEqual:@"finished"])
            @throw [NSException exceptionWithName:@"InvalidRecovery" reason:@"Original uploader is unavailable" userInfo:nil];
        self.recoveryAttempt = attempt;
        self.recoveryState = @"draining";
    }
    dispatch_async(self.worker, ^{
        NSMutableDictionary *row = [@{@"version":@1, @"run_id":self.runID, @"attempt_id":attempt,
            @"process_mode":@"same_process", @"identity_verified":@YES,
            @"config_verified":@YES, @"storage_owner_verified":@YES} mutableCopy];
        @try {
            NSDictionary *drain = [self.uploadMonitor drainWithPolicy:policy progress:^(NSDictionary *sample) {
                NSMutableDictionary *marked = [sample mutableCopy]; marked[@"attempt_id"] = attempt;
                [self appendRecovery:@"upload-recovery-drain.jsonl" row:marked];
            }];
            NSDictionary *queue = drain[@"queue_snapshot"] ?: @{};
            BOOL rejected = [queue[@"upload_rejected_count"] unsignedIntegerValue] > 0 || [queue[@"http_400_count"] unsignedIntegerValue] > 0;
            BOOL settled = [drain[@"queue_drained"] boolValue] && !rejected;
            row[@"status"] = settled ? @"completed" : @"pending";
            row[@"upload_completion"] = @{@"version":@4, @"run_id":self.runID,
                @"policy":@"progress_aware_queue_drain_v1", @"drain_policy":policy,
                @"status":settled ? @"queue_empty" : rejected ? @"failed" : @"timeout",
                @"producer_closed":@YES,
                @"queue_coverage":@[@"aggregate_sdk_database", @"replay_resource_files", @"inflight_sdk_requests"],
                @"next_round_blocked":settled ? @NO : @YES,
                @"consecutive_empty_samples":drain[@"consecutive_empty_samples"] ?: @0,
                @"required_empty_samples":policy[@"empty_samples"] ?: @3,
                @"queue_snapshot":queue, @"drain_duration_ms":drain[@"drain_duration_ms"] ?: @0,
                @"sdk_storage_retained":@YES, @"safe_to_clear_sdk_storage":@NO};
        } @catch (NSException *exception) {
            row[@"status"] = @"failed"; row[@"reason"] = exception.name;
        }
        [self appendRecovery:@"upload-recovery.jsonl" row:row];
        @synchronized (self) { self.recoveryState = row[@"status"]; }
    });
}
- (void)appendRecovery:(NSString *)name row:(NSDictionary *)row {
    NSData *data = [NSJSONSerialization dataWithJSONObject:row options:0 error:nil];
    if (!data) return;
    NSURL *path = [self.runDirectory URLByAppendingPathComponent:name];
    if (![NSFileManager.defaultManager fileExistsAtPath:path.path]) [NSData.data writeToURL:path atomically:YES];
    NSFileHandle *handle = [NSFileHandle fileHandleForWritingToURL:path error:nil];
    if (!handle) return;
    @try { [handle seekToEndOfFile]; [handle writeData:data]; [handle writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]]; }
    @finally { [handle closeFile]; }
}
- (void)beginDrain {
    [self beginDrainWithPolicy:@{@"version":@1, @"soft_seconds":@120, @"step_seconds":@30,
        @"hard_seconds":@300, @"sample_seconds":@1, @"empty_samples":@3}];
}
- (void)beginDrainWithPolicy:(NSDictionary *)policy {
    @synchronized (self) {
        if (self.draining || self.uploadCompletion) return;
        self.draining = YES;
    }
    dispatch_async(self.worker, ^{
        NSNumber *workloadEnded = @((long long)(NSDate.date.timeIntervalSince1970*1000));
        NSDictionary *start = self.snapshot;
        NSDictionary *drain = self.enabled ? [self.uploadMonitor drainWithPolicy:policy progress:^(NSDictionary *snapshot) {
            @synchronized (self) { self.queueSnapshot = snapshot; }
            NSData *line = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nil];
            NSURL *path = [self.runDirectory URLByAppendingPathComponent:@"upload-drain.jsonl"];
            if (line) {
                if (![NSFileManager.defaultManager fileExistsAtPath:path.path]) [NSData.data writeToURL:path atomically:YES];
                NSFileHandle *handle = [NSFileHandle fileHandleForWritingToURL:path error:nil];
                if (handle) { [handle seekToEndOfFile]; [handle writeData:line]; [handle writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]]; [handle closeFile]; }
            }
        }] : @{@"queue_snapshot":@{}, @"consecutive_empty_samples":@0, @"queue_drained":@YES, @"timed_out":@NO, @"drain_duration_ms":@0};
        NSDictionary *queue = drain[@"queue_snapshot"] ?: @{};
        BOOL rejected = [queue[@"upload_rejected_count"] unsignedIntegerValue] > 0 || [queue[@"http_400_count"] unsignedIntegerValue] > 0;
        BOOL settled = !self.enabled || ([drain[@"queue_drained"] boolValue] && !rejected);
        NSDictionary *completion = @{@"version":@4, @"run_id":self.runID,
            @"workload_end_time_ms":workloadEnded,
            @"status":!self.enabled ? @"not_required" : rejected ? @"failed" : settled ? @"queue_empty" : [drain[@"timed_out"] boolValue] ? @"timeout" : @"unverified",
            @"policy":@"progress_aware_queue_drain_v1", @"drain_policy":policy,
            @"next_round_blocked":settled ? @NO : @YES,
            @"consecutive_empty_samples":drain[@"consecutive_empty_samples"] ?: @0, @"required_empty_samples":policy[@"empty_samples"] ?: @3,
            @"timeout_seconds":policy[@"hard_seconds"] ?: @300, @"drain_duration_ms":drain[@"drain_duration_ms"] ?: @0,
            @"queue_snapshot":queue, @"safe_to_clear_sdk_storage":@NO, @"sdk_storage_retained":@YES,
            @"producer_closed":@YES,
            @"queue_coverage":@[@"aggregate_sdk_database", @"replay_resource_files", @"inflight_sdk_requests"],
            @"http_400_count":queue[@"http_400_count"] ?: @0,
            @"upload_failure_count":queue[@"upload_failure_count"] ?: @0,
            @"upload_rejected_count":queue[@"upload_rejected_count"] ?: @0,
            @"pending_event_count":queue[@"database_record_count"] ?: NSNull.null, @"acknowledged_event_count":NSNull.null,
            @"error_details_file":@"sdk-upload-errors.jsonl",
            @"sdk_traffic_window":@{@"start":start, @"end":self.snapshot},
            @"scope":@"Whole run including warmup, measured work, Replay and final RUM view updates; queue empty is not ingestion proof",
            @"reason":!self.enabled ? @"SDK was not initialized for this baseline" : settled ? @"Native queue probe observed three empty samples; preserve SDK storage" : @"Native queues or transport rejection did not permit settlement; preserve SDK storage"};
        @synchronized (self) { self.uploadCompletion = completion; self.draining = NO; }
    });
}
- (void)finishWithCompletion:(void (^)(NSDictionary *))completion {
    @synchronized (self) {
        if (self.result) {
            if (completion) { NSDictionary *result = self.result; dispatch_async(dispatch_get_main_queue(), ^{ completion(result); }); }
            return;
        }
        if ([self.state isEqual:@"finishing"]) return;
        self.state = @"finishing";
    }
    dispatch_async(self.worker, ^{
        NSMutableDictionary *value = [@{@"schema_version":@1, @"run_id":self.runID ?: NSNull.null,
            @"collector_version":self.class.SDKVersion, @"collector_source":self.class.collectorSource,
            @"platform":@"ios", @"scope":@"sdk_transport_body_bytes_caller_process",
            @"summary":NSNull.null, @"duration_ms":NSNull.null,
            @"sdk_enabled":@(self.enabled), @"activation_policy":@"baseline_and_sdk_on",
            @"status":@"unavailable"} mutableCopy];
        NSError *error = nil;
        if (self.collector && self.sessionID) {
            double ended = PerfDiagnosticsClock();
            NSDictionary *summary = [self.collector stop:&error];
            if (summary) {
                value[@"summary"] = summary; value[@"duration_ms"] = @(MAX(0, ended-self.startedMS));
                @synchronized (self) { self.lastSummary = summary; }
                BOOL exported = [self.collector exportSession:self.sessionID
                    toDirectory:[self.runDirectory URLByAppendingPathComponent:@"sdk-diagnostics" isDirectory:YES] error:&error];
                if (exported) value[@"status"] = @"collected";
            }
            if (error || !summary) self.failure = @"collector_stop_or_export_failed";
        }
        [self.collector close];
        @synchronized (self) { self.collector = nil; }
        value[@"error"] = self.failure ?: NSNull.null;
        NSData *data = [NSJSONSerialization dataWithJSONObject:value options:NSJSONWritingSortedKeys error:&error];
        if (!data || ![data writeToURL:[self.runDirectory URLByAppendingPathComponent:@"sdk_diagnostics.json"] options:NSDataWritingAtomic error:&error]) {
            self.failure = @"collector_result_write_failed"; value[@"error"] = self.failure;
        }
        @synchronized (self) { self.result = value; self.state = self.failure ? @"failed" : @"finished"; }
        if (completion) dispatch_async(dispatch_get_main_queue(), ^{ completion(value); });
    });
}
@end
