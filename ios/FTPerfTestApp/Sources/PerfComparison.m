#import "PerfComparison.h"
#import "SDKAdapter.h"
#import "PerfReport.h"

static NSDictionary *ReadJSON(NSURL *url) {
    NSData *data = [NSData dataWithContentsOfURL:url];
    id value = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    return [value isKindOfClass:NSDictionary.class] ? value : @{};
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
        NSDictionary *metadata = run ? ReadJSON([run URLByAppendingPathComponent:@"run.json"]) : @{};
        double target = [metadata[@"config"][@"duration_seconds"] doubleValue];
        NSDictionary *metrics = summary[@"resource_summary"][@"summary"] ?: @{};
        NSMutableDictionary *row = [entry mutableCopy]; row[@"status"] = summary[@"status"] ?: @"not_run";
        row[@"cpu_pct"] = metrics[@"cpu_process_pct_single_core_avg"] ?: NSNull.null;
        row[@"cpu_total_pct"] = metrics[@"cpu_process_pct_total_avg"] ?: NSNull.null;
        row[@"cpu_total_pct_peak"] = metrics[@"cpu_process_pct_total_max"] ?: NSNull.null;
        row[@"footprint_bytes"] = metrics[@"memory_phys_footprint_bytes_avg"] ?: NSNull.null;
        row[@"footprint_peak_bytes"] = metrics[@"memory_phys_footprint_bytes_max"] ?: NSNull.null;
        row[@"thread_peak"] = metrics[@"thread_count_max"] ?: NSNull.null;
        row[@"fd_peak"] = metrics[@"fd_count_max"] ?: NSNull.null;
        row[@"network_rate_avg"] = metrics[@"network_workload_bytes_per_sec_avg"] ?: NSNull.null;
        row[@"network_rate_peak"] = metrics[@"network_workload_bytes_per_sec_max"] ?: NSNull.null;
        NSDictionary *coverageKeys = @{@"cpu_pct":@"cpu_process_pct_single_core", @"cpu_total_pct":@"cpu_process_pct_total", @"cpu_total_pct_peak":@"cpu_process_pct_total", @"footprint_bytes":@"memory_phys_footprint_bytes", @"footprint_peak_bytes":@"memory_phys_footprint_bytes", @"thread_peak":@"thread_count", @"fd_peak":@"fd_count", @"network_rate_avg":@"network_workload_bytes_per_sec", @"network_rate_peak":@"network_workload_bytes_per_sec"};
        NSMutableDictionary *coverage = [NSMutableDictionary new];
        for (NSString *key in coverageKeys) {
            id ms = metrics[[coverageKeys[key] stringByAppendingString:@"_coverage_ms"]];
            coverage[key] = ms ?: NSNull.null;
            if (target <= 0 || ![ms isKindOfClass:NSNumber.class] || [ms doubleValue] < target*900) row[key] = NSNull.null;
        }
        row[@"resource_coverage_ms"] = coverage;
        row[@"samples"] = summary[@"stress_generated_count"] ?: NSNull.null;
        double frames = 0, duration = 0; NSUInteger completeEvents = 0; NSDictionary *lastStress;
        for (NSString *name in @[@"frame_samples.jsonl",@"stress.jsonl"]) {
            NSString *text = run ? [NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:name] encoding:NSUTF8StringEncoding error:nil] : nil;
            for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
                id sample = [NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
                if (![sample isKindOfClass:NSDictionary.class]) continue;
                if ([name isEqual:@"frame_samples.jsonl"] && [sample[@"phase"] isEqual:@"measured"]) { frames += [sample[@"frame_count"] doubleValue]; duration += [sample[@"foreground_duration_ms"] doubleValue]; }
                else if ([name isEqual:@"stress.jsonl"] && [sample[@"phase"] isEqual:@"complete"] && [sample[@"scenario"] isEqual:entry[@"scenario"]]) { lastStress = sample; completeEvents++; }
            }
        }
        row[@"fps"] = target > 0 && duration >= target*900 ? @(frames*1000/duration) : NSNull.null;
        row[@"quality_eligible"] = @([row[@"status"] isEqual:@"completed"] && target > 0 && [lastStress[@"duration_ms"] doubleValue] >= target*1000 && completeEvents == 1 && [lastStress[@"value"] isKindOfClass:NSNumber.class] && [lastStress[@"value"] doubleValue] >= 0 && ![lastStress[@"error_count"] integerValue] && ![lastStress[@"http_failure_count"] integerValue] && ![summary[@"compatibility_failed"] integerValue]);
        row[@"actual_rate"] = lastStress[@"completed_rate_per_second"] ?: lastStress[@"actual_rate_per_second"] ?: NSNull.null;
        row[@"http_failures"] = lastStress[@"http_failure_count"] ?: NSNull.null;
        for (NSString *key in @[@"log_count",@"rum_action_count",@"rum_resource_count",@"rum_error_count"]) row[key] = lastStress[key] ?: NSNull.null;
        row[@"api_p95_ns"] = lastStress[@"api_call_p95_ns"] ?: NSNull.null;
        row[@"api_p99_ns"] = lastStress[@"api_call_p99_ns"] ?: NSNull.null;
        row[@"throughput_ratio"] = [row[@"actual_rate"] isKindOfClass:NSNumber.class] && [row[@"rate"] doubleValue] > 0 ? @([row[@"actual_rate"] doubleValue]/[row[@"rate"] doubleValue]) : NSNull.null;
        [rows addObject:row]; byCase[row[@"case_id"]] = row;
    }
    for (NSMutableDictionary *row in rows) {
        NSDictionary *base = [row[@"baseline_case_id"] isKindOfClass:NSString.class] ? byCase[row[@"baseline_case_id"]] : nil;
        BOOL paired = [row[@"quality_eligible"] boolValue] && [base[@"quality_eligible"] boolValue] && [row[@"rate"] isEqual:base[@"rate"]];
        for (NSString *key in @[@"cpu_pct",@"cpu_total_pct",@"footprint_bytes",@"thread_peak",@"fd_peak",@"fps"]) {
            row[[@"delta_" stringByAppendingString:key]] = paired && [row[key] isKindOfClass:NSNumber.class] && [base[key] isKindOfClass:NSNumber.class] ? @([row[key] doubleValue]-[base[key] doubleValue]) : NSNull.null;
        }
    }
    NSMutableArray *groups = [NSMutableArray new];
    for (NSString *scenario in @[@"baseline",@"sdk_light",@"sdk_medium"]) for (NSString *tier in @[@"light",@"medium"]) {
        NSMutableArray *members = [NSMutableArray new]; for (NSDictionary *row in rows) if ([row[@"scenario"] isEqual:scenario] && [row[@"tier"] isEqual:tier] && [row[@"quality_eligible"] boolValue]) [members addObject:row];
        if (!members.count) continue;
        NSMutableDictionary *group = [@{@"scenario":scenario,@"tier":tier,@"completed_runs":@(members.count),@"rate":members[0][@"rate"]} mutableCopy];
        for (NSString *key in @[@"cpu_pct",@"cpu_total_pct",@"footprint_bytes",@"fps",@"actual_rate",@"throughput_ratio",@"network_rate_avg",@"api_p95_ns",@"api_p99_ns",@"delta_cpu_pct",@"delta_cpu_total_pct",@"delta_footprint_bytes",@"delta_thread_peak",@"delta_fd_peak",@"log_count",@"rum_action_count",@"rum_resource_count",@"rum_error_count",@"delta_fps"]) {
            NSMutableArray *values = [NSMutableArray new]; for (NSDictionary *row in members) if ([row[key] isKindOfClass:NSNumber.class]) [values addObject:row[key]];
            group[key] = Median(values);
        }
        for (NSString *key in @[@"cpu_total_pct_peak",@"footprint_peak_bytes",@"thread_peak",@"fd_peak",@"network_rate_peak"]) {
            NSNumber *peak = nil;
            for (NSDictionary *row in members) if ([row[key] isKindOfClass:NSNumber.class] && (!peak || [row[key] doubleValue] > peak.doubleValue)) peak = row[key];
            group[key] = peak ?: (id)NSNull.null;
        }
        [groups addObject:group];
    }
    NSDictionary *result = @{@"schema_version":@1,@"run_id":directory.lastPathComponent,@"status":overall[@"status"] ?: @"interrupted",@"aggregation":@"median_of_completed_runs; deltas_are_medians_of_matched_pair_differences",@"performance_eligible":@NO,@"isolation":@"same_process_preserved",@"groups":groups,@"cases":rows,@"configuration":runInfo[@"requested_config"] ?: @{}};
    NSData *json = [NSJSONSerialization dataWithJSONObject:result options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:error];
    if (!json || ![json writeToURL:[directory URLByAppendingPathComponent:@"comparison_summary.json"] options:NSDataWritingAtomic error:error]) return NO;
    NSURL *styleURL = [NSBundle.mainBundle URLForResource:@"report" withExtension:@"css"];
    if (!styleURL) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfComparison" code:2 userInfo:@{NSLocalizedDescriptionKey:@"Report stylesheet is missing from the app bundle. Rebuild the app with report.css included."}];
        return NO;
    }
    NSString *style = [NSString stringWithContentsOfURL:styleURL encoding:NSUTF8StringEncoding error:error];
    if (!style) return NO;
    NSURL *chartsURL = [NSBundle.mainBundle URLForResource:@"ios_report_charts" withExtension:@"json"];
    NSDictionary *charts = chartsURL ? ReadJSON(chartsURL) : @{};
    if (!charts.count) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfComparison" code:3 userInfo:@{NSLocalizedDescriptionKey:@"Report chart definitions are missing. Regenerate and rebuild the app project."}];
        return NO;
    }
    NSString *html = [PerfReport comparison:result run:runInfo directory:directory style:style charts:charts];
    return [html writeToURL:[directory URLByAppendingPathComponent:@"report.html"] atomically:YES encoding:NSUTF8StringEncoding error:error];
}
@end
