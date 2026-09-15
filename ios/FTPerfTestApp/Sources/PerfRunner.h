#import "PerfConfig.h"
#import "RunStore.h"
@interface PerfRunner : NSObject
@property(atomic, readonly) BOOL running;
@property(nonatomic, readonly) BOOL hasStartedSDK;
@property(nonatomic, readonly) RunStore *store;
@property(atomic, readonly) NSString *phase;
@property(atomic, readonly) double measurementStarted;
@property(nonatomic, copy) void (^progress)(NSString *);
// App comparisons own nested cases and explicitly record their weaker isolation.
@property(nonatomic) NSURL *runParentDirectory;
@property(nonatomic) NSString *comparisonID, *comparisonCaseID, *comparisonBaselineID;
- (void)start:(PerfConfig *)config scenario:(NSString *)scenario baselineRate:(NSInteger)baselineRate;
- (void)stop;
@end
