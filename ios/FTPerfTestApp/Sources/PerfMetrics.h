#import <UIKit/UIKit.h>
#import "RunStore.h"
#import "PerfHTTPMetrics.h"
@interface PerfMetrics : NSObject
@property(nonatomic, copy) NSString *phase;
@property(nonatomic) PerfHTTPMetrics *httpMetrics;
- (instancetype)initWithStore:(RunStore *)store scenario:(NSString *)scenario interval:(double)interval;
- (void)start;
- (NSDictionary *)stop;
@end
