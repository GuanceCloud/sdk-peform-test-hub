#import "PerfConfig.h"
@class RunStore;
@interface SDKAdapter : NSObject
+ (BOOL)hasInitializedInProcess;
@property(nonatomic, readonly) BOOL started;
@property(nonatomic, readonly) NSDictionary *effective;
@property(nonatomic) RunStore *uploadStore;
- (NSDictionary *)uploadQueueSnapshot;
- (void)start:(PerfConfig *)config;
- (void)startView:(NSString *)name runID:(NSString *)runID;
- (void)stopView;
- (void)log:(NSDictionary *)tags;
- (void)action:(NSDictionary *)tags;
- (void)error:(NSDictionary *)tags;
- (NSDictionary *)traceHeaders:(NSURL *)url key:(NSString *)key;
- (void)startResource:(NSString *)key;
- (void)finishResource:(NSString *)key request:(NSURLRequest *)request response:(NSURLResponse *)response data:(NSData *)data error:(NSError *)error start:(double)start end:(double)end;
- (BOOL)hasReplayContext;
- (void)pauseReplayRecording;
- (void)flush;
- (void)shutdown;
@end
