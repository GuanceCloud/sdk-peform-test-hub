#import "RunStore.h"
#import <QuartzCore/QuartzCore.h>
double PerfNow(void) { return CACurrentMediaTime(); }
NSNumber *PerfWallTime(void) { return @((long long)(NSDate.date.timeIntervalSince1970 * 1000)); }
static BOOL PerfLaunchIdentifierConsumed = NO;
@interface RunStore ()
@property NSString *launchID;
@end
@implementation RunStore
+ (NSURL *)launchStatusURL:(NSString *)launchID {
    if (![launchID isKindOfClass:NSString.class] || launchID.length != 36) return nil;
    NSUUID *identifier = [[NSUUID alloc] initWithUUIDString:launchID];
    if (!identifier || ![identifier.UUIDString.lowercaseString isEqual:launchID]) return nil;
    NSURL *documents = [NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    return [documents URLByAppendingPathComponent:[NSString stringWithFormat:@"ft-perf-launch-%@.json", launchID]];
}
+ (NSURL *)root {
    NSURL *base = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask].firstObject;
    NSURL *root = [base URLByAppendingPathComponent:@"ft-perf" isDirectory:YES];
    [NSFileManager.defaultManager createDirectoryAtURL:root withIntermediateDirectories:YES attributes:nil error:nil];
    return root;
}
+ (NSArray<NSURL *> *)history {
    NSArray *urls = [NSFileManager.defaultManager contentsOfDirectoryAtURL:self.root includingPropertiesForKeys:nil options:NSDirectoryEnumerationSkipsHiddenFiles error:nil];
    NSMutableArray *directories = [NSMutableArray new];
    for (NSURL *url in urls) { NSNumber *directory, *link; [url getResourceValue:&directory forKey:NSURLIsDirectoryKey error:nil]; [url getResourceValue:&link forKey:NSURLIsSymbolicLinkKey error:nil]; if (directory.boolValue && !link.boolValue) [directories addObject:url]; }
    return [directories sortedArrayUsingComparator:^NSComparisonResult(NSURL *a, NSURL *b) { return [b.lastPathComponent compare:a.lastPathComponent]; }];
}
+ (NSURL *)exportCache {
    NSURL *url = [[NSURL fileURLWithPath:NSTemporaryDirectory() isDirectory:YES] URLByAppendingPathComponent:@"ft-perf-exports" isDirectory:YES];
    [NSFileManager.defaultManager createDirectoryAtURL:url withIntermediateDirectories:YES attributes:nil error:nil]; return url;
}
+ (unsigned long long)bytesAtURL:(NSURL *)url {
    unsigned long long size = 0;
    for (NSURL *file in [NSFileManager.defaultManager enumeratorAtURL:url includingPropertiesForKeys:@[NSURLFileSizeKey, NSURLIsRegularFileKey, NSURLIsSymbolicLinkKey] options:0 errorHandler:nil]) {
        NSNumber *bytes, *regular, *link; [file getResourceValue:&bytes forKey:NSURLFileSizeKey error:nil];
        [file getResourceValue:&regular forKey:NSURLIsRegularFileKey error:nil]; [file getResourceValue:&link forKey:NSURLIsSymbolicLinkKey error:nil];
        if (regular.boolValue && !link.boolValue) size += bytes.unsignedLongLongValue;
    } return size;
}
+ (BOOL)deletionError:(NSString *)reason error:(NSError **)error {
    if (error) *error = [NSError errorWithDomain:@"FTPerfHistory" code:1 userInfo:@{NSLocalizedDescriptionKey:reason}]; return NO;
}
+ (BOOL)deleteHistoryAtURL:(NSURL *)url error:(NSError **)error {
    NSURL *root = self.root.URLByResolvingSymlinksInPath.URLByStandardizingPath;
    NSURL *resolved = url.URLByResolvingSymlinksInPath.URLByStandardizingPath;
    NSNumber *link; [url getResourceValue:&link forKey:NSURLIsSymbolicLinkKey error:nil];
    if (!url.isFileURL || link.boolValue || ![resolved.URLByDeletingLastPathComponent.path isEqual:root.path]) return [self deletionError:@"Only test history entries can be deleted." error:error];
    NSMutableArray *directories = [NSMutableArray arrayWithObject:resolved];
    NSArray *children = [NSFileManager.defaultManager contentsOfDirectoryAtURL:[resolved URLByAppendingPathComponent:@"runs"] includingPropertiesForKeys:nil options:0 error:nil];
    [directories addObjectsFromArray:children ?: @[]];
    for (NSURL *directory in directories) {
        NSData *data = [NSData dataWithContentsOfURL:[directory URLByAppendingPathComponent:@"summary.json"]];
        NSDictionary *summary = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if (![summary isKindOfClass:NSDictionary.class] || ![@[@"completed",@"stopped",@"failed",@"interrupted"] containsObject:summary[@"status"]]) return [self deletionError:@"Finish or recover the active test before deleting it." error:error];
    }
    NSData *launchData = [NSData dataWithContentsOfURL:[resolved URLByAppendingPathComponent:@"launch.json"]];
    NSDictionary *launch = launchData ? [NSJSONSerialization JSONObjectWithData:launchData options:0 error:nil] : nil;
    if (![NSFileManager.defaultManager removeItemAtURL:resolved error:error]) return NO;
    for (NSURL *zip in @[[self.exportCache URLByAppendingPathComponent:[resolved.lastPathComponent stringByAppendingString:@".zip"]], [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:[resolved.lastPathComponent stringByAppendingString:@".zip"]]]) {
        if ([NSFileManager.defaultManager fileExistsAtPath:zip.path] && ![NSFileManager.defaultManager removeItemAtURL:zip error:error]) return NO;
    }
    NSURL *statusURL = [launch isKindOfClass:NSDictionary.class] ? [self launchStatusURL:launch[@"launch_id"]] : nil;
    if (statusURL) {
        NSData *data = [NSData dataWithContentsOfURL:statusURL]; NSDictionary *status = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if ([status isKindOfClass:NSDictionary.class] && [status[@"run_id"] isEqual:resolved.lastPathComponent] && ![NSFileManager.defaultManager removeItemAtURL:statusURL error:error]) return NO;
    }
    return YES;
}
+ (BOOL)clearExportCache:(NSError **)error {
    NSArray *cached = [NSFileManager.defaultManager contentsOfDirectoryAtURL:self.exportCache includingPropertiesForKeys:nil options:0 error:error];
    if (!cached) return NO;
    NSMutableArray *urls = [cached mutableCopy];
    // Older releases stored ZIPs directly in tmp. Only touch names belonging to known runs.
    for (NSURL *run in self.history) {
        NSURL *legacy = [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:[run.lastPathComponent stringByAppendingString:@".zip"]];
        if ([NSFileManager.defaultManager fileExistsAtPath:legacy.path]) [urls addObject:legacy];
    }
    for (NSURL *url in urls) {
        if (![NSFileManager.defaultManager removeItemAtURL:url error:error]) return NO;
    } return YES;
}
+ (unsigned long long)exportBytes {
    unsigned long long size = [self bytesAtURL:self.exportCache];
    for (NSURL *run in self.history) {
        NSURL *legacy = [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:[run.lastPathComponent stringByAppendingString:@".zip"]];
        NSNumber *bytes; [legacy getResourceValue:&bytes forKey:NSURLFileSizeKey error:nil]; size += bytes.unsignedLongLongValue;
    } return size;
}
+ (BOOL)clearHistory:(NSError **)error {
    for (NSURL *url in self.history) if (![self deleteHistoryAtURL:url error:error]) return NO;
    return [self clearExportCache:error];
}
+ (void)recoverInterruptedRuns {
    for (NSURL *directory in self.history) {
        // Comparison cases are nested so one history item owns all its raw data.
        for (NSURL *child in [NSFileManager.defaultManager contentsOfDirectoryAtURL:[directory URLByAppendingPathComponent:@"runs"] includingPropertiesForKeys:nil options:0 error:nil]) {
            NSNumber *isDirectory, *isLink; [child getResourceValue:&isDirectory forKey:NSURLIsDirectoryKey error:nil]; [child getResourceValue:&isLink forKey:NSURLIsSymbolicLinkKey error:nil];
            NSString *expectedParent = [directory.URLByResolvingSymlinksInPath.path stringByAppendingPathComponent:@"runs"];
            if (!isDirectory.boolValue || isLink.boolValue || ![child.URLByResolvingSymlinksInPath.URLByDeletingLastPathComponent.path isEqual:expectedParent]) continue;
            NSURL *url = [child URLByAppendingPathComponent:@"summary.json"]; NSData *bytes = [NSData dataWithContentsOfURL:url];
            NSDictionary *value = bytes ? [NSJSONSerialization JSONObjectWithData:bytes options:0 error:nil] : nil;
            if (![value isKindOfClass:NSDictionary.class] || [value[@"status"] isEqual:@"running"]) {
                NSDictionary *recovered = @{@"run_id":child.lastPathComponent,@"status":@"interrupted",@"reason":@"Previous process ended before finalization"};
                [[NSJSONSerialization dataWithJSONObject:recovered options:0 error:nil] writeToURL:url atomically:YES];
            }
        }
        NSURL *summaryURL = [directory URLByAppendingPathComponent:@"summary.json"];
        NSData *data = [NSData dataWithContentsOfURL:summaryURL];
        NSDictionary *summary = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if ([summary[@"status"] isEqual:@"running"] || !summary) {
            NSDictionary *recovered = @{@"run_id":directory.lastPathComponent, @"status":@"interrupted", @"recovered_at_ms":PerfWallTime(), @"reason":@"Previous process ended before finalization"};
            NSData *launchData = [NSData dataWithContentsOfURL:[directory URLByAppendingPathComponent:@"launch.json"]];
            NSDictionary *launch = launchData ? [NSJSONSerialization JSONObjectWithData:launchData options:0 error:nil] : nil;
            RunStore *store = [[RunStore alloc] initWithRunID:directory.lastPathComponent launchID:[launch isKindOfClass:NSDictionary.class] ? launch[@"launch_id"] : nil];
            [store write:@"summary.json" object:recovered];
        }
    }
}
- (instancetype)initWithRunID:(NSString *)runID parentDirectory:(NSURL *)parent {
    if ((self = [super init])) {
        _runID = runID; _directory = [parent URLByAppendingPathComponent:runID isDirectory:YES];
        NSError *error; if (![NSFileManager.defaultManager createDirectoryAtURL:_directory withIntermediateDirectories:YES attributes:nil error:&error]) _writeError = error.localizedDescription;
    } return self;
}
- (instancetype)initWithRunID:(NSString *)runID {
    NSString *launchID;
    @synchronized (RunStore.class) {
        // A host launch identifies one run. Later manual runs in the same
        // process must not replace the original launch's recovery pointer.
        if (!PerfLaunchIdentifierConsumed) {
            launchID = NSProcessInfo.processInfo.environment[@"FT_PERF_LAUNCH_ID"];
            PerfLaunchIdentifierConsumed = YES;
        }
    }
    return [self initWithRunID:runID launchID:launchID];
}
- (instancetype)initWithRunID:(NSString *)runID launchID:(NSString *)launchID {
    if ((self = [super init])) {
        _runID = runID;
        _directory = [RunStore.root URLByAppendingPathComponent:runID isDirectory:YES];
        NSError *error;
        if (![NSFileManager.defaultManager createDirectoryAtURL:_directory withIntermediateDirectories:YES attributes:nil error:&error]) _writeError = error.localizedDescription;
        if (launchID && ![RunStore launchStatusURL:launchID]) {
            _writeError = @"Invalid launch identifier";
        } else if (launchID) {
            _launchID = launchID;
            [self write:@"launch.json" object:@{@"launch_id":launchID, @"run_id":runID}];
        }
    }
    return self;
}
- (BOOL)write:(NSString *)name object:(id)object {
    @synchronized (self) {
        NSError *error;
        NSData *data = [NSJSONSerialization dataWithJSONObject:object options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys error:&error];
        BOOL success = data && [data writeToURL:[self.directory URLByAppendingPathComponent:name] options:NSDataWritingAtomic error:&error];
        if (!success) _writeError = error.localizedDescription ?: @"JSON write failed";
        if (success && self.launchID && [name isEqual:@"summary.json"]) {
            NSDictionary *status = @{@"schema_version":@1, @"launch_id":self.launchID, @"run_id":self.runID,
                @"status":object[@"status"] ?: @"unknown", @"updated_at_ms":PerfWallTime()};
            NSData *statusData = [NSJSONSerialization dataWithJSONObject:status options:NSJSONWritingSortedKeys error:&error];
            success = statusData && [statusData writeToURL:[RunStore launchStatusURL:self.launchID] options:NSDataWritingAtomic error:&error];
            if (!success) _writeError = @"Launch status publication failed";
        }
        return success;
    }
}
- (BOOL)append:(NSString *)name object:(NSDictionary *)object {
    @synchronized (self) {
        NSError *error;
        NSData *data = [NSJSONSerialization dataWithJSONObject:object options:NSJSONWritingSortedKeys error:&error];
        if (!data) { _writeError = error.localizedDescription; return NO; }
        NSURL *url = [self.directory URLByAppendingPathComponent:name];
        if (![NSFileManager.defaultManager fileExistsAtPath:url.path]) [NSData.data writeToURL:url atomically:YES];
        NSFileHandle *file = [NSFileHandle fileHandleForWritingToURL:url error:&error];
        if (!file) { _writeError = error.localizedDescription; return NO; }
        @try {
            [file seekToEndOfFile]; [file writeData:data]; [file writeData:[@"\n" dataUsingEncoding:NSUTF8StringEncoding]]; [file closeFile];
            return YES;
        } @catch (NSException *exception) { _writeError = exception.reason; [file closeFile]; return NO; }
    }
}
- (unsigned long long)sizeBytes {
    return [RunStore bytesAtURL:self.directory];
}
@end
