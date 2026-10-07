#import "PerfMetrics.h"
#import "PerfSystemMetrics.h"
#import "PerfReportCore.h"
#import <mach/mach.h>
#import <sys/resource.h>

@interface PerfMetrics ()
@property RunStore *store;
@property NSString *scenario;
@property NSTimer *timer;
@property CADisplayLink *displayLink;
@property double interval, started, previous, previousCPU, previousFrame;
@property NSMutableArray<NSNumber *> *frameTimes;
@property NSMutableArray<NSDictionary *> *measuredSamples;
@property NSUInteger frameCount;
@property NSDictionary *previousInterfaces, *previousHTTP;
@end
@implementation PerfMetrics
- (instancetype)initWithStore:(RunStore *)store scenario:(NSString *)scenario interval:(double)interval {
    if ((self = [super init])) { _store = store; _scenario = scenario; _interval = interval; _phase = @"warmup"; _frameTimes = [NSMutableArray new]; _measuredSamples = [NSMutableArray new]; }
    return self;
}
- (double)cpuSeconds {
    return PerfSystemMetrics.processCPUSeconds;
}
- (void)start {
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(resetFrameBoundary:)
        name:UIApplicationWillResignActiveNotification object:nil];
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(resetFrameBoundary:)
        name:UIApplicationDidBecomeActiveNotification object:nil];
    self.started = self.previous = PerfNow(); self.previousCPU = self.cpuSeconds;
    self.previousInterfaces = [PerfSystemMetrics networkInterfaces];
    self.previousHTTP = [self.httpMetrics snapshotForPhase:self.phase];
    self.displayLink = [CADisplayLink displayLinkWithTarget:self selector:@selector(frame:)];
    self.displayLink.preferredFramesPerSecond = 60;
    [self.displayLink addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
    self.timer = [NSTimer timerWithTimeInterval:self.interval target:self selector:@selector(sample) userInfo:nil repeats:YES];
    [NSRunLoop.mainRunLoop addTimer:self.timer forMode:NSRunLoopCommonModes];
}
- (void)setPhase:(NSString *)phase {
    if (_timer) [self sample];
    _phase = [phase copy]; self.previousFrame = 0;
    self.previousHTTP = [self.httpMetrics snapshotForPhase:phase];
    self.previous = PerfNow(); self.previousCPU = self.cpuSeconds;
}
- (void)frame:(CADisplayLink *)link {
    if (UIApplication.sharedApplication.applicationState != UIApplicationStateActive) { self.previousFrame = 0; return; }
    if (self.previousFrame > 0) { [self.frameTimes addObject:@((link.timestamp - self.previousFrame) * 1000)]; self.frameCount++; }
    self.previousFrame = link.timestamp;
}
- (void)resetFrameBoundary:(NSNotification *)notification { self.previousFrame = 0; }
- (void)dealloc { [NSNotificationCenter.defaultCenter removeObserver:self]; }
- (void)sample {
    double now = PerfNow(), seconds = now - self.previous, cpu = self.cpuSeconds;
    if (seconds <= 0) return;
    NSInteger cores = NSProcessInfo.processInfo.activeProcessorCount;
    id cpuPct = cpu >= self.previousCPU && self.previousCPU >= 0 ? @((cpu - self.previousCPU) / seconds * 100) : NSNull.null;
    NSDictionary *process = PerfSystemMetrics.processSnapshot;
    NSDictionary *disk = [NSFileManager.defaultManager attributesOfFileSystemForPath:self.store.directory.path error:nil];
    id fdCount = process[@"fd_count"];
    NSDictionary *interfaces = [PerfSystemMetrics networkInterfaces];
    NSDictionary *http = [self.httpMetrics snapshotForPhase:self.phase];
    id dbBytes = process[@"disk_sdk_database_bytes"];
    NSDictionary *unavailable = @{@"status":@"unavailable", @"source":@"ios_public_api", @"reason":@"No per-process byte counter collected; HTTP workload bytes are separate"};
    NSMutableDictionary *row = [@{@"run_id":self.store.runID, @"scenario":self.scenario, @"phase":self.phase,
        @"measurement_contract_version":@1, @"time_ms":PerfWallTime(), @"elapsed_ms":@((now-self.started)*1000), @"sample_interval_ms":@(seconds*1000),
        @"cpu_core_count":@(cores), @"cpu_peak_window_ms":@(self.interval*1000), @"cpu_process_pct_single_core":cpuPct,
        @"cpu_process_pct_total":cpuPct == NSNull.null ? NSNull.null : @([cpuPct doubleValue]/MAX(1, cores)),
        @"memory_phys_footprint_bytes":process[@"memory_phys_footprint_bytes"],
        @"memory_resident_bytes":process[@"memory_resident_bytes"],
        @"thread_count":process[@"thread_count"],
        @"fd_count":fdCount, @"disk_sdk_database_bytes":dbBytes,
        @"disk_sdk_event_cache_bytes":process[@"disk_sdk_event_cache_bytes"],
        @"sdk_event_cache_files":process[@"sdk_event_cache_files"],
        @"disk_run_dir_bytes":@(self.store.sizeBytes), @"disk_usable_bytes":disk[NSFileSystemFreeSize] ?: NSNull.null,
        @"network_process_rx_bytes":NSNull.null, @"network_process_tx_bytes":NSNull.null,
        @"thermal_state":@(NSProcessInfo.processInfo.thermalState), @"low_power_mode":@(NSProcessInfo.processInfo.lowPowerModeEnabled),
        @"metric_availability":@{@"network_process_rx_bytes":unavailable, @"network_process_tx_bytes":unavailable}
    } mutableCopy];
    [row addEntriesFromDictionary:[PerfSystemMetrics networkRates:interfaces previous:self.previousInterfaces seconds:seconds]];
    row[@"network_device_interfaces"] = interfaces ?: @{};
    BOOL httpValid = http && self.previousHTTP && [http[@"tasks"] integerValue] == [http[@"completed_tasks"] integerValue] &&
        [self.previousHTTP[@"tasks"] integerValue] == [self.previousHTTP[@"completed_tasks"] integerValue] &&
        [http[@"missing_tasks"] integerValue] == [self.previousHTTP[@"missing_tasks"] integerValue];
    for (NSString *direction in @[@"rx", @"tx"]) {
        row[[NSString stringWithFormat:@"network_workload_%@_bytes", direction]] = http ? http[direction] : NSNull.null;
        row[[NSString stringWithFormat:@"network_workload_%@_bytes_per_sec", direction]] = httpValid ? @(([http[direction] doubleValue]-[self.previousHTTP[direction] doubleValue])/seconds) : NSNull.null;
    }
    for (NSString *direction in @[@"rx", @"tx"]) {
        NSString *bodyKey = [direction stringByAppendingString:@"_body_bytes"];
        NSString *headerKey = [direction stringByAppendingString:@"_header_bytes"];
        row[[NSString stringWithFormat:@"network_workload_%@", bodyKey]] = http[bodyKey] ?: NSNull.null;
        row[[NSString stringWithFormat:@"network_workload_%@", headerKey]] = http[headerKey] ?: NSNull.null;
        row[[NSString stringWithFormat:@"network_workload_%@_per_sec", bodyKey]] = httpValid && http[bodyKey] && self.previousHTTP[bodyKey] ? @(([http[bodyKey] doubleValue]-[self.previousHTTP[bodyKey] doubleValue])/seconds) : NSNull.null;
    }
    BOOL bodyValid = [row[@"network_workload_rx_body_bytes_per_sec"] isKindOfClass:NSNumber.class] && [row[@"network_workload_tx_body_bytes_per_sec"] isKindOfClass:NSNumber.class];
    row[@"network_workload_body_bytes_per_sec"] = bodyValid ? @([row[@"network_workload_rx_body_bytes_per_sec"] doubleValue]+[row[@"network_workload_tx_body_bytes_per_sec"] doubleValue]) : NSNull.null;
    row[@"network_workload_bytes_per_sec"] = httpValid ? @([row[@"network_workload_rx_bytes_per_sec"] doubleValue]+[row[@"network_workload_tx_bytes_per_sec"] doubleValue]) : NSNull.null;
    row[@"network_workload_metrics_task_count"] = http ? http[@"tasks"] : NSNull.null;
    row[@"network_workload_completed_task_count"] = http ? http[@"completed_tasks"] : NSNull.null;
    row[@"network_workload_missing_task_count"] = http ? http[@"missing_tasks"] : NSNull.null;
    NSMutableDictionary *availability = [row[@"metric_availability"] mutableCopy];
    availability[@"fd_count"] = @{@"status":fdCount == NSNull.null ? @"unavailable" : @"measured", @"source":@"dev_fd_or_fcntl", @"scope":@"process; non-atomic snapshot; observer directory FD excluded"};
    availability[@"disk_sdk_database_bytes"] = @{@"status":dbBytes == NSNull.null ? @"unavailable" : @"measured", @"source":@"stat_pinned_sdk_database", @"scope":@"GuanceSDK SQLite + WAL + SHM + journal; excludes Replay and in-memory queues"};
    availability[@"disk_sdk_event_cache_bytes"] = @{@"status":dbBytes == NSNull.null ? @"unavailable" : @"measured", @"source":@"stat_pinned_sdk_database", @"scope":@"SDK event cache: SQLite + WAL + SHM + journal including retained history; excludes Replay, host outputs and memory queues", @"reason":dbBytes == NSNull.null ? @"SDK database metadata is inaccessible" : NSNull.null};
    availability[@"network_device"] = @{@"status":[row[@"network_total_rx_bytes_per_sec"] isKindOfClass:NSNumber.class] && [row[@"network_total_tx_bytes_per_sec"] isKindOfClass:NSNumber.class] ? @"measured" : @"unavailable", @"source":@"getifaddrs_AF_LINK", @"scope":@"device en*/pdp_ip* interfaces, all apps; interface changes and counter resets invalidate interval"};
    availability[@"network_workload"] = @{@"status":httpValid ? @"measured" : @"unavailable", @"source":@"NSURLSessionTaskMetrics", @"scope":@"completed workload transactions including redirects; headers + encoded body; excludes SDK uploads, socket/TLS overhead and in-flight bytes"};
    availability[@"network_workload_body"] = @{@"status":bodyValid ? @"measured" : @"unavailable", @"source":@"NSURLSessionTaskMetrics", @"scope":@"completed workload transactions including redirects; encoded body only; excludes headers, SDK uploads, socket/TLS overhead and in-flight bytes"};
    row[@"metric_availability"] = availability;
    row[@"collector_duration_ms"] = @((PerfNow()-now)*1000);
    self.previousInterfaces = interfaces; self.previousHTTP = http;
    [self.store append:@"resource_samples.jsonl" object:row];
    if ([self.phase isEqual:@"measured"]) [self.measuredSamples addObject:row];
    double foregroundMs = 0; NSInteger slow = 0;
    for (NSNumber *dt in self.frameTimes) { foregroundMs += dt.doubleValue; if (dt.doubleValue > 25) slow++; }
    [self.store append:@"frame_samples.jsonl" object:@{@"run_id":self.store.runID, @"scenario":self.scenario, @"phase":self.phase,
        @"time_ms":row[@"time_ms"], @"elapsed_ms":row[@"elapsed_ms"], @"source":@"CADisplayLink_callback",
        @"render_target_fps":@60, @"display_maximum_fps":@(UIScreen.mainScreen.maximumFramesPerSecond),
        @"frame_count":@(self.frameCount), @"foreground_duration_ms":@(foregroundMs),
        @"fps_duration_scope":@"sum_of_foreground_callback_intervals",
        @"render_fps":foregroundMs > 0 ? @(self.frameCount*1000/foregroundMs) : NSNull.null,
        @"slow_frame_count":@(slow), @"slow_frame_threshold_ms":@25, @"frame_times_ms":[self.frameTimes copy]}];
    [self.frameTimes removeAllObjects]; self.frameCount = 0;
    self.previous = now; self.previousCPU = cpu;
}
- (NSDictionary *)stop {
    [NSNotificationCenter.defaultCenter removeObserver:self];
    [self sample]; [self.timer invalidate]; [self.displayLink invalidate]; self.timer = nil; self.displayLink = nil;
    NSMutableDictionary *summary = [@{@"sample_count":@(self.measuredSamples.count), @"measurement_contract_version":@1, @"phase":@"measured", @"aggregation":@"duration_weighted"} mutableCopy];
    NSArray *keys = @[@"cpu_process_pct_single_core", @"cpu_process_pct_total", @"memory_phys_footprint_bytes", @"memory_resident_bytes", @"thread_count", @"fd_count", @"disk_sdk_database_bytes", @"disk_sdk_event_cache_bytes", @"network_workload_body_bytes_per_sec", @"network_workload_rx_body_bytes_per_sec", @"network_workload_tx_body_bytes_per_sec", @"network_workload_bytes_per_sec", @"network_workload_rx_bytes_per_sec", @"network_workload_tx_bytes_per_sec", @"network_total_rx_bytes_per_sec", @"network_total_tx_bytes_per_sec", @"collector_duration_ms"];
    // measuredSamples is populated only during the measured phase. Stamp that
    // known provenance for historical/injected rows that omitted a phase key.
    NSMutableArray *measuredRows = [NSMutableArray new];
    for (NSDictionary *row in self.measuredSamples) {
        NSMutableDictionary *copy = [row mutableCopy]; copy[@"phase"] = @"measured";
        [measuredRows addObject:copy];
    }
    NSError *analysisError = nil;
    NSDictionary *statistics = [PerfReportCore weightedMetrics:measuredRows keys:keys error:&analysisError];
    if (analysisError) summary[@"analysis_error"] = analysisError.localizedDescription;
    summary[@"analysis_core"] = statistics ? @"report_core.js:v1" : @"unavailable";
    for (NSString *key in keys) {
        NSDictionary *stat = statistics[key];
        summary[[key stringByAppendingString:@"_avg"]] = stat[@"avg"] ?: NSNull.null;
        summary[[key stringByAppendingString:@"_max"]] = stat[@"max"] ?: NSNull.null;
        summary[[key stringByAppendingString:@"_coverage_ms"]] = stat[@"coverage_ms"] ?: NSNull.null;
        summary[[key stringByAppendingString:@"_sample_count"]] = stat[@"sample_count"] ?: NSNull.null;
        if ([key hasPrefix:@"cpu_process_pct_"]) {
            for (NSString *field in @[@"raw_interval_max", @"peak_aggregation", @"peak_window_ms", @"peak_sample_count", @"peak_coverage_ms", @"peak_incomplete_duration_ms", @"peak_availability_reason"])
                summary[[NSString stringWithFormat:@"%@_%@", key, field]] = stat[field] ?: NSNull.null;
        }
    }
    NSDictionary *result = @{@"run_id":self.store.runID, @"scenario_summaries":@{self.scenario:summary}, @"summary":summary};
    [self.store write:@"resource_summary.json" object:result];
    return result;
}
@end
