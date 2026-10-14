#import "PerfComparison.h"
#import "SDKAdapter.h"
#import "PerfReport.h"
#import "PerfReportPresentation.h"
#import "PerfReportCore.h"
#import "PerfReportSections.h"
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
static NSDictionary *ReportResources(NSArray *samples, NSDictionary *fallback, id interval) {
    NSMutableDictionary *result = [fallback mutableCopy];
    NSMutableArray *timedSamples = [NSMutableArray new];
    BOOL hasTiming = samples.count > 0;
    for (NSDictionary *sample in samples) if (!PerfReportNumber(sample[@"elapsed_ms"])) hasTiming = NO;
    for (NSDictionary *sample in samples) {
        NSMutableDictionary *copy = [sample mutableCopy];
        if (hasTiming && !sample[@"cpu_peak_window_ms"] && PerfReportNumber(interval) && [interval doubleValue] > 0) copy[@"cpu_peak_window_ms"] = interval;
        [timedSamples addObject:copy];
    }
    samples = timedSamples;
    NSArray *keys = @[@"cpu_process_pct_single_core",@"cpu_process_pct_total",@"memory_phys_footprint_bytes",@"memory_resident_bytes",@"thread_count",@"fd_count",@"disk_sdk_database_bytes",@"disk_sdk_event_cache_bytes",@"network_workload_bytes_per_sec"];
    NSMutableArray *measured = [NSMutableArray new];
    for (NSDictionary *sample in samples) if ([sample[@"phase"] isEqual:@"measured"]) [measured addObject:sample];
    if (samples.count) {
        NSError *analysisError = nil;
        NSDictionary *statistics = [PerfReportCore weightedMetrics:samples keys:keys error:&analysisError];
        if (analysisError) result[@"analysis_error"] = analysisError.localizedDescription;
        result[@"analysis_core"] = statistics ? @"report_core.js:v1" : @"unavailable";
        for (NSString *key in keys) {
            NSDictionary *stat = statistics[key];
            result[[key stringByAppendingString:@"_avg"]] = stat[@"avg"] ?: NSNull.null;
            result[[key stringByAppendingString:@"_max"]] = stat[@"max"] ?: NSNull.null;
            result[[key stringByAppendingString:@"_coverage_ms"]] = stat[@"coverage_ms"] ?: NSNull.null;
            result[[key stringByAppendingString:@"_sample_count"]] = stat[@"sample_count"] ?: NSNull.null;
            if ([key hasPrefix:@"cpu_process_pct_"]) {
                for (NSString *field in @[@"raw_interval_max", @"peak_aggregation", @"peak_window_ms", @"peak_sample_count", @"peak_coverage_ms", @"peak_incomplete_duration_ms", @"peak_availability_reason"])
                    result[[NSString stringWithFormat:@"%@_%@", key, field]] = stat[field] ?: NSNull.null;
            }
        }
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
    id free=NSNull.null; NSMutableArray *diskSamples=[NSMutableArray new];
    for (NSDictionary *sample in timed) {
        id value=sample[@"disk_usable_bytes"];
        if (PerfReportNumber(value) && [value doubleValue]>=0 && (!PerfReportNumber(free) || [value doubleValue]<[free doubleValue])) free=value;
        if (PerfReportNumber(sample[@"disk_run_dir_bytes"]) && [sample[@"disk_run_dir_bytes"] doubleValue]>=0) [diskSamples addObject:sample];
    }
    result[@"disk_usable_bytes_min"]=free; result[@"disk_sample_count"]=@(diskSamples.count);
    result[@"disk_observation_span_ms"]=diskSamples.count>1 ? @([diskSamples.lastObject[@"elapsed_ms"] doubleValue]-[diskSamples.firstObject[@"elapsed_ms"] doubleValue]) : NSNull.null;
    return result;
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
    NSMutableDictionary *statusInputs=[NSMutableDictionary new];
    NSMutableDictionary *contractByCase=[NSMutableDictionary new];
    NSMutableDictionary *strictByCase=[NSMutableDictionary new];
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
        row[@"workload_status"]=summary[@"workload_status"] ?: NSNull.null;
        row[@"measurement_status"]=summary[@"measurement_status"] ?: NSNull.null;
        row[@"delivery_status"]=summary[@"delivery_status"] ?: NSNull.null;
        row[@"verdict"]=summary[@"verdict"] ?: NSNull.null;
        NSMutableDictionary *statusRun=[NSMutableDictionary new], *statusSummary=[NSMutableDictionary new];
        for (NSString *key in @[@"run_id",@"platform",@"native_platform",@"scenario",@"threshold_version"]) if (metadata[key]) statusRun[key]=metadata[key];
        NSDictionary *config=[metadata[@"config"] isKindOfClass:NSDictionary.class] ? metadata[@"config"] : @{};
        if (config[@"scenario"]) statusRun[@"config"]=@{@"scenario":config[@"scenario"]};
        NSDictionary *effective=[metadata[@"effective_config"] isKindOfClass:NSDictionary.class] ? metadata[@"effective_config"] : @{};
        if (effective[@"sdk_initialized"]) statusRun[@"effective_config"]=@{@"sdk_initialized":effective[@"sdk_initialized"]};
        for (NSString *key in @[@"run_id",@"status",@"workload_status",@"measurement_status",@"delivery_status",@"verdict",@"threshold_version",@"upload_completion"])
            if (summary[key]) statusSummary[key]=summary[key];
        statusInputs[row[@"case_id"]]=@{@"run":statusRun,@"summary":statusSummary};
        NSMutableDictionary *strictEvidence=[statusInputs[row[@"case_id"]] mutableCopy];
        NSMutableDictionary *strictRun=[statusRun mutableCopy];
        for (NSString *key in @[@"run_id",@"baseline_run_id",@"baseline_case_id",@"matrix_case_id",
                                @"platform",@"native_platform",@"device",@"engine",@"creator_version",
                                @"scene_hash",@"build_type",@"cache_isolation",@"http_workload_id",@"isolation_evidence",@"process_boundary"])
            if (metadata[key]) strictRun[key]=metadata[key];
        NSDictionary *environment=[metadata[@"environment"] isKindOfClass:NSDictionary.class] ? metadata[@"environment"] : @{};
        NSMutableDictionary *strictEnvironment=[NSMutableDictionary new];
        for (NSString *key in @[@"thermal_state",@"low_power_mode"])
            if (environment[key]) strictEnvironment[key]=environment[key];
        strictRun[@"environment"]=strictEnvironment;
        NSMutableDictionary *strictConfig=[NSMutableDictionary new];
        for (NSString *key in @[@"scenario",@"rate_per_second",@"thread_count",@"enable_log",
                                @"enable_rum",@"enable_trace",@"duration_seconds"])
            if (config[key]) strictConfig[key]=config[key];
        strictRun[@"config"]=strictConfig;
        NSDictionary *requestedConfig=[metadata[@"requested_config"] isKindOfClass:NSDictionary.class] ? metadata[@"requested_config"] : @{};
        NSDictionary *measurementConfig=[requestedConfig[@"measurement"] isKindOfClass:NSDictionary.class] ? requestedConfig[@"measurement"] : @{};
        if (measurementConfig[@"sample_interval_ms"])
            strictRun[@"requested_config"]=@{@"measurement":@{@"sample_interval_ms":measurementConfig[@"sample_interval_ms"]}};
        strictEvidence[@"run"]=strictRun;
        if ([metadata[@"workload_definition"] isKindOfClass:NSDictionary.class])
            strictEvidence[@"workload_definition"]=metadata[@"workload_definition"];
        strictByCase[row[@"case_id"]]=strictEvidence;
        NSMutableDictionary *contractRun=[NSMutableDictionary new];
        for (NSString *key in @[@"platform",@"build_type",@"build_identity",@"sdk_version",@"device",@"environment",@"measurement_contract"])
            if (metadata[key]) contractRun[key]=metadata[key];
        NSDictionary *requested=[metadata[@"requested_config"] isKindOfClass:NSDictionary.class] ? metadata[@"requested_config"] : @{};
        if ([requested[@"workload"] isKindOfClass:NSDictionary.class])
            contractRun[@"requested_config"]=@{@"workload":requested[@"workload"]};
        contractByCase[row[@"case_id"]]=contractRun;
        NSDictionary *device=[metadata[@"device"] isKindOfClass:NSDictionary.class] ? metadata[@"device"] : @{};
        row[@"device_model"]=device[@"model"] ?: NSNull.null;
        row[@"os_version"]=device[@"os_version"] ?: NSNull.null;
        row[@"simulator"]=device[@"simulator"] ?: NSNull.null;
        row[@"build_type"]=metadata[@"build_type"] ?: NSNull.null;
        row[@"sdk_version"]=metadata[@"sdk_version"] ?: NSNull.null;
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
        NSUInteger completeEvents = 0, allCompleteEvents = 0; NSDictionary *lastStress = @{};
        NSMutableArray *resourceSamples = [NSMutableArray new];
        NSMutableArray *frameSamples = [NSMutableArray new];
        for (NSString *name in @[@"frame_samples.jsonl",@"stress.jsonl",@"resource_samples.jsonl",@"compatibility.jsonl",@"replay_samples.jsonl"]) {
            NSString *text = run ? [NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:name] encoding:NSUTF8StringEncoding error:nil] : nil;
            for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
                id sample = [NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
                if (![sample isKindOfClass:NSDictionary.class]) continue;
                if (sample[@"run_id"] && entry[@"run_id"] && ![sample[@"run_id"] isEqual:entry[@"run_id"]]) continue;
                if ([name isEqual:@"stress.jsonl"] && [sample[@"phase"] isEqual:@"complete"]) allCompleteEvents++;
                if ([name isEqual:@"resource_samples.jsonl"]) [resourceSamples addObject:sample];
                else if ([name isEqual:@"replay_samples.jsonl"]) [replay addObject:sample];
                else if ([name isEqual:@"compatibility.jsonl"]) [compatibility addObject:sample];
                else if ([name isEqual:@"frame_samples.jsonl"]) [frameSamples addObject:sample];
                else if ([name isEqual:@"stress.jsonl"] && [sample[@"phase"] isEqual:@"complete"] && [sample[@"scenario"] isEqual:entry[@"scenario"]]) { lastStress = sample; completeEvents++; }
            }
        }
        NSMutableArray *thermalSamples=[NSMutableArray new];
        for (NSDictionary *sample in resourceSamples) {
            if (([sample[@"phase"] isEqual:@"warmup"] || [sample[@"phase"] isEqual:@"measured"]) && sample[@"thermal_state"])
                [thermalSamples addObject:@{@"phase":sample[@"phase"],@"thermal_state":sample[@"thermal_state"]}];
        }
        strictEvidence[@"resource_samples"]=thermalSamples;
        NSError *frameError=nil;
        NSDictionary *frameSummary=[PerfReportCore frameTimings:@{row[@"case_id"]:frameSamples} error:&frameError][row[@"case_id"]];
        if (frameError) row[@"frame_analysis_error"]=frameError.localizedDescription;
        double frameCoverage=PerfReportNumber(frameSummary[@"foreground_duration_ms"])
            ? [frameSummary[@"foreground_duration_ms"] doubleValue] : 0;
        BOOL frameCovered=target > 0 && frameCoverage >= target*900;
        row[@"frame_count"]=frameSummary[@"frame_count"] ?: NSNull.null;
        row[@"frame_interval_count"]=frameSummary[@"frame_interval_count"] ?: NSNull.null;
        row[@"frame_coverage_ms"]=frameSummary[@"foreground_duration_ms"] ?: NSNull.null;
        row[@"frame_window_availability_reason"]=frameSummary[@"frame_window_availability_reason"] ?: NSNull.null;
        row[@"frame_time_quantile_method"]=frameSummary[@"frame_time_quantile_method"] ?: NSNull.null;
        id frameWindowReason=frameSummary[@"frame_window_availability_reason"];
        row[@"frame_time_availability_reason"]=frameError.localizedDescription ?:
            (frameWindowReason != NSNull.null ? frameWindowReason : nil) ?: (frameCovered
                ? (frameSummary[@"frame_time_availability_reason"] ?: NSNull.null) : @"Insufficient measured frame coverage");
        for (NSString *key in @[@"render_fps",@"frame_time_p95_ms",@"frame_time_p99_ms",@"slow_frame_ratio"])
            row[[key isEqual:@"render_fps"] ? @"fps" : key]=frameCovered && PerfReportNumber(frameSummary[key])
                ? frameSummary[key] : NSNull.null;
        samplesByCase[row[@"case_id"]] = PerfReportWindowTiming(resourceSamples, metadata[@"requested_config"][@"measurement"][@"sample_interval_ms"]);
        metrics = ReportResources(resourceSamples, metrics, metadata[@"requested_config"][@"measurement"][@"sample_interval_ms"]);
        NSMutableDictionary *cpuPeakEvidence = [NSMutableDictionary new];
        for (NSString *key in @[@"cpu_process_pct_total", @"cpu_process_pct_single_core"]) {
            NSMutableDictionary *evidence = [NSMutableDictionary new];
            for (NSString *field in @[@"raw_interval_max", @"peak_aggregation", @"peak_window_ms", @"peak_sample_count", @"peak_coverage_ms", @"peak_incomplete_duration_ms", @"peak_availability_reason"])
                evidence[field] = metrics[[NSString stringWithFormat:@"%@_%@", key, field]] ?: NSNull.null;
            cpuPeakEvidence[key] = evidence;
        }
        row[@"resource_peak_provenance"] = cpuPeakEvidence;
        for (NSString *key in @[@"disk_sdk_database_bytes", @"disk_sdk_event_cache_bytes"]) {
            id coverage = metrics[[key stringByAppendingString:@"_coverage_ms"]];
            BOOL covered = target > 0 && PerfReportNumber(coverage) && [coverage doubleValue] >= target*900;
            row[key] = covered ? metrics[[key stringByAppendingString:@"_avg"]] ?: NSNull.null : NSNull.null;
            row[[key stringByAppendingString:@"_max"]] = covered ? metrics[[key stringByAppendingString:@"_max"]] ?: NSNull.null : NSNull.null;
        }

        for (NSArray *mapping in @[@[@"cpu_pct",@"cpu_process_pct_total_avg"],@[@"cpu_peak",@"cpu_process_pct_total_max"],
                                   @[@"footprint_bytes",@"memory_phys_footprint_bytes_avg"],@[@"footprint_peak",@"memory_phys_footprint_bytes_max"],
                                   @[@"resident_bytes",@"memory_resident_bytes_avg"],@[@"resident_peak",@"memory_resident_bytes_max"],
                                   @[@"threads",@"thread_count_avg"],@[@"threads_peak",@"thread_count_max"],
                                   @[@"fds",@"fd_count_avg"],@[@"fds_peak",@"fd_count_max"],
                                   @[@"coverage_ms",@"cpu_process_pct_total_coverage_ms"]]) row[mapping[0]]=metrics[mapping[1]] ?: NSNull.null;
        for (NSString *key in diskKeys) row[key]=metrics[key] ?: NSNull.null;
        for (NSString *key in @[@"log_count",@"rum_action_count",@"rum_resource_count",@"rum_error_count",
                                @"http_success_count",@"http_failure_count",@"http_response_body_bytes",@"uploaded_count",@"sample_target_count",@"sample_attempted_count",@"sample_completed_count",@"sample_failed_count",@"sample_not_started_count",@"sample_backpressure_count",@"sample_inflight_count",@"sample_inflight_peak",@"max_inflight_samples",@"issued_rate_per_second",@"production_duration_ms"])
            row[key]=PerfReportNumber(lastStress[key]) ? lastStress[key] : NSNull.null;
        NSMutableArray *diagnosticEvents = [NSMutableArray new];
        NSString *diagnosticText = run ? [NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:@"sdk-diagnostics/events.jsonl"] encoding:NSUTF8StringEncoding error:nil] : nil;
        BOOL malformedDiagnostics = NO;
        for (NSString *line in [diagnosticText componentsSeparatedByString:@"\n"]) {
            if (!line.length) continue;
            id event = [NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
            if ([event isKindOfClass:NSDictionary.class]) [diagnosticEvents addObject:event];
            else malformedDiagnostics = YES;
        }
        NSDictionary *diagnosticExport = run ? ReadJSON([run URLByAppendingPathComponent:@"sdk_diagnostics.json"]) : @{};
        NSDictionary *uploaded = [PerfReportCore uploadedEvents:@{@"run":metadata,
            @"envelope":diagnosticExport, @"events":diagnosticEvents,
            @"legacy_count":lastStress[@"uploaded_count"] ?: NSNull.null,
            @"complete_case_count":@(allCompleteEvents), @"error":malformedDiagnostics ? @"Invalid diagnostic artifacts" : NSNull.null} error:nil];
        row[@"uploaded_events"] = uploaded ?: @{@"status":@"unavailable", @"reason":@"Shared report core unavailable"};
        row[@"uploaded_count"] = uploaded[@"value"] ?: NSNull.null;
        NSError *durationError=nil;
        NSDictionary *durationStats=[PerfReportCore durationStatistics:@{row[@"case_id"]:@{@"platform":@"ios",@"row":lastStress}}
            error:&durationError][row[@"case_id"]];
        if (durationError) row[@"duration_analysis_error"]=durationError.localizedDescription;
        for (NSString *prefix in @[@"sample_duration",@"sdk_api_duration",@"http_duration"]) {
            NSDictionary *stats=durationStats[prefix];
            for (NSString *q in @[@"p95",@"p99"]) {
                id value=stats[[q stringByAppendingString:@"_ns"]];
                row[[NSString stringWithFormat:@"%@_%@_ms",prefix,q]]=PerfReportNumber(value)
                    ? @([value doubleValue]/1e6) : NSNull.null;
            }
            for (NSString *suffix in @[@"scope",@"count",@"quantile_method",@"relative_error_bound",
                                     @"absolute_error_floor_ns",@"availability_reason"]) {
                row[[NSString stringWithFormat:@"%@_%@",prefix,suffix]]=stats[suffix] ?: NSNull.null;
            }
        }
        row[@"label"]=[NSString stringWithFormat:@"%@ · %@ · %@ sample/s",row[@"scenario"],row[@"tier"] ?: @"",row[@"rate"] ?: @"N/A"];
        row[@"memory_metric"]=@"Physical footprint";
        NSMutableDictionary *throughputEvent=[NSMutableDictionary new];
        for (NSString *key in @[@"sample_completed_count",@"value",@"sample_count",@"duration_ms",
                               @"load_basis",@"workload_budgets",@"planned_duration_ms",@"sample_target_count",@"workload_revision"])
            if (lastStress[key]) throughputEvent[key]=lastStress[key];
        NSError *throughputError=nil;
        NSDictionary *throughput=[PerfReportCore workloadThroughput:@{row[@"case_id"]:@{
            @"event":throughputEvent, @"target_rate_per_second":row[@"rate"] ?: NSNull.null}}
            error:&throughputError][row[@"case_id"]];
        row[@"actual_rate"]=throughput[@"actual_rate_per_second"] ?: NSNull.null;
        row[@"target_rate"]=throughput[@"target_rate_per_second"] ?: row[@"rate"] ?: NSNull.null;
        if ([lastStress[@"load_basis"] isEqual:@"scripted_budget_v1"]) {
            row[@"workload_budgets"]=lastStress[@"workload_budgets"] ?: @{};
            row[@"label"]=[NSString stringWithFormat:@"%@ · %@ · %@ step/s",row[@"scenario"],row[@"tier"] ?: @"",row[@"target_rate"]];
        }
        row[@"throughput_ratio"]=throughput[@"throughput_ratio"] ?: NSNull.null;
        row[@"throughput_count_source"]=throughput[@"count_source"] ?: NSNull.null;
        row[@"throughput_rate_availability_reason"]=throughput[@"rate_availability_reason"] ?: NSNull.null;
        row[@"throughput_ratio_availability_reason"]=throughput[@"ratio_availability_reason"] ?: NSNull.null;
        if (throughputError) row[@"throughput_analysis_error"]=throughputError.localizedDescription;
        row[@"http_failures"] = lastStress[@"http_failure_count"] ?: NSNull.null;
        row[@"scheduler"] = lastStress[@"scheduler"] ?: @"legacy_platform_specific";
        row[@"api_p95_ns"] = durationStats[@"sdk_api_duration"][@"p95_ns"] ?: NSNull.null;
        row[@"api_duration_scope"] = lastStress[@"sdk_api_duration_scope"] ?: @"legacy_ios_adapter_groups";
        NSMutableDictionary *validityEvent=[NSMutableDictionary new];
        for (NSString *key in @[@"duration_ms",@"value",@"sample_count",@"error_count",@"http_failure_count"])
            if (lastStress[key]) validityEvent[key]=lastStress[key];
        id compatibilityFailed=summary[@"compatibility_failed"];
        NSDictionary *validityInput=@{@"summary_status":summary[@"status"] ?: NSNull.null,
            @"workload_status":summary[@"workload_status"] ?: NSNull.null,
            @"target_duration_seconds":@(target), @"complete_event_count":@(completeEvents),
            @"compatibility_failed":@([compatibilityFailed respondsToSelector:@selector(boolValue)] && [compatibilityFailed boolValue]),
            @"event":validityEvent};
        NSError *validityError=nil;
        NSDictionary *validity=[PerfReportCore workloadValidity:@{row[@"case_id"]:validityInput}
            error:&validityError][row[@"case_id"]];
        row[@"quality_eligible"]=validity[@"eligible"] ?: @NO;
        row[@"quality_reasons"]=validity[@"reasons"] ?: @[@"Shared workload validity is unavailable"];
        if (validityError) row[@"quality_analysis_error"]=validityError.localizedDescription;
        NSMutableDictionary *statusEvidence=[statusInputs[row[@"case_id"]] mutableCopy];
        statusEvidence[@"workload_validity"]=@{@"reasons":row[@"quality_reasons"]};
        statusInputs[row[@"case_id"]]=statusEvidence;
        row[@"api_p99_ns"] = durationStats[@"sdk_api_duration"][@"p99_ns"] ?: NSNull.null;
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
    NSError *statusError=nil;
    NSDictionary *normalizedStatuses=[PerfReportCore statusDimensions:statusInputs error:&statusError];
    for (NSMutableDictionary *row in rows) {
        NSDictionary *dimensions=normalizedStatuses[row[@"case_id"]];
        if (!dimensions) row[@"status_analysis_error"]=statusError.localizedDescription ?: @"Shared status analysis unavailable";
        row[@"status_dimensions"]=dimensions ?: @{};
        for (NSString *key in @[@"execution",@"measurement",@"delivery",@"verdict"])
            row[[@"normalized_" stringByAppendingString:key]]=dimensions[key] ?: NSNull.null;
    }
    NSMutableDictionary *contractPairs=[NSMutableDictionary new];
    NSMutableDictionary *strictPairs=[NSMutableDictionary new];
    for (NSDictionary *row in rows) {
        NSString *baselineID=[row[@"baseline_case_id"] isKindOfClass:NSString.class] ? row[@"baseline_case_id"] : nil;
        if (baselineID && contractByCase[baselineID]) {
            contractPairs[row[@"case_id"]]=@{@"current":contractByCase[row[@"case_id"]],@"reference":contractByCase[baselineID]};
            strictPairs[row[@"case_id"]]=@{@"kind":@"sdk_total",@"current":strictByCase[row[@"case_id"]],@"reference":strictByCase[baselineID]};
        }
    }
    NSError *contractError=nil;
    NSDictionary *contractResults=contractPairs.count ? [PerfReportCore contractPairReasons:contractPairs error:&contractError] : @{};
    NSError *strictError=nil;
    NSDictionary *strictResults=strictPairs.count ? [PerfReportCore strictPairPrerequisites:strictPairs error:&strictError] : @{};
    NSError *identityError=nil;
    NSDictionary *identityResults=strictPairs.count ? [PerfReportCore pairIdentityReasons:strictPairs error:&identityError] : @{};
    NSError *workloadError=nil;
    NSDictionary *workloadResults=strictPairs.count ? [PerfReportCore pairWorkloadReasons:strictPairs error:&workloadError] : @{};
    NSError *contextError=nil;
    NSDictionary *contextResults=strictPairs.count ? [PerfReportCore pairContextReasons:strictPairs error:&contextError] : @{};
    for (NSMutableDictionary *row in rows) {
        NSDictionary *base = [row[@"baseline_case_id"] isKindOfClass:NSString.class] ? byCase[row[@"baseline_case_id"]] : nil;
        NSMutableArray *strictReasons=[NSMutableArray new];
        if (!base) [strictReasons addObject:@"Linked baseline case is unavailable"];
        else if (contractError) [strictReasons addObject:@"Shared contract pair analysis unavailable"];
        else [strictReasons addObjectsFromArray:contractResults[row[@"case_id"]][@"reasons"] ?: @[]];
        if (base && strictError) [strictReasons addObject:@"Shared strict pair prerequisites unavailable"];
        else if (base) [strictReasons addObjectsFromArray:strictResults[row[@"case_id"]][@"reasons"] ?: @[]];
        if (base && identityError) [strictReasons addObject:@"Shared pair identity analysis unavailable"];
        else if (base) [strictReasons addObjectsFromArray:identityResults[row[@"case_id"]][@"reasons"] ?: @[]];
        if (base && workloadError) [strictReasons addObject:@"Shared pair workload analysis unavailable"];
        else if (base) {
            NSDictionary *workload=workloadResults[row[@"case_id"]];
            [strictReasons addObjectsFromArray:workload[@"reasons"] ?: @[]];
            [strictReasons addObjectsFromArray:workload[@"strict_reasons"] ?: @[]];
        }
        if (base && contextError) [strictReasons addObject:@"Shared pair context analysis unavailable"];
        else if (base) [strictReasons addObjectsFromArray:contextResults[row[@"case_id"]][@"reasons"] ?: @[]];
        [strictReasons addObject:@"Same-process comparison does not establish independent isolation"];
        row[@"strict_pair_eligible"]=@NO;
        row[@"strict_pair_reasons"]=strictReasons;
        row[@"strict_pair_reason_text"]=[strictReasons componentsJoinedByString:@" | "];
        NSMutableArray *pairReasons=[NSMutableArray new];
        if (!base) [pairReasons addObject:@"Linked baseline case is unavailable"];
        if (![row[@"quality_eligible"] boolValue]) [pairReasons addObject:@"Current case is not quality eligible"];
        if (base && ![base[@"quality_eligible"] boolValue]) [pairReasons addObject:@"Baseline case is not quality eligible"];
        if (base && ![row[@"rate"] isEqual:base[@"rate"]]) [pairReasons addObject:@"Target rates differ"];
        if (base && ![row[@"scheduler"] isEqual:base[@"scheduler"]]) [pairReasons addObject:@"Schedulers differ"];
        if (base && contextError) [pairReasons addObject:@"Shared pair context analysis unavailable"];
        else if (base) [pairReasons addObjectsFromArray:contextResults[row[@"case_id"]][@"thermal_reasons"] ?: @[]];
        BOOL paired = pairReasons.count == 0;
        row[@"pair_eligible"] = @(paired); row[@"pair_reasons"] = pairReasons;
        NSArray *deltaKeys=@[@"cpu_pct",@"cpu_total_pct",@"footprint_bytes",@"thread_peak",@"fd_peak",@"fps"];
        NSMutableDictionary *pairInputs=[NSMutableDictionary new];
        for (NSString *key in deltaKeys) pairInputs[key]=@{@"current":row[key] ?: NSNull.null,
                                                           @"reference":base[key] ?: NSNull.null};
        NSError *pairError=nil;
        NSDictionary *deltas=paired ? [PerfReportCore pairedDeltas:pairInputs error:&pairError] : nil;
        if (pairError) row[@"pair_analysis_error"]=pairError.localizedDescription;
        row[@"pair_calculation_status"]=paired ? (deltas ? @"computed" : @"unavailable") : @"ineligible";
        for (NSString *key in deltaKeys) {
            row[[@"delta_" stringByAppendingString:key]]=deltas[key][@"absolute"] ?: NSNull.null;
            row[[[@"delta_" stringByAppendingString:key] stringByAppendingString:@"_relative_pct"]]=deltas[key][@"relative_pct"] ?: NSNull.null;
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
        @"disk_sdk_event_cache_bytes",@"disk_sdk_event_cache_bytes_max",@"disk_sdk_database_bytes",@"disk_sdk_database_bytes_max",
        @"threads",@"threads_peak",@"fds",@"fds_peak",@"fps",@"frame_time_p95_ms",@"frame_time_p99_ms",
        @"slow_frame_ratio",@"frame_interval_count",@"frame_count",@"frame_coverage_ms",
        @"target_rate",@"actual_rate",@"throughput_ratio",@"samples",@"coverage_ms",
        @"delta_cpu_pct",@"delta_footprint_bytes",@"delta_fps",@"log_count",@"rum_action_count",@"rum_resource_count",@"rum_error_count",
        @"http_success_count",@"http_failure_count",@"http_response_body_bytes",@"uploaded_count",@"sample_target_count",@"sample_attempted_count",@"sample_completed_count",@"sample_failed_count",@"sample_not_started_count",@"sample_backpressure_count",@"sample_inflight_count",@"sample_inflight_peak",@"max_inflight_samples",@"issued_rate_per_second",@"production_duration_ms"] mutableCopy];
    [metricKeys addObjectsFromArray:@[@"cpu_single_pct",@"cpu_total_pct",@"cpu_total_pct_peak",@"footprint_peak_bytes",@"thread_peak",@"fd_peak",@"network_rate_avg",@"network_rate_peak",@"api_p95_ns",@"api_p99_ns",@"delta_cpu_total_pct",@"delta_thread_peak",@"delta_fd_peak"]];
    [metricKeys addObjectsFromArray:diskKeys];
    for (NSString *prefix in @[@"sample_duration",@"sdk_api_duration",@"http_duration"]) for (NSString *q in @[@"p95",@"p99"])
        [metricKeys addObject:[NSString stringWithFormat:@"%@_%@_ms",prefix,q]];
    for (NSString *key in bucketOrder) {
        NSArray *members=buckets[key]; NSDictionary *first=members.firstObject;
        NSMutableDictionary *group=[@{@"scenario":first[@"scenario"],@"tier":first[@"tier"] ?: @"",
            @"label":first[@"label"],@"rate":first[@"target_rate"] ?: first[@"rate"] ?: NSNull.null,@"completed_runs":@(members.count),@"memory_metric":@"Physical footprint"} mutableCopy];
        NSMutableDictionary *series=[NSMutableDictionary new];
        for (NSString *metric in metricKeys) {
            NSMutableArray *values=[NSMutableArray new];
            for (NSDictionary *row in members) if (PerfReportNumber(row[metric])) [values addObject:row[metric]];
            series[metric]=values;
        }
        NSError *analysisError=nil;
        NSDictionary *statistics=[PerfReportCore repeatedMetrics:series error:&analysisError];
        if (analysisError) group[@"analysis_error"]=analysisError.localizedDescription;
        group[@"analysis_core"]=statistics ? @"report_core.js:v1" : @"unavailable";
        if (!statistics) {
            NSMutableDictionary *missing=[NSMutableDictionary new];
            for (NSString *metric in metricKeys) missing[metric]=@{@"median":NSNull.null,@"min":NSNull.null,@"max":NSNull.null,@"count":@0};
            statistics=missing;
        }
        for (NSString *metric in metricKeys) group[metric]=statistics[metric][@"median"];
        NSMutableSet *uploadReasons = [NSMutableSet new];
        BOOL uploadsNotRequired = YES;
        for (NSDictionary *member in members) {
            NSDictionary *evidence = member[@"uploaded_events"];
            uploadsNotRequired = uploadsNotRequired && [evidence[@"status"] isEqual:@"not_required"];
            if ([evidence[@"reason"] isKindOfClass:NSString.class]) [uploadReasons addObject:evidence[@"reason"]];
        }
        group[@"uploaded_value"] = uploadsNotRequired ? @"Not applicable" :
            PerfReportNumber(group[@"uploaded_count"]) ? [NSString stringWithFormat:@"%.3f", [group[@"uploaded_count"] doubleValue]] : @"N/A";
        group[@"uploaded_reason"] = uploadReasons.count ? [[[uploadReasons allObjects] sortedArrayUsingSelector:@selector(compare:)] componentsJoinedByString:@"; "] : @"Serial batch and successful request evidence";
        // Main chart aliases use the median of per-run peaks; statistics retains the range.
        group[@"statistics"]=statistics; [groups addObject:group];
    }
    BOOL analysisReady=YES;
    if (statusError) analysisReady=NO;
    if (contractError) analysisReady=NO;
    if (strictError) analysisReady=NO;
    if (identityError) analysisReady=NO;
    if (workloadError) analysisReady=NO;
    if (contextError) analysisReady=NO;
    for (NSDictionary *group in groups) if (group[@"analysis_error"]) analysisReady=NO;
    for (NSDictionary *row in rows) if (row[@"pair_analysis_error"]) analysisReady=NO;
    for (NSDictionary *row in rows) if (row[@"frame_analysis_error"]) analysisReady=NO;
    for (NSDictionary *row in rows) if (row[@"duration_analysis_error"]) analysisReady=NO;
    NSMutableDictionary *parentCases=[NSMutableDictionary new];
    for (NSDictionary *row in rows) if ([row[@"case_id"] isKindOfClass:NSString.class])
        parentCases[row[@"case_id"]]=row[@"status_dimensions"] ?: @{};
    NSError *reportError=nil;
    NSDictionary *reportStatus=[PerfReportCore reportStatus:@{@"cases":parentCases,@"planned_count":@(rows.count),
        @"excluded_count":@0,@"analysis_ready":@(analysisReady),@"comparison_eligible":@NO}
        error:&reportError];
    if (reportError) analysisReady=NO;
    NSDictionary *result = @{@"schema_version":@1,@"run_id":directory.lastPathComponent,@"status":overall[@"status"] ?: @"interrupted",@"analysis_status":analysisReady ? @"computed" : @"unavailable",@"report_status":reportStatus ?: @{},@"measurement_contract_version":@1,@"cpu_denominator":@"cpu_core_count",@"comparison_kind":@"exploratory_same_process",@"aggregation":@"median_of_completed_runs; deltas_are_medians_of_matched_pair_differences",@"performance_eligible":@NO,@"isolation":@"same_process_preserved",@"groups":groups,@"cases":rows,@"configuration":runInfo[@"requested_config"] ?: @{}};
    NSData *json = [NSJSONSerialization dataWithJSONObject:result options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:error];
    if (!json || ![json writeToURL:[directory URLByAppendingPathComponent:@"comparison_summary.json"] options:NSDataWritingAtomic error:error]) return NO;
    NSURL *chartsURL = [NSBundle.mainBundle URLForResource:@"ios_report_charts" withExtension:@"json"];
    NSDictionary *charts = chartsURL ? ReadJSON(chartsURL) : @{};
    if (!charts.count) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfComparison" code:3 userInfo:@{NSLocalizedDescriptionKey:@"Report chart definitions are missing. Regenerate and rebuild the app project."}];
        return NO;
    }
    NSMutableString *summarySection=[NSMutableString stringWithString:@"<h1>SDK Performance Report</h1>"];
    NSMutableString *environmentSection=[NSMutableString new], *casesSection=[NSMutableString new];
    NSMutableString *performanceSection=[NSMutableString new], *comparisonsSection=[NSMutableString new];
    NSMutableString *specializedSection=[NSMutableString new], *correctnessSection=[NSMutableString new], *evidenceSection=[NSMutableString new];
    NSMutableString *body=summarySection;
    if ([runInfo[@"evidence_kind"] isEqual:@"synthetic_report_fixture"])
        [body appendString:@"<p class='notice'>Synthetic report fixtures only. These values are not device measurements.</p>"];
    [body appendFormat:@"<p data-no-i18n>%@ · %@</p>",Escape(directory.lastPathComponent),Escape(result[@"status"])];
    [body appendString:@"<div class='data-note'><p>Same-process comparison · Not G1 acceptance</p><p>Same-process differences are exploratory. SDK caches are preserved; they do not establish isolated SDK overhead.</p></div>"];
    [body appendString:@"<p class='data-note'>Completed workloads with pending delivery contribute to exploratory statistics. Delivery remains pending; these observations do not establish complete upload or strict isolation.</p>"];
    if (!analysisReady) [body appendString:@"<p class='notice'>Some comparison statistics are unavailable because the shared report core failed. See comparison_summary.json for affected cases and groups.</p>"];
    [body appendFormat:@"<div class='metric-grid'><div class='metric-card'><div class='metric-label'>Runs</div><div class='metric-value'>%lu</div></div><div class='metric-card'><div class='metric-label'>Configurations</div><div class='metric-value'>%lu</div></div><div class='metric-card'><div class='metric-label'>Run status</div><div class='metric-value'><span>%@</span></div></div></div>",(unsigned long)rows.count,(unsigned long)groups.count,Escape(result[@"status"])];
    [body appendString:PerfReportAssessment(reportStatus ?: @{}, @"#section-evidence")];
    [body appendString:@"<h3>Per-case normalized status</h3>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"normalized_execution",@"Execution"],@[@"normalized_measurement",@"Measurement"],@[@"normalized_delivery",@"Delivery"],@[@"normalized_verdict",@"Verdict"]])];
    body=environmentSection;
    [body appendString:@"<p class='muted'>Per-case recorded device and build fields. Missing fields in older exports remain N/A.</p>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"device_model",@"Device"],@[@"os_version",@"OS"],@[@"simulator",@"Simulator"],@[@"build_type",@"Build"],@[@"sdk_version",@"GuanceSDK"]])];
    body=casesSection;
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"scenario",@"Scenario"],@[@"rate",@"Target sample/s",@1],@[@"baseline_case_id",@"Linked baseline"],@[@"status",@"Recorded status"]])];
    id requestedConfig=runInfo[@"requested_config"];
    NSData *requestedJSON=requestedConfig && [NSJSONSerialization isValidJSONObject:requestedConfig]
        ? [NSJSONSerialization dataWithJSONObject:requestedConfig options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:nil] : nil;
    NSString *requestedText=requestedJSON ? [[NSString alloc] initWithData:requestedJSON encoding:NSUTF8StringEncoding] : @"N/A";
    [body appendFormat:@"<details><summary>Requested configuration</summary><pre>%@</pre></details>",Escape(requestedText)];
    body=comparisonsSection;
    [body appendString:@"<h3>Comparison summary</h3><p class='muted'>Repeated medians with min–max and valid run count. Same-process paired differences remain exploratory.</p>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"completed_runs",@"Runs",@1],
        @[@"target_rate",@"Target step/s",@1],@[@"actual_rate",@"Actual step/s",@1],@[@"throughput_ratio",@"Completion %",@.01],
        @[@"cpu_pct",@"CPU mean % / all cores",@1],@[@"cpu_peak",@"CPU peak % / all cores",@1],
        @[@"memory_metric",@"Memory metric"],@[@"footprint_bytes",@"Memory mean MiB",@1048576],@[@"footprint_peak",@"Memory peak MiB",@1048576],
        @[@"threads",@"Threads mean",@1],@[@"threads_peak",@"Threads peak",@1],@[@"fds",@"FD mean",@1],@[@"fds_peak",@"FD peak",@1]])];
    body=performanceSection;
    [body appendString:@"<h3>Per-run throughput provenance</h3><p class='muted'>Completed sample count is the numerator when recorded. Older runs use attempted workload counts with that limitation shown below.</p>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"throughput_count_source",@"Count source"],
        @[@"throughput_rate_availability_reason",@"Rate availability"],@[@"throughput_ratio_availability_reason",@"Ratio availability"]])];
    NSMutableArray *budgetRows=[NSMutableArray new];
    NSArray *budgetKeys=@[@"steps",@"logs",@"actions",@"views",@"scrolls",@"http",@"images"];
    for (NSDictionary *entry in rows) if (entry[@"workload_budgets"][@"errors"]) { budgetKeys=[budgetKeys arrayByAddingObject:@"errors"]; break; }
    for (NSDictionary *row in rows) if (row[@"workload_budgets"]) {
        NSMutableDictionary *budget=[@{@"case_id":row[@"case_id"]} mutableCopy];
        for (NSString *key in budgetKeys) {
            NSDictionary *fact=row[@"workload_budgets"][key];
            budget[key]=fact[@"completed"] && fact[@"planned"] ? [NSString stringWithFormat:@"%@ / %@",fact[@"completed"],fact[@"planned"]] : @"N/A";
        }
        [budgetRows addObject:budget];
    }
    if (budgetRows.count) {
        [body appendString:@"<h3>Scripted inputs: completed / planned</h3><p class='muted'>Completion is bounded by every input budget, including decoded and displayed images.</p>"];
        NSMutableArray *columns=[@[@[@"case_id",@"Case"]] mutableCopy];
        for (NSString *key in budgetKeys) [columns addObject:@[key,key.capitalizedString]];
        [body appendString:PerfReportTable(budgetRows,columns)];
    }
    [body appendString:@"<h3>Workload and timing</h3><p class='muted'>Compare only matching scopes and quantile methods; missing timings are N/A.</p>"];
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
    [body appendString:PerfReportBars(@"Stress Throughput: Target vs Actual",groups,@[@[@"target_rate",@"Target step/s",@1],@[@"actual_rate",@"Actual step/s",@1]],@"/s")];
    [body appendString:PerfReportBars(@"Stress Completion Ratio",groups,@[@[@"throughput_ratio",@"Actual / target %",@.01]],@"%")];
    NSArray *titles=@[@"Sample Tail Duration (including HTTP)",@"SDK Call Group Tail Duration",@"HTTP Tail Duration"];
    for (NSUInteger i=0;i<timings.count;i++) {
        NSString *prefix=timings[i][0];
        [body appendString:PerfReportBars(titles[i],groups,@[@[[prefix stringByAppendingString:@"_p95_ms"],@"P95 ms",@1],@[[prefix stringByAppendingString:@"_p99_ms"],@"P99 ms",@1]],@" ms")];
    }
    [body appendString:PerfReportBars(@"SDK Generated Calls",groups,events,@" calls")];
    [body appendString:@"</div>"];
    body=specializedSection;
    [body appendString:@"<h3>Measurement definitions</h3>"];
    NSMutableArray *definitions=[NSMutableArray new];
    for (NSDictionary *row in rows) for (NSArray *timing in timings) {
        NSString *prefix=timing[0];
        [definitions addObject:@{@"label":row[@"label"],@"timing":timing[1],@"scope":row[[prefix stringByAppendingString:@"_scope"]] ?: NSNull.null,
            @"count":row[[prefix stringByAppendingString:@"_count"]] ?: NSNull.null,@"method":row[[prefix stringByAppendingString:@"_quantile_method"]] ?: NSNull.null,
            @"error":row[[prefix stringByAppendingString:@"_relative_error_bound"]] ?: NSNull.null,
            @"floor":row[[prefix stringByAppendingString:@"_absolute_error_floor_ns"]] ?: NSNull.null,
            @"availability":row[[prefix stringByAppendingString:@"_availability_reason"]] ?: NSNull.null}];
    }
    [body appendString:PerfReportTable(definitions,@[@[@"label",@"Scenario / load"],@[@"timing",@"Timing"],@[@"scope",@"Scope"],@[@"count",@"Count",@1],@[@"method",@"Quantile method"],@[@"error",@"Relative error bound",@1],@[@"floor",@"Absolute error floor ns",@1],@[@"availability",@"Availability"]])];
    body=comparisonsSection;
    [body appendString:@"<h3>Exploratory same-process differences</h3>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"delta_cpu_pct",@"Δ CPU pp",@1],@[@"delta_footprint_bytes",@"Δ MiB",@1048576],@[@"delta_fps",@"Δ FPS",@1]])];
    [body appendString:@"<h3>Strict pair eligibility</h3><p class='muted'>App pairs are exploratory. Shared contract, status, workload and identity checks expose missing or mismatched evidence; no same-process App pair is accepted as an independent performance comparison.</p>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"baseline_case_id",@"Linked baseline"],@[@"strict_pair_reason_text",@"Strict ineligibility reasons"]])];
    body=performanceSection;
    [body appendString:@"<h3>Scenario Comparison</h3><p class='muted'>Main charts use the light-load baseline; medium-load controls remain in the tables and paired deltas. Peak bars show the highest measured peak; tables retain repeated-run medians and ranges.</p>"];
    [body appendString:[PerfReport scenarioCharts:@"resources" result:result charts:charts]];
    body=comparisonsSection;
    [body appendString:[PerfReport scenarioCharts:@"overhead" result:result charts:charts]];
    body=performanceSection;
    [body appendString:@"<h3>Aligned measured phases</h3><p class='muted'>One panel per repetition. Warmup, cooldown and gaps are omitted; curves break at each run boundary.</p>"];
    [body appendString:[PerfReport alignedTimelines:result directory:directory charts:charts]];
    [body appendString:@"<h3>Disk Evidence</h3><p class='muted'>First/last measured observations. Run directory growth is not SDK cache size or bytes written.</p>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"disk_run_dir_bytes_start",@"Run directory start",@"storage_bytes"],@[@"disk_run_dir_bytes_end",@"Run directory end",@"storage_bytes"],@[@"disk_run_dir_bytes_growth",@"Run directory growth",@"storage_bytes"],@[@"disk_usable_bytes_min",@"Minimum free disk",@"storage_bytes"],@[@"disk_sample_count",@"Disk samples",@1],@[@"disk_observation_span_ms",@"Observed span ms",@1]])];
    [body appendString:@"<h3>Network and Availability</h3><p class='muted'>Workload HTTP and SDK uploads have different scopes. Upload request counts are separate from event counts.</p>"];
    NSString *uploadTitle = @"SDK uploaded events (Log + RUM, whole session)";
    for (NSDictionary *row in rows) if ([row[@"uploaded_events"][@"status"] isEqual:@"legacy"]) uploadTitle = @"SDK uploaded events";
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"http_success_count",@"HTTP successes",@1],@[@"http_failure_count",@"HTTP failures",@1],@[@"http_response_body_bytes",@"HTTP response body",@"storage_bytes"],@[@"uploaded_value",uploadTitle],@[@"uploaded_reason",@"Upload count evidence"]])];
    [body appendString:@"<p class='muted'>Reconstructed SDK uploaded events count Log + RUM records in successful requests across the whole diagnostic session (including warmup and drain), not just measured work or unique generated events. Replay is excluded. Ambiguous batches remain unavailable. Historical recorded counts retain their unverified scope. HTTP counts and body bytes cover measured workload requests only.</p><h3>Time Series</h3><p class='muted'>Measured phase only. Each run uses its own elapsed clock; curves are not joined across runs. CPU curves use complete sampling windows. Network-rate legends show duration-weighted measured means; multi-run series use labels only.</p>"];
    for (NSDictionary *row in rows) {
        [body appendFormat:@"<details><summary data-no-i18n>%@ · %@</summary><div class='chart-grid'>",Escape(row[@"case_id"]),Escape(row[@"label"])];
        for (NSArray *plot in @[@[@"cpu_process_pct_total",@"CPU % / all active cores",@1],@[@"memory_phys_footprint_bytes",@"Physical footprint",@1048576],@[@"thread_count",@"Threads",@1],@[@"disk_run_dir_bytes",@"Run directory size",@1048576],@[@"disk_usable_bytes",@"Free disk space",@1048576]])
            [body appendString:PerfReportTrend(plot[1],samplesByCase[row[@"case_id"]],plot[0],[plot[2] doubleValue])];
        [body appendString:@"</div></details>"];
    }
    [body appendString:@"<h3>Frame Timing</h3>"];
    [body appendString:PerfReportTable(groups,@[@[@"label",@"Scenario / load"],@[@"fps",@"Render FPS",@1],
        @[@"delta_fps",@"Δ FPS",@1],@[@"frame_time_p95_ms",@"Frame P95 ms",@1],
        @[@"frame_time_p99_ms",@"Frame P99 ms",@1],@[@"slow_frame_ratio",@"Slow frame ratio %",@100]])];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"frame_count",@"Frame count",@1],
        @[@"frame_interval_count",@"Frame interval count",@1],@[@"frame_coverage_ms",@"Frame coverage ms",@1],
        @[@"frame_time_quantile_method",@"Quantile method"],
        @[@"frame_time_availability_reason",@"Availability"]])];
    [body appendString:@"<p class='muted'>FPS measures CADisplayLink callbacks, not GPU presentation or Replay saved frames.</p>"];
    body=specializedSection;
    [body appendString:@"<h3>Replay Evidence</h3>"];
    [body appendString:PerfReportTable(replay,@[@[@"run_id",@"Run ID"],@[@"phase",@"Phase"],@[@"image_saved_count",@"Saved images",@1],@[@"observed_saved_fps",@"Replay observed FPS",@1],@[@"image_payload_bytes",@"Image payload MiB",@1048576]])];
    [body appendString:@"<p class='muted'>N/A: Replay counters are unavailable unless explicitly recorded; configured FPS is not observed FPS.</p>"];
    body=correctnessSection;
    [body appendString:@"<p class='muted'>Normalized statuses retain conservative inferences and downgrade unsupported delivery claims. Raw status fields and source reasons remain in comparison_summary.json. SDK delivery is not inferred from completed workload or HTTP success.</p>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"normalized_execution",@"Execution"],@[@"normalized_measurement",@"Measurement"],@[@"normalized_delivery",@"Delivery"],@[@"normalized_verdict",@"Verdict"],@[@"http_failures",@"HTTP failures",@1]])];
    [body appendString:@"<h3>Compatibility</h3>"];
    [body appendString:PerfReportTable(compatibility,@[@[@"run_id",@"Run ID"],@[@"case_id",@"Case"],@[@"status",@"Status"],@[@"reason",@"Evidence / limitation"]])];
    body=evidenceSection;
    [body appendString:@"<details><summary>All cases</summary>"];
    [body appendString:PerfReportTable(rows,@[@[@"case_id",@"Case"],@[@"status",@"Status"],@[@"rate",@"Target sample/s",@1],@[@"samples",@"Samples",@1],@[@"coverage_ms",@"Coverage ms",@1],@[@"http_failures",@"HTTP failures",@1],@[@"api_p95_ns",@"SDK call groups p95 ms",@1000000],@[@"run_id",@"Run ID"]])];
    [body appendString:@"</details><details><summary>Summary JSON</summary><pre>"];
    [body appendString:Escape([[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding])];
    [body appendString:@"</pre></details><p>Single-run duration-weighted means and observed peaks; measured phase only. Same-process differences are exploratory. SDK caches are preserved.</p>"];
    NSString *sections=[PerfReportSections renderGroups:@{@"summary":summarySection,@"environment":environmentSection,
        @"cases":casesSection,@"performance":performanceSection,@"comparisons":comparisonsSection,
        @"specialized":specializedSection,@"correctness":correctnessSection,@"evidence":evidenceSection} error:error];
    if (!sections) return NO;
    body=[sections mutableCopy];
    NSString *language=[NSLocale.preferredLanguages.firstObject hasPrefix:@"zh"] ? @"zh" : @"en";
    NSString *html=PerfReportDocument(body,language,error);
    return html && [html writeToURL:[directory URLByAppendingPathComponent:@"report.html"] atomically:YES encoding:NSUTF8StringEncoding error:error];
}
@end
