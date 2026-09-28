#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN
@class PerfSDKUploadMonitor;
// Shared by native and framework hosts. Lifecycle work runs on a private worker;
// status/snapshot calls are read-only and safe for the synchronous Cocos bridge.
@interface PerfSDKDiagnostics : NSObject
@property(nonatomic, readonly, nullable) PerfSDKUploadMonitor *uploadMonitor;
- (instancetype)initWithStorageDirectory:(NSURL *)directory;
+ (NSString *)SDKVersion;
+ (NSString *)collectorSource;
- (void)startWithRunID:(NSString *)runID directory:(NSURL *)directory sdkEnabled:(BOOL)enabled completion:(nullable void (^)(void))completion;
- (NSDictionary *)snapshot;
- (NSDictionary *)status;
- (void)beginDrain;
- (void)beginDrainWithPolicy:(NSDictionary *)policy;
- (void)recoverUploadsWithAttempt:(NSString *)attempt policy:(NSDictionary *)policy;
- (void)finishWithCompletion:(nullable void (^)(NSDictionary *result))completion;
@end
NS_ASSUME_NONNULL_END
