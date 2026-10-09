#import "PerfBrowsingWorkload.h"

static const NSUInteger TIMES[] = {0,1,2,3,4,5,6,8,10,12,13,15,16,18,20,22,25,26,27,28,29,30,32,35,38,40,42,45,48,52};
static const NSUInteger LOG_TIMES[] = {0,2,4,5,6,8,10,12,13,16,18,22,25,27,29,30,32,35,38,42,45,48,52};
static const NSUInteger ACTION_TIMES[] = {4,8,12,16,18,22,25,32,35,38,42,45,52};
static const NSUInteger VIEW_TIMES[] = {0,25,45};
static const NSUInteger SCROLL_TIMES[] = {6,10,13,15,20,29,40,48};
static BOOL Contains(const NSUInteger *values,NSUInteger count,NSUInteger second) {
    for(NSUInteger i=0;i<count;i++) if(values[i]==second) return YES;
    return NO;
}
#define HAS_TIME(array, second) Contains(array,sizeof(array)/sizeof(array[0]),second)
@implementation PerfBrowsingStep
- (BOOL)has:(PerfBrowsingFlags)flag { return (self.flags & flag)!=0; }
- (BOOL)ui { return [self has:PerfBrowsingView|PerfBrowsingScroll] || self.businessAction; }
@end
@implementation PerfBrowsingWorkload
+ (NSString *)identity { return @"ios-native-browsing-v4"; }
+ (NSString *)scheduler { return @"fixed_plan_skip_expired_slots_250ms_cap_v1"; }
- (instancetype)initWithSeconds:(NSUInteger)seconds medium:(BOOL)medium rate:(NSUInteger)rate {
    return [self initWithSeconds:seconds medium:medium rate:rate errors:NO];
}
- (instancetype)initWithSeconds:(NSUInteger)seconds medium:(BOOL)medium rate:(NSUInteger)rate errors:(BOOL)errors {
    NSParameterAssert(!medium || rate>=2);
    if((self=[super init])) { _seconds=seconds; _medium=medium; _rate=rate; _mixedErrors=errors; }
    return self;
}
- (NSString *)identity { return self.mixedErrors ? @"ios-native-browsing-v5" : PerfBrowsingWorkload.identity; }
- (NSUInteger)count {
    if(self.medium) return self.seconds*self.rate;
    NSUInteger count=self.seconds/60*30;
    for(NSUInteger i=0;i<30;i++) if(TIMES[i]<self.seconds%60) count++;
    return count;
}
- (double)offsetSeconds:(NSUInteger)index {
    return self.medium ? (double)index/self.rate : index/30*60+TIMES[index%30];
}
- (PerfBrowsingStep *)step:(NSUInteger)index {
    NSUInteger elapsed=self.medium ? index/self.rate : index/30*60+TIMES[index%30];
    NSUInteger second=elapsed%60; BOOL scheduled=!self.medium || index%self.rate==0;
    NSUInteger flags=PerfBrowsingHTTP | (self.medium ? PerfBrowsingLog|PerfBrowsingAction : 0);
    if(scheduled) {
        if(HAS_TIME(LOG_TIMES,second)) flags|=PerfBrowsingLog;
        if(HAS_TIME(ACTION_TIMES,second)) flags|=PerfBrowsingAction;
        if(second==3 || second==28) flags|=PerfBrowsingImage;
        if(HAS_TIME(VIEW_TIMES,second)) flags|=PerfBrowsingView;
        if(HAS_TIME(SCROLL_TIMES,second)) flags|=PerfBrowsingScroll;
    }
    PerfBrowsingStep *step=[PerfBrowsingStep new]; step.flags=flags; step.cycle=elapsed/60; step.second=second;
    step.businessAction=scheduled && HAS_TIME(ACTION_TIMES,second);
    if(self.medium && self.mixedErrors && (index+1)%100==0 && !step.businessAction)
        step.flags=(flags & ~PerfBrowsingAction)|PerfBrowsingError;
    step.page=second>=25 && second<45 ? @"detail" : @"list";
    return step;
}
- (NSUInteger)planned:(PerfBrowsingFlags)flag {
    if(self.medium && self.mixedErrors && (flag & (PerfBrowsingError|PerfBrowsingAction))) {
        NSUInteger errors=0;
        for(NSUInteger index=99;index<self.count;index+=100) {
            @autoreleasepool { if([[self step:index] has:PerfBrowsingError]) errors++; }
        }
        if(flag & (PerfBrowsingLog|PerfBrowsingHTTP)) return self.count;
        if((flag & (PerfBrowsingAction|PerfBrowsingError))==(PerfBrowsingAction|PerfBrowsingError)) return self.count;
        if(flag==PerfBrowsingError) return errors;
        if(flag==PerfBrowsingAction) return self.count-errors;
        NSUInteger count=0;
        for(NSUInteger i=0;i<self.count;i++) {
            @autoreleasepool { if([[self step:i] has:flag]) count++; }
        }
        return count;
    }
    // Metrics ticks must not allocate a step for every mixed sample in the run.
    if(self.medium && (flag & (PerfBrowsingLog|PerfBrowsingAction|PerfBrowsingHTTP))) return self.count;
    NSUInteger cycle=0,partial=0;
    for(NSUInteger i=0;i<30;i++) {
        @autoreleasepool {
            NSUInteger index=self.medium ? TIMES[i]*self.rate : i;
            if([[self step:index] has:flag]) { cycle++; if(TIMES[i]<self.seconds%60) partial++; }
        }
    }
    return self.seconds/60*cycle+partial;
}
+ (NSString *)logMessage:(NSUInteger)index {
    NSMutableString *message=[NSMutableString stringWithFormat:@"Browsing event %lu ",(unsigned long)index];
    while(message.length<256) [message appendString:@"x"];
    return [message substringToIndex:256];
}
@end
