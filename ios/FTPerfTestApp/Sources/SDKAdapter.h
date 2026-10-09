#import "PerfConfig.h"
@class RunStore, PerfSDKUploadMonitor;
@interface SDKAdapter : NSObject
+ (BOOL)hasInitializedInProcess;
@property(nonatomic, readonly) BOOL started;
@property(nonatomic, readonly) NSDictionary *effective;
@property(nonatomic) RunStore *uploadStore;
@property(nonatomic) PerfSDKUploadMonitor *uploadMonitor;
- (NSDictionary *)uploadQueueSnapshot;
- (NSDictionary *)drainUploadsWithTimeoutSeconds:(double)seconds progress:(void (^)(NSDictionary *snapshot))progress;
- (NSDictionary *)drainUploadsWithPolicy:(NSDictionary *)policy progress:(void (^)(NSDictionary *snapshot))progress;
- (void)start:(PerfConfig *)config;
- (void)startView:(NSString *)name runID:(NSString *)runID;
- (void)stopView;
- (void)log:(NSDictionary *)tags;
- (void)action:(NSDictionary *)tags;
- (void)logMessage:(NSString *)message tags:(NSDictionary *)tags;
- (void)action:(NSString *)name type:(NSString *)type tags:(NSDictionary *)tags;
- (void)error:(NSDictionary *)tags;
- (NSDictionary *)traceHeaders:(NSURL *)url key:(NSString *)key;
- (void)startResource:(NSString *)key;
- (void)finishResource:(NSString *)key request:(NSURLRequest *)request response:(NSURLResponse *)response data:(NSData *)data error:(NSError *)error start:(double)start end:(double)end;
- (BOOL)hasReplayContext;
- (void)pauseReplayRecording;
- (void)flush;
- (void)shutdown;
@end
