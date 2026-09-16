#import "PerfDurationStats.h"
#import <math.h>

@interface PerfDurationStats ()
@property NSMutableDictionary<NSNumber *, NSNumber *> *buckets;
@property NSUInteger count;
@property double sum, maximum;
@end
@implementation PerfDurationStats
- (instancetype)init {
    if ((self = [super init])) _buckets = [NSMutableDictionary new];
    return self;
}
- (void)addNanoseconds:(double)ns {
    if (!isfinite(ns) || ns < 0) return;
    NSNumber *bucket = @(ns > 1 ? (NSInteger)ceil(log(ns)/log(1.05)) : 0);
    @synchronized (self) {
        self.count++; self.sum += ns; self.maximum = MAX(self.maximum, ns);
        self.buckets[bucket] = @([self.buckets[bucket] unsignedIntegerValue] + 1);
    }
}
- (id)percentile:(double)p {
    if (!self.count) return NSNull.null;
    NSUInteger cumulative = 0, target = (NSUInteger)ceil(p*self.count);
    for (NSNumber *key in [self.buckets.allKeys sortedArrayUsingSelector:@selector(compare:)]) {
        cumulative += self.buckets[key].unsignedIntegerValue;
        if (cumulative >= target) return @(MIN(self.maximum, pow(1.05, key.integerValue)));
    }
    return @(self.maximum);
}
- (NSDictionary *)fields:(NSString *)prefix scope:(NSString *)scope {
    @synchronized (self) {
        NSMutableDictionary *result = [NSMutableDictionary new];
        NSDictionary *values = @{@"count":@(self.count), @"avg_ns":self.count ? @(self.sum/self.count) : NSNull.null,
            @"p95_ns":[self percentile:.95], @"p99_ns":[self percentile:.99], @"scope":scope,
            @"quantile_method":@"log_histogram_upper_edge", @"relative_error_bound":@.05,
            @"absolute_error_floor_ns":@1};
        for (NSString *key in values) result[[NSString stringWithFormat:@"%@_%@", prefix, key]] = values[key];
        return result;
    }
}
@end
