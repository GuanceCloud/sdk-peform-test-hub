#import "PerfHTTPMetrics.h"
@interface PerfHTTPMetrics ()
@property NSMutableDictionary *phases;
@end
@implementation PerfHTTPMetrics
+ (NSDictionary *)failureForResponse:(NSURLResponse *)response bodyBytes:(NSUInteger)bytes
                  expectedBodyBytes:(NSUInteger)expected error:(NSError *)error {
    NSNumber *status=[response isKindOfClass:NSHTTPURLResponse.class] ? @([(NSHTTPURLResponse *)response statusCode]) : nil;
    if(!error && status.integerValue==200 && bytes==expected) return nil;
    NSString *kind=error ? @"transport_error" : !status ? @"missing_http_response" : status.integerValue!=200 ? @"http_status" : @"body_length";
    if([error.domain isEqual:NSURLErrorDomain]) {
        switch(error.code) {
            case NSURLErrorTimedOut: kind=@"timeout"; break;
            case NSURLErrorNetworkConnectionLost: kind=@"connection_lost"; break;
            case NSURLErrorCannotConnectToHost: kind=@"cannot_connect"; break;
            case NSURLErrorNotConnectedToInternet: kind=@"not_connected"; break;
            case NSURLErrorCancelled: kind=@"cancelled"; break;
        }
    }
    // Only retain known system domains; an arbitrary domain may contain data.
    NSString *domain=error && [@[NSURLErrorDomain,NSPOSIXErrorDomain,NSCocoaErrorDomain] containsObject:error.domain] ? error.domain : error ? @"other" : nil;
    return @{@"kind":kind,@"http_status":status ?: NSNull.null,@"response_body_bytes":@(bytes),
        @"expected_body_bytes":@(expected),@"error_domain":domain ?: NSNull.null,@"error_code":error ? @(error.code) : NSNull.null};
}
- (instancetype)init { if ((self = [super init])) _phases = [NSMutableDictionary new]; return self; }
- (NSDictionary *)snapshotForPhase:(NSString *)phase {
    @synchronized (self) { return [self.phases[phase] copy] ?: @{@"rx":@0, @"tx":@0, @"rx_body_bytes":@0, @"tx_body_bytes":@0, @"rx_header_bytes":@0, @"tx_header_bytes":@0, @"tasks":@0, @"missing_tasks":@0, @"completed_tasks":@0}; }
}
- (void)recordCompletionForPhase:(NSString *)phase {
    @synchronized (self) {
        NSMutableDictionary *row = [[self snapshotForPhase:phase] mutableCopy];
        row[@"completed_tasks"] = @([row[@"completed_tasks"] integerValue]+1);
        self.phases[phase] = row;
    }
}
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task didFinishCollectingMetrics:(NSURLSessionTaskMetrics *)metrics {
    NSString *phase = task.taskDescription;
    if (![@[@"warmup", @"measured"] containsObject:phase]) return;
    long long rx = 0, tx = 0, rxBody = 0, txBody = 0, rxHeader = 0, txHeader = 0; BOOL available = metrics.transactionMetrics.count > 0;
    for (NSURLSessionTaskTransactionMetrics *item in metrics.transactionMetrics) {
        if (item.countOfResponseHeaderBytesReceived < 0 || item.countOfResponseBodyBytesReceived < 0 ||
            item.countOfRequestHeaderBytesSent < 0 || item.countOfRequestBodyBytesSent < 0) { available = NO; break; }
        rxBody += item.countOfResponseBodyBytesReceived; txBody += item.countOfRequestBodyBytesSent;
        rxHeader += item.countOfResponseHeaderBytesReceived; txHeader += item.countOfRequestHeaderBytesSent;
        rx += item.countOfResponseHeaderBytesReceived + item.countOfResponseBodyBytesReceived;
        tx += item.countOfRequestHeaderBytesSent + item.countOfRequestBodyBytesSent;
    }
    @synchronized (self) {
        NSDictionary *old = [self snapshotForPhase:phase];
        self.phases[phase] = @{@"rx":@([old[@"rx"] longLongValue]+(available ? rx : 0)),
                               @"tx":@([old[@"tx"] longLongValue]+(available ? tx : 0)),
                               @"rx_body_bytes":@([old[@"rx_body_bytes"] longLongValue]+(available ? rxBody : 0)),
                               @"tx_body_bytes":@([old[@"tx_body_bytes"] longLongValue]+(available ? txBody : 0)),
                               @"rx_header_bytes":@([old[@"rx_header_bytes"] longLongValue]+(available ? rxHeader : 0)),
                               @"tx_header_bytes":@([old[@"tx_header_bytes"] longLongValue]+(available ? txHeader : 0)),
                               @"tasks":@([old[@"tasks"] integerValue]+1),
                               @"completed_tasks":old[@"completed_tasks"],
                               @"missing_tasks":@([old[@"missing_tasks"] integerValue]+(!available))};
    }
}
@end
