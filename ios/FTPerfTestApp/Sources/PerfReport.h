#import <Foundation/Foundation.h>

// Presentation only: aggregation and baseline pairing remain in PerfComparison.
@interface PerfReport : NSObject
+ (NSString *)groupedBars:(NSString *)title rows:(NSArray *)rows columns:(NSArray *)columns unit:(NSString *)unit;
+ (NSString *)comparison:(NSDictionary *)result run:(NSDictionary *)run directory:(NSURL *)directory style:(NSString *)style charts:(NSDictionary *)charts;
+ (NSString *)scenarioCharts:(NSString *)section result:(NSDictionary *)result charts:(NSDictionary *)charts;
+ (NSString *)alignedTimelines:(NSDictionary *)result directory:(NSURL *)directory charts:(NSDictionary *)charts;
@end
