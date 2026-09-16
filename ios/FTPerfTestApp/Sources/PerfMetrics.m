#import "PerfMetrics.h"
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
@end
@implementation PerfMetrics
- (instancetype)initWithStore:(RunStore *)store scenario:(NSString *)scenario interval:(double)interval {
    if ((self = [super init])) { _store = store; _scenario = scenario; _interval = interval; _phase = @"warmup"; _frameTimes = [NSMutableArray new]; _measuredSamples = [NSMutableArray new]; }
    return self;
}
- (double)cpuSeconds {
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage) != 0) return -1;
    return usage.ru_utime.tv_sec + usage.ru_utime.tv_usec / 1e6 + usage.ru_stime.tv_sec + usage.ru_stime.tv_usec / 1e6;
}
- (void)start {
    self.started = self.previous = PerfNow(); self.previousCPU = self.cpuSeconds;
    self.displayLink = [CADisplayLink displayLinkWithTarget:self selector:@selector(frame:)];
    self.displayLink.preferredFramesPerSecond = 60;
    [self.displayLink addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
    self.timer = [NSTimer timerWithTimeInterval:self.interval target:self selector:@selector(sample) userInfo:nil repeats:YES];
    [NSRunLoop.mainRunLoop addTimer:self.timer forMode:NSRunLoopCommonModes];
}
- (void)setPhase:(NSString *)phase {
    if (_timer) [self sample];
    _phase = [phase copy]; self.previousFrame = 0;
    self.previous = PerfNow(); self.previousCPU = self.cpuSeconds;
}
- (void)frame:(CADisplayLink *)link {
    if (UIApplication.sharedApplication.applicationState != UIApplicationStateActive) { self.previousFrame = 0; return; }
    if (self.previousFrame > 0) { [self.frameTimes addObject:@((link.timestamp - self.previousFrame) * 1000)]; self.frameCount++; }
    self.previousFrame = link.timestamp;
}
- (void)sample {
    double now = PerfNow(), seconds = now - self.previous, cpu = self.cpuSeconds;
    if (seconds <= 0) return;
    NSInteger cores = NSProcessInfo.processInfo.activeProcessorCount;
    id cpuPct = cpu >= self.previousCPU && self.previousCPU >= 0 ? @((cpu - self.previousCPU) / seconds * 100) : NSNull.null;
    task_vm_info_data_t vm = {0}; mach_msg_type_number_t count = TASK_VM_INFO_COUNT;
    BOOL memoryAvailable = task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&vm, &count) == KERN_SUCCESS;
    thread_act_array_t threads; mach_msg_type_number_t threadCount = 0;
    BOOL threadsAvailable = task_threads(mach_task_self(), &threads, &threadCount) == KERN_SUCCESS;
    if (threadsAvailable) {
        for (mach_msg_type_number_t i = 0; i < threadCount; i++) mach_port_deallocate(mach_task_self(), threads[i]);
        vm_deallocate(mach_task_self(), (vm_address_t)threads, threadCount * sizeof(thread_t));
    }
    NSDictionary *disk = [NSFileManager.defaultManager attributesOfFileSystemForPath:self.store.directory.path error:nil];
    NSDictionary *unavailable = @{@"status":@"unavailable", @"source":@"ios_public_api", @"reason":@"No per-process byte counter collected; HTTP workload bytes are separate"};
    NSMutableDictionary *row = [@{@"run_id":self.store.runID, @"scenario":self.scenario, @"phase":self.phase,
        @"measurement_contract_version":@1, @"time_ms":PerfWallTime(), @"elapsed_ms":@((now-self.started)*1000), @"sample_interval_ms":@(seconds*1000),
        @"cpu_core_count":@(cores), @"cpu_process_pct_single_core":cpuPct,
        @"cpu_process_pct_total":cpuPct == NSNull.null ? NSNull.null : @([cpuPct doubleValue]/MAX(1, cores)),
        @"memory_phys_footprint_bytes":memoryAvailable ? @(vm.phys_footprint) : NSNull.null,
        @"memory_resident_bytes":memoryAvailable ? @(vm.resident_size) : NSNull.null,
        @"thread_count":threadsAvailable ? @(threadCount) : NSNull.null,
        @"disk_run_dir_bytes":@(self.store.sizeBytes), @"disk_usable_bytes":disk[NSFileSystemFreeSize] ?: NSNull.null,
        @"network_process_rx_bytes":NSNull.null, @"network_process_tx_bytes":NSNull.null,
        @"thermal_state":@(NSProcessInfo.processInfo.thermalState), @"low_power_mode":@(NSProcessInfo.processInfo.lowPowerModeEnabled),
        @"metric_availability":@{@"network_process_rx_bytes":unavailable, @"network_process_tx_bytes":unavailable}
    } mutableCopy];
    [self.store append:@"resource_samples.jsonl" object:row];
    if ([self.phase isEqual:@"measured"]) [self.measuredSamples addObject:row];
    double foregroundMs = 0; NSInteger slow = 0;
    for (NSNumber *dt in self.frameTimes) { foregroundMs += dt.doubleValue; if (dt.doubleValue > 25) slow++; }
    [self.store append:@"frame_samples.jsonl" object:@{@"run_id":self.store.runID, @"scenario":self.scenario, @"phase":self.phase,
        @"time_ms":row[@"time_ms"], @"elapsed_ms":row[@"elapsed_ms"], @"source":@"CADisplayLink_callback",
        @"render_target_fps":@60, @"display_maximum_fps":@(UIScreen.mainScreen.maximumFramesPerSecond),
        @"frame_count":@(self.frameCount), @"foreground_duration_ms":@(foregroundMs),
        @"render_fps":foregroundMs > 0 ? @(self.frameCount*1000/foregroundMs) : NSNull.null,
        @"slow_frame_count":@(slow), @"slow_frame_threshold_ms":@25, @"frame_times_ms":[self.frameTimes copy]}];
    [self.frameTimes removeAllObjects]; self.frameCount = 0;
    self.previous = now; self.previousCPU = cpu;
}
- (NSDictionary *)stop {
    [self sample]; [self.timer invalidate]; [self.displayLink invalidate]; self.timer = nil; self.displayLink = nil;
    NSMutableDictionary *summary = [@{@"sample_count":@(self.measuredSamples.count), @"measurement_contract_version":@1, @"phase":@"measured", @"aggregation":@"duration_weighted"} mutableCopy];
    for (NSString *key in @[@"cpu_process_pct_single_core", @"cpu_process_pct_total", @"memory_phys_footprint_bytes", @"memory_resident_bytes", @"thread_count"]) {
        double weighted = 0, coverage = 0, peak = 0; NSUInteger validCount = 0;
        for (NSDictionary *row in self.measuredSamples) {
            if (![row[key] isKindOfClass:NSNumber.class]) continue;
            double weight = [row[@"sample_interval_ms"] doubleValue], value = [row[key] doubleValue];
            if (!isfinite(value) || !isfinite(weight) || weight <= 0 || value < 0) continue;
            validCount++; weighted += value * weight; coverage += weight; peak = MAX(peak, value);
        }
        summary[[key stringByAppendingString:@"_avg"]] = coverage ? @(weighted/coverage) : NSNull.null;
        summary[[key stringByAppendingString:@"_max"]] = coverage ? @(peak) : NSNull.null;
        summary[[key stringByAppendingString:@"_coverage_ms"]] = @(coverage);
        summary[[key stringByAppendingString:@"_sample_count"]] = @(validCount);
    }
    NSDictionary *result = @{@"run_id":self.store.runID, @"scenario_summaries":@{self.scenario:summary}, @"summary":summary};
    [self.store write:@"resource_summary.json" object:result];
    return result;
}
@end
