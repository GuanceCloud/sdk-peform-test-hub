#import "PerfSDKUploadMonitor.h"
#import <objc/runtime.h>
#import <objc/message.h>
#import <GuanceSDK/FTSDKAgent.h>

// Test-host instrumentation for the pinned SDK; no production SDK source changes.
typedef void (^PerfUploadCompletion)(NSHTTPURLResponse *, NSData *, NSError *);
static __weak PerfSDKUploadMonitor *PerfUploadObserver;
@interface PerfSDKUploadMonitor ()
@property NSUInteger inflightUploads, http400Count, uploadFailureCount, uploadRejectedCount, uploadSuccessCount;
@property BOOL uploadObserverAvailable;
@property BOOL errorDetailsFailed;
@property NSArray<NSString *> *redactedUploadValues;
@property NSString *runID;
@property NSURL *runDirectory;
+ (BOOL)observesUploadPath:(NSString *)path;
- (void)observeUploadResponse:(NSHTTPURLResponse *)response data:(NSData *)data error:(NSError *)error path:(NSString *)path;
@end

static BOOL PerfInstallUploadObserver(void) {
    static BOOL available;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        Method method = class_getInstanceMethod(NSClassFromString(@"FTHTTPClient"), NSSelectorFromString(@"sendRequest:completion:"));
        if (!method) return;
        IMP original = method_getImplementation(method);
        IMP replacement = imp_implementationWithBlock(^(id client, id request, PerfUploadCompletion completion) {
            SEL pathSelector = NSSelectorFromString(@"path");
            NSString *path = [request respondsToSelector:pathSelector] ? ((id (*)(id, SEL))objc_msgSend)(request, pathSelector) : nil;
            // Configuration fetches share FTHTTPClient but do not upload run
            // data. A missing optional config endpoint must not fail the drain.
            if (![PerfSDKUploadMonitor observesUploadPath:path]) {
                ((void (*)(id, SEL, id, PerfUploadCompletion))original)(client, NSSelectorFromString(@"sendRequest:completion:"), request, completion);
                return;
            }
            PerfSDKUploadMonitor *observer = PerfUploadObserver;
            @synchronized (observer) { observer.inflightUploads++; }
            ((void (*)(id, SEL, id, PerfUploadCompletion))original)(client, NSSelectorFromString(@"sendRequest:completion:"), request,
                ^(NSHTTPURLResponse *response, NSData *data, NSError *error) {
                    @try {
                        [observer observeUploadResponse:response data:data error:error path:path];
                        if (completion) completion(response, data, error);
                    } @finally {
                        @synchronized (observer) { if (observer.inflightUploads) observer.inflightUploads--; }
                    }
                });
        });
        method_setImplementation(method, replacement);
        available = YES;
    });
    return available;
}
@implementation PerfSDKUploadMonitor
+ (BOOL)observesUploadPath:(NSString *)path {
    // Unknown requests remain observed, so an SDK change fails conservatively.
    return ![@[@"/v1/datakit/pull", @"/v1/env_variable"] containsObject:path ?: @""];
}
- (instancetype)initWithRunID:(NSString *)runID directory:(NSURL *)directory redactedValues:(NSArray<NSString *> *)values {
    if ((self = [super init])) { _runID = runID; _runDirectory = directory; _redactedUploadValues = [values copy] ?: @[]; }
    return self;
}
- (void)start { self.uploadObserverAvailable = PerfInstallUploadObserver(); PerfUploadObserver = self; }
- (void)configureRedactedValues:(NSArray<NSString *> *)values { @synchronized (self) { self.redactedUploadValues = [values copy] ?: @[]; } }
- (void)observeUploadResponse:(NSHTTPURLResponse *)response data:(NSData *)data error:(NSError *)error path:(NSString *)path {
    // A discarded 4xx batch can leave an empty database. Never report that as
    // successful drain; keep all transport failures visible, including retries.
    @synchronized (self) {
        if (error || response.statusCode < 200 || response.statusCode >= 300) self.uploadFailureCount++;
        else if (![path isEqual:@"/v1/check/rum/replay_assets"]) self.uploadSuccessCount++;
        // The pinned Log/RUM and Replay workers discard these responses instead
        // of retrying. Retried transport failures remain counted, but may settle
        // once their retained data is sent and all queues become empty.
        if (!error && response.statusCode >= 300 && response.statusCode < 500 &&
            response.statusCode != 403 && response.statusCode != 429) self.uploadRejectedCount++;
    }
    if (response.statusCode != 400) return;
    @synchronized (self) {
        self.http400Count++;
        if (!self.runDirectory) return;
        NSString *body = [[NSString alloc] initWithData:data ?: [NSData data] encoding:NSUTF8StringEncoding];
        NSString *encoding = body ? @"utf-8" : @"base64";
        if (!body) body = [data base64EncodedStringWithOptions:0] ?: @"";
        for (NSString *value in self.redactedUploadValues) {
            if (value.length) body = [body stringByReplacingOccurrencesOfString:value withString:@"[REDACTED]"];
        }
        // Do not persist request bodies, credentials, headers or URL query strings.
        // Response payloads may contain user data. Native callers supply the
        // existing redaction set; framework callers retain status/size only.
        NSMutableDictionary *row = [@{@"run_id":self.runID, @"time_ms":@((long long)(NSDate.date.timeIntervalSince1970*1000)),
            @"status_code":@400, @"endpoint_path":response.URL.path ?: @"", @"response_bytes":@(data.length)} mutableCopy];
        if (self.redactedUploadValues.count) { row[@"response_body"] = body; row[@"body_encoding"] = encoding; }
        NSData *json = [NSJSONSerialization dataWithJSONObject:row options:0 error:nil];
        NSURL *url = [self.runDirectory URLByAppendingPathComponent:@"sdk-upload-errors.jsonl"];
        if (![NSFileManager.defaultManager fileExistsAtPath:url.path]) [NSData.data writeToURL:url atomically:YES];
        NSFileHandle *file = [NSFileHandle fileHandleForWritingToURL:url error:nil];
        @try {
            if (!file || !json) self.errorDetailsFailed = YES;
            else { [file seekToEndOfFile]; [file writeData:json]; [file writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]]; }
        }
        @catch (NSException *exception) { self.errorDetailsFailed = YES; }
        @finally { [file closeFile]; }
    }
}
- (NSDictionary *)drainWithTimeoutSeconds:(double)seconds progress:(void (^)(NSDictionary *))progress {
    return [self drainWithPolicy:@{@"version":@1, @"soft_seconds":@(seconds), @"step_seconds":@30,
        @"hard_seconds":@(seconds), @"sample_seconds":@1, @"empty_samples":@3} progress:progress];
}
- (NSDictionary *)drainWithPolicy:(NSDictionary *)policy progress:(void (^)(NSDictionary *))progress {
    NSAssert(!NSThread.isMainThread, @"SDK upload drain requires a worker thread");
    double soft = [policy[@"soft_seconds"] doubleValue], step = [policy[@"step_seconds"] doubleValue];
    double hard = [policy[@"hard_seconds"] doubleValue], interval = [policy[@"sample_seconds"] doubleValue];
    NSUInteger requiredEmpty = [policy[@"empty_samples"] unsignedIntegerValue];
    if (![policy[@"version"] isEqual:@1] || soft < 1 || step < 1 || hard < soft || hard > 7200
        || interval < 1 || interval > 10 || requiredEmpty < 2 || requiredEmpty > 10)
        @throw [NSException exceptionWithName:@"InvalidDrainPolicy" reason:@"Invalid upload drain policy" userInfo:nil];
    double started = NSProcessInfo.processInfo.systemUptime;
    NSUInteger emptySamples = 0; NSDictionary *snapshot;
    NSString *probeError = nil;
    double deadline = soft, progressAt = -1;
    NSInteger priorPending = NSIntegerMax;
    NSUInteger priorSuccess = 0;
    BOOL sawSuccess = NO;
    while (NSProcessInfo.processInfo.systemUptime-started < hard) {
        double elapsed = NSProcessInfo.processInfo.systemUptime-started;
        if (elapsed >= deadline) {
            if (deadline >= hard || progressAt < MAX(0, deadline-step)) break;
            deadline = MIN(hard, deadline+step);
        }
        @try {
            [FTSDKAgent.sharedInstance flushSyncData];
            snapshot = [self uploadQueueSnapshot];
        } @catch (NSException *exception) {
            probeError = exception.name ?: @"queue_probe_exception";
            snapshot = @{@"readable":@NO, @"empty":@NO, @"reason":@"Pinned SDK queue probe failed", @"error":probeError};
        }
        NSInteger pending = [snapshot[@"database_record_count"] integerValue]
            + [snapshot[@"replay_pending_file_count"] integerValue]
            + [snapshot[@"inflight_request_count"] integerValue];
        NSUInteger successes = [snapshot[@"upload_success_count"] unsignedIntegerValue];
        BOOL useful = [snapshot[@"readable"] boolValue] &&
            (pending < priorPending || (sawSuccess && successes > priorSuccess));
        if (useful) progressAt = NSProcessInfo.processInfo.systemUptime-started;
        if ([snapshot[@"readable"] boolValue]) { priorPending = pending; priorSuccess = successes; sawSuccess = YES; }
        NSMutableDictionary *sample = [snapshot mutableCopy];
        sample[@"version"] = @4; sample[@"run_id"] = self.runID ?: @"";
        sample[@"elapsed_ms"] = @((NSProcessInfo.processInfo.systemUptime-started)*1000);
        sample[@"deadline_ms"] = @(deadline*1000); sample[@"useful_progress"] = @(useful);
        sample[@"producer_closed"] = @YES;
        snapshot = sample;
        if (progress) progress(snapshot);
        if (probeError) break;
        if ([snapshot[@"upload_rejected_count"] unsignedIntegerValue] > 0 ||
            [snapshot[@"http_400_count"] unsignedIntegerValue] > 0) break;
        emptySamples = [snapshot[@"empty"] boolValue] ? emptySamples+1 : 0;
        if (emptySamples >= requiredEmpty) break;
        [NSThread sleepForTimeInterval:interval];
    }
    return @{@"queue_snapshot":snapshot ?: @{}, @"consecutive_empty_samples":@(emptySamples),
        @"queue_drained":@(emptySamples >= requiredEmpty), @"timed_out":@(emptySamples < requiredEmpty && !probeError), @"probe_error":probeError ?: NSNull.null,
        @"drain_policy":policy,
        @"drain_duration_ms":@((NSProcessInfo.processInfo.systemUptime-started)*1000)};
}
- (NSDictionary *)uploadQueueSnapshot {
    // Called on a worker queue after producers stop. Empty files/directories are
    // not pending events. Resource ID metadata under com.ft/1 is not an upload.
    SEL sync = NSSelectorFromString(@"syncProcess");
    BOOL synchronized = [FTSDKAgent.sharedInstance respondsToSelector:sync];
    if (synchronized) ((void (*)(id, SEL))objc_msgSend)(FTSDKAgent.sharedInstance, sync);
    // flushSyncData only starts the network worker in this pinned SDK. Flush
    // the in-memory log batch too, after the RUM/logger producer barriers.
    Class managerClass = NSClassFromString(@"FTTrackDataManager");
    SEL instance = NSSelectorFromString(@"sharedInstance"), insert = NSSelectorFromString(@"insertCacheToDB");
    id manager = [managerClass respondsToSelector:instance] ? ((id (*)(id, SEL))objc_msgSend)(managerClass, instance) : nil;
    synchronized = synchronized && [manager respondsToSelector:insert];
    if (synchronized) ((void (*)(id, SEL))objc_msgSend)(manager, insert);
    Class databaseClass = NSClassFromString(@"FTTrackerEventDBTool");
    SEL shared = NSSelectorFromString(@"sharedManager"), count = NSSelectorFromString(@"getDatasCount");
    id database = [databaseClass respondsToSelector:shared] ? ((id (*)(id, SEL))objc_msgSend)(databaseClass, shared) : nil;
    NSInteger records = [database respondsToSelector:count] ? ((NSInteger (*)(id, SEL))objc_msgSend)(database, count) : -1;
    NSURL *cache = [[NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject URLByAppendingPathComponent:@"com.ft"];
    __block BOOL readable = synchronized;
    NSUInteger files = 0;
    for (NSString *feature in @[@"session-replay", @"session-replay-resources"]) {
        for (NSString *suffix in @[@"", @".pending", @".cache"]) {
            NSURL *directory = [cache URLByAppendingPathComponent:[feature stringByAppendingString:suffix]];
            if (![NSFileManager.defaultManager fileExistsAtPath:directory.path]) continue;
            NSDirectoryEnumerator *enumerator = [NSFileManager.defaultManager enumeratorAtURL:directory
                includingPropertiesForKeys:@[NSURLIsRegularFileKey, NSURLFileSizeKey] options:0
                errorHandler:^BOOL(NSURL *url, NSError *error) { readable = NO; return NO; }];
            for (NSURL *file in enumerator) {
                NSError *error;
                NSDictionary *values = [file resourceValuesForKeys:@[NSURLIsRegularFileKey, NSURLFileSizeKey] error:&error];
                if (error) readable = NO;
                if ([values[NSURLIsRegularFileKey] boolValue] && [values[NSURLFileSizeKey] unsignedLongLongValue] > 0) files++;
            }
        }
    }
    @synchronized (self) {
        return @{@"observed_elapsed_ms":@(NSProcessInfo.processInfo.systemUptime*1000), @"source":@"PerfSDKUploadMonitor pinned GuanceSDK queue probe", @"database_record_count":@(records), @"replay_pending_file_count":@(files),
            @"inflight_request_count":@(self.inflightUploads), @"http_400_count":@(self.http400Count),
            @"upload_failure_count":@(self.uploadFailureCount),
            @"upload_error_details_write_failed":@(self.errorDetailsFailed),
            @"upload_rejected_count":@(self.uploadRejectedCount), @"upload_success_count":@(self.uploadSuccessCount),
            @"readable":(readable && records >= 0 && self.uploadObserverAvailable) ? @YES : @NO,
            @"empty":(readable && records == 0 && files == 0 && self.inflightUploads == 0 && self.uploadObserverAvailable) ? @YES : @NO};
    }
}
@end
