#import "SDKAdapter.h"
#import "RunStore.h"
#import "PerfSDKUploadMonitor.h"
#import <GuanceSDK/FTSDKAgent.h>
#import <GuanceSDK/FTSessionReplay.h>
#import <GuanceSDK/FTSessionReplayConfig+ExternalRecorder.h>
#import <GuanceSDK/FTRumSessionReplay+ExternalRecorder.h>

static BOOL PerfSDKInitializedInProcess = NO;
@implementation SDKAdapter
+ (BOOL)observesUploadPath:(NSString *)path { return [PerfSDKUploadMonitor observesUploadPath:path]; }
+ (BOOL)hasInitializedInProcess { return PerfSDKInitializedInProcess; }
- (void)start:(PerfConfig *)config {
    NSAssert(NSThread.isMainThread, @"SDK must start on main thread");
    if (self.uploadStore && !self.uploadMonitor) {
        self.uploadMonitor = [[PerfSDKUploadMonitor alloc] initWithRunID:self.uploadStore.runID directory:self.uploadStore.directory
            redactedValues:@[config.clientToken ?: @"", config.rumAppID ?: @"", config.datawayURL ?: @"", config.datakitURL ?: @""]];
        [self.uploadMonitor start];
    }
    [self.uploadMonitor configureRedactedValues:@[config.clientToken ?: @"", config.rumAppID ?: @"", config.datawayURL ?: @"", config.datakitURL ?: @""]];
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
- (void)logMessage:(NSString *)message tags:(NSDictionary *)tags { [FTSDKAgent.sharedInstance logging:message status:FTStatusInfo property:tags]; }
- (void)action:(NSString *)name type:(NSString *)type tags:(NSDictionary *)tags { [FTExternalDataManager.sharedManager addAction:name actionType:type property:tags]; }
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
- (NSDictionary *)uploadQueueSnapshot { return [self.uploadMonitor uploadQueueSnapshot] ?: @{@"readable":@NO, @"empty":@NO}; }
- (NSDictionary *)drainUploadsWithTimeoutSeconds:(double)seconds progress:(void (^)(NSDictionary *))progress {
    return [self.uploadMonitor drainWithTimeoutSeconds:seconds progress:progress];
}
- (NSDictionary *)drainUploadsWithPolicy:(NSDictionary *)policy progress:(void (^)(NSDictionary *))progress {
    return [self.uploadMonitor drainWithPolicy:policy progress:progress];
}
- (void)flush { if (self.started) [FTSDKAgent.sharedInstance flushSyncData]; }
- (void)shutdown { if (self.started) [FTSDKAgent shutDown]; _started = NO; }
@end
