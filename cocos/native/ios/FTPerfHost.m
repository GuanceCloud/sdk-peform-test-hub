#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <mach/mach.h>
#import <sys/resource.h>
#import <sys/utsname.h>
#import <unistd.h>
#import "PerfSystemMetrics.h"
#import "PerfSDKDiagnostics.h"

static NSMutableDictionary<NSString *, PerfSDKDiagnostics *> *FTPerfMonitoring;
static BOOL FTPerfOwnsIdleTimer;
static BOOL FTPerfPreviousIdleTimerDisabled;
static NSDictionary *FTPerfScreenState;

@interface FTPerfHost : NSObject
+ (NSString *)invoke:(NSString *)message;
@end
@implementation FTPerfHost
+ (void)refreshTestScreenAwake {
    // Scene-based startup may request monitoring before its window is active.
    // Apply the outstanding request again once UIKit activates that scene.
    if (!NSThread.isMainThread) {
        dispatch_async(dispatch_get_main_queue(), ^{ [self refreshTestScreenAwake]; });
        return;
    }
    @synchronized(self) {
        UIApplication *application = UIApplication.sharedApplication;
        if (FTPerfOwnsIdleTimer) application.idleTimerDisabled = YES;
        FTPerfScreenState = @{@"owned_by_test":@(FTPerfOwnsIdleTimer),
            @"idle_timer_disabled":@(application.idleTimerDisabled),
            @"application_state":@(application.applicationState),
            @"observed_time_ms":@((long long)(NSDate.date.timeIntervalSince1970 * 1000))};
    }
}
+ (NSDictionary *)testScreenState {
    if (NSThread.isMainThread) {
        UIApplication *application = UIApplication.sharedApplication;
        FTPerfScreenState = @{@"owned_by_test":@(FTPerfOwnsIdleTimer),
            @"idle_timer_disabled":@(application.idleTimerDisabled),
            @"application_state":@(application.applicationState),
            @"observed_time_ms":@((long long)(NSDate.date.timeIntervalSince1970 * 1000))};
    }
    return FTPerfScreenState ?: @{};
}
+ (void)setTestScreenAwake:(BOOL)awake {
    void (^update)(void) = ^{
        UIApplication *application = UIApplication.sharedApplication;
        if (awake) {
            if (!FTPerfOwnsIdleTimer) {
                FTPerfPreviousIdleTimerDisabled = application.idleTimerDisabled;
                FTPerfOwnsIdleTimer = YES;
            }
            application.idleTimerDisabled = YES;
        } else if (FTPerfOwnsIdleTimer) {
            application.idleTimerDisabled = FTPerfPreviousIdleTimerDisabled;
            FTPerfOwnsIdleTimer = NO;
        }
        [self testScreenState];
    };
    if (NSThread.isMainThread) update();
    else dispatch_async(dispatch_get_main_queue(), update);
}
+ (NSURL *)root {
    NSURL *documents = [NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    NSURL *root = [documents URLByAppendingPathComponent:@"ft-perf" isDirectory:YES];
    [NSFileManager.defaultManager createDirectoryAtURL:root withIntermediateDirectories:YES attributes:nil error:nil];
    return root;
}
+ (BOOL)safeName:(NSString *)name {
    if (![name isKindOfClass:NSString.class] || !name.length || [name containsString:@".."] || [name hasPrefix:@"."]) return NO;
    NSCharacterSet *allowed = [NSCharacterSet characterSetWithCharactersInString:@"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."];
    return [name rangeOfCharacterFromSet:allowed.invertedSet].location == NSNotFound;
}
+ (NSString *)invoke:(NSString *)message {
    @synchronized(self) {
        @try {
            NSDictionary *request = [NSJSONSerialization JSONObjectWithData:[message dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
            NSString *action = request[@"action"]; id data = @{};
            if ([action isEqual:@"metrics"]) {
                struct utsname system; uname(&system);
#if defined(NDEBUG)
                NSString *buildType = @"release";
#else
                NSString *buildType = @"debug";
#endif
                NSMutableDictionary *metrics = [PerfSystemMetrics.processSnapshot mutableCopy];
                NSString *runID = request[@"run_id"];
                if (runID && ![self safeName:runID]) @throw [NSException exceptionWithName:@"InvalidPath" reason:@"Invalid run ID" userInfo:nil];
                NSURL *runDirectory = runID ? [self.root URLByAppendingPathComponent:runID isDirectory:YES] : nil;
                [metrics addEntriesFromDictionary:[PerfSystemMetrics diskSnapshotForDirectory:runDirectory]];
                [metrics addEntriesFromDictionary:@{@"native_platform":@"ios", @"model":[NSString stringWithUTF8String:system.machine], @"os_version":UIDevice.currentDevice.systemVersion,
                         @"build_type":buildType, @"build_identity":@"FT_PERF_BUILD_ID_UNRECORDED", @"display_maximum_fps":@(UIScreen.mainScreen.maximumFramesPerSecond),
                         @"process_id":@(getpid()), @"package":NSBundle.mainBundle.bundleIdentifier ?: @"",
                         @"native_sdk_version":PerfSDKDiagnostics.SDKVersion, @"session_replay_version":PerfSDKDiagnostics.SDKVersion,
                         @"native_sdk_versions":@{@"sdk":PerfSDKDiagnostics.SDKVersion, @"session_replay":PerfSDKDiagnostics.SDKVersion, @"diagnostics":PerfSDKDiagnostics.SDKVersion},
                         @"diagnostics_version":PerfSDKDiagnostics.SDKVersion, @"native_collector_source":@"PerfSystemMetrics",
                         @"thermal_state":@(NSProcessInfo.processInfo.thermalState), @"low_power_mode":@(NSProcessInfo.processInfo.lowPowerModeEnabled),
                         @"simulator":TARGET_OS_SIMULATOR ? @YES : @NO, @"network_process_rx_bytes":NSNull.null, @"network_process_tx_bytes":NSNull.null}];
                metrics[@"network_device_interfaces"] = PerfSystemMetrics.networkInterfaces ?: @{};
                metrics[@"screen_awake_state"] = [self testScreenState];
                data = metrics;
            } else if ([@[@"monitoring_start", @"monitoring_status", @"monitoring_drain", @"monitoring_finish"] containsObject:action]) {
                NSString *runID = request[@"run_id"];
                if (![self safeName:runID]) @throw [NSException exceptionWithName:@"InvalidPath" reason:@"Invalid run ID" userInfo:nil];
                NSURL *directory = [self.root URLByAppendingPathComponent:runID isDirectory:YES];
                BOOL isDirectory = NO;
                if (![NSFileManager.defaultManager fileExistsAtPath:directory.path isDirectory:&isDirectory] || !isDirectory)
                    @throw [NSException exceptionWithName:@"InvalidRun" reason:@"Monitoring requires an existing run directory" userInfo:nil];
                if (!FTPerfMonitoring) FTPerfMonitoring = [NSMutableDictionary new];
                PerfSDKDiagnostics *monitor = FTPerfMonitoring[runID];
                if ([action isEqual:@"monitoring_start"] && !monitor) {
                    if (FTPerfMonitoring.count) @throw [NSException exceptionWithName:@"InvalidRun" reason:@"A diagnostics run already owns this process; use a fresh process for the next case" userInfo:nil];
                    monitor = [PerfSDKDiagnostics new]; FTPerfMonitoring[runID] = monitor;
                    [self setTestScreenAwake:YES];
                    [monitor startWithRunID:runID directory:directory sdkEnabled:[request[@"sdk_enabled"] boolValue] completion:nil];
                }
                if (!monitor) @throw [NSException exceptionWithName:@"InvalidRun" reason:@"Monitoring has not started for this run" userInfo:nil];
                if ([action isEqual:@"monitoring_drain"]) {
                    NSDictionary *policy = [request[@"upload_drain"] isKindOfClass:NSDictionary.class] ? request[@"upload_drain"] : nil;
                    if (policy) [monitor beginDrainWithPolicy:policy]; else [monitor beginDrain];
                }
                if ([action isEqual:@"monitoring_finish"]) [monitor finishWithCompletion:^(NSDictionary *result) {
                    [self setTestScreenAwake:NO];
                }];
                data = monitor.status;
            } else if ([action isEqual:@"upload_recovery_poll"]) {
                data = @{@"state":@"idle"};
                for (NSString *runID in FTPerfMonitoring ?: @{}) {
                    NSURL *directory = [self.root URLByAppendingPathComponent:runID isDirectory:YES];
                    NSURL *requestURL = [directory URLByAppendingPathComponent:@"upload-recovery-request.json"];
                    NSData *raw = [NSData dataWithContentsOfURL:requestURL];
                    if (!raw) continue;
                    NSDictionary *recovery = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
                    NSString *attempt = recovery[@"attempt_id"];
                    if (![self safeName:attempt] || ![recovery[@"run_id"] isEqual:runID])
                        @throw [NSException exceptionWithName:@"InvalidRecovery" reason:@"Recovery identity mismatch" userInfo:nil];
                    NSDictionary *summary = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[directory URLByAppendingPathComponent:@"summary.json"]] options:0 error:nil];
                    NSDictionary *original = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[directory URLByAppendingPathComponent:@"run.json"]] options:0 error:nil];
                    if (![summary[@"status"] isEqual:@"upload_pending"] || ![summary[@"workload_status"] isEqual:@"completed"]
                        || ![original[@"run_id"] isEqual:runID]
                        || ![original[@"native_sdk_versions"][@"sdk"] isEqual:PerfSDKDiagnostics.SDKVersion])
                        @throw [NSException exceptionWithName:@"InvalidRecovery" reason:@"Original run cannot be reattached" userInfo:nil];
                    PerfSDKDiagnostics *monitor = FTPerfMonitoring[runID];
                    if (![monitor.status[@"recovery_attempt_id"] isEqual:attempt]
                            && ![monitor.status[@"recovery_state"] isEqual:@"draining"])
                        [monitor recoverUploadsWithAttempt:attempt policy:recovery[@"upload_drain"]];
                    data = @{@"state":monitor.status[@"recovery_state"] ?: @"idle", @"attempt_id":attempt};
                }
            } else if ([action isEqual:@"launch_options"]) {
                NSArray<NSString *> *arguments = NSProcessInfo.processInfo.arguments;
                BOOL autoRun = [arguments containsObject:@"--ft-perf-autostart"] || [arguments containsObject:@"--autostart"];
                NSLog(@"FTPerfHost launch controls: autostart=%d", autoRun);
                NSMutableDictionary *options = [@{ @"auto_run":@(autoRun),
                    @"mode":[arguments containsObject:@"--full-comparison"] ? @"full" : @"single" } mutableCopy];
                for (NSUInteger index = 0; index < arguments.count; index++) {
                    NSString *argument = arguments[index];
                    if ([argument hasPrefix:@"--ft-perf-mode="]) options[@"mode"] = [argument substringFromIndex:@"--ft-perf-mode=".length];
                    else if ([argument isEqual:@"--ft-perf-mode"] && index + 1 < arguments.count) options[@"mode"] = arguments[++index];
                    else if ([argument isEqual:@"--scenario"] && index + 1 < arguments.count) options[@"scenario"] = arguments[++index];
                    else if ([argument isEqual:@"--replay"] && index + 1 < arguments.count) options[@"replay_enabled"] = @([arguments[++index] isEqual:@"on"]);
                    else if ([argument isEqual:@"--baseline-rate"] && index + 1 < arguments.count) options[@"baseline_rate"] = @([arguments[++index] integerValue]);
                }
                NSDictionary<NSString *, NSString *> *environment = NSProcessInfo.processInfo.environment;
                NSDictionary<NSString *, NSString *> *fields = @{ @"FT_PERF_DATAKIT_URL":@"datakit_url", @"FT_PERF_DATAWAY_URL":@"dataway_url",
                    @"FT_PERF_CLIENT_TOKEN":@"client_token", @"FT_PERF_RUM_APP_ID":@"rum_app_id",
                    @"FT_PERF_HTTP_URL":@"http_url", @"FT_PERF_HTTP_WORKLOAD_ID":@"http_workload_id", @"FT_PERF_LAUNCH_ID":@"launch_id" };
                for (NSString *key in fields) if (environment[key]) options[fields[key]] = environment[key];
                data = options;
            } else if ([action isEqual:@"load_case"]) {
                NSURL *url = [self.root URLByAppendingPathComponent:@"next-case.json"];
                if (![NSFileManager.defaultManager fileExistsAtPath:url.path]) {
                    data = @{@"available":@NO};
                } else {
                    NSDictionary *attributes = [NSFileManager.defaultManager attributesOfItemAtPath:url.path error:nil];
                    if (![attributes[NSFileType] isEqual:NSFileTypeRegular])
                        @throw [NSException exceptionWithName:@"InvalidProfile" reason:@"next-case.json must be a regular file" userInfo:nil];
                    NSFileHandle *handle = [NSFileHandle fileHandleForReadingFromURL:url error:nil];
                    if (!handle) @throw [NSException exceptionWithName:@"InvalidProfile" reason:@"Cannot read next-case.json" userInfo:nil];
                    NSData *contents;
                    @try { contents = [handle readDataOfLength:65537]; } @finally { [handle closeFile]; }
                    if (!contents.length || contents.length > 65536)
                        @throw [NSException exceptionWithName:@"InvalidProfile" reason:@"next-case.json must be 1–65536 bytes" userInfo:nil];
                    id profile = [NSJSONSerialization JSONObjectWithData:contents options:0 error:nil];
                    if (![profile isKindOfClass:NSDictionary.class])
                        @throw [NSException exceptionWithName:@"InvalidProfile" reason:@"next-case.json must contain a JSON object" userInfo:nil];
                    data = @{@"available":@YES, @"profile":profile};
                }
            } else if ([action isEqual:@"gate"]) {
                NSData *contents = [NSData dataWithContentsOfURL:[self.root URLByAppendingPathComponent:@"ios-gate.json"]];
                data = contents ? [NSJSONSerialization JSONObjectWithData:contents options:0 error:nil] : @{@"status":@"pending", @"reason":@"iOS physical-device gate evidence not installed"};
            } else if ([action isEqual:@"history"] || [action isEqual:@"recover"]) {
                NSMutableArray *runs = [NSMutableArray new];
                for (NSURL *url in [NSFileManager.defaultManager contentsOfDirectoryAtURL:self.root includingPropertiesForKeys:nil options:0 error:nil]) {
                    NSData *contents = [NSData dataWithContentsOfURL:[url URLByAppendingPathComponent:@"summary.json"]];
                    if (contents) {
                        NSMutableDictionary *row = [[NSJSONSerialization JSONObjectWithData:contents options:0 error:nil] mutableCopy];
                        if ([action isEqual:@"recover"] && [row[@"status"] isEqual:@"running"]) {
                            row[@"status"] = @"interrupted"; row[@"recovered_at_ms"] = @((long long)(NSDate.date.timeIntervalSince1970*1000));
                            NSError *error;
                            NSData *updated = [NSJSONSerialization dataWithJSONObject:row options:0 error:&error];
                            if (!updated || ![updated writeToURL:[url URLByAppendingPathComponent:@"summary.json"] options:NSDataWritingAtomic error:&error])
                                @throw [NSException exceptionWithName:@"WriteFailed" reason:@"Interrupted-run recovery failed" userInfo:nil];
                        }
                        if (row) [runs addObject:row];
                    }
                }
                [runs sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) { return [b[@"run_id"] compare:a[@"run_id"]]; }];
                data = @{@"root":self.root.path, @"runs":runs};
            } else {
                NSString *runID = request[@"run_id"], *file = request[@"file"];
                if (![self safeName:runID]) @throw [NSException exceptionWithName:@"InvalidPath" reason:@"Invalid run ID" userInfo:nil];
                NSURL *directory = [self.root URLByAppendingPathComponent:runID isDirectory:YES];
                NSError *error;
                if ([action isEqual:@"create"]) {
                    if (![NSFileManager.defaultManager createDirectoryAtURL:directory withIntermediateDirectories:YES attributes:nil error:&error]) @throw [NSException exceptionWithName:@"WriteFailed" reason:error.localizedDescription userInfo:nil];
                    BOOL used = [NSUserDefaults.standardUserDefaults boolForKey:@"FTPerfHasCreatedRun"];
                    [NSUserDefaults.standardUserDefaults setBool:YES forKey:@"FTPerfHasCreatedRun"];
                    // The run-history marker is not evidence of a clean SDK cache.
                    data = @{@"path":directory.path, @"cache_isolation":@"preserved",
                             @"first_run_in_host_storage":@(!used)};
                } else if ([action isEqual:@"export"]) {
                    NSData *summary = [NSData dataWithContentsOfURL:[directory URLByAppendingPathComponent:@"summary.json"]];
                    NSDictionary *row = summary ? [NSJSONSerialization JSONObjectWithData:summary options:0 error:nil] : nil;
                    if (!row || [row[@"status"] isEqual:@"running"]) @throw [NSException exceptionWithName:@"InvalidRun" reason:@"Export requires a finalized run" userInfo:nil];
                    NSURL *destination = [self.root URLByAppendingPathComponent:[runID stringByAppendingString:@".zip"]];
                    NSURL *temporary = [self.root URLByAppendingPathComponent:[runID stringByAppendingString:@".zip.tmp"]];
                    __block NSError *copyError;
                    [NSFileManager.defaultManager removeItemAtURL:temporary error:nil];
                    [[[NSFileCoordinator alloc] initWithFilePresenter:nil] coordinateReadingItemAtURL:directory options:NSFileCoordinatorReadingForUploading error:&error byAccessor:^(NSURL *newURL) {
                        [NSFileManager.defaultManager copyItemAtURL:newURL toURL:temporary error:&copyError];
                    }];
                    if (error || copyError) @throw [NSException exceptionWithName:@"ExportFailed" reason:@"Could not archive run" userInfo:nil];
                    [NSFileManager.defaultManager removeItemAtURL:destination error:nil];
                    if (![NSFileManager.defaultManager moveItemAtURL:temporary toURL:destination error:&error]) @throw [NSException exceptionWithName:@"ExportFailed" reason:@"Could not save run archive" userInfo:nil];
                    data = @{@"path":destination.path};
                    dispatch_async(dispatch_get_main_queue(), ^{
                        UIWindow *window = nil;
                        for (UIScene *scene in UIApplication.sharedApplication.connectedScenes) if ([scene isKindOfClass:UIWindowScene.class]) {
                            for (UIWindow *candidate in ((UIWindowScene *)scene).windows) if (candidate.isKeyWindow) window = candidate;
                        }
                        UIViewController *presenter = window.rootViewController;
                        while (presenter.presentedViewController) presenter = presenter.presentedViewController;
                        UIActivityViewController *share = [[UIActivityViewController alloc] initWithActivityItems:@[destination] applicationActivities:nil];
                        share.popoverPresentationController.sourceView = presenter.view;
                        share.popoverPresentationController.sourceRect = CGRectMake(CGRectGetMidX(presenter.view.bounds), CGRectGetMidY(presenter.view.bounds), 1, 1);
                        [presenter presentViewController:share animated:YES completion:nil];
                    });
                } else {
                    if (![self safeName:file]) @throw [NSException exceptionWithName:@"InvalidPath" reason:@"Invalid artifact filename" userInfo:nil];
                    NSData *contents = [NSJSONSerialization dataWithJSONObject:request[@"value"] options:0 error:&error];
                    if (!contents) @throw [NSException exceptionWithName:@"InvalidJSON" reason:@"Artifact encoding failed" userInfo:nil];
                    NSURL *url = [directory URLByAppendingPathComponent:file];
                    if ([action isEqual:@"write"]) {
                        if (![contents writeToURL:url options:NSDataWritingAtomic error:&error]) @throw [NSException exceptionWithName:@"WriteFailed" reason:error.localizedDescription userInfo:nil];
                    } else if ([action isEqual:@"append"]) {
                        if (![NSFileManager.defaultManager fileExistsAtPath:url.path]) [NSData.data writeToURL:url atomically:YES];
                        NSFileHandle *handle = [NSFileHandle fileHandleForWritingToURL:url error:&error];
                        if (!handle) @throw [NSException exceptionWithName:@"WriteFailed" reason:error.localizedDescription userInfo:nil];
                        @try { [handle seekToEndOfFile]; [handle writeData:contents]; [handle writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]]; }
                        @finally { [handle closeFile]; }
                    } else @throw [NSException exceptionWithName:@"Unsupported" reason:@"Unknown host action" userInfo:nil];
                }
            }
            return [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:@{@"ok":@YES, @"data":data ?: @{}} options:0 error:nil] encoding:NSUTF8StringEncoding];
        } @catch (NSException *exception) {
            NSLog(@"FTPerfHost operation failed: %@", exception.name);
            return [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:@{@"ok":@NO, @"error":exception.reason ?: @"Native host error"} options:0 error:nil] encoding:NSUTF8StringEncoding];
        }
    }
}
@end
