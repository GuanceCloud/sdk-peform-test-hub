#import "PerfCompatibilityProbes.h"
#import "SDKAdapter.h"
#import "PerfConfig.h"

@implementation PerfCompatibilityProbes
+ (NSArray<NSDictionary *> *)runWithAdapter:(SDKAdapter *)adapter config:(PerfConfig *)config runID:(NSString *)runID {
    NSMutableArray *rows = [NSMutableArray new];
    NSArray *probes = @[@[@"compat.log.api", @"log"], @[@"compat.rum.view", @"rum"],
        @[@"compat.rum.action", @"rum"], @[@"compat.rum.resource.api", @"rum"],
        @[@"compat.rum.error", @"rum"], @[@"compat.trace.header", @"trace"],
        @[@"compat.session_replay.module", @"module_presence"]];
    for (NSArray *probe in probes) {
        NSString *caseID = probe[0], *module = probe[1];
        NSMutableDictionary *row = [@{@"run_id":runID, @"case_id":caseID,
            @"compatibility_contract_version":@1, @"name":caseID, @"status":@"skipped",
            @"reason":@"Module disabled; no operation attempted", @"details":@{}} mutableCopy];
        double start = NSProcessInfo.processInfo.systemUptime;
        if ([module isEqual:@"module_presence"] || (adapter.started && [config.modules[module] boolValue])) {
            @try {
                NSDictionary *tags = @{@"run_id":runID, @"case_id":caseID};
                if ([caseID isEqual:@"compat.log.api"]) [adapter log:tags];
                else if ([caseID isEqual:@"compat.rum.view"]) {
                    [adapter startView:@"PerfCompatibilityView" runID:runID]; [adapter stopView];
                } else if ([caseID isEqual:@"compat.rum.action"]) {
                    [adapter startView:@"PerfCompatibilityActionView" runID:runID]; [adapter action:tags]; [adapter stopView];
                } else if ([caseID isEqual:@"compat.rum.error"]) {
                    [adapter startView:@"PerfCompatibilityErrorView" runID:runID]; [adapter error:tags]; [adapter stopView];
                } else if ([caseID isEqual:@"compat.rum.resource.api"]) {
                    NSString *key = [runID stringByAppendingString:@"-resource-api"];
                    NSURL *url = [NSURL URLWithString:@"https://fixture.invalid/perf-api-probe"];
                    NSData *body = [@"synthetic" dataUsingEncoding:NSUTF8StringEncoding];
                    NSURLRequest *request = [NSURLRequest requestWithURL:url];
                    NSHTTPURLResponse *response = [[NSHTTPURLResponse alloc] initWithURL:url statusCode:200 HTTPVersion:@"HTTP/1.1" headerFields:@{}];
                    [adapter startView:@"PerfCompatibilityResourceView" runID:runID];
                    [adapter startResource:key];
                    [adapter finishResource:key request:request response:response data:body error:nil start:start end:NSProcessInfo.processInfo.systemUptime];
                    [adapter stopView];
                    row[@"details"] = @{@"synthetic_resource":@YES, @"network_request_sent":@NO};
                } else if ([caseID isEqual:@"compat.trace.header"]) {
                    NSDictionary *headers = [adapter traceHeaders:[NSURL URLWithString:@"https://fixture.invalid/perf-api-probe"] key:NSUUID.UUID.UUIDString];
                    row[@"details"] = @{@"header_count":@(headers.count)};
                    if (!headers.count) @throw [NSException exceptionWithName:@"MissingTraceHeaders" reason:@"Enabled Trace API returned no headers" userInfo:nil];
                } else if ([caseID isEqual:@"compat.session_replay.module"]) {
                    BOOL present = NSClassFromString(@"FTSessionReplayConfig") != nil;
                    row[@"details"] = @{@"core":@(present)};
                    if (!present) { row[@"status"] = @"unsupported"; row[@"reason"] = @"Replay module is absent"; }
                }
                if (![row[@"status"] isEqual:@"unsupported"]) {
                    row[@"status"] = @"passed";
                    row[@"reason"] = [module isEqual:@"module_presence"] ? @"Runtime module present; recording and delivery not inferred" : @"Public API returned without exception; generation and delivery not inferred";
                }
            } @catch (NSException *exception) {
                row[@"status"] = @"failed"; row[@"reason"] = exception.reason ?: exception.name;
            }
        }
        row[@"duration_ms"] = @((NSProcessInfo.processInfo.systemUptime-start)*1000);
        [rows addObject:row];
    }
    return rows;
}
@end
