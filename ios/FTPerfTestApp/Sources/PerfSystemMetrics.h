#import <Foundation/Foundation.h>

// Read-only process/device observations. Missing observations are NSNull, never zero.
@interface PerfSystemMetrics : NSObject
+ (double)processCPUSeconds;
+ (NSDictionary *)processSnapshot;
+ (id)fileDescriptorCount;
+ (NSDictionary *)networkInterfaces;
+ (NSDictionary *)networkRates:(NSDictionary *)current previous:(NSDictionary *)previous seconds:(double)seconds;
+ (id)databaseBytesAtURL:(NSURL *)url;
+ (NSDictionary *)diskSnapshotForDirectory:(NSURL *)directory;
@end
