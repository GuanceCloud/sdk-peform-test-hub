#import "PerfComparison.h"
#import "SDKAdapter.h"
#import "PerfReport.h"
#import "PerfReportPresentation.h"
#import <TargetConditionals.h>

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
static id Median(NSArray *values) {
    if (!values.count) return NSNull.null;
    NSArray *sorted = [values sortedArrayUsingSelector:@selector(compare:)]; NSUInteger n = sorted.count;
    return n%2 ? sorted[n/2] : @(([sorted[n/2-1] doubleValue]+[sorted[n/2] doubleValue])/2);
}
static NSDictionary *ReportResources(NSArray *samples, NSDictionary *fallback) {
    NSMutableDictionary *result = [fallback mutableCopy];
    NSArray *keys = @[@"cpu_process_pct_single_core",@"cpu_process_pct_total",@"memory_phys_footprint_bytes",@"memory_resident_bytes",@"thread_count",@"fd_count",@"network_workload_bytes_per_sec"];
    NSMutableArray *measured = [NSMutableArray new];
    for (NSDictionary *sample in samples) if ([sample[@"phase"] isEqual:@"measured"]) [measured addObject:sample];
    if (samples.count) for (NSString *key in keys) {
        double sum=0, coverage=0, peak=0; NSUInteger count=0;
        for (NSDictionary *sample in measured) {
            id value=sample[key], weight=sample[@"sample_interval_ms"];
            if (!PerfReportNumber(value) || [value doubleValue]<0 || !PerfReportNumber(weight) || [weight doubleValue]<=0) continue;
            sum += [value doubleValue]*[weight doubleValue]; coverage += [weight doubleValue];
            peak=MAX(peak,[value doubleValue]); count++;
        }
        result[[key stringByAppendingString:@"_avg"]] = coverage ? @(sum/coverage) : NSNull.null;
        result[[key stringByAppendingString:@"_max"]] = coverage ? @(peak) : NSNull.null;
        result[[key stringByAppendingString:@"_coverage_ms"]] = @(coverage);
        result[[key stringByAppendingString:@"_sample_count"]] = @(count);
    }
    NSMutableArray *timed = [NSMutableArray new];
    for (NSDictionary *sample in measured) if (PerfReportNumber(sample[@"elapsed_ms"])) [timed addObject:sample];
    [timed sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) { return [a[@"elapsed_ms"] compare:b[@"elapsed_ms"]]; }];
    for (NSString *key in @[@"disk_run_dir_bytes",@"disk_usable_bytes",@"network_process_rx_bytes",@"network_process_tx_bytes"]) {
        for (NSString *boundary in @[@"start",@"end"]) {
            id value = [boundary isEqual:@"start"] ? timed.firstObject[key] : timed.lastObject[key];
            result[[NSString stringWithFormat:@"%@_%@",key,boundary]] = PerfReportNumber(value) && [value doubleValue]>=0 ? value : NSNull.null;
        }
    }
    id start=result[@"disk_run_dir_bytes_start"], end=result[@"disk_run_dir_bytes_end"];
    result[@"disk_run_dir_bytes_growth"] = PerfReportNumber(start) && PerfReportNumber(end) ? @([end doubleValue]-[start doubleValue]) : NSNull.null;
    id free=NSNull.null; NSUInteger diskCount=0;
    for (NSDictionary *sample in timed) {
        id value=sample[@"disk_usable_bytes"];
        if (PerfReportNumber(value) && [value doubleValue]>=0 && (!PerfReportNumber(free) || [value doubleValue]<[free doubleValue])) free=value;
        if (PerfReportNumber(sample[@"disk_run_dir_bytes"]) && [sample[@"disk_run_dir_bytes"] doubleValue]>=0) diskCount++;
    }
    result[@"disk_usable_bytes_min"]=free; result[@"disk_sample_count"]=@(diskCount);
    result[@"disk_observation_span_ms"]=timed.count>1 ? @([timed.lastObject[@"elapsed_ms"] doubleValue]-[timed.firstObject[@"elapsed_ms"] doubleValue]) : NSNull.null;
    return result;
}
static NSDictionary *ReportRepeated(NSArray *values) {
    if (!values.count) return @{@"median":NSNull.null,@"min":NSNull.null,@"max":NSNull.null,@"count":@0};
    NSArray *sorted=[values sortedArrayUsingSelector:@selector(compare:)];
    return @{@"median":Median(values),@"min":sorted.firstObject,@"max":sorted.lastObject,@"count":@(values.count)};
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
    self.store = [[RunStore alloc] initWithRunID:[NSString stringWithFormat:@"%@-comparison-%@",PerfWallTime(),NSUUID.UUID.UUIDString.lowercaseString]];
    self.index = 0; self.cooldownUntil = 0; self.stopped = NO; self.running = YES;
#ifdef DEBUG
    NSString *buildType = @"debug";
#else
    NSString *buildType = @"release";
#endif
    [self.store write:@"run.json" object:@{@"schema_version":@1,@"run_id":self.store.runID,@"kind":@"comparison",@"platform":@"ios",@"requested_config":config.redacted,@"start_time_ms":PerfWallTime(),@"performance_eligible":@NO,
        @"device":@{@"simulator":TARGET_OS_SIMULATOR ? @YES : @NO},@"build_type":buildType}];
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
    __weak PerfRunner *caseRunner = self.runner;
    self.runner.progress = ^(NSString *message) { if (weakSelf.running && caseRunner && weakSelf.runner == caseRunner && !caseRunner.store) { weakSelf.detail = message; [weakSelf finish:@"failed"]; } };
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
    NSMutableDictionary *summary = [@{@"run_id":self.store.runID,@"kind":@"comparison",@"status":self.store.writeError ? @"failed" : status,
        @"completed_cases":@(completed),@"total_cases":@(self.cases.count),@"end_time_ms":PerfWallTime(),@"performance_eligible":@NO} mutableCopy];
    // The renderer needs the final summary, but the host must only see terminal
    // launch status after every report artifact is ready for immutable export.
    NSError *error;
    NSData *summaryData = [NSJSONSerialization dataWithJSONObject:summary options:NSJSONWritingPrettyPrinted error:&error];
    if (![summaryData writeToURL:[self.store.directory URLByAppendingPathComponent:@"summary.json"] options:NSDataWritingAtomic error:&error] ||
        ![PerfComparison writeReportAtURL:self.store.directory error:&error]) {
        summary[@"status"] = @"failed"; summary[@"report_error"] = error.localizedDescription ?: @"Report could not be written";
    }
    [self.store write:@"summary.json" object:summary];
    self.running = NO; [self notify];
}
+ (BOOL)writeReportAtURL:(NSURL *)directory error:(NSError **)error {
    NSDictionary *plan = ReadJSON([directory URLByAppendingPathComponent:@"comparison.json"]);
    NSDictionary *overall = ReadJSON([directory URLByAppendingPathComponent:@"summary.json"]);
    NSDictionary *runInfo = ReadJSON([directory URLByAppendingPathComponent:@"run.json"]);
    NSMutableArray *rows = [NSMutableArray new]; NSMutableDictionary *byCase = [NSMutableDictionary new];
    NSMutableDictionary *samplesByCase = [NSMutableDictionary new];
    NSMutableArray *compatibility = [NSMutableArray new];
    NSMutableArray *replay = [NSMutableArray new];
    NSArray *diskKeys = @[@"disk_run_dir_bytes_start",@"disk_run_dir_bytes_end",@"disk_run_dir_bytes_growth",
                          @"disk_usable_bytes_min",@"disk_sample_count",@"disk_observation_span_ms",
                          @"network_process_rx_bytes_end",@"network_process_tx_bytes_end"];
    for (NSDictionary *entry in plan[@"cases"]) {
        NSString *path = entry[@"path"];
        NSURL *run = path ? [directory URLByAppendingPathComponent:path] : nil;
        if (run && ![run.URLByResolvingSymlinksInPath.path hasPrefix:[[directory.URLByResolvingSymlinksInPath.path stringByAppendingPathComponent:@"runs"] stringByAppendingString:@"/"]]) continue;
        NSDictionary *summary = run ? ReadJSON([run URLByAppendingPathComponent:@"summary.json"]) : @{};
        NSDictionary *metadata = run ? ReadJSON([run URLByAppendingPathComponent:@"run.json"]) : @{};
        double target = [metadata[@"config"][@"duration_seconds"] doubleValue];
        NSDictionary *metrics = summary[@"resource_summary"][@"summary"] ?: @{};
        NSMutableDictionary *row = [entry mutableCopy]; row[@"status"] = summary[@"status"] ?: @"not_run";
        row[@"cpu_pct"] = metrics[@"cpu_process_pct_total_avg"] ?: NSNull.null;
        row[@"cpu_single_pct"] = metrics[@"cpu_process_pct_single_core_avg"] ?: NSNull.null;
        row[@"cpu_total_pct"] = metrics[@"cpu_process_pct_total_avg"] ?: NSNull.null;
        row[@"cpu_total_pct_peak"] = metrics[@"cpu_process_pct_total_max"] ?: NSNull.null;
        row[@"footprint_bytes"] = metrics[@"memory_phys_footprint_bytes_avg"] ?: NSNull.null;
        row[@"footprint_peak_bytes"] = metrics[@"memory_phys_footprint_bytes_max"] ?: NSNull.null;
        row[@"thread_peak"] = metrics[@"thread_count_max"] ?: NSNull.null;
        row[@"fd_peak"] = metrics[@"fd_count_max"] ?: NSNull.null;
        row[@"network_rate_avg"] = metrics[@"network_workload_bytes_per_sec_avg"] ?: NSNull.null;
        row[@"network_rate_peak"] = metrics[@"network_workload_bytes_per_sec_max"] ?: NSNull.null;
        NSDictionary *coverageKeys = @{@"cpu_pct":@"cpu_process_pct_total", @"cpu_total_pct":@"cpu_process_pct_total", @"cpu_total_pct_peak":@"cpu_process_pct_total", @"footprint_bytes":@"memory_phys_footprint_bytes", @"footprint_peak_bytes":@"memory_phys_footprint_bytes", @"thread_peak":@"thread_count", @"fd_peak":@"fd_count", @"network_rate_avg":@"network_workload_bytes_per_sec", @"network_rate_peak":@"network_workload_bytes_per_sec"};
        NSMutableDictionary *coverage = [NSMutableDictionary new];
        for (NSString *key in coverageKeys) {
            id ms = metrics[[coverageKeys[key] stringByAppendingString:@"_coverage_ms"]];
            coverage[key] = ms ?: NSNull.null;
            if (target <= 0 || ![ms isKindOfClass:NSNumber.class] || [ms doubleValue] < target*900) row[key] = NSNull.null;
        }
        row[@"resource_coverage_ms"] = coverage;
        row[@"samples"] = summary[@"stress_generated_count"] ?: NSNull.null;
        double frames = 0, duration = 0; NSUInteger completeEvents = 0; NSDictionary *lastStress = @{};
        NSMutableArray *resourceSamples = [NSMutableArray new];
        for (NSString *name in @[@"frame_samples.jsonl",@"stress.jsonl",@"resource_samples.jsonl",@"compatibility.jsonl",@"replay_samples.jsonl"]) {
            NSString *text = run ? [NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:name] encoding:NSUTF8StringEncoding error:nil] : nil;
            for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
                id sample = [NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
                if (![sample isKindOfClass:NSDictionary.class]) continue;
                if (sample[@"run_id"] && entry[@"run_id"] && ![sample[@"run_id"] isEqual:entry[@"run_id"]]) continue;
                if ([name isEqual:@"resource_samples.jsonl"]) [resourceSamples addObject:sample];
                else if ([name isEqual:@"replay_samples.jsonl"]) [replay addObject:sample];
                else if ([name isEqual:@"compatibility.jsonl"]) [compatibility addObject:sample];
                else if ([name isEqual:@"frame_samples.jsonl"] && [sample[@"phase"] isEqual:@"measured"]) { frames += [sample[@"frame_count"] doubleValue]; duration += [sample[@"foreground_duration_ms"] doubleValue]; }
                else if ([name isEqual:@"stress.jsonl"] && [sample[@"phase"] isEqual:@"complete"] && [sample[@"scenario"] isEqual:entry[@"scenario"]]) { lastStress = sample; completeEvents++; }
            }
        }
        samplesByCase[row[@"case_id"]] = resourceSamples;
        metrics = ReportResources(resourceSamples, metrics);
        for (NSArray *mapping in @[@[@"cpu_pct",@"cpu_process_pct_total_avg"],@[@"cpu_peak",@"cpu_process_pct_total_max"],
                                   @[@"footprint_bytes",@"memory_phys_footprint_bytes_avg"],@[@"footprint_peak",@"memory_phys_footprint_bytes_max"],
                                   @[@"resident_bytes",@"memory_resident_bytes_avg"],@[@"resident_peak",@"memory_resident_bytes_max"],
                                   @[@"threads",@"thread_count_avg"],@[@"threads_peak",@"thread_count_max"],
                                   @[@"fds",@"fd_count_avg"],@[@"fds_peak",@"fd_count_max"],
                                   @[@"coverage_ms",@"cpu_process_pct_total_coverage_ms"]]) row[mapping[0]]=metrics[mapping[1]] ?: NSNull.null;
        for (NSString *key in diskKeys) row[key]=metrics[key] ?: NSNull.null;
        for (NSString *key in @[@"log_count",@"rum_action_count",@"rum_resource_count",@"rum_error_count",
                                @"http_success_count",@"http_failure_count",@"http_response_body_bytes",@"uploaded_count",@"accepted_count",@"sample_target_count",@"sample_attempted_count",@"sample_completed_count",@"sample_failed_count",@"sample_not_started_count",@"sample_backpressure_count",@"sample_inflight_count",@"sample_inflight_peak",@"max_inflight_samples",@"issued_rate_per_second",@"production_duration_ms"])
            row[key]=PerfReportNumber(lastStress[key]) ? lastStress[key] : NSNull.null;
        for (NSString *prefix in @[@"sample_duration",@"sdk_api_duration",@"http_duration"]) {
            for (NSString *q in @[@"p95",@"p99"]) {
                NSString *key=[NSString stringWithFormat:@"%@_%@_ns",prefix,q];
                id value=lastStress[key];
                if (!value && [prefix isEqual:@"sdk_api_duration"] && !lastStress[@"measurement_contract_version"])
                    value=lastStress[[NSString stringWithFormat:@"api_call_%@_ns",q]];
                row[[NSString stringWithFormat:@"%@_%@_ms",prefix,q]]=PerfReportNumber(value) ? @([value doubleValue]/1e6) : NSNull.null;
            }
            for (NSString *suffix in @[@"scope",@"count",@"quantile_method",@"relative_error_bound",@"absolute_error_floor_ns"]) {
                NSString *key=[NSString stringWithFormat:@"%@_%@",prefix,suffix]; row[key]=lastStress[key] ?: NSNull.null;
            }
        }
        if (!lastStress[@"measurement_contract_version"] && lastStress[@"api_call_p95_ns"]) {
            row[@"sdk_api_duration_scope"]=@"legacy_adapter_groups_excluding_http_wait";
            row[@"sdk_api_duration_quantile_method"]=lastStress[@"api_quantile_method"] ?: @"unrecorded";
            row[@"sdk_api_duration_count"]=lastStress[@"api_call_count"] ?: NSNull.null;
        }
        row[@"label"]=[NSString stringWithFormat:@"%@ · %@ · %@ sample/s",row[@"scenario"],row[@"tier"] ?: @"",row[@"rate"] ?: @"N/A"];
        row[@"memory_metric"]=@"Physical footprint";
        row[@"fps"] = target > 0 && duration >= target*900 ? @(frames*1000/duration) : NSNull.null;
        id generated=lastStress[@"value"], elapsed=lastStress[@"duration_ms"];
        row[@"actual_rate"] = lastStress[@"completed_rate_per_second"] ?: (PerfReportNumber(generated) && PerfReportNumber(elapsed) && [elapsed doubleValue]>0
            ? @([generated doubleValue]*1000/[elapsed doubleValue]) : lastStress[@"actual_rate_per_second"] ?: NSNull.null);
        row[@"throughput_ratio"]=PerfReportNumber(row[@"actual_rate"]) && PerfReportNumber(row[@"rate"]) && [row[@"rate"] doubleValue]>0
            ? @([row[@"actual_rate"] doubleValue]/[row[@"rate"] doubleValue]) : NSNull.null;
        row[@"http_failures"] = lastStress[@"http_failure_count"] ?: NSNull.null;
        row[@"scheduler"] = lastStress[@"scheduler"] ?: @"legacy_platform_specific";
        row[@"api_p95_ns"] = lastStress[@"sdk_api_duration_p95_ns"] ?: lastStress[@"api_call_p95_ns"] ?: NSNull.null;
        row[@"api_duration_scope"] = lastStress[@"sdk_api_duration_scope"] ?: @"legacy_ios_adapter_groups";
        row[@"quality_eligible"] = @([row[@"status"] isEqual:@"completed"] && target > 0 && [lastStress[@"duration_ms"] doubleValue] >= target*1000 && completeEvents == 1 && [lastStress[@"value"] isKindOfClass:NSNumber.class] && [lastStress[@"value"] doubleValue] >= 0 && ![lastStress[@"error_count"] integerValue] && ![lastStress[@"http_failure_count"] integerValue] && ![summary[@"compatibility_failed"] integerValue]);
        row[@"api_p99_ns"] = lastStress[@"sdk_api_duration_p99_ns"] ?: lastStress[@"api_call_p99_ns"] ?: NSNull.null;
        // Recompute aliases from measured raw samples and apply the same coverage gate to both renderers.
        NSMutableDictionary *allCoverage = [coverageKeys mutableCopy];
        [allCoverage addEntriesFromDictionary:@{@"cpu_single_pct":@"cpu_process_pct_single_core",@"cpu_peak":@"cpu_process_pct_total",@"footprint_peak":@"memory_phys_footprint_bytes",@"resident_bytes":@"memory_resident_bytes",@"resident_peak":@"memory_resident_bytes",@"threads":@"thread_count",@"threads_peak":@"thread_count",@"fds":@"fd_count",@"fds_peak":@"fd_count"}];
        for (NSString *key in allCoverage) {
            NSString *metric = allCoverage[key];
            BOOL peak = [key containsString:@"peak"];
            id ms = metrics[[metric stringByAppendingString:@"_coverage_ms"]];
            coverage[key] = ms ?: NSNull.null;
            row[key] = target > 0 && PerfReportNumber(ms) && [ms doubleValue] >= target*900 ? (metrics[[metric stringByAppendingString:peak ? @"_max" : @"_avg"]] ?: NSNull.null) : NSNull.null;
        }
        [rows addObject:row]; byCase[row[@"case_id"]] = row;
    }
    for (NSMutableDictionary *row in rows) {
        NSDictionary *base = [row[@"baseline_case_id"] isKindOfClass:NSString.class] ? byCase[row[@"baseline_case_id"]] : nil;
        BOOL paired = [row[@"quality_eligible"] boolValue] && [base[@"quality_eligible"] boolValue] && [row[@"rate"] isEqual:base[@"rate"]] && [row[@"scheduler"] isEqual:base[@"scheduler"]];
        for (NSString *key in @[@"cpu_pct",@"cpu_total_pct",@"footprint_bytes",@"thread_peak",@"fd_peak",@"fps"]) {
            row[[@"delta_" stringByAppendingString:key]] = paired && [row[key] isKindOfClass:NSNumber.class] && [base[key] isKindOfClass:NSNumber.class] ? @([row[key] doubleValue]-[base[key] doubleValue]) : NSNull.null;
        }
    }
    NSMutableArray *groups = [NSMutableArray new];
    NSMutableDictionary *buckets = [NSMutableDictionary new]; NSMutableArray *bucketOrder = [NSMutableArray new];
    for (NSDictionary *row in rows) {
        if (![row[@"quality_eligible"] boolValue]) continue;
        // Keep baseline rates and timing definitions separate, even in edited or historical exports.
        NSArray *identity=@[row[@"scenario"] ?: @"",row[@"tier"] ?: @"",row[@"rate"] ?: NSNull.null,row[@"scheduler"],
                            row[@"sample_duration_scope"],row[@"sdk_api_duration_scope"],row[@"http_duration_scope"],
                            row[@"sample_duration_quantile_method"],row[@"sdk_api_duration_quantile_method"],row[@"http_duration_quantile_method"],
                            row[@"sample_duration_relative_error_bound"],row[@"sdk_api_duration_relative_error_bound"],row[@"http_duration_relative_error_bound"],
                            row[@"sample_duration_absolute_error_floor_ns"],row[@"sdk_api_duration_absolute_error_floor_ns"],row[@"http_duration_absolute_error_floor_ns"]];
        NSString *key=[[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:identity options:0 error:nil] encoding:NSUTF8StringEncoding];
        if (!buckets[key]) { buckets[key]=[NSMutableArray new]; [bucketOrder addObject:key]; }
        [buckets[key] addObject:row];
    }
    NSMutableArray *metricKeys = [@[@"cpu_pct",@"cpu_peak",@"footprint_bytes",@"footprint_peak",@"resident_bytes",@"resident_peak",
        @"threads",@"threads_peak",@"fds",@"fds_peak",@"fps",@"actual_rate",@"throughput_ratio",@"samples",@"coverage_ms",
        @"delta_cpu_pct",@"delta_footprint_bytes",@"delta_fps",@"log_count",@"rum_action_count",@"rum_resource_count",@"rum_error_count",
        @"http_success_count",@"http_failure_count",@"http_response_body_bytes",@"uploaded_count",@"accepted_count",@"sample_target_count",@"sample_attempted_count",@"sample_completed_count",@"sample_failed_count",@"sample_not_started_count",@"sample_backpressure_count",@"sample_inflight_count",@"sample_inflight_peak",@"max_inflight_samples",@"issued_rate_per_second",@"production_duration_ms"] mutableCopy];
    [metricKeys addObjectsFromArray:@[@"cpu_single_pct",@"cpu_total_pct",@"cpu_total_pct_peak",@"footprint_peak_bytes",@"thread_peak",@"fd_peak",@"network_rate_avg",@"network_rate_peak",@"api_p95_ns",@"api_p99_ns",@"delta_cpu_total_pct",@"delta_thread_peak",@"delta_fd_peak"]];
    [metricKeys addObjectsFromArray:diskKeys];
    for (NSString *prefix in @[@"sample_duration",@"sdk_api_duration",@"http_duration"]) for (NSString *q in @[@"p95",@"p99"])
        [metricKeys addObject:[NSString stringWithFormat:@"%@_%@_ms",prefix,q]];
    for (NSString *key in bucketOrder) {
        NSArray *members=buckets[key]; NSDictionary *first=members.firstObject;
        NSMutableDictionary *group=[@{@"scenario":first[@"scenario"],@"tier":first[@"tier"] ?: @"",
            @"label":first[@"label"],@"rate":first[@"rate"] ?: NSNull.null,@"completed_runs":@(members.count),@"memory_metric":@"Physical footprint"} mutableCopy];
        NSMutableDictionary *statistics=[NSMutableDictionary new];
        for (NSString *metric in metricKeys) {
            NSMutableArray *values=[NSMutableArray new];
            for (NSDictionary *row in members) if (PerfReportNumber(row[metric])) [values addObject:row[metric]];
            statistics[metric]=ReportRepeated(values); group[metric]=statistics[metric][@"median"];
        }
        for (NSString *peak in @[@"cpu_total_pct_peak",@"footprint_peak_bytes",@"thread_peak",@"fd_peak",@"network_rate_peak"]) group[peak]=statistics[peak][@"max"];
        group[@"statistics"]=statistics; [groups addObject:group];
    }
    NSDictionary *result = @{@"schema_version":@1,@"run_id":directory.lastPathComponent,@"status":overall[@"status"] ?: @"interrupted",@"measurement_contract_version":@1,@"cpu_denominator":@"cpu_core_count",@"comparison_kind":@"exploratory_same_process",@"aggregation":@"median_of_completed_runs; deltas_are_medians_of_matched_pair_differences",@"performance_eligible":@NO,@"isolation":@"same_process_preserved",@"groups":groups,@"cases":rows,@"configuration":runInfo[@"requested_config"] ?: @{}};
    NSData *json = [NSJSONSerialization dataWithJSONObject:result options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:error];
    if (!json || ![json writeToURL:[directory URLByAppendingPathComponent:@"comparison_summary.json"] options:NSDataWritingAtomic error:error]) return NO;
    NSURL *chartsURL = [NSBundle.mainBundle URLForResource:@"ios_report_charts" withExtension:@"json"];
    NSDictionary *charts = chartsURL ? ReadJSON(chartsURL) : @{};
    if (!charts.count) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfComparison" code:3 userInfo:@{NSLocalizedDescriptionKey:@"Report chart definitions are missing. Regenerate and rebuild the app project."}];
        return NO;
    }
    NSMutableString *body = [NSMutableString stringWithString:@"<h1>SDK Performance Report</h1>"];
    if ([runInfo[@"evidence_kind"] isEqual:@"synthetic_report_fixture"])
        [body appendString:@"<p class='notice'>Synthetic report fixtures only. These values are not device measurements.</p>"];
    [body appendFormat:@"<p data-no-i18n>%@ · %@</p>",Escape(directory.lastPathComponent),Escape(result[@"status"])];
    [body appendString:@"<div class='data-note'><p>Same-process comparison · Not G1 acceptance</p><p>Same-process differences are exploratory. SDK caches are preserved; they do not establish isolated SDK overhead.</p></div>"];
    [body appendFormat:@"<div class='metric-grid'><div class='metric-card'><div class='metric-label'>Runs</div><div class='metric-value'>%lu</div></div><div class='metric-card'><div class='metric-label'>Configurations</div><div class='metric-value'>%lu</div></div><div class='metric-card'><div class='metric-label'>Run status</div><div class='metric-value'><span>%@</span></div></div></div>",(unsigned long)rows.count,(unsigned long)groups.count,Escape(result[@"status"])];
    [body appendString:@"<nav><a href='#overview'>Scenario Overview</a><a href='#stress'>Stress Evidence</a><a href='#resources'>Resource Evidence</a><a href='#compatibility'>Compatibility</a><a href='#raw'>Raw Tables</a><a href='#json'>Raw JSON</a></nav>"];
    [body appendString:@"<h2 id='overview'>Scenario Overview</h2><h3>Comparison summary</h3><p class='muted'>Repeated medians with min–max and valid run count. Means and peaks are aggregated separately.</p>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"completed_runs",@"Runs",@1],
        @[@"rate",@"Target sample/s",@1],@[@"actual_rate",@"Actual sample/s",@1],@[@"throughput_ratio",@"Actual / target %",@.01],
        @[@"cpu_pct",@"CPU mean % / all cores",@1],@[@"cpu_peak",@"CPU peak % / all cores",@1],
        @[@"memory_metric",@"Memory metric"],@[@"footprint_bytes",@"Memory mean MiB",@1048576],@[@"footprint_peak",@"Memory peak MiB",@1048576],
        @[@"threads",@"Threads mean",@1],@[@"threads_peak",@"Threads peak",@1],@[@"fds",@"FD mean",@1],@[@"fds_peak",@"FD peak",@1]])];
    [body appendString:@"<h2 id='stress'>Stress Evidence</h2><p class='muted'>Compare only matching scopes and quantile methods; missing timings are N/A.</p>"];
    NSMutableArray *timingColumns=[@[@[@"label",@"Scenario / load"]] mutableCopy];
    NSArray *timings=@[@[@"sample_duration",@"Sample"],@[@"sdk_api_duration",@"SDK call groups"],@[@"http_duration",@"HTTP"]];
    for (NSArray *timing in timings) for (NSString *q in @[@"p95",@"p99"])
        [timingColumns addObject:@[[NSString stringWithFormat:@"%@_%@_ms",timing[0],q],[NSString stringWithFormat:@"%@ %@ ms",timing[1],q.uppercaseString],@1]];
    [body appendString:PerfReportTable(groups,timingColumns)];
    [body appendString:@"<p class='muted'>Generated calls, not delivered events. Repetitions show per-run medians, not sums.</p>"];
    NSArray *events=@[@[@"log_count",@"Log",@1],@[@"rum_action_count",@"RUM action",@1],@[@"rum_resource_count",@"RUM resource",@1],@[@"rum_error_count",@"RUM error",@1]];
    [body appendString:PerfReportTable(groups,[@[@[@"label",@"Scenario / load"],@[@"samples",@"Samples",@1]] arrayByAddingObjectsFromArray:events])];
    [body appendString:@"<p>Issued rate uses the production window; completed rate includes in-flight completion. Not started includes capacity rejection, scheduler delay and early stop.</p>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"sample_target_count",@"Planned",@1],@[@"sample_attempted_count",@"Issued",@1],@[@"sample_completed_count",@"Completed",@1],@[@"sample_failed_count",@"Failed",@1],@[@"sample_not_started_count",@"Not started",@1],@[@"sample_backpressure_count",@"Capacity rejected",@1],@[@"sample_inflight_count",@"In flight",@1],@[@"sample_inflight_peak",@"Peak in flight",@1],@[@"max_inflight_samples",@"In-flight limit",@1],@[@"issued_rate_per_second",@"Issued sample/s",@1],@[@"production_duration_ms",@"Production ms",@1]])];
    [body appendString:@"<div class='chart-grid'>"];
    [body appendString:PerfReportBars(@"Stress Throughput: Target vs Actual",groups,@[@[@"rate",@"Target sample/s",@1],@[@"actual_rate",@"Actual sample/s",@1]],@"/s")];
    [body appendString:PerfReportBars(@"Stress Completion Ratio",groups,@[@[@"throughput_ratio",@"Actual / target %",@.01]],@"%")];
    NSArray *titles=@[@"Sample Tail Duration (including HTTP)",@"SDK Call Group Tail Duration",@"HTTP Tail Duration"];
    for (NSUInteger i=0;i<timings.count;i++) {
        NSString *prefix=timings[i][0];
        [body appendString:PerfReportBars(titles[i],groups,@[@[[prefix stringByAppendingString:@"_p95_ms"],@"P95 ms",@1],@[[prefix stringByAppendingString:@"_p99_ms"],@"P99 ms",@1]],@" ms")];
    }
    [body appendString:PerfReportBars(@"SDK Generated Calls",groups,events,@" calls")];
    [body appendString:@"</div><h3>Measurement definitions</h3>"];
    NSMutableArray *definitions=[NSMutableArray new];
    for (NSDictionary *row in rows) for (NSArray *timing in timings) {
        NSString *prefix=timing[0];
        [definitions addObject:@{@"label":row[@"label"],@"timing":timing[1],@"scope":row[[prefix stringByAppendingString:@"_scope"]] ?: NSNull.null,
            @"count":row[[prefix stringByAppendingString:@"_count"]] ?: NSNull.null,@"method":row[[prefix stringByAppendingString:@"_quantile_method"]] ?: NSNull.null,
            @"error":row[[prefix stringByAppendingString:@"_relative_error_bound"]] ?: NSNull.null,
            @"floor":row[[prefix stringByAppendingString:@"_absolute_error_floor_ns"]] ?: NSNull.null}];
    }
    [body appendString:PerfReportTable(definitions,@[@[@"label",@"Scenario / load"],@[@"timing",@"Timing"],@[@"scope",@"Scope"],@[@"count",@"Count",@1],@[@"method",@"Quantile method"],@[@"error",@"Relative error bound",@1],@[@"floor",@"Absolute error floor ns",@1]])];
    [body appendString:@"<h2 id='resources'>Resource Evidence</h2><h3>Exploratory same-process differences</h3>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"delta_cpu_pct",@"Δ CPU pp",@1],@[@"delta_footprint_bytes",@"Δ MiB",@1048576],@[@"delta_fps",@"Δ FPS",@1]])];
    [body appendString:@"<h3>Scenario Comparison</h3><p class='muted'>Main charts use the light-load baseline; medium-load controls remain in the tables and paired deltas. Peak bars show the highest measured peak; tables retain repeated-run medians and ranges.</p>"];
    [body appendString:[PerfReport scenarioCharts:@"resources" result:result charts:charts]];
    [body appendString:[PerfReport scenarioCharts:@"overhead" result:result charts:charts]];
    [body appendString:@"<h3>Aligned measured phases</h3><p class='muted'>One panel per repetition. Warmup, cooldown and gaps are omitted; curves break at each run boundary.</p>"];
    [body appendString:[PerfReport alignedTimelines:result directory:directory charts:charts]];
    [body appendString:@"<h3>Disk Evidence</h3><p class='muted'>First/last measured observations. Run directory growth is not SDK cache size or bytes written.</p>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"disk_run_dir_bytes_start",@"Run directory start MiB",@1048576],@[@"disk_run_dir_bytes_end",@"Run directory end MiB",@1048576],@[@"disk_run_dir_bytes_growth",@"Run directory growth MiB",@1048576],@[@"disk_usable_bytes_min",@"Minimum free disk MiB",@1048576],@[@"disk_sample_count",@"Disk samples",@1],@[@"disk_observation_span_ms",@"Observed span ms",@1]])];
    [body appendString:@"<h3>Network and Availability</h3><p class='muted'>Process counters, test HTTP and SDK uploads have different scopes. HTTP success does not prove SDK ingestion.</p>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"network_process_rx_bytes_end",@"Process RX counter MiB",@1048576],@[@"network_process_tx_bytes_end",@"Process TX counter MiB",@1048576],@[@"http_success_count",@"HTTP successes",@1],@[@"http_failure_count",@"HTTP failures",@1],@[@"http_response_body_bytes",@"HTTP response body MiB",@1048576],@[@"uploaded_count",@"SDK uploaded events",@1],@[@"accepted_count",@"SDK accepted events",@1]])];
    [body appendString:@"<p class='muted'>N/A: per-process traffic is not collected; FD is available in newer runs; SDK upload/ingestion requires independent evidence. HTTP body bytes exclude headers, requests and protocol overhead.</p><h3>Time Series</h3><p class='muted'>Measured phase only. Each run uses its own elapsed clock; curves are not joined across runs. Legend values are the last sample, not the run average.</p>"];
    for (NSDictionary *row in rows) {
        [body appendFormat:@"<details><summary data-no-i18n>%@ · %@</summary><div class='chart-grid'>",Escape(row[@"case_id"]),Escape(row[@"label"])];
        for (NSArray *plot in @[@[@"cpu_process_pct_total",@"CPU % / all active cores",@1],@[@"memory_phys_footprint_bytes",@"Physical footprint",@1048576],@[@"thread_count",@"Threads",@1],@[@"disk_run_dir_bytes",@"Run directory size",@1048576],@[@"disk_usable_bytes",@"Free disk space",@1048576]])
            [body appendString:PerfReportTrend([NSString stringWithFormat:@"%@%@",plot[1],[plot[2] doubleValue]==1048576 ? @" (MiB)" : @""],samplesByCase[row[@"case_id"]],plot[0],[plot[2] doubleValue])];
        [body appendString:@"</div></details>"];
    }
    [body appendString:@"<h3>Frame Timing</h3>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"fps",@"Render FPS",@1],@[@"delta_fps",@"Δ FPS",@1]])];
    [body appendString:@"<p class='muted'>FPS measures CADisplayLink callbacks, not GPU presentation or Replay saved frames.</p><h3>Replay Evidence</h3>"];
    [body appendString:PerfReportTable(replay,@[@[@"run_id",@"Run ID"],@[@"phase",@"Phase"],@[@"image_saved_count",@"Saved images",@1],@[@"observed_saved_fps",@"Replay observed FPS",@1],@[@"image_payload_bytes",@"Image payload MiB",@1048576]])];
    [body appendString:@"<p class='muted'>N/A: Replay counters are unavailable unless explicitly recorded; configured FPS is not observed FPS.</p>"];
    [body appendString:@"<h2 id='compatibility'>Compatibility</h2>"];
    [body appendString:PerfReportTable(compatibility,@[@[@"run_id",@"Run ID"],@[@"case_id",@"Case"],@[@"status",@"Status"],@[@"reason",@"Evidence / limitation"]])];
    [body appendString:@"<h2 id='raw'>Raw Tables</h2><details><summary>All cases</summary>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"status",@"Status"],@[@"rate",@"Target sample/s",@1],@[@"samples",@"Samples",@1],@[@"coverage_ms",@"Coverage ms",@1],@[@"http_failures",@"HTTP failures",@1],@[@"api_p95_ns",@"SDK call groups p95 ms",@1000000],@[@"run_id",@"Run ID"]])];
    [body appendString:@"</details><h2 id='json'>Raw JSON</h2><details><summary>Summary</summary><pre>"];
    [body appendString:Escape([[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding])];
    [body appendString:@"</pre></details><h2>Method and limitations</h2><p>Single-run duration-weighted means and observed peaks; measured phase only.</p><p>Same-process differences are exploratory. SDK caches are preserved; they do not establish isolated SDK overhead.</p>"];
    NSString *language=[NSLocale.preferredLanguages.firstObject hasPrefix:@"zh"] ? @"zh" : @"en";
    NSString *html=PerfReportDocument(body,language,error);
    return html && [html writeToURL:[directory URLByAppendingPathComponent:@"report.html"] atomically:YES encoding:NSUTF8StringEncoding error:error];
}
@end
