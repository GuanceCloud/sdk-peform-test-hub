#import <UIKit/UIKit.h>
#import "PerfConfig.h"
#import "RunStore.h"

// Functional UI evidence is separate from measured performance scenarios.
@interface CompatibilityRun : NSObject
@property(nonatomic, readonly) BOOL running;
@property(nonatomic, readonly) RunStore *store;
@property(nonatomic, copy) void (^completion)(NSString *message);
- (void)start:(PerfConfig *)config presenter:(UIViewController *)presenter;
- (void)stop;
@end
