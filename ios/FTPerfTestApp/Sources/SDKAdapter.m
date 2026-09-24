#import "SDKAdapter.h"
#import "RunStore.h"
#import <objc/runtime.h>
#import <objc/message.h>
#import <GuanceSDK/FTSDKAgent.h>
#import <GuanceSDK/FTSessionReplay.h>

// Test-host instrumentation for the pinned SDK; no production SDK source changes.
typedef void (^PerfUploadCompletion)(NSHTTPURLResponse *, NSData *, NSError *);
static BOOL PerfSDKInitializedInProcess = NO;
static __weak SDKAdapter *PerfUploadObserver;
@interface SDKAdapter ()
@property NSUInteger inflightUploads, http400Count, uploadFailureCount, uploadRejectedCount, uploadSuccessCount;
@property BOOL uploadObserverAvailable;
@property NSArray<NSString *> *redactedUploadValues;
+ (BOOL)observesUploadPath:(NSString *)path;
- (void)observeUploadResponse:(NSHTTPURLResponse *)response data:(NSData *)data error:(NSError *)error;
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
            if (![SDKAdapter observesUploadPath:path]) {
                ((void (*)(id, SEL, id, PerfUploadCompletion))original)(client, NSSelectorFromString(@"sendRequest:completion:"), request, completion);
                return;
            }
            SDKAdapter *observer = PerfUploadObserver;
            @synchronized (observer) { observer.inflightUploads++; }
            ((void (*)(id, SEL, id, PerfUploadCompletion))original)(client, NSSelectorFromString(@"sendRequest:completion:"), request,
                ^(NSHTTPURLResponse *response, NSData *data, NSError *error) {
                    @try {
                        [observer observeUploadResponse:response data:data error:error];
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
@implementation SDKAdapter
+ (BOOL)observesUploadPath:(NSString *)path {
    // Unknown requests remain observed, so an SDK change fails conservatively.
    return ![@[@"/v1/datakit/pull", @"/v1/env_variable"] containsObject:path ?: @""];
}
+ (BOOL)hasInitializedInProcess { return PerfSDKInitializedInProcess; }
- (void)start:(PerfConfig *)config {
    NSAssert(NSThread.isMainThread, @"SDK must start on main thread");
    self.redactedUploadValues = @[config.clientToken ?: @"", config.rumAppID ?: @"", config.datawayURL ?: @"", config.datakitURL ?: @""];
    if (self.uploadStore) {
        self.uploadObserverAvailable = PerfInstallUploadObserver();
        PerfUploadObserver = self;
    }
    NSDictionary *values = config.sdk;
    FTSDKConfig *base = config.datawayURL.length ? [[FTSDKConfig alloc] initWithDatawayUrl:config.datawayURL clientToken:config.clientToken] : [[FTSDKConfig alloc] initWithDatakitUrl:config.datakitURL];
    NSDictionary *source = values[@"FTSDKConfig"];
    NSMutableDictionary *effective = [NSMutableDictionary new], *applied = [NSMutableDictionary new];
    effective[@"module_enabled"] = config.modules;
    effective[@"configuration_evidence"] = @"Public configuration getters before initialization; remote overrides disabled. Not server ingestion evidence.";
#define BOOL_FIELD(target, name) do { target.name = [source[@#name] boolValue]; applied[@#name] = @(target.name); } while (0)
#define INT_FIELD(target, name) do { target.name = [source[@#name] intValue]; applied[@#name] = @(target.name); } while (0)
    BOOL_FIELD(base, autoSync); INT_FIELD(base, syncPageSize); INT_FIELD(base, syncSleepTime);
    BOOL_FIELD(base, compressIntakeRequests); BOOL_FIELD(base, enableSDKDebugLog); BOOL_FIELD(base, remoteConfiguration);
    BOOL_FIELD(base, enableLimitWithDbSize);
    base.dbCacheLimit = [source[@"dbCacheLimit"] longValue]; applied[@"dbCacheLimit"] = @(base.dbCacheLimit);
    base.dbDiscardType = [source[@"dbDiscardType"] isEqual:@"FTDBDiscardOldest"] ? FTDBDiscardOldest : FTDBDiscard;
    applied[@"dbDiscardType"] = base.dbDiscardType == FTDBDiscardOldest ? @"FTDBDiscardOldest" : @"FTDBDiscard";
    base.env = @"local"; base.service = @"ft-ios-perf";
    effective[@"FTSDKConfig"] = applied;
    // Even a failed initialization can leave process hooks installed.
    PerfSDKInitializedInProcess = YES;
    [FTSDKAgent startWithConfigOptions:base];
    _started = YES;
    FTSDKAgent *agent = FTSDKAgent.sharedInstance;
    if ([config.modules[@"rum"] boolValue]) {
        source = values[@"FTRumConfig"];
        applied = [NSMutableDictionary new];
        FTRumConfig *rum = [[FTRumConfig alloc] initWithAppid:config.rumAppID];
        INT_FIELD(rum, sampleRate); INT_FIELD(rum, sessionOnErrorSampleRate);
        BOOL_FIELD(rum, enableTraceUserView); BOOL_FIELD(rum, enableTraceUserAction); BOOL_FIELD(rum, enableTraceUserResource);
        BOOL_FIELD(rum, enableTrackAppCrash); BOOL_FIELD(rum, enableTrackAppANR); BOOL_FIELD(rum, enableTrackAppFreeze);
        INT_FIELD(rum, rumCacheLimitCount);
        rum.rumDiscardType = [source[@"rumDiscardType"] isEqual:@"FTRUMDiscardOldest"] ? FTRUMDiscardOldest : FTRUMDiscard;
        applied[@"rumDiscardType"] = rum.rumDiscardType == FTRUMDiscardOldest ? @"FTRUMDiscardOldest" : @"FTRUMDiscard";
        effective[@"FTRumConfig"] = applied;
        [agent startRumWithConfigOptions:rum];
    }
    if ([config.modules[@"log"] boolValue]) {
        source = values[@"FTLoggerConfig"]; FTLoggerConfig *logger = [[FTLoggerConfig alloc] init];
        applied = [NSMutableDictionary new];
        INT_FIELD(logger, sampleRate); BOOL_FIELD(logger, enableCustomLog); BOOL_FIELD(logger, enableLinkRumData); BOOL_FIELD(logger, printCustomLogToConsole);
        INT_FIELD(logger, logCacheLimitCount);
        logger.discardType = [source[@"discardType"] isEqual:@"FTDiscardOldest"] ? FTDiscardOldest : FTDiscard;
        applied[@"discardType"] = logger.discardType == FTDiscardOldest ? @"FTDiscardOldest" : @"FTDiscard";
        effective[@"FTLoggerConfig"] = applied;
        [agent startLoggerWithConfigOptions:logger];
    }
    if ([config.modules[@"trace"] boolValue]) {
        source = values[@"FTTraceConfig"]; FTTraceConfig *trace = [[FTTraceConfig alloc] init];
        applied = [NSMutableDictionary new];
        INT_FIELD(trace, sampleRate); BOOL_FIELD(trace, enableAutoTrace); BOOL_FIELD(trace, enableLinkRumData);
        trace.networkTraceType = FTNetworkTraceTypeDDtrace;
        applied[@"networkTraceType"] = trace.networkTraceType == FTNetworkTraceTypeDDtrace ? @"FTNetworkTraceTypeDDtrace" : @"unexpected";
        effective[@"FTTraceConfig"] = applied;
        [agent startTraceWithConfigOptions:trace];
    }
    if ([config.modules[@"replay"] boolValue]) {
        source = values[@"FTSessionReplayConfig"]; FTSessionReplayConfig *replay = [FTSessionReplayConfig new];
        applied = [NSMutableDictionary new];
        INT_FIELD(replay, sampleRate); INT_FIELD(replay, sessionReplayOnErrorSampleRate);
        BOOL_FIELD(replay, enableSwiftUI); BOOL_FIELD(replay, externalRecorderMode);
        NSDictionary *touch = @{@"FTTouchPrivacyLevelHide":@(FTTouchPrivacyLevelHide), @"FTTouchPrivacyLevelShow":@(FTTouchPrivacyLevelShow)};
        NSDictionary *text = @{@"FTTextAndInputPrivacyLevelMaskAll":@(FTTextAndInputPrivacyLevelMaskAll),
                               @"FTTextAndInputPrivacyLevelMaskAllInputs":@(FTTextAndInputPrivacyLevelMaskAllInputs),
                               @"FTTextAndInputPrivacyLevelMaskSensitiveInputs":@(FTTextAndInputPrivacyLevelMaskSensitiveInputs)};
        NSDictionary *image = @{@"FTImagePrivacyLevelMaskAll":@(FTImagePrivacyLevelMaskAll),
                                @"FTImagePrivacyLevelMaskNonBundledOnly":@(FTImagePrivacyLevelMaskNonBundledOnly),
                                @"FTImagePrivacyLevelMaskNone":@(FTImagePrivacyLevelMaskNone)};
        replay.touchPrivacy = [touch[source[@"touchPrivacy"]] unsignedIntegerValue];
        replay.textAndInputPrivacy = [text[source[@"textAndInputPrivacy"]] unsignedIntegerValue];
        replay.imagePrivacy = [image[source[@"imagePrivacy"]] unsignedIntegerValue];
        applied[@"touchPrivacy"] = [touch allKeysForObject:@(replay.touchPrivacy)].firstObject ?: @"unexpected";
        applied[@"textAndInputPrivacy"] = [text allKeysForObject:@(replay.textAndInputPrivacy)].firstObject ?: @"unexpected";
        applied[@"imagePrivacy"] = [image allKeysForObject:@(replay.imagePrivacy)].firstObject ?: @"unexpected";
        effective[@"FTSessionReplayConfig"] = applied;
        [FTRumSessionReplay.sharedInstance startWithSessionReplayConfig:replay];
    }
#undef BOOL_FIELD
#undef INT_FIELD
    _effective = effective;
}
- (void)startView:(NSString *)name runID:(NSString *)runID { [FTExternalDataManager.sharedManager startViewWithName:name property:@{@"run_id":runID}]; }
- (void)stopView { [FTExternalDataManager.sharedManager stopView]; }
- (void)log:(NSDictionary *)tags { [FTSDKAgent.sharedInstance logging:@"Synthetic performance event" status:FTStatusInfo property:tags]; }
- (void)action:(NSDictionary *)tags { [FTExternalDataManager.sharedManager addAction:@"PerfStressAction" actionType:@"stress" property:tags]; }
- (void)error:(NSDictionary *)tags { [FTExternalDataManager.sharedManager addErrorWithType:@"synthetic" message:@"Synthetic mixed error" stack:@"No crash triggered" property:tags]; }
- (NSDictionary *)traceHeaders:(NSURL *)url key:(NSString *)key { return [FTExternalDataManager.sharedManager getTraceHeaderWithKey:key url:url] ?: @{}; }
- (void)startResource:(NSString *)key { [FTExternalDataManager.sharedManager startResourceWithKey:key]; }
- (void)finishResource:(NSString *)key request:(NSURLRequest *)request response:(NSURLResponse *)response data:(NSData *)data error:(NSError *)error start:(double)start end:(double)end {
    FTResourceContentModel *content = [[FTResourceContentModel alloc] initWithRequest:request response:response data:data error:error];
    FTResourceMetricsModel *metrics = [FTResourceMetricsModel new];
    metrics.fetchStartNsTimeInterval = (long long)(start * 1e9); metrics.fetchEndNsTimeInterval = (long long)(end * 1e9);
    metrics.responseSize = @(data.length);
    [FTExternalDataManager.sharedManager addResourceWithKey:key metrics:metrics content:content];
    [FTExternalDataManager.sharedManager stopResourceWithKey:key];
}
- (BOOL)hasReplayContext { return [FTRumSessionReplay.sharedInstance currentExternalRUMContext] != nil; }
- (void)pauseReplayRecording {
    if (self.started && self.effective[@"FTSessionReplayConfig"]) {
        // Pause production while keeping Replay storage and uploading alive.
        [FTRumSessionReplay.sharedInstance setExternalRecorderActive:YES forOwner:@"perf-upload-drain"];
    }
}
- (void)observeUploadResponse:(NSHTTPURLResponse *)response data:(NSData *)data error:(NSError *)error {
    // A discarded 4xx batch can leave an empty database. Never report that as
    // successful drain; keep all transport failures visible, including retries.
    @synchronized (self) {
        if (error || response.statusCode < 200 || response.statusCode >= 300) self.uploadFailureCount++;
        else self.uploadSuccessCount++;
        // The pinned Log/RUM and Replay workers discard these responses instead
        // of retrying. Retried transport failures remain counted, but may settle
        // once their retained data is sent and all queues become empty.
        if (!error && response.statusCode >= 300 && response.statusCode < 500 &&
            response.statusCode != 403 && response.statusCode != 429) self.uploadRejectedCount++;
    }
    if (response.statusCode != 400) return;
    @synchronized (self) {
        self.http400Count++;
        if (!self.uploadStore) return;
        NSString *body = [[NSString alloc] initWithData:data ?: [NSData data] encoding:NSUTF8StringEncoding];
        NSString *encoding = body ? @"utf-8" : @"base64";
        if (!body) body = [data base64EncodedStringWithOptions:0] ?: @"";
        for (NSString *value in self.redactedUploadValues) {
            if (value.length) body = [body stringByReplacingOccurrencesOfString:value withString:@"[REDACTED]"];
        }
        // Do not persist request bodies, credentials, headers or URL query strings.
        [self.uploadStore append:@"sdk-upload-errors.jsonl" object:@{
            @"run_id":self.uploadStore.runID, @"time_ms":PerfWallTime(), @"status_code":@400,
            @"endpoint_path":response.URL.path ?: @"", @"response_body":body,
            @"body_encoding":encoding, @"response_bytes":@(data.length)}];
    }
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
        return @{@"database_record_count":@(records), @"replay_pending_file_count":@(files),
            @"inflight_request_count":@(self.inflightUploads), @"http_400_count":@(self.http400Count),
            @"upload_failure_count":@(self.uploadFailureCount),
            @"upload_rejected_count":@(self.uploadRejectedCount), @"upload_success_count":@(self.uploadSuccessCount),
            @"readable":@(readable && records >= 0 && self.uploadObserverAvailable),
            @"empty":@(readable && records == 0 && files == 0 && self.inflightUploads == 0 && self.uploadObserverAvailable)};
    }
}
- (void)flush { if (self.started) [FTSDKAgent.sharedInstance flushSyncData]; }
- (void)shutdown { if (self.started) [FTSDKAgent shutDown]; _started = NO; }
@end
