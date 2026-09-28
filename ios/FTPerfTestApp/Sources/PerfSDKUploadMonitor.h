#import <Foundation/Foundation.h>
// Shared pinned-SDK test instrumentation. Install before SDK initialization;
// inspect queues only on a worker after producers stop. Never deletes SDK data.
@interface PerfSDKUploadMonitor : NSObject
+ (BOOL)observesUploadPath:(NSString *)path;
- (instancetype)initWithRunID:(NSString *)runID directory:(NSURL *)directory redactedValues:(NSArray<NSString *> *)values;
- (void)start;
- (void)configureRedactedValues:(NSArray<NSString *> *)values;
- (NSDictionary *)uploadQueueSnapshot;
- (NSDictionary *)drainWithTimeoutSeconds:(double)seconds progress:(void (^)(NSDictionary *snapshot))progress;
- (NSDictionary *)drainWithPolicy:(NSDictionary *)policy progress:(void (^)(NSDictionary *snapshot))progress;
@end
