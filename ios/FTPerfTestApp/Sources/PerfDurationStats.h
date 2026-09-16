#import <Foundation/Foundation.h>

// Bounded logarithmic histogram of invocation durations, including failures.
@interface PerfDurationStats : NSObject
- (void)addNanoseconds:(double)ns;
- (NSDictionary *)fields:(NSString *)prefix scope:(NSString *)scope;
@end
