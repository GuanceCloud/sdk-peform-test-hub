#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

@interface PerfReportSections : NSObject
+ (nullable NSString *)renderGroups:(NSDictionary<NSString *, NSString *> *)groups
                              error:(NSError * _Nullable * _Nullable)error;
@end

NS_ASSUME_NONNULL_END
