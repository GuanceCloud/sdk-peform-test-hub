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
            NSURL *root = self.storageDirectory;
            collector = [[FTDiagnostics alloc] initWithDirectory:root config:[FTDiagnosticsConfig new] error:&error];
            [root setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:nil];
            if (collector) sessionID = [collector start:&error];
            if (!sessionID) { [collector close]; collector = nil; }
        }
        @synchronized (self) {
            self.collector = collector; self.sessionID = sessionID; self.startedMS = started;
            self.failure = enabled && !sessionID ? @"collector_start_failed" : nil;
            self.state = self.failure ? @"failed" : enabled ? @"active" : @"not_required";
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
            @"queue":self.queueSnapshot ?: @{@"readable":@NO, @"empty":@NO,
                @"reason":@"Native upload drain has not observed the current SDK queues"}};
    }
}
- (void)beginDrain {
    @synchronized (self) {
        if (self.draining || self.uploadCompletion) return;
        self.draining = YES;
    }
    dispatch_async(self.worker, ^{
        NSNumber *workloadEnded = @((long long)(NSDate.date.timeIntervalSince1970*1000));
        NSDictionary *start = self.snapshot;
        NSDictionary *drain = self.enabled ? [self.uploadMonitor drainWithTimeoutSeconds:120 progress:^(NSDictionary *snapshot) {
            @synchronized (self) { self.queueSnapshot = snapshot; }
        }] : @{@"queue_snapshot":@{}, @"consecutive_empty_samples":@0, @"queue_drained":@YES, @"timed_out":@NO, @"drain_duration_ms":@0};
        NSDictionary *queue = drain[@"queue_snapshot"] ?: @{};
        BOOL rejected = [queue[@"upload_rejected_count"] unsignedIntegerValue] > 0 || [queue[@"http_400_count"] unsignedIntegerValue] > 0;
        BOOL settled = !self.enabled || ([drain[@"queue_drained"] boolValue] && !rejected);
        NSDictionary *completion = @{@"version":@3, @"run_id":self.runID,
            @"workload_end_time_ms":workloadEnded,
            @"status":!self.enabled ? @"not_required" : rejected ? @"failed" : settled ? @"queue_empty" : [drain[@"timed_out"] boolValue] ? @"timeout" : @"unverified",
            @"policy":@"preserved_storage_queue_drain_v1", @"next_round_blocked":settled ? @NO : @YES,
            @"consecutive_empty_samples":drain[@"consecutive_empty_samples"] ?: @0, @"required_empty_samples":@3,
            @"timeout_seconds":@120, @"drain_duration_ms":drain[@"drain_duration_ms"] ?: @0,
            @"queue_snapshot":queue, @"safe_to_clear_sdk_storage":@NO, @"sdk_storage_retained":@YES,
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
            @"sdk_enabled":@(self.enabled), @"status":self.enabled ? @"unavailable" : @"not_required"} mutableCopy];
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
