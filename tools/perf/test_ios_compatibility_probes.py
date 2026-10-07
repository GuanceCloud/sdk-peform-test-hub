"""Run common iOS API probe conditions without a simulator or business SDK."""
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest


SOURCES = Path(__file__).resolve().parents[2] / 'ios/FTPerfTestApp/Sources'


@unittest.skipUnless(platform.system() == 'Darwin', 'Foundation requires macOS')
class IOSCompatibilityProbeTests(unittest.TestCase):
    def test_disabled_modules_exceptions_trace_and_synthetic_resource_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            main = root / 'main.m'
            main.write_text(r'''
#import "PerfCompatibilityProbes.h"
#import "SDKAdapter.h"
#import "PerfConfig.h"
#define CHECK(value) do { if (!(value)) { fprintf(stderr,"check failed at %d\n",__LINE__); return 1; } } while (0)
@interface PerfConfig ()
@property NSDictionary *testModules;
@end
@implementation PerfConfig
- (NSDictionary *)modules { return self.testModules; }
@end
@interface FTSessionReplayConfig : NSObject @end
@implementation FTSessionReplayConfig @end
@interface SDKAdapter ()
@property NSUInteger calls;
@property BOOL failLog, emptyTrace;
@end
@implementation SDKAdapter
- (BOOL)started { return YES; }
- (void)startView:(NSString *)name runID:(NSString *)runID { self.calls++; }
- (void)stopView { self.calls++; }
- (void)log:(NSDictionary *)tags { self.calls++; if (self.failLog) @throw [NSException exceptionWithName:@"Synthetic" reason:@"Synthetic API exception" userInfo:nil]; }
- (void)action:(NSDictionary *)tags { self.calls++; }
- (void)error:(NSDictionary *)tags { self.calls++; }
- (NSDictionary *)traceHeaders:(NSURL *)url key:(NSString *)key { self.calls++; return self.emptyTrace ? @{} : @{@"synthetic-header":@"synthetic"}; }
- (void)startResource:(NSString *)key { self.calls++; }
- (void)finishResource:(NSString *)key request:(NSURLRequest *)request response:(NSURLResponse *)response data:(NSData *)data error:(NSError *)error start:(double)start end:(double)end {
    NSCAssert([request.URL.host isEqual:@"fixture.invalid"] && data.length == 9 && end >= start, @"Synthetic resource scope"); self.calls++;
}
@end
int main(void) { @autoreleasepool {
    PerfConfig *config=[PerfConfig new]; config.testModules=@{@"log":@NO,@"rum":@NO,@"trace":@NO};
    SDKAdapter *adapter=[SDKAdapter new];
    NSArray *rows=[PerfCompatibilityProbes runWithAdapter:adapter config:config runID:@"fixture"];
    CHECK(rows.count==7 && adapter.calls==0);
    for (NSDictionary *row in rows) CHECK([row[@"status"] isEqual:[row[@"case_id"] isEqual:@"compat.session_replay.module"] ? @"passed" : @"skipped"]);
    config.testModules=@{@"log":@YES,@"rum":@YES,@"trace":@YES};
    rows=[PerfCompatibilityProbes runWithAdapter:adapter config:config runID:@"fixture"];
    for (NSDictionary *row in rows) CHECK([row[@"status"] isEqual:@"passed"]);
    CHECK([rows[3][@"details"][@"synthetic_resource"] boolValue]);
    CHECK(![rows[3][@"details"][@"network_request_sent"] boolValue]);
    adapter.failLog=YES; adapter.emptyTrace=YES;
    rows=[PerfCompatibilityProbes runWithAdapter:adapter config:config runID:@"fixture"];
    CHECK([rows[0][@"status"] isEqual:@"failed"]);
    CHECK([rows[5][@"status"] isEqual:@"failed"]);
    CHECK([rows[5][@"details"][@"header_count"] unsignedIntegerValue]==0);
    return 0;
} }
''')
            binary = root / 'probe-tests'
            compiled = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc',
                                       '-Wno-incomplete-implementation', '-framework', 'Foundation',
                                       '-I', str(SOURCES), str(main),
                                       str(SOURCES / 'PerfCompatibilityProbes.m'), '-o', str(binary)],
                                      capture_output=True, text=True, timeout=30)
            self.assertEqual(compiled.returncode, 0, compiled.stderr[-6000:])
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr[-6000:])


if __name__ == '__main__':
    unittest.main()
