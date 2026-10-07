#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

@interface PerfReportCore : NSObject
+ (NSDictionary *)compatibilityCases:(NSArray<NSDictionary *> *)rows error:(NSError **)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)cpuTimeline:(NSArray<NSDictionary *> *)rows
                                                             keys:(NSArray<NSString *> *)keys
                                                            error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary *)uploadedEvents:(NSDictionary *)input error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)weightedMetrics:(NSArray<NSDictionary *> *)rows
                                                             keys:(NSArray<NSString *> *)keys
                                                            error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)frameTimings:(NSDictionary<NSString *, NSArray<NSDictionary *> *> *)cases
                                                            error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)durationStatistics:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                                    error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)repeatedMetrics:(NSDictionary<NSString *, NSArray *> *)series
                                                            error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)pairedDeltas:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                         error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)statusDimensions:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                                error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)workloadValidity:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                                 error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)workloadThroughput:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                                   error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary *)reportStatus:(NSDictionary *)input
                                   error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary *)reportAssessment:(NSDictionary *)status
                                       error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary *)evaluateAcceptance:(NSDictionary *)input
                                         error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)contractPairReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                                   error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)strictPairPrerequisites:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                                       error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)pairIdentityReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                                  error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)pairWorkloadReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                                  error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)pairContextReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                                 error:(NSError * _Nullable * _Nullable)error;
+ (nullable NSDictionary<NSString *, NSDictionary *> *)replayPairReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                               error:(NSError * _Nullable * _Nullable)error;
@end

NS_ASSUME_NONNULL_END
