#import <Foundation/Foundation.h>

// Only the workload NSURLSession delegates here; SDK sessions are not intercepted.
@interface PerfHTTPMetrics : NSObject <NSURLSessionTaskDelegate>
- (NSDictionary *)snapshotForPhase:(NSString *)phase;
- (void)recordCompletionForPhase:(NSString *)phase;
// Fixed browsing responses require HTTP 200 and the exact fixture body size.
// Evidence excludes URLs, headers, payloads and NSError descriptions/userInfo.
+ (NSDictionary *)failureForResponse:(NSURLResponse *)response bodyBytes:(NSUInteger)bytes
                  expectedBodyBytes:(NSUInteger)expected error:(NSError *)error;
@end
