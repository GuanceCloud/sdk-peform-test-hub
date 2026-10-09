#import "PerfLoadScheduler.h"
#import <QuartzCore/QuartzCore.h>

@interface PerfLoadScheduler ()
@property NSUInteger limit, target, attempted, completed, failed, rejected, pending, peak;
@property double started, seconds, productionSeconds, finished;
@property BOOL producing;
@property BOOL scripted;
@property NSUInteger late;
@property double maxDelay;
@end
@implementation PerfLoadScheduler
+ (NSString *)identity { return @"parallel_async_bounded_no_extra_wait_v1"; }
- (instancetype)initWithLimit:(NSUInteger)limit {
    if ((self = [super init])) _limit = MAX(1, limit);
    return self;
}
- (NSDictionary *)snapshot {
    @synchronized (self) {
        double elapsed = self.started ? (self.finished ?: CACurrentMediaTime()) - self.started : 0;
        double production = self.producing ? MIN(self.seconds, elapsed) : self.productionSeconds;
        return @{@"scheduler":self.scripted ? @"fixed_plan_skip_expired_slots_250ms_cap_v1" : PerfLoadScheduler.identity,
            @"sample_target_count":@(self.target), @"sample_attempted_count":@(self.attempted),
            @"sample_completed_count":@(self.completed), @"sample_failed_count":@(self.failed),
            @"sample_not_started_count":@(self.target > self.attempted ? self.target-self.attempted : 0),
            @"sample_backpressure_count":@(self.rejected), @"sample_inflight_count":@(self.pending),
            @"sample_inflight_peak":@(self.peak), @"max_inflight_samples":@(self.limit),
            @"production_duration_ms":@(production*1000),
            @"issued_rate_per_second":production > 0 ? @(self.attempted/production) : @0,
            @"completed_rate_per_second":elapsed > 0 ? @(self.completed/elapsed) : @0,
            @"schedule_late_count":@(self.late), @"schedule_delay_max_ms":@(self.maxDelay*1000)};
    }
}
- (void)runSeconds:(double)seconds rate:(NSUInteger)rate threads:(NSUInteger)threads
         cancelled:(BOOL (^)(void))cancelled
              work:(void (^)(NSUInteger, NSUInteger, void (^)(BOOL)))work tick:(void (^)(void))tick {
    NSParameterAssert(seconds > 0 && rate > 0 && threads > 0);
    @synchronized (self) {
        self.started = CACurrentMediaTime(); self.seconds = seconds; self.producing = YES;
        self.target = (NSUInteger)ceil(seconds*rate);
    }
    double start = self.started, deadline = start+seconds;
    dispatch_group_t producers = dispatch_group_create(), inflight = dispatch_group_create();
    for (NSUInteger producer=0; producer<threads; producer++) {
        dispatch_group_async(producers, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            double step = (double)threads/rate, next = start+(double)producer/rate;
            while (!cancelled() && CACurrentMediaTime() < deadline && next < deadline) {
                @autoreleasepool {
                    double now = CACurrentMediaTime();
                    if (now < next) { [NSThread sleepForTimeInterval:MIN(.01, next-now)]; continue; }
                    NSUInteger index = 0;
                    @synchronized (self) {
                        if (self.pending >= self.limit) self.rejected++;
                        else { index = ++self.attempted; self.pending++; self.peak = MAX(self.peak, self.pending); }
                    }
                    if (index) {
                        dispatch_group_enter(inflight);
                        NSObject *token = [NSObject new]; __block BOOL settled = NO;
                        void (^done)(BOOL) = ^(BOOL success) {
                            @synchronized (token) { if (settled) return; settled = YES; }
                            @synchronized (self) { self.pending--; if (success) self.completed++; else self.failed++; }
                            dispatch_group_leave(inflight);
                        };
                        @try { work(index, producer, done); }
                        @catch (NSException *exception) { done(NO); }
                    }
                    // Resume immediately after a slow producer call, without a catch-up burst.
                    next = MAX(next+step, CACurrentMediaTime());
                }
            }
        });
    }
    double lastTick = start;
    while (dispatch_group_wait(producers, dispatch_time(DISPATCH_TIME_NOW, 20*NSEC_PER_MSEC)) != 0) {
        if (CACurrentMediaTime()-lastTick >= 1) { if (tick) tick(); lastTick = CACurrentMediaTime(); }
    }
    while (!cancelled() && CACurrentMediaTime() < deadline) [NSThread sleepForTimeInterval:MAX(0, MIN(.01, deadline-CACurrentMediaTime()))];
    @synchronized (self) { self.productionSeconds = MIN(seconds, CACurrentMediaTime()-start); self.producing = NO; }
    // All callbacks must settle before warmup counters or SDK state can be reset.
    while (dispatch_group_wait(inflight, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC)) != 0) if (tick) tick();
    @synchronized (self) { self.finished = CACurrentMediaTime(); }
}
- (void)runSeconds:(double)seconds schedule:(id<PerfLoadSchedule>)schedule threads:(NSUInteger)threads
         cancelled:(BOOL (^)(void))cancelled
              work:(void (^)(NSUInteger, NSUInteger, void (^)(BOOL)))work tick:(void (^)(void))tick {
    NSParameterAssert(seconds > 0 && threads > 0);
    @synchronized (self) {
        self.scripted=YES; self.started=CACurrentMediaTime(); self.seconds=seconds;
        self.producing=YES; self.target=schedule.count;
    }
    double start=self.started, deadline=start+seconds;
    dispatch_group_t producers=dispatch_group_create(), inflight=dispatch_group_create();
    for(NSUInteger producer=0; producer<threads; producer++) {
        dispatch_group_async(producers,dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
            for(NSUInteger slot=producer; slot<schedule.count; slot+=threads) {
                @autoreleasepool {
                    double due=start+[schedule offsetSeconds:slot];
                    while(!cancelled() && CACurrentMediaTime()<due)
                        [NSThread sleepForTimeInterval:MAX(0,MIN(.01,due-CACurrentMediaTime()))];
                    if(cancelled() || CACurrentMediaTime()>=deadline) break;
                    double delay=MAX(0,CACurrentMediaTime()-due);
                    double allowed=slot+threads<schedule.count ? MIN(.25,[schedule offsetSeconds:slot+threads]-[schedule offsetSeconds:slot]) : .25;
                    @synchronized(self) {
                        self.maxDelay=MAX(self.maxDelay,delay);
                        if(delay>=allowed) { self.late++; continue; }
                        if(self.pending>=self.limit) { self.rejected++; continue; }
                        self.attempted++; self.pending++; self.peak=MAX(self.peak,self.pending);
                    }
                    dispatch_group_enter(inflight);
                    NSObject *token=[NSObject new]; __block BOOL settled=NO;
                    void (^done)(BOOL)=^(BOOL success) {
                        @synchronized(token) { if(settled) return; settled=YES; }
                        @synchronized(self) { self.pending--; if(success) self.completed++; else self.failed++; }
                        dispatch_group_leave(inflight);
                    };
                    @try { work(slot+1,producer,done); } @catch(NSException *exception) { done(NO); }
                }
            }
        });
    }
    double lastTick=start;
    while(dispatch_group_wait(producers,dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC))!=0) {
        if(CACurrentMediaTime()-lastTick>=1) { if(tick) tick(); lastTick=CACurrentMediaTime(); }
    }
    while(!cancelled() && CACurrentMediaTime()<deadline) {
        [NSThread sleepForTimeInterval:MAX(0,MIN(.01,deadline-CACurrentMediaTime()))];
        if(CACurrentMediaTime()-lastTick>=1) { if(tick) tick(); lastTick=CACurrentMediaTime(); }
    }
    @synchronized(self) { self.productionSeconds=MIN(seconds,CACurrentMediaTime()-start); self.producing=NO; }
    while(dispatch_group_wait(inflight,dispatch_time(DISPATCH_TIME_NOW,NSEC_PER_SEC))!=0) if(tick) tick();
    @synchronized(self) { self.finished=CACurrentMediaTime(); }
}
@end
