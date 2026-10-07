#import "PerfReportCore.h"
#import <JavaScriptCore/JavaScriptCore.h>

static NSDictionary *Calculate(NSString *method, NSArray *arguments, NSArray<NSString *> *keys, NSError **error) {
    NSURL *sourceURL = [NSBundle.mainBundle URLForResource:@"report_core" withExtension:@"js"];
    NSString *source = sourceURL ? [NSString stringWithContentsOfURL:sourceURL encoding:NSUTF8StringEncoding error:error] : nil;
    if (!source) {
        if (error && !*error) *error = [NSError errorWithDomain:@"FTPerfReportCore" code:1
            userInfo:@{NSLocalizedDescriptionKey:@"Bundled report_core.js is unavailable"}];
        return nil;
    }
    JSContext *context = [JSContext new];
    [context evaluateScript:source withSourceURL:sourceURL];
    JSValue *function = context[@"FTPerfReportCore"][method];
    if (context.exception || !function || function.isUndefined) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfReportCore" code:2
            userInfo:@{NSLocalizedDescriptionKey:@"Shared report core failed to load"}];
        return nil;
    }
    JSValue *answer = [function callWithArguments:arguments];
    id result = [answer toObject];
    if (context.exception || ![result isKindOfClass:NSDictionary.class]) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfReportCore" code:3
            userInfo:@{NSLocalizedDescriptionKey:@"Shared report core failed to calculate metrics"}];
        return nil;
    }
    for (NSString *key in keys) if (![result[key] isKindOfClass:NSDictionary.class]) {
        if (error) *error = [NSError errorWithDomain:@"FTPerfReportCore" code:4
            userInfo:@{NSLocalizedDescriptionKey:@"Shared report core omitted a metric"}];
        return nil;
    }
    return result;
}

@implementation PerfReportCore
+ (NSDictionary *)compatibilityCases:(NSArray<NSDictionary *> *)rows error:(NSError **)error {
    return Calculate(@"compatibilityCases", @[rows], @[], error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)cpuTimeline:(NSArray<NSDictionary *> *)rows
                                                      keys:(NSArray<NSString *> *)keys
                                                     error:(NSError **)error {
    return Calculate(@"cpuTimeline", @[rows, keys], keys, error);
}
+ (NSDictionary *)uploadedEvents:(NSDictionary *)input error:(NSError **)error {
    return Calculate(@"uploadedEvents", @[input], @[], error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)weightedMetrics:(NSArray<NSDictionary *> *)rows
                                                      keys:(NSArray<NSString *> *)keys
                                                     error:(NSError **)error {
    return Calculate(@"weightedMetrics", @[rows, keys], keys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)frameTimings:(NSDictionary<NSString *, NSArray<NSDictionary *> *> *)cases
                                                      error:(NSError **)error {
    return Calculate(@"frameTimings", @[cases], cases.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)durationStatistics:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                               error:(NSError **)error {
    return Calculate(@"durationStatistics", @[cases], cases.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)repeatedMetrics:(NSDictionary<NSString *, NSArray *> *)series
                                                      error:(NSError **)error {
    return Calculate(@"repeatedMetrics", @[series], series.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)pairedDeltas:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                   error:(NSError **)error {
    return Calculate(@"pairedDeltas", @[pairs], pairs.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)statusDimensions:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                      error:(NSError **)error {
    return Calculate(@"statusDimensions", @[cases], cases.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)workloadValidity:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                      error:(NSError **)error {
    return Calculate(@"workloadValidity", @[cases], cases.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)workloadThroughput:(NSDictionary<NSString *, NSDictionary *> *)cases
                                                        error:(NSError **)error {
    return Calculate(@"workloadThroughput", @[cases], cases.allKeys, error);
}
+ (NSDictionary *)reportStatus:(NSDictionary *)input error:(NSError **)error {
    NSDictionary *wrapped=Calculate(@"reportStatus", @[input], @[], error);
    return wrapped;
}
+ (NSDictionary *)evaluateAcceptance:(NSDictionary *)input error:(NSError **)error {
    return Calculate(@"evaluateAcceptance", @[input], @[], error);
}
+ (NSDictionary *)reportAssessment:(NSDictionary *)status error:(NSError **)error {
    return Calculate(@"reportAssessment", @[status], @[], error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)contractPairReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                         error:(NSError **)error {
    return Calculate(@"contractPairReasons", @[pairs], pairs.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)strictPairPrerequisites:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                             error:(NSError **)error {
    return Calculate(@"strictPairPrerequisites", @[pairs], pairs.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)pairIdentityReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                        error:(NSError **)error {
    return Calculate(@"pairIdentityReasons", @[pairs], pairs.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)pairWorkloadReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                        error:(NSError **)error {
    return Calculate(@"pairWorkloadReasons", @[pairs], pairs.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)pairContextReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                       error:(NSError **)error {
    return Calculate(@"pairContextReasons", @[pairs], pairs.allKeys, error);
}
+ (NSDictionary<NSString *, NSDictionary *> *)replayPairReasons:(NSDictionary<NSString *, NSDictionary *> *)pairs
                                                     error:(NSError **)error {
    return Calculate(@"replayPairReasons", @[pairs], pairs.allKeys, error);
}
@end
