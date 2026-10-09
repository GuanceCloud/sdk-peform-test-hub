#import "PerfLoadScheduler.h"

typedef NS_OPTIONS(NSUInteger, PerfBrowsingFlags) {
    PerfBrowsingLog=1, PerfBrowsingAction=2, PerfBrowsingHTTP=4,
    PerfBrowsingImage=8, PerfBrowsingView=16, PerfBrowsingScroll=32, PerfBrowsingError=64
};
@interface PerfBrowsingStep : NSObject
@property NSUInteger flags, cycle, second;
@property BOOL businessAction;
@property NSString *page;
- (BOOL)has:(PerfBrowsingFlags)flag;
- (BOOL)ui;
@end

// Same input plan as Android v4; SDK calls and rendered views remain platform-specific.
@interface PerfBrowsingWorkload : NSObject <PerfLoadSchedule>
@property(nonatomic, readonly) NSUInteger seconds, rate;
@property(nonatomic, readonly) BOOL medium;
@property(nonatomic, readonly) BOOL mixedErrors;
+ (NSString *)identity;
+ (NSString *)scheduler;
- (instancetype)initWithSeconds:(NSUInteger)seconds medium:(BOOL)medium rate:(NSUInteger)rate;
- (instancetype)initWithSeconds:(NSUInteger)seconds medium:(BOOL)medium rate:(NSUInteger)rate errors:(BOOL)errors;
- (NSString *)identity;
- (PerfBrowsingStep *)step:(NSUInteger)index;
- (NSUInteger)planned:(PerfBrowsingFlags)flag;
+ (NSString *)logMessage:(NSUInteger)index;
@end
