#import "PerfRunner.h"
@interface PerfComparison : NSObject
@property(nonatomic, readonly) BOOL running;
@property(nonatomic, readonly) RunStore *store;
@property(nonatomic, readonly) NSString *detail;
@property(nonatomic, readonly) float fraction;
@property(nonatomic, copy) void (^progress)(void);
- (BOOL)start:(PerfConfig *)config error:(NSError **)error;
- (void)stop;
+ (NSArray<NSDictionary *> *)plan:(PerfConfig *)config;
+ (BOOL)writeReportAtURL:(NSURL *)directory error:(NSError **)error;
@end
