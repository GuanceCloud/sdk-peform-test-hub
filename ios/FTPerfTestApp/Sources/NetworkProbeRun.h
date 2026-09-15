#import "PerfConfig.h"
#import "RunStore.h"

@interface NetworkProbeRun : NSObject
@property(nonatomic, readonly) BOOL running;
@property(nonatomic, readonly) RunStore *store;
@property(nonatomic, copy) void (^progress)(NSString *message);
- (void)start:(PerfConfig *)config;
- (void)stop;
@end
