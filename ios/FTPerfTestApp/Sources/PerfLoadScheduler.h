#import <Foundation/Foundation.h>

@protocol PerfLoadSchedule <NSObject>
- (NSUInteger)count;
- (double)offsetSeconds:(NSUInteger)index;
@end

// Paces parallel producers independently of asynchronous sample completion.
// A sample owns an admission slot until its completion callback returns it.
@interface PerfLoadScheduler : NSObject
+ (NSString *)identity;
- (instancetype)initWithLimit:(NSUInteger)limit;
- (void)runSeconds:(double)seconds rate:(NSUInteger)rate threads:(NSUInteger)threads
         cancelled:(BOOL (^)(void))cancelled
              work:(void (^)(NSUInteger index, NSUInteger producer, void (^done)(BOOL)))work
              tick:(void (^)(void))tick;
- (NSDictionary *)snapshot;
- (void)runSeconds:(double)seconds schedule:(id<PerfLoadSchedule>)schedule threads:(NSUInteger)threads
         cancelled:(BOOL (^)(void))cancelled
              work:(void (^)(NSUInteger index, NSUInteger producer, void (^done)(BOOL)))work
              tick:(void (^)(void))tick;
@end
