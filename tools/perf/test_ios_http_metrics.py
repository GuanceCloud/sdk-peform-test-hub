"""Validate completed iOS HTTP component accounting through delegate callbacks."""
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest

SOURCES = Path(__file__).resolve().parents[2] / 'ios/FTPerfTestApp/Sources'


@unittest.skipUnless(platform.system() == 'Darwin', 'Foundation requires macOS')
class IOSHTTPMetricsTests(unittest.TestCase):
    def test_redirect_components_missing_metrics_and_completion_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            main = root / 'main.m'
            main.write_text(r'''
#import "PerfHTTPMetrics.h"
#define CHECK(value) do { if (!(value)) { fprintf(stderr,"check failed at %d\n",__LINE__); return 1; } } while (0)
@interface Transaction : NSObject
@property int64_t countOfResponseHeaderBytesReceived, countOfResponseBodyBytesReceived;
@property int64_t countOfRequestHeaderBytesSent, countOfRequestBodyBytesSent;
@end
@implementation Transaction @end
@interface Metrics : NSObject
@property NSArray *transactionMetrics;
@end
@implementation Metrics @end
@interface Task : NSObject
@property NSString *taskDescription;
@end
@implementation Task @end
int main(void) { @autoreleasepool {
    PerfHTTPMetrics *collector=[PerfHTTPMetrics new];
    Task *task=[Task new]; task.taskDescription=@"measured";
    Transaction *redirect=[Transaction new];
    redirect.countOfResponseHeaderBytesReceived=10; redirect.countOfResponseBodyBytesReceived=30;
    redirect.countOfRequestHeaderBytesSent=5;
    Transaction *final=[Transaction new];
    final.countOfResponseHeaderBytesReceived=20; final.countOfResponseBodyBytesReceived=70;
    final.countOfRequestHeaderBytesSent=7; final.countOfRequestBodyBytesSent=2;
    Metrics *metrics=[Metrics new]; metrics.transactionMetrics=@[redirect,final];
    [collector URLSession:nil task:(NSURLSessionTask *)task didFinishCollectingMetrics:(NSURLSessionTaskMetrics *)metrics];
    NSDictionary *snapshot=[collector snapshotForPhase:@"measured"];
    CHECK([snapshot[@"rx"] longLongValue]==130 && [snapshot[@"tx"] longLongValue]==14);
    CHECK([snapshot[@"rx_body_bytes"] longLongValue]==100 && [snapshot[@"tx_body_bytes"] longLongValue]==2);
    CHECK([snapshot[@"rx_header_bytes"] longLongValue]==30 && [snapshot[@"tx_header_bytes"] longLongValue]==12);
    CHECK([snapshot[@"tasks"] unsignedIntegerValue]==1 && [snapshot[@"completed_tasks"] unsignedIntegerValue]==0);
    [collector recordCompletionForPhase:@"measured"];
    CHECK([[collector snapshotForPhase:@"measured"][@"completed_tasks"] unsignedIntegerValue]==1);
    // Completion can precede a late metrics receipt; missing components do not
    // invent bytes or overwrite the known completed subtotal.
    [collector recordCompletionForPhase:@"measured"];
    final.countOfResponseBodyBytesReceived=-1;
    [collector URLSession:nil task:(NSURLSessionTask *)task didFinishCollectingMetrics:(NSURLSessionTaskMetrics *)metrics];
    snapshot=[collector snapshotForPhase:@"measured"];
    CHECK([snapshot[@"completed_tasks"] unsignedIntegerValue]==2);
    CHECK([snapshot[@"missing_tasks"] unsignedIntegerValue]==1);
    CHECK([snapshot[@"rx_body_bytes"] longLongValue]==100 && [snapshot[@"rx"] longLongValue]==130);
    CHECK([[collector snapshotForPhase:@"warmup"][@"rx_body_bytes"] longLongValue]==0);
    return 0;
} }
''')
            binary = root / 'http-metrics-tests'
            compiled = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc',
                                       '-framework', 'Foundation', '-I', str(SOURCES), str(main),
                                       str(SOURCES / 'PerfHTTPMetrics.m'), '-o', str(binary)],
                                      capture_output=True, text=True, timeout=30)
            self.assertEqual(compiled.returncode, 0, compiled.stderr[-6000:])
            executed = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(executed.returncode, 0, executed.stderr[-6000:])


if __name__ == '__main__':
    unittest.main()
