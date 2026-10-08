#import "NetworkProbeRun.h"
#import "SDKAdapter.h"
#import "PerfSDKDiagnostics.h"
#import <UIKit/UIKit.h>
#import <sys/utsname.h>

@interface NetworkProbeRun ()
@property(nonatomic) BOOL running;
@property(nonatomic) RunStore *store;
@property SDKAdapter *adapter;
@property NSMutableArray *cases;
@property double started;
@property NSURLSession *session;
@property BOOL rumProbe, viewOpen;
@property PerfConfig *config;
@end
@implementation NetworkProbeRun
- (void)notify:(NSString *)message { if (self.progress) self.progress(message); }
- (void)record:(NSString *)caseID status:(NSString *)status reason:(NSString *)reason details:(NSDictionary *)details {
    if (!self.running) return;
    NSDictionary *row = @{@"run_id":self.store.runID, @"case_id":caseID, @"status":status, @"reason":reason,
        @"time_ms":PerfWallTime(), @"elapsed_ms":@((PerfNow()-self.started)*1000), @"details":details ?: @{}};
    [self.cases addObject:row]; [self.store append:@"compatibility.jsonl" object:row];
}
- (void)after:(NSTimeInterval)seconds perform:(void (^)(NetworkProbeRun *run))block {
    __weak typeof(self) weakSelf = self; NSString *runID = self.store.runID;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, seconds*NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        NetworkProbeRun *run = weakSelf; if (run.running && [run.store.runID isEqual:runID]) block(run);
    });
}
- (void)start:(PerfConfig *)config {
    NSAssert(NSThread.isMainThread, @"Start network probe on main thread");
    if (self.running) return;
    NSError *error;
    if (![config validateConnection:&error]) { [self notify:error.localizedDescription]; return; }
    BOOL logProbe = [config.modules[@"log"] boolValue] && ![config.modules[@"rum"] boolValue] && ![config.modules[@"trace"] boolValue] && ![config.modules[@"replay"] boolValue];
    BOOL rumProbe = ![config.modules[@"log"] boolValue] && [config.modules[@"rum"] boolValue] && [config.modules[@"trace"] boolValue] && ![config.modules[@"replay"] boolValue];
    if (!logProbe && !rumProbe) {
        [self notify:@"Network probe requires a Log-only or RUM+Trace profile; Replay must be disabled"]; return;
    }
    if (!config.datakitURL.length && !config.datawayURL.length) { [self notify:@"Network probe requires an explicit test collector URL"]; return; }
    if (logProbe && ([config.sdk[@"FTLoggerConfig"][@"sampleRate"] intValue] != 100 || ![config.sdk[@"FTLoggerConfig"][@"enableCustomLog"] boolValue])) {
        [self notify:@"Network probe requires custom Log enabled and sampleRate=100"]; return;
    }
    if (rumProbe && ([config.sdk[@"FTRumConfig"][@"sampleRate"] intValue] != 100 || [config.sdk[@"FTTraceConfig"][@"sampleRate"] intValue] != 100 ||
        [config.sdk[@"FTSDKConfig"][@"autoSync"] boolValue] || [config.sdk[@"FTRumConfig"][@"enableTraceUserView"] boolValue] || [config.sdk[@"FTRumConfig"][@"enableTraceUserAction"] boolValue])) {
        [self notify:@"RUM+Trace probe requires 100% sampling, manual views/actions and autoSync=false"]; return;
    }
    if (rumProbe) {
        NSURL *url = [NSURL URLWithString:config.requestURL];
        if (!url.host.length || ![@[@"http", @"https"] containsObject:url.scheme.lowercaseString] || url.user || url.password || url.query || url.fragment) {
            [self notify:@"RUM+Trace probe requires an HTTP workload base URL without credentials, query or fragment"]; return;
        }
    }
    self.running = YES; self.started = PerfNow(); self.cases = [NSMutableArray new];
    self.rumProbe = rumProbe; self.config = config;
    self.store = [[RunStore alloc] initWithRunID:[NSString stringWithFormat:@"%@-%@", PerfWallTime(), NSUUID.UUID.UUIDString.lowercaseString]];
    BOOL automatic = [config.sdk[@"FTSDKConfig"][@"autoSync"] boolValue];
    struct utsname system; uname(&system);
#if DEBUG
    NSString *build = @"debug";
#else
    NSString *build = @"release";
#endif
    NSMutableDictionary *metadata = [@{@"schema_version":@2, @"run_id":self.store.runID, @"platform":@"ios", @"native_platform":@"ios",
        @"scenario":@"compatibility_network", @"run_kind":@"compatibility", @"network_probe_mode":rumProbe ? @"rum_trace" : automatic ? @"automatic" : @"manual_flush",
        @"start_time_ms":PerfWallTime(), @"sdk_version":PerfSDKDiagnostics.SDKVersion, @"build_type":build,
        @"device":@{@"model":[NSString stringWithUTF8String:system.machine], @"os_version":UIDevice.currentDevice.systemVersion, @"simulator":TARGET_OS_SIMULATOR ? @YES : @NO},
        @"performance_eligible":@NO, @"requested_config":config.redacted, @"probe_count":rumProbe ? @3 : @12,
        @"observation_seconds":rumProbe ? @30 : automatic ? @20 : @8,
        @"cache_isolation":NSProcessInfo.processInfo.environment[@"FT_PERF_CACHE_ISOLATION"] ?: @"unverified",
        @"evidence_scope":rumProbe ? @"Three synthetic manual views/resources/actions and one nonfatal error. Reconcile RUM session/view and request Trace IDs with collector evidence; backend and Replay unverified." : @"Synthetic Log-only transport probe; reconcile run_id/probe_index against independent collector receipt. SDK ingestion, RUM and Replay are not inferred."} mutableCopy];
    [self.store write:@"run.json" object:metadata]; [self.store write:@"summary.json" object:@{@"run_id":self.store.runID, @"status":@"running"}];
    self.adapter = [SDKAdapter new];
    @try {
        [self.adapter start:config]; metadata[@"effective_config"] = self.adapter.effective;
        [self.store write:@"run.json" object:metadata];
        [self record:@"sdk.init" status:@"passed" reason:@"Public initialization returned" details:nil];
        if (rumProbe) { [self beginRUMProbe]; return; }
        for (NSInteger index = 1; index <= 12; index++) [self.adapter log:@{@"run_id":self.store.runID, @"probe_index":@(index)}];
        [self record:@"network.probes_generated" status:@"passed" reason:@"12 synthetic Log API calls returned; delivery requires collector evidence" details:@{@"probe_count":@12}];
    } @catch (NSException *exception) {
        [self record:@"network.probes_generated" status:@"failed" reason:exception.name details:nil]; [self finish:@"failed"]; return;
    }
    [self notify:automatic ? @"Network probe · observe automatic sync for 20s; no manual flush" : @"Network probe · 3s without auto sync, then explicit flush and 5s observation"];
    if (!automatic) [self after:3 perform:^(NetworkProbeRun *run) {
        [run record:@"network.manual_flush_invoked" status:@"observed" reason:@"Timestamp immediately before public flushSyncData; not an upload acknowledgement" details:nil];
        [run.adapter flush];
    }];
    [self after:automatic ? 20 : 8 perform:^(NetworkProbeRun *run) {
        [run record:@"network.collector_reconciliation" status:@"pending" reason:@"Compare exact synthetic marker IDs, receipt times, response outcome and duplicates in independent collector output" details:nil];
        [run finish:@"completed"];
    }];
}
- (void)beginRUMProbe {
    NSURLSessionConfiguration *configuration = NSURLSessionConfiguration.ephemeralSessionConfiguration;
    configuration.timeoutIntervalForRequest = 5; configuration.timeoutIntervalForResource = 5;
    configuration.URLCache = nil;
    self.session = [NSURLSession sessionWithConfiguration:configuration];
    [self notify:@"RUM / Trace probe · three manual views and HTTP resources; collector association review follows"];
    [self performRUMRequest:1];
    [self after:30 perform:^(NetworkProbeRun *run) {
        [run record:@"rum.timeout" status:@"failed" reason:@"RUM HTTP/flush observation did not finish within 30s" details:nil]; [run finish:@"failed"];
    }];
}
- (void)performRUMRequest:(NSInteger)index {
    if (!self.running) return;
    NSString *viewName = [NSString stringWithFormat:@"FTPerfNetwork_%@_%ld", self.store.runID, (long)index];
    NSString *resourceID = [NSString stringWithFormat:@"%@-r%ld", self.store.runID, (long)index];
    NSString *path = [NSString stringWithFormat:@"rum-probe/%@/%ld", self.store.runID, (long)index];
    NSURL *url = [[NSURL URLWithString:self.config.requestURL] URLByAppendingPathComponent:path];
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:5];
    [self.adapter startView:viewName runID:self.store.runID]; self.viewOpen = YES;
    [self.adapter action:@{@"run_id":self.store.runID, @"probe_index":@(index)}];
    [self.adapter startResource:resourceID];
    NSDictionary *headers = [self.adapter traceHeaders:url key:resourceID];
    for (NSString *key in headers) [request setValue:headers[key] forHTTPHeaderField:key];
    double started = NSDate.date.timeIntervalSince1970;
    NSString *runID = self.store.runID;
    __weak typeof(self) weakSelf = self;
    [[self.session dataTaskWithRequest:request completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        double ended = NSDate.date.timeIntervalSince1970;
        dispatch_async(dispatch_get_main_queue(), ^{
            NetworkProbeRun *run = weakSelf; if (!run.running || ![run.store.runID isEqual:runID]) return;
            NSInteger status = [response isKindOfClass:NSHTTPURLResponse.class] ? [(NSHTTPURLResponse *)response statusCode] : 0;
            @try {
                [run.adapter finishResource:resourceID request:request response:response data:data error:error start:started end:ended];
                if (index == 3) [run.adapter error:@{@"run_id":run.store.runID, @"probe_index":@(index)}];
                [run.adapter stopView]; run.viewOpen = NO;
            } @catch (NSException *exception) {
                [run record:@"rum.sdk_call" status:@"failed" reason:exception.name details:nil]; [run finish:@"failed"]; return;
            }
            BOOL success = !error && status == 200 && data.length == 512;
            [run record:[NSString stringWithFormat:@"rum.http.%ld", (long)index] status:success ? @"passed" : @"failed"
                reason:@"Local workload result and generated trace headers; collector must verify RUM association"
                details:@{@"probe_index":@(index), @"resource_id":resourceID, @"view_name":viewName,
                    @"trace_id":[request valueForHTTPHeaderField:@"x-datadog-trace-id"] ?: NSNull.null,
                    @"span_id":[request valueForHTTPHeaderField:@"x-datadog-parent-id"] ?: NSNull.null,
                    @"http_status":@(status), @"response_bytes":@(data.length), @"error_code":error ? @(error.code) : NSNull.null}];
            if (!success) { [run finish:@"failed"]; return; }
            if (index < 3) [run after:0.25 perform:^(NetworkProbeRun *r) { [r performRUMRequest:index+1]; }];
            else [run after:1 perform:^(NetworkProbeRun *r) {
                [r record:@"rum.manual_flush_invoked" status:@"observed" reason:@"All synthetic views stopped; public flush requested" details:nil];
                [r.adapter flush];
                [r after:5 perform:^(NetworkProbeRun *finalRun) {
                    [finalRun record:@"rum.collector_reconciliation" status:@"pending" reason:@"Verify Resource IDs, HTTP trace/span IDs, shared session and distinct views in emitted RUM" details:nil];
                    [finalRun finish:@"completed"];
                }];
            }];
        });
    }] resume];
}
- (void)stop { if (self.running) [self finish:@"stopped"]; }
- (void)finish:(NSString *)status {
    if (!self.running) return;
    self.running = NO;
    [self.session invalidateAndCancel]; self.session = nil;
    // No extra flush: an end-of-run flush would invalidate automatic-sync evidence.
    @try { if (self.viewOpen) [self.adapter stopView]; [self.adapter shutdown]; } @catch (NSException *exception) { status = @"failed"; }
    self.viewOpen = NO;
    self.adapter = nil;
    if (self.store.writeError) status = @"failed";
    [self.store write:@"summary.json" object:@{@"run_id":self.store.runID, @"status":status, @"run_kind":@"compatibility",
        @"end_time_ms":PerfWallTime(), @"duration_ms":@((PerfNow()-self.started)*1000), @"performance_eligible":@NO,
        @"acceptance_status":@"pending", @"compatibility":self.cases, @"write_error":self.store.writeError ?: NSNull.null}];
    [self notify:[NSString stringWithFormat:@"Network probe %@ · %@ · collector reconciliation pending", status, self.store.runID]];
}
@end
