#import <Foundation/Foundation.h>
@interface RunStore : NSObject
@property(nonatomic, readonly) NSString *runID;
@property(nonatomic, readonly) NSURL *directory;
@property(nonatomic, readonly) NSString *writeError;
+ (NSURL *)root;
+ (NSArray<NSURL *> *)history;
+ (void)recoverInterruptedRuns;
+ (NSURL *)exportCache;
+ (unsigned long long)exportBytes;
+ (unsigned long long)bytesAtURL:(NSURL *)url;
+ (BOOL)deleteHistoryAtURL:(NSURL *)url error:(NSError **)error;
+ (BOOL)clearHistory:(NSError **)error;
+ (BOOL)clearExportCache:(NSError **)error;
- (instancetype)initWithRunID:(NSString *)runID;
- (instancetype)initWithRunID:(NSString *)runID parentDirectory:(NSURL *)parent;
- (instancetype)initWithRunID:(NSString *)runID launchID:(NSString *)launchID;
+ (NSURL *)launchStatusURL:(NSString *)launchID;
- (BOOL)write:(NSString *)name object:(id)object;
- (BOOL)append:(NSString *)name object:(NSDictionary *)object;
- (unsigned long long)sizeBytes;
@end
FOUNDATION_EXPORT double PerfNow(void);
FOUNDATION_EXPORT NSNumber *PerfWallTime(void);
