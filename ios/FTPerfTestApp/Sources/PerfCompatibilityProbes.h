#import <Foundation/Foundation.h>
@class SDKAdapter, PerfConfig;

/** Common public API probes. Delivery is assessed independently. */
@interface PerfCompatibilityProbes : NSObject
+ (NSArray<NSDictionary *> *)runWithAdapter:(SDKAdapter *)adapter config:(PerfConfig *)config runID:(NSString *)runID;
@end
