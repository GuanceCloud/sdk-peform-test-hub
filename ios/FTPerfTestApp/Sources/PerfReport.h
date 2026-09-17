#import <Foundation/Foundation.h>

// Presentation only: aggregation and baseline pairing remain in PerfComparison.
@interface PerfReport : NSObject
+ (NSString *)comparison:(NSDictionary *)result run:(NSDictionary *)run directory:(NSURL *)directory style:(NSString *)style charts:(NSDictionary *)charts;
@end
