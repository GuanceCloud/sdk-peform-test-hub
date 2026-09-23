#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <mach/mach.h>
#import <sys/resource.h>
#import <sys/utsname.h>

@interface FTPerfHost : NSObject
+ (NSString *)invoke:(NSString *)message;
@end
@implementation FTPerfHost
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
                struct rusage usage; BOOL cpuOK = getrusage(RUSAGE_SELF, &usage) == 0;
                task_vm_info_data_t vm = {0}; mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
                BOOL memoryOK = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vm, &count) == KERN_SUCCESS;
                struct utsname system; uname(&system);
#if defined(NDEBUG)
                NSString *buildType = @"release";
#else
                NSString *buildType = @"debug";
#endif
                data = @{@"native_platform":@"ios", @"model":[NSString stringWithUTF8String:system.machine], @"os_version":UIDevice.currentDevice.systemVersion,
                         @"build_type":buildType, @"build_identity":@"FT_PERF_BUILD_ID_UNRECORDED", @"display_maximum_fps":@(UIScreen.mainScreen.maximumFramesPerSecond),
                         @"cpu_core_count":@(NSProcessInfo.processInfo.activeProcessorCount),
                         @"cpu_process_ms":cpuOK ? @((usage.ru_utime.tv_sec+usage.ru_stime.tv_sec)*1000.0+(usage.ru_utime.tv_usec+usage.ru_stime.tv_usec)/1000.0) : NSNull.null,
                         @"memory_phys_footprint_bytes":memoryOK ? @(vm.phys_footprint) : NSNull.null,
                         @"memory_resident_bytes":memoryOK ? @(vm.resident_size) : NSNull.null,
                         @"thermal_state":@(NSProcessInfo.processInfo.thermalState), @"low_power_mode":@(NSProcessInfo.processInfo.lowPowerModeEnabled),
                         @"simulator":TARGET_OS_SIMULATOR ? @YES : @NO, @"network_process_rx_bytes":NSNull.null, @"network_process_tx_bytes":NSNull.null};
            } else if ([action isEqual:@"launch_options"]) {
                NSArray<NSString *> *arguments = NSProcessInfo.processInfo.arguments;
                BOOL autoRun = [arguments containsObject:@"--ft-perf-autostart"] || [arguments containsObject:@"--autostart"];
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
                NSDictionary<NSString *, NSString *> *fields = @{ @"FT_PERF_DATAKIT_URL":@"datakit_url", @"FT_PERF_RUM_APP_ID":@"rum_app_id",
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
                    data = @{@"path":directory.path, @"cache_isolation":used ? @"preserved" : @"fresh_install"};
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
            return [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:@{@"ok":@NO, @"error":exception.reason ?: @"Native host error"} options:0 error:nil] encoding:NSUTF8StringEncoding];
        }
    }
}
@end
