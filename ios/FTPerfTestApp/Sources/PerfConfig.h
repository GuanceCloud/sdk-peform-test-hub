#import <Foundation/Foundation.h>

@interface PerfConfig : NSObject
@property(nonatomic, readonly) NSDictionary *profile;
@property(nonatomic, readonly) NSDictionary *workload;
@property(nonatomic, readonly) NSDictionary *modules;
@property(nonatomic, readonly) NSDictionary *sdk;
@property(nonatomic, readonly) BOOL browsing;
@property(nonatomic, copy) NSString *datakitURL;
@property(nonatomic, copy) NSString *datawayURL;
@property(nonatomic, copy) NSString *clientToken;
@property(nonatomic, copy) NSString *rumAppID;
@property(nonatomic, copy) NSString *requestURL;
+ (NSDictionary *)defaultProfile;
+ (instancetype)fromDictionary:(NSDictionary *)dictionary error:(NSError **)error;
- (NSDictionary *)redacted;
- (BOOL)validateConnection:(NSError **)error;
@end
