#import <XCTest/XCTest.h>

@interface FTPerfHost : NSObject
+ (NSURL *)root;
+ (NSString *)invoke:(NSString *)message;
@end

// Use the production parser against an isolated directory. No SDK or gate calls.
static NSURL *fixtureRoot;
@interface FTPerfImportFixtureHost : FTPerfHost
@end
@implementation FTPerfImportFixtureHost
+ (NSURL *)root { return fixtureRoot; }
@end

@interface FTPerfHostImportTests : XCTestCase
@end
@implementation FTPerfHostImportTests
- (void)setUp {
    [super setUp];
    fixtureRoot = [NSURL fileURLWithPath:[NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString] isDirectory:YES];
    XCTAssertTrue([NSFileManager.defaultManager createDirectoryAtURL:fixtureRoot withIntermediateDirectories:YES attributes:nil error:nil]);
}
- (void)tearDown {
    [NSFileManager.defaultManager removeItemAtURL:fixtureRoot error:nil];
    fixtureRoot = nil;
    [super tearDown];
}
- (NSDictionary *)loadCase {
    NSString *response = [FTPerfImportFixtureHost invoke:@"{\"action\":\"load_case\"}"];
    return [NSJSONSerialization JSONObjectWithData:[response dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
}
- (void)write:(NSData *)contents {
    XCTAssertTrue([contents writeToURL:[fixtureRoot URLByAppendingPathComponent:@"next-case.json"] atomically:YES]);
}
- (void)testMissingFileAndObjectImport {
    NSDictionary *missing = self.loadCase;
    XCTAssertEqualObjects(missing[@"ok"], @YES);
    XCTAssertEqualObjects(missing[@"data"][@"available"], @NO);
    [self write:[@"{\"execution\":{\"matrix_case_id\":\"fixture-only\"}}" dataUsingEncoding:NSUTF8StringEncoding]];
    NSDictionary *loaded = self.loadCase;
    XCTAssertEqualObjects(loaded[@"ok"], @YES);
    XCTAssertEqualObjects(loaded[@"data"][@"profile"][@"execution"][@"matrix_case_id"], @"fixture-only");
    XCTAssertEqual([NSFileManager.defaultManager contentsOfDirectoryAtPath:fixtureRoot.path error:nil].count, 1u);
}
- (void)testLaunchOptionsDefaultToManualSingleRun {
    NSString *response = [FTPerfImportFixtureHost invoke:@"{\"action\":\"launch_options\"}"];
    NSDictionary *result = [NSJSONSerialization JSONObjectWithData:[response dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
    XCTAssertEqualObjects(result[@"ok"], @YES);
    XCTAssertEqualObjects(result[@"data"][@"auto_run"], @NO);
    XCTAssertEqualObjects(result[@"data"][@"mode"], @"single");
}
- (void)testMalformedScalarAndOversizedProfilesAreRejected {
    for (NSString *value in @[@"{", @"[]", @"null", @"12", @""]) {
        [self write:[value dataUsingEncoding:NSUTF8StringEncoding]];
        XCTAssertEqualObjects(self.loadCase[@"ok"], @NO);
    }
    NSMutableData *contents = [[@"{}" dataUsingEncoding:NSUTF8StringEncoding] mutableCopy];
    [contents appendData:[[@" " stringByPaddingToLength:65534 withString:@" " startingAtIndex:0] dataUsingEncoding:NSUTF8StringEncoding]];
    [self write:contents]; XCTAssertEqualObjects(self.loadCase[@"ok"], @YES);
    [contents appendData:[@" " dataUsingEncoding:NSUTF8StringEncoding]];
    [self write:contents]; XCTAssertEqualObjects(self.loadCase[@"ok"], @NO);
}
- (void)testDirectoryAndSymlinkCannotBeImported {
    NSURL *path = [fixtureRoot URLByAppendingPathComponent:@"next-case.json"];
    XCTAssertTrue([NSFileManager.defaultManager createDirectoryAtURL:path withIntermediateDirectories:NO attributes:nil error:nil]);
    XCTAssertEqualObjects(self.loadCase[@"ok"], @NO);
    [NSFileManager.defaultManager removeItemAtURL:path error:nil];
    NSURL *target = [fixtureRoot URLByAppendingPathComponent:@"source.json"];
    XCTAssertTrue([[@"{}" dataUsingEncoding:NSUTF8StringEncoding] writeToURL:target atomically:YES]);
    XCTAssertTrue([NSFileManager.defaultManager createSymbolicLinkAtURL:path withDestinationURL:target error:nil]);
    XCTAssertEqualObjects(self.loadCase[@"ok"], @NO);
}
@end
