#import "PerfComparison.h"
#import "SDKAdapter.h"

static NSDictionary *ReadJSON(NSURL *url) {
    NSData *data = [NSData dataWithContentsOfURL:url];
    id value = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    return [value isKindOfClass:NSDictionary.class] ? value : @{};
}
static NSString *Escape(id value) {
    NSString *text = [value description] ?: @"";
    for (NSArray *pair in @[@[@"&",@"&amp;"],@[@"<",@"&lt;"],@[@">",@"&gt;"],@[@"\"",@"&quot;"]]) text = [text stringByReplacingOccurrencesOfString:pair[0] withString:pair[1]];
    return text;
}
static NSString *Number(id value, double scale) {
    return [value isKindOfClass:NSNumber.class] && isfinite([value doubleValue]) ? [NSString stringWithFormat:@"%.2f",[value doubleValue]/scale] : @"—";
}
static id Median(NSArray *values) {
    if (!values.count) return NSNull.null;
    NSArray *sorted = [values sortedArrayUsingSelector:@selector(compare:)]; NSUInteger n = sorted.count;
    return n%2 ? sorted[n/2] : @(([sorted[n/2-1] doubleValue]+[sorted[n/2] doubleValue])/2);
}
@interface PerfComparison ()
@property BOOL running, stopped;
@property RunStore *store;
@property PerfConfig *config;
@property PerfRunner *runner;
@property NSTimer *timer;
@property NSMutableArray<NSMutableDictionary *> *cases;
@property NSUInteger index;
@property double cooldownUntil;
@property float stoppedFraction;
@property NSString *detail;
@end
@implementation PerfComparison
+ (NSArray<NSDictionary *> *)plan:(PerfConfig *)config {
    NSMutableArray *cases = [NSMutableArray new];
    // All SDK-off cases precede SDK initialization: shutdown cannot undo hooks.
    for (NSNumber *sdkOn in @[@NO,@YES]) for (NSInteger repeat = 1; repeat <= [config.workload[@"repetitions"] integerValue]; repeat++) {
        for (NSString *tier in @[@"light",@"medium"]) {
            NSString *base = [NSString stringWithFormat:@"r%ld-%@-baseline",(long)repeat,tier];
            NSString *identifier = sdkOn.boolValue ? [NSString stringWithFormat:@"r%ld-sdk_%@",(long)repeat,tier] : base;
            [cases addObject:@{@"case_id":identifier,@"scenario":sdkOn.boolValue ? [@"sdk_" stringByAppendingString:tier] : @"baseline",
                @"tier":tier,@"repetition":@(repeat),@"rate":config.workload[[tier stringByAppendingString:@"_rate_per_second"]],
                @"baseline_case_id":sdkOn.boolValue ? base : (id)NSNull.null,@"status":@"pending"}];
        }
    } return cases;
}
- (PerfRunner *)newRunner { return [PerfRunner new]; }
- (BOOL)sdkHasInitialized { return SDKAdapter.hasInitializedInProcess; }
- (void)notify { if (self.progress) self.progress(); }
- (BOOL)start:(PerfConfig *)config error:(NSError **)error {
    NSAssert(NSThread.isMainThread,@"Comparison runs on the main thread");
    if (self.running) return NO;
    if ([self sdkHasInitialized]) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfComparison" code:1 userInfo:@{NSLocalizedDescriptionKey:@"Close and reopen the app before a full comparison. SDK-off measurements require a process that has not initialized the SDK."}]; return NO;
    }
    if (![config validateConnection:error]) return NO;
    self.config = [PerfConfig fromDictionary:config.profile error:error]; if (!self.config) return NO;
    self.config.datakitURL = config.datakitURL; self.config.datawayURL = config.datawayURL; self.config.clientToken = config.clientToken;
    self.config.rumAppID = config.rumAppID; self.config.requestURL = config.requestURL;
    self.cases = [NSMutableArray new]; for (NSDictionary *row in [PerfComparison plan:config]) [self.cases addObject:row.mutableCopy];
    self.store = [[RunStore alloc] initWithRunID:[NSString stringWithFormat:@"%@-comparison-%@",PerfWallTime(),NSUUID.UUID.UUIDString.lowercaseString] launchID:nil];
    self.index = 0; self.cooldownUntil = 0; self.stopped = NO; self.running = YES;
    [self.store write:@"run.json" object:@{@"schema_version":@1,@"run_id":self.store.runID,@"kind":@"comparison",@"platform":@"ios",@"requested_config":config.redacted,@"start_time_ms":PerfWallTime(),@"performance_eligible":@NO}];
    [self.store write:@"summary.json" object:@{@"run_id":self.store.runID,@"status":@"running",@"kind":@"comparison"}];
    [self savePlan];
    if (self.store.writeError) { [self finish:@"failed"]; return YES; }
    [self startNext];
    if (self.running) self.timer = [NSTimer scheduledTimerWithTimeInterval:0.25 target:self selector:@selector(tick) userInfo:nil repeats:YES];
    return YES;
}
- (BOOL)savePlan {
    return [self.store write:@"comparison.json" object:@{@"schema_version":@1,@"run_id":self.store.runID,@"cases":self.cases,
        @"isolation":@"same_process_preserved",@"performance_eligible":@NO,@"cooldown_seconds":self.config.workload[@"cooldown_seconds"]}];
}
- (void)startNext {
    NSMutableDictionary *row = self.cases[self.index];
    self.runner = [self newRunner]; self.runner.runParentDirectory = [self.store.directory URLByAppendingPathComponent:@"runs" isDirectory:YES];
    self.runner.comparisonID = self.store.runID; self.runner.comparisonCaseID = row[@"case_id"];
    for (NSDictionary *base in self.cases) if ([base[@"case_id"] isEqual:row[@"baseline_case_id"]]) self.runner.comparisonBaselineID = base[@"run_id"];
    __weak typeof(self) weakSelf = self;
    self.runner.progress = ^(NSString *message) { if (weakSelf.running && !weakSelf.runner.store) { weakSelf.detail = message; [weakSelf finish:@"failed"]; } };
    row[@"status"] = @"running"; [self savePlan];
    if (self.store.writeError) { [self finish:@"failed"]; return; }
    [self.runner start:self.config scenario:row[@"scenario"] baselineRate:[row[@"rate"] integerValue]];
    if (!self.runner.store) { row[@"status"] = @"failed"; self.detail = @"Unable to start the next case."; [self finish:@"failed"]; return; }
    row[@"run_id"] = self.runner.store.runID; row[@"path"] = [@"runs/" stringByAppendingString:self.runner.store.runID];
    if (self.runner.comparisonBaselineID) row[@"baseline_run_id"] = self.runner.comparisonBaselineID;
    if (![self savePlan]) { self.stopped = YES; [self.runner stop]; }
    [self tick];
}
- (float)fraction {
    if (self.stopped) return self.stoppedFraction;
    double part = 0;
    if (self.runner) {
        if ([self.runner.phase isEqual:@"drain"]) part = 1;
        else if (self.runner.measurementStarted > 0) part = MIN(1,MAX(0,PerfNow()-self.runner.measurementStarted)/MAX(1,[self.config.workload[@"duration_seconds"] doubleValue]));
    }
    return MIN(1,(self.index+part)/MAX(1,self.cases.count));
}
- (void)tick {
    if (!self.running) return;
    if (!self.runner) {
        if (self.stopped) { [self finish:@"stopped"]; return; }
        if (PerfNow() >= self.cooldownUntil) { [self startNext]; return; }
        self.detail = [NSString stringWithFormat:@"%lu / %lu cases saved · Cooling down %.0f s",(unsigned long)self.index,(unsigned long)self.cases.count,ceil(self.cooldownUntil-PerfNow())]; [self notify]; return;
    }
    NSMutableDictionary *row = self.cases[self.index];
    NSString *name = [row[@"scenario"] isEqual:@"baseline"] ? @"SDK off" : [row[@"tier"] capitalizedString];
    self.detail = [NSString stringWithFormat:@"Case %lu / %lu · %@ %@/s · Repeat %@\n%@",(unsigned long)self.index+1,(unsigned long)self.cases.count,name,row[@"rate"],row[@"repetition"],self.stopped ? @"Stopping…" : (@{@"warmup":@"Warming up",@"measured":@"Measuring",@"drain":@"Saving case"}[self.runner.phase] ?: @"Finishing")];
    if (self.runner.running) { [self notify]; return; }
    NSDictionary *summary = ReadJSON([self.runner.store.directory URLByAppendingPathComponent:@"summary.json"]);
    row[@"status"] = self.runner.store.writeError ? @"failed" : (summary[@"status"] ?: @"failed");
    self.runner = nil;
    [self savePlan];
    if (self.store.writeError || ![row[@"status"] isEqual:@"completed"]) { [self finish:self.store.writeError ? @"failed" : row[@"status"]]; return; }
    self.index++;
    if (self.stopped) { [self finish:@"stopped"]; return; }
    if (self.index == self.cases.count) { [self finish:@"completed"]; return; }
    self.cooldownUntil = PerfNow()+[self.config.workload[@"cooldown_seconds"] doubleValue]; [self notify];
}
- (void)stop {
    if (!self.running || self.stopped) return;
    self.stoppedFraction = self.fraction; self.stopped = YES;
    if (self.runner.running) [self.runner stop]; else [self finish:@"stopped"];
}
- (void)finish:(NSString *)status {
    [self.timer invalidate]; self.timer = nil;
    NSUInteger completed = 0; for (NSDictionary *row in self.cases) if ([row[@"status"] isEqual:@"completed"]) completed++;
    [self savePlan];
    [self.store write:@"summary.json" object:@{@"run_id":self.store.runID,@"kind":@"comparison",@"status":self.store.writeError ? @"failed" : status,
        @"completed_cases":@(completed),@"total_cases":@(self.cases.count),@"end_time_ms":PerfWallTime(),@"performance_eligible":@NO}];
    NSError *error;
    if (![PerfComparison writeReportAtURL:self.store.directory error:&error]) {
        NSMutableDictionary *summary = [ReadJSON([self.store.directory URLByAppendingPathComponent:@"summary.json"]) mutableCopy];
        summary[@"status"] = @"failed"; summary[@"report_error"] = error.localizedDescription ?: @"Report could not be written"; [self.store write:@"summary.json" object:summary];
    }
    self.running = NO; [self notify];
}
+ (BOOL)writeReportAtURL:(NSURL *)directory error:(NSError **)error {
    NSDictionary *plan = ReadJSON([directory URLByAppendingPathComponent:@"comparison.json"]);
    NSDictionary *overall = ReadJSON([directory URLByAppendingPathComponent:@"summary.json"]);
    NSDictionary *runInfo = ReadJSON([directory URLByAppendingPathComponent:@"run.json"]);
    NSMutableArray *rows = [NSMutableArray new]; NSMutableDictionary *byCase = [NSMutableDictionary new];
    for (NSDictionary *entry in plan[@"cases"]) {
        NSString *path = entry[@"path"];
        NSURL *run = path ? [directory URLByAppendingPathComponent:path] : nil;
        if (run && ![run.URLByResolvingSymlinksInPath.path hasPrefix:[[directory.URLByResolvingSymlinksInPath.path stringByAppendingPathComponent:@"runs"] stringByAppendingString:@"/"]]) continue;
        NSDictionary *summary = run ? ReadJSON([run URLByAppendingPathComponent:@"summary.json"]) : @{};
        NSDictionary *metrics = summary[@"resource_summary"][@"summary"] ?: @{};
        NSMutableDictionary *row = [entry mutableCopy]; row[@"status"] = summary[@"status"] ?: @"not_run";
        row[@"cpu_pct"] = metrics[@"cpu_process_pct_single_core_avg"] ?: NSNull.null;
        row[@"footprint_bytes"] = metrics[@"memory_phys_footprint_bytes_avg"] ?: NSNull.null;
        row[@"samples"] = summary[@"stress_generated_count"] ?: NSNull.null;
        double frames = 0, duration = 0; NSDictionary *lastStress;
        for (NSString *name in @[@"frame_samples.jsonl",@"stress.jsonl"]) {
            NSString *text = run ? [NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:name] encoding:NSUTF8StringEncoding error:nil] : nil;
            for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
                id sample = [NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
                if (![sample isKindOfClass:NSDictionary.class]) continue;
                if ([name isEqual:@"frame_samples.jsonl"] && [sample[@"phase"] isEqual:@"measured"]) { frames += [sample[@"frame_count"] doubleValue]; duration += [sample[@"foreground_duration_ms"] doubleValue]; }
                else if ([name isEqual:@"stress.jsonl"] && [sample[@"phase"] isEqual:@"complete"]) lastStress = sample;
            }
        }
        row[@"fps"] = duration > 0 ? @(frames*1000/duration) : NSNull.null;
        row[@"actual_rate"] = lastStress[@"actual_rate_per_second"] ?: NSNull.null;
        row[@"http_failures"] = lastStress[@"http_failure_count"] ?: NSNull.null;
        row[@"api_p95_ns"] = lastStress[@"api_call_p95_ns"] ?: NSNull.null;
        [rows addObject:row]; byCase[row[@"case_id"]] = row;
    }
    for (NSMutableDictionary *row in rows) {
        NSDictionary *base = [row[@"baseline_case_id"] isKindOfClass:NSString.class] ? byCase[row[@"baseline_case_id"]] : nil;
        BOOL paired = [row[@"status"] isEqual:@"completed"] && [base[@"status"] isEqual:@"completed"] && [row[@"rate"] isEqual:base[@"rate"]];
        for (NSString *key in @[@"cpu_pct",@"footprint_bytes",@"fps"]) {
            row[[@"delta_" stringByAppendingString:key]] = paired && [row[key] isKindOfClass:NSNumber.class] && [base[key] isKindOfClass:NSNumber.class] ? @([row[key] doubleValue]-[base[key] doubleValue]) : NSNull.null;
        }
    }
    NSMutableArray *groups = [NSMutableArray new];
    for (NSString *scenario in @[@"baseline",@"sdk_light",@"sdk_medium"]) for (NSString *tier in @[@"light",@"medium"]) {
        NSMutableArray *members = [NSMutableArray new]; for (NSDictionary *row in rows) if ([row[@"scenario"] isEqual:scenario] && [row[@"tier"] isEqual:tier] && [row[@"status"] isEqual:@"completed"]) [members addObject:row];
        if (!members.count) continue;
        NSMutableDictionary *group = [@{@"scenario":scenario,@"tier":tier,@"completed_runs":@(members.count),@"rate":members[0][@"rate"]} mutableCopy];
        for (NSString *key in @[@"cpu_pct",@"footprint_bytes",@"fps",@"actual_rate",@"delta_cpu_pct",@"delta_footprint_bytes",@"delta_fps"]) {
            NSMutableArray *values = [NSMutableArray new]; for (NSDictionary *row in members) if ([row[key] isKindOfClass:NSNumber.class]) [values addObject:row[key]];
            group[key] = Median(values);
        } [groups addObject:group];
    }
    NSDictionary *result = @{@"schema_version":@1,@"run_id":directory.lastPathComponent,@"status":overall[@"status"] ?: @"interrupted",@"aggregation":@"median_of_completed_runs; deltas_are_medians_of_matched_pair_differences",@"performance_eligible":@NO,@"isolation":@"same_process_preserved",@"groups":groups,@"cases":rows,@"configuration":runInfo[@"requested_config"] ?: @{}};
    NSData *json = [NSJSONSerialization dataWithJSONObject:result options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:error];
    if (!json || ![json writeToURL:[directory URLByAppendingPathComponent:@"comparison_summary.json"] options:NSDataWritingAtomic error:error]) return NO;
    NSMutableString *html = [NSMutableString stringWithString:@"<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>iOS full comparison</title><style>body{font:16px -apple-system,sans-serif;margin:24px;color:#18212b;background:#f4f6fa}h1{font-size:26px}h2{font-size:20px}section{background:white;padding:18px;border-radius:14px;margin:16px 0}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%}th,td{padding:12px;text-align:left;border-bottom:1px solid #ddd}p{line-height:1.5}.muted{color:#506074}</style><h1>iOS full comparison</h1>"];
    [html appendFormat:@"<p>Status: <b>%@</b></p><p class='muted'>%@</p>",Escape(result[@"status"]),Escape(directory.lastPathComponent)];
    NSDictionary *work = runInfo[@"requested_config"][@"workload"] ?: @{};
    [html appendFormat:@"<p>Duration: %@ s · Warmup: %@ s · Repeats: %@<br>Threads: %@ · Cooldown: %@ s</p><p class='muted'>Same-process comparison · Not G1 acceptance</p>",Escape(work[@"duration_seconds"]),Escape(work[@"warmup_seconds"]),Escape(work[@"repetitions"]),Escape(work[@"thread_count"]),Escape(work[@"cooldown_seconds"])];
    [html appendString:@"<section><h2>Comparison summary</h2><div class='scroll'><table><tr><th>Mode</th><th>Load /s</th><th>Runs</th><th>CPU %</th><th>Δ CPU pp</th><th>Footprint MiB</th><th>Δ MiB</th><th>FPS</th><th>Δ FPS</th><th>Actual /s</th></tr>"];
    for (NSDictionary *group in groups) {
        NSString *name = [group[@"scenario"] isEqual:@"baseline"] ? [@"SDK off · " stringByAppendingString:group[@"tier"]] : [group[@"tier"] capitalizedString];
        [html appendFormat:@"<tr><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td></tr>",Escape(name),Escape(group[@"rate"]),Escape(group[@"completed_runs"]),Number(group[@"cpu_pct"],1),Number(group[@"delta_cpu_pct"],1),Number(group[@"footprint_bytes"],1048576),Number(group[@"delta_footprint_bytes"],1048576),Number(group[@"fps"],1),Number(group[@"delta_fps"],1),Number(group[@"actual_rate"],1)];
    }
    [html appendString:@"</table></div></section><section><h2>All cases</h2><div class='scroll'><table><tr><th>Case</th><th>Status</th><th>Samples</th><th>HTTP failures</th><th>API p95 µs</th><th>Run ID</th></tr>"];
    for (NSDictionary *row in rows) [html appendFormat:@"<tr><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td><td>%@</td></tr>",Escape(row[@"case_id"]),Escape(row[@"status"]),Number(row[@"samples"],1),Number(row[@"http_failures"],1),Number(row[@"api_p95_ns"],1000),Escape(row[@"run_id"] ?: @"—")];
    [html appendString:@"</table></div></section><section><details><summary>Method and limitations</summary><p>All SDK-off cases run before SDK initialization. Light and medium each have a baseline at the same workload rate. Warmup is excluded. Repeated runs use medians; incomplete runs are excluded from aggregates.</p><p>Same-process comparison with preserved SDK caches. Results are exploratory and do not satisfy physical-device G1 acceptance. CPU is relative to one core; FPS measures CADisplayLink callbacks, not GPU presentation. Backend ingestion is not verified.</p></details></section><p>Export includes this report, comparison_summary.json, the plan and raw per-case files. Missing metrics are shown as —.</p></html>"];
    return [html writeToURL:[directory URLByAppendingPathComponent:@"report.html"] atomically:YES encoding:NSUTF8StringEncoding error:error];
}
@end
