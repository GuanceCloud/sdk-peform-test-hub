#import <UIKit/UIKit.h>
#import "RunStore.h"
@interface PerfMetrics : NSObject
@property(nonatomic, copy) NSString *phase;
- (instancetype)initWithStore:(RunStore *)store scenario:(NSString *)scenario interval:(double)interval;
- (void)start;
- (NSDictionary *)stop;
@end
