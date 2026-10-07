"""Exercise shared iOS collectors without a simulator or business SDK network."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / 'ios/FTPerfTestApp/Sources'
SDK = ROOT / 'ios/FTPerfTestApp/Pods/GuanceSDK/Sources'


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun') and
                     (SDK / 'Diagnostics/FTDiagnostics.m').is_file(),
                     'Requires Darwin Foundation and installed alpha.8 Diagnostics pod')
class IOSDiagnosticsTests(unittest.TestCase):
    def test_shared_lifecycle_exports_actual_diagnostics_and_preserves_failures(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            headers = folder / 'GuanceSDK'
            headers.mkdir()
            shutil.copy(SDK / 'Diagnostics/include/FTDiagnostics.h', headers)
            shutil.copy(SDK / 'Agent/Core/FTSDKVersion.h', headers)
            (headers / 'FTSDKAgent.h').write_text('''#import <Foundation/Foundation.h>
@interface FTSDKAgent : NSObject
+ (instancetype)sharedInstance;
- (void)flushSyncData;
- (void)syncProcess;
@end
''')
            main = folder / 'main.m'
            main.write_text(r'''#import "PerfSDKDiagnostics.h"
#import "PerfSDKUploadMonitor.h"
#import "PerfSystemMetrics.h"
#import "FTDiagnosticsBridge.h"
#import <GuanceSDK/FTSDKAgent.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"failed line %d\n",__LINE__); return 1; } } while(0)
// Only transport and queue adapters are doubled. FTDiagnostics and its event
// bridge below are the installed SDK implementation; no server/device involved.
@implementation FTSDKAgent
+ (instancetype)sharedInstance { static id instance; if (!instance) instance=[self new]; return instance; }
- (void)flushSyncData {}
- (void)syncProcess {}
@end
@interface FTTrackDataManager : NSObject
@end
@implementation FTTrackDataManager
+ (instancetype)sharedInstance { static id instance; if (!instance) instance=[self new]; return instance; }
- (void)insertCacheToDB {}
@end
@interface FTTrackerEventDBTool : NSObject
@end
@implementation FTTrackerEventDBTool
+ (instancetype)sharedManager { static id instance; if (!instance) instance=[self new]; return instance; }
- (NSInteger)getDatasCount { return 0; }
@end
@interface FTHTTPClient : NSObject
- (void)sendRequest:(id)request completion:(void (^)(NSHTTPURLResponse *,NSData *,NSError *))completion;
@end
@implementation FTHTTPClient
- (void)sendRequest:(id)request completion:(void (^)(NSHTTPURLResponse *,NSData *,NSError *))completion {
    completion([[NSHTTPURLResponse alloc] initWithURL:[NSURL URLWithString:@"https://invalid.test/v1/write/logging"]
        statusCode:400 HTTPVersion:@"HTTP/1.1" headerFields:@{}], [@"private-response" dataUsingEncoding:NSUTF8StringEncoding], nil);
}
@end
@interface Request : NSObject
@property NSString *path;
@end
@implementation Request
@end
@interface DrainProbe : PerfSDKUploadMonitor
@end
@implementation DrainProbe
- (NSDictionary *)uploadQueueSnapshot {
    return @{@"readable":@YES,@"empty":@YES,@"http_400_count":@1,@"upload_rejected_count":@1,
             @"upload_failure_count":@1,@"database_record_count":@0};
}
@end
static BOOL Wait(BOOL (^condition)(void)) {
    double end = NSProcessInfo.processInfo.systemUptime+8;
    while (!condition() && NSProcessInfo.processInfo.systemUptime<end)
        [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:.005]];
    return condition();
}
static NSURL *Directory(NSURL *root,NSString *name) {
    NSURL *url=[root URLByAppendingPathComponent:name];
    [NSFileManager.defaultManager createDirectoryAtURL:url withIntermediateDirectories:YES attributes:nil error:nil]; return url;
}
int main(int argc,const char **argv) { @autoreleasepool {
    NSURL *root=[NSURL fileURLWithPath:@(argv[1])];
    NSDictionary *process=PerfSystemMetrics.processSnapshot;
    CHECK([process[@"cpu_process_ms"] isKindOfClass:NSNumber.class]);
    CHECK([process[@"memory_resident_bytes"] isKindOfClass:NSNumber.class]);
    CHECK([process[@"thread_count"] unsignedIntegerValue]>0);
    PerfSDKDiagnostics *off=[[PerfSDKDiagnostics alloc] initWithStorageDirectory:[root URLByAppendingPathComponent:@"off-storage"]];
    __block BOOL offStarted=NO,offFinished=NO;
    [off startWithRunID:@"baseline" directory:Directory(root,@"baseline") sdkEnabled:NO completion:^{offStarted=YES;}];
    CHECK(Wait(^BOOL{return offStarted;})); CHECK([off.status[@"state"] isEqual:@"active"]);
    CHECK(off.uploadMonitor == nil);
    CHECK([NSFileManager.defaultManager fileExistsAtPath:[root URLByAppendingPathComponent:@"off-storage"].path]);
    [off beginDrain]; CHECK(Wait(^BOOL{return [off.status[@"upload_completion"] isKindOfClass:NSDictionary.class];}));
    CHECK(CFGetTypeID((__bridge CFTypeRef)off.status[@"upload_completion"][@"next_round_blocked"]) == CFBooleanGetTypeID());
    CHECK(![off.status[@"upload_completion"][@"next_round_blocked"] boolValue]);
    [off finishWithCompletion:^(NSDictionary *value){offFinished=YES;}]; CHECK(Wait(^BOOL{return offFinished;}));
    CHECK([off.status[@"result"][@"summary"] isKindOfClass:NSDictionary.class]);
    CHECK(![off.status[@"result"][@"sdk_enabled"] boolValue]);
    CHECK([off.status[@"result"][@"status"] isEqual:@"collected"]);
    CHECK([NSFileManager.defaultManager fileExistsAtPath:[root URLByAppendingPathComponent:@"baseline/sdk-diagnostics/events.jsonl"].path]);
    PerfSDKDiagnostics *on=[[PerfSDKDiagnostics alloc] initWithStorageDirectory:[root URLByAppendingPathComponent:@"sdk-storage"]];
    NSURL *run=Directory(root,@"sdk"); __block BOOL started=NO,finished=NO;
    [on startWithRunID:@"sdk" directory:run sdkEnabled:YES completion:^{started=YES;}];
    CHECK(Wait(^BOOL{return started;})); CHECK([on.status[@"state"] isEqual:@"active"]);
    NSDictionary *before=on.snapshot;
    FTDiagnosticsAttempt *attempt=[FTDiagnosticsBridge begin:@"log" payloadBytes:40];
    [attempt finishWithStatus:200 requestBytes:64 responseBytes:20 source:@"fixture"];
    NSDictionary *after=on.snapshot;
    CHECK([after[@"summary"][@"counters"][@"log.upload_end.request_body_bytes"] integerValue]==64);
    CHECK([after[@"elapsed_realtime_ms"] doubleValue]>=[before[@"elapsed_realtime_ms"] doubleValue]);
    Request *request=[Request new]; request.path=@"/v1/write/logging";
    [[FTHTTPClient new] sendRequest:request completion:^(NSHTTPURLResponse *r,NSData *d,NSError *e){}];
    __block NSDictionary *queue;
    dispatch_async(dispatch_get_global_queue(0,0),^{ queue=[on.uploadMonitor uploadQueueSnapshot]; });
    CHECK(Wait(^BOOL{return queue!=nil;}));
    CHECK([queue[@"readable"] boolValue]); CHECK([queue[@"http_400_count"] integerValue]==1);
    CHECK(CFGetTypeID((__bridge CFTypeRef)queue[@"readable"]) == CFBooleanGetTypeID());
    CHECK(CFGetTypeID((__bridge CFTypeRef)queue[@"empty"]) == CFBooleanGetTypeID());
    CHECK([queue[@"upload_rejected_count"] integerValue]==1);
    NSString *errors=[NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:@"sdk-upload-errors.jsonl"] encoding:NSUTF8StringEncoding error:nil];
    CHECK(![errors containsString:@"private-response"]);
    // A physically empty observed queue after a discarded request does not
    // permit the next case. Rejection now stops observation immediately.
    [on setValue:[DrainProbe new] forKey:@"uploadMonitor"];
    [on beginDrain]; CHECK(Wait(^BOOL{return [on.status[@"upload_completion"] isKindOfClass:NSDictionary.class];}));
    CHECK([on.status[@"upload_completion"][@"consecutive_empty_samples"] integerValue]==0);
    CHECK([on.status[@"upload_completion"][@"status"] isEqual:@"failed"]);
    CHECK([on.status[@"upload_completion"][@"next_round_blocked"] boolValue]);
    CHECK(CFGetTypeID((__bridge CFTypeRef)on.status[@"upload_completion"][@"next_round_blocked"]) == CFBooleanGetTypeID());
    CHECK(![on.status[@"upload_completion"][@"safe_to_clear_sdk_storage"] boolValue]);
    [on finishWithCompletion:^(NSDictionary *value){finished=YES;}]; CHECK(Wait(^BOOL{return finished;}));
    CHECK([on.status[@"state"] isEqual:@"finished"]);
    CHECK([NSFileManager.defaultManager fileExistsAtPath:[run URLByAppendingPathComponent:@"sdk-diagnostics/events.jsonl"].path]);
    CHECK([on.status[@"result"][@"summary"][@"state"] isEqual:@"stopped"]);
    CHECK([on.status[@"result"][@"summary"][@"counters"][@"log.upload_end.request_body_bytes"] integerValue]==64);
    __block BOOL again=NO; [on finishWithCompletion:^(NSDictionary *value){again=YES;}]; CHECK(Wait(^BOOL{return again;}));
    PerfSDKDiagnostics *conflict=[[PerfSDKDiagnostics alloc] initWithStorageDirectory:[root URLByAppendingPathComponent:@"conflict-storage"]];
    NSURL *conflictRun=Directory(root,@"conflict"); started=NO; finished=NO;
    [conflict startWithRunID:@"conflict" directory:conflictRun sdkEnabled:YES completion:^{started=YES;}];
    CHECK(Wait(^BOOL{return started;})); Directory(conflictRun,@"sdk-diagnostics");
    [conflict finishWithCompletion:^(NSDictionary *value){finished=YES;}]; CHECK(Wait(^BOOL{return finished;}));
    CHECK([conflict.status[@"state"] isEqual:@"failed"]);
    CHECK([conflict.status[@"result"][@"error"] isEqual:@"collector_stop_or_export_failed"]);
    CHECK([conflict.status[@"result"][@"summary"] isKindOfClass:NSDictionary.class]);
    return 0;
} }
''')
            binary = folder / 'diagnostics-tests'
            base = SDK / 'Core/BaseUtils/Base'
            compiled = subprocess.run([
                'xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                '-framework', 'Foundation', '-I', str(folder), '-I', str(SOURCES),
                '-I', str(base), '-I', str(SDK / 'Diagnostics/include'),
                str(main), str(SOURCES / 'PerfSDKDiagnostics.m'),
                str(SOURCES / 'PerfSDKUploadMonitor.m'), str(SOURCES / 'PerfSystemMetrics.m'),
                str(SDK / 'Diagnostics/FTDiagnostics.m'), str(base / 'FTDiagnosticsBridge.m'),
                '-o', str(binary),
            ], capture_output=True, text=True, timeout=60)
            self.assertEqual(compiled.returncode, 0, compiled.stderr[-8000:])
            executed = subprocess.run([str(binary), str(folder)], capture_output=True,
                                      text=True, timeout=30)
            self.assertEqual(executed.returncode, 0, executed.stderr[-8000:])


if __name__ == '__main__':
    unittest.main()
