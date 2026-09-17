#import <Foundation/Foundation.h>

// Only the workload NSURLSession delegates here; SDK sessions are not intercepted.
@interface PerfHTTPMetrics : NSObject <NSURLSessionTaskDelegate>
- (NSDictionary *)snapshotForPhase:(NSString *)phase;
- (void)recordCompletionForPhase:(NSString *)phase;
@end
