#import "PerfConfig.h"
#import <math.h>

static void Check(BOOL valid, NSString *message) {
    if (!valid) @throw [NSException exceptionWithName:@"InvalidConfiguration" reason:message userInfo:nil];
}
static void Number(id value, double low, double high, BOOL integer, NSString *name) {
    Check([value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value) != CFBooleanGetTypeID(),
          [name stringByAppendingString:@" must be a number"]);
    if (integer) Check(!CFNumberIsFloatType((__bridge CFNumberRef)value),
                       [name stringByAppendingString:@" must be an integer"]);
    double n = [value doubleValue];
    Check(isfinite(n) && n >= low && n <= high && (!integer || floor(n) == n),
          [NSString stringWithFormat:@"%@ must be %@ in %.0f..%.0f", name, integer ? @"an integer" : @"a number", low, high]);
}

@implementation PerfConfig
+ (NSDictionary *)defaultProfile {
    NSURL *url = [NSBundle.mainBundle URLForResource:@"native-default" withExtension:@"json"];
    NSData *data = url ? [NSData dataWithContentsOfURL:url] : nil;
    return data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : @{};
}
+ (instancetype)fromDictionary:(NSDictionary *)dictionary error:(NSError **)error {
    @try {
        Check([dictionary isKindOfClass:NSDictionary.class], @"Configuration must be a JSON object");
        NSDictionary *defaults = [self defaultProfile];
        // Older saved/v1 profiles retain their legacy workload explicitly.
        if (!dictionary[@"scenario_workload"]) {
            NSMutableDictionary *compatible = [dictionary mutableCopy];
            compatible[@"scenario_workload"] = @{@"kind":@"legacy"}; dictionary = compatible;
        }
        Check([@[@{@"kind":@"legacy"}, @{@"kind":@"browsing_v4"}, @{@"kind":@"browsing_v5"}] containsObject:dictionary[@"scenario_workload"]], @"Unsupported workload kind");
        Check([dictionary[@"platform"] isEqual:@"ios"], @"Expected iOS profile");
        Check([dictionary[@"schema_version"] isEqual:@1], @"Unsupported profile schema");
        Check([NSSet setWithArray:dictionary.allKeys].count == [NSSet setWithArray:defaults.allKeys].count &&
              [[NSSet setWithArray:dictionary.allKeys] isEqualToSet:[NSSet setWithArray:defaults.allKeys]], @"Unknown or missing profile fields");
        NSDictionary *work = dictionary[@"workload"];
        Check([work isKindOfClass:NSDictionary.class], @"Missing workload");
        Check([[NSSet setWithArray:work.allKeys] isEqualToSet:[NSSet setWithArray:[defaults[@"workload"] allKeys]]], @"Unknown or missing workload fields");
        for (NSString *key in @[@"duration_seconds", @"light_rate_per_second", @"medium_rate_per_second"])
            Number(work[key], 1, [key isEqual:@"duration_seconds"] ? 1800 : 500, YES, key);
        Number(work[@"thread_count"], 1, 8, YES, @"thread_count");
        Number(work[@"warmup_seconds"], 0, 60, YES, @"warmup_seconds");
        Number(work[@"cooldown_seconds"], 0, 120, YES, @"cooldown_seconds");
        Number(work[@"repetitions"], 1, 20, YES, @"repetitions");
        if ([@[@"browsing_v4",@"browsing_v5"] containsObject:dictionary[@"scenario_workload"][@"kind"]]) {
            Check([work[@"light_rate_per_second"] integerValue] == 1 && [work[@"medium_rate_per_second"] integerValue] >= 2, @"Browsing light reserves rate=1; medium must be at least 2");
            Check([work[@"duration_seconds"] integerValue] % 60 == 0 && [@[@0,@60] containsObject:work[@"warmup_seconds"]], @"Browsing requires complete cycles and warmup 0 or 60");
        }
        Check([work[@"allow_destructive"] isEqual:@NO], @"Destructive scenarios are not implemented");
        Check([work[@"scenarios"] isEqual:defaults[@"workload"][@"scenarios"]], @"Use baseline, sdk_light, sdk_medium");
        NSDictionary *modules = dictionary[@"modules"];
        Check([modules isKindOfClass:NSDictionary.class] && [[NSSet setWithArray:modules.allKeys] isEqualToSet:[NSSet setWithArray:[defaults[@"modules"] allKeys]]], @"Invalid modules");
        for (id value in modules.allValues)
            Check(CFGetTypeID((__bridge CFTypeRef)value) == CFBooleanGetTypeID(), @"Module flags must be booleans");
        Check(![modules[@"replay"] boolValue] || [modules[@"rum"] boolValue], @"Replay requires RUM");
        NSDictionary *sdk = dictionary[@"sdk_config"];
        Check([sdk isKindOfClass:NSDictionary.class] && [[NSSet setWithArray:sdk.allKeys] isEqualToSet:[NSSet setWithArray:[defaults[@"sdk_config"] allKeys]]], @"Invalid SDK groups");
        NSDictionary *optional = @{@"FTSDKConfig":@[@"enableLimitWithDbSize", @"dbCacheLimit", @"dbDiscardType"],
                                  @"FTLoggerConfig":@[@"logCacheLimitCount", @"discardType"],
                                  @"FTRumConfig":@[@"rumCacheLimitCount", @"rumDiscardType"]};
        NSDictionary *enums = @{
            @"dbDiscardType":@[@"FTDBDiscard", @"FTDBDiscardOldest"],
            @"discardType":@[@"FTDiscard", @"FTDiscardOldest"],
            @"rumDiscardType":@[@"FTRUMDiscard", @"FTRUMDiscardOldest"],
            @"touchPrivacy":@[@"FTTouchPrivacyLevelHide", @"FTTouchPrivacyLevelShow"],
            @"textAndInputPrivacy":@[@"FTTextAndInputPrivacyLevelMaskAll", @"FTTextAndInputPrivacyLevelMaskAllInputs", @"FTTextAndInputPrivacyLevelMaskSensitiveInputs"],
            @"imagePrivacy":@[@"FTImagePrivacyLevelMaskAll", @"FTImagePrivacyLevelMaskNonBundledOnly", @"FTImagePrivacyLevelMaskNone"]};
        NSMutableDictionary *normalizedSDK = [NSMutableDictionary new];
        for (NSString *group in sdk) {
            Check([sdk[group] isKindOfClass:NSDictionary.class], @"SDK group must be an object");
            NSMutableDictionary *values = [sdk[group] mutableCopy]; NSDictionary *reference = defaults[@"sdk_config"][group];
            for (NSString *key in optional[group]) if (!values[key]) values[key] = reference[key];
            Check([values isKindOfClass:NSDictionary.class] && [[NSSet setWithArray:values.allKeys] isEqualToSet:[NSSet setWithArray:reference.allKeys]], [@"Unknown or missing SDK fields: " stringByAppendingString:group]);
            for (NSString *key in values) {
                id value = values[key], base = reference[key];
                if ([base isKindOfClass:NSString.class]) {
                    Check(enums[key] ? [enums[key] containsObject:value] : [value isEqual:base], [@"Unsupported enum: " stringByAppendingString:key]);
                } else if (CFGetTypeID((__bridge CFTypeRef)base) == CFBooleanGetTypeID()) {
                    Check([value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value) == CFBooleanGetTypeID(), [key stringByAppendingString:@" must be boolean"]);
                } else if ([key isEqual:@"syncPageSize"]) Number(value, 5, 10000, YES, key);
                else if ([key isEqual:@"syncSleepTime"]) Number(value, 0, 5000, YES, key);
                else if ([key isEqual:@"dbCacheLimit"]) Number(value, 30*1024*1024, 1024*1024*1024, YES, key);
                else if ([key isEqual:@"logCacheLimitCount"]) Number(value, 1000, 2147483647, YES, key);
                else if ([key isEqual:@"rumCacheLimitCount"]) Number(value, 10000, 2147483647, YES, key);
                else Number(value, 0, 100, YES, key);
            }
            normalizedSDK[group] = values;
        }
        Check(![sdk[@"FTSessionReplayConfig"][@"externalRecorderMode"] boolValue], @"UIKit host requires native recorder mode");
        Check(![sdk[@"FTSDKConfig"][@"remoteConfiguration"] boolValue], @"Remote configuration must remain off for reproducible runs");
        Check(![sdk[@"FTSDKConfig"][@"enableSDKDebugLog"] boolValue], @"Debug logs disabled in resource measurements");
        Check(![sdk[@"FTRumConfig"][@"enableTraceUserResource"] boolValue], @"Manual resource producer requires automatic resource tracking off");
        Check(![sdk[@"FTTraceConfig"][@"enableAutoTrace"] boolValue], @"Manual trace headers require automatic trace injection off");
        NSDictionary *measurement = dictionary[@"measurement"];
        Check([measurement isKindOfClass:NSDictionary.class] && [[NSSet setWithArray:measurement.allKeys] isEqualToSet:[NSSet setWithArray:[defaults[@"measurement"] allKeys]]], @"Invalid measurement fields");
        Number(measurement[@"sample_interval_ms"], 1000, 5000, YES, @"sample_interval_ms");
        Check([measurement[@"build_type"] isEqual:@"release"] && [measurement[@"physical_device_required"] isEqual:@YES], @"Use release/physical-device requirement; simulator results remain functional only");
        Check([dictionary[@"connection"] isEqual:defaults[@"connection"]], @"Inject connection values through private runtime fields");
        Check([dictionary[@"sdk_reference_version"] isEqual:defaults[@"sdk_reference_version"]], @"Profile SDK version must match pinned build");
        PerfConfig *config = [self new];
        // Round-trip removes mutable aliases retained by the editor.
        NSMutableDictionary *normalized = [dictionary mutableCopy]; normalized[@"sdk_config"] = normalizedSDK;
        config->_profile = [NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:normalized options:0 error:nil] options:0 error:nil];
        config->_workload = config.profile[@"workload"];
        config->_modules = config.profile[@"modules"];
        config->_sdk = config.profile[@"sdk_config"];
        config.datakitURL = @""; config.datawayURL = @""; config.clientToken = @"";
        config.rumAppID = @"perf_offline_rum_app";
        config.requestURL = @"https://example.com/";
        return config;
    } @catch (NSException *exception) {
        if (error) *error = [NSError errorWithDomain:@"PerfConfig" code:1 userInfo:@{NSLocalizedDescriptionKey:exception.reason ?: @"Invalid configuration"}];
        return nil;
    }
}
- (BOOL)browsing { return [@[@"browsing_v4",@"browsing_v5"] containsObject:self.profile[@"scenario_workload"][@"kind"]]; }
- (BOOL)validateConnection:(NSError **)error {
    NSString *reason = nil;
    if (self.datakitURL.length && self.datawayURL.length) reason = @"Choose Datakit or Dataway, not both";
    if (self.datawayURL.length && !self.clientToken.length) reason = @"Dataway requires a client token";
    for (NSString *value in @[self.datakitURL, self.datawayURL, self.requestURL]) {
        if (!value.length) continue;
        NSURL *url = [NSURL URLWithString:value];
        if (!url.host.length || ![@[@"http", @"https"] containsObject:url.scheme.lowercaseString]) reason = @"URLs must use HTTP(S) with a host";
    }
    if (!self.requestURL.length) reason = @"A workload HTTP URL is required";
    if ([self.modules[@"rum"] boolValue] && !self.rumAppID.length) reason = @"RUM app ID is required";
    if (reason && error) *error = [NSError errorWithDomain:@"PerfConfig" code:2 userInfo:@{NSLocalizedDescriptionKey:reason}];
    return reason == nil;
}
- (NSDictionary *)redacted {
    NSMutableDictionary *result = [self.profile mutableCopy];
    result[@"configuration_only"] = @NO;
    result[@"connection"] = @{@"mode":self.datawayURL.length ? @"dataway" : self.datakitURL.length ? @"datakit" : @"offline",
                              @"dataway_url_present":@(self.datawayURL.length > 0), @"datakit_url_present":@(self.datakitURL.length > 0),
                              @"client_token_present":@(self.clientToken.length > 0), @"rum_app_id_present":@(self.rumAppID.length > 0),
                              @"http_request_url_present":@(self.requestURL.length > 0)};
    return result;
}
@end
