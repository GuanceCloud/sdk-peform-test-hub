#import <XCTest/XCTest.h>
#import "PerfBrowsingWorkload.h"
#import "PerfConfig.h"
#import "PerfBrowsingSceneView.h"

@interface PerfBrowsingWorkloadTests : XCTestCase
@end
@implementation PerfBrowsingWorkloadTests
- (void)testLightAndMediumRetainTheSameBusinessCadence {
    PerfBrowsingWorkload *light=[[PerfBrowsingWorkload alloc] initWithSeconds:180 medium:NO rate:50];
    PerfBrowsingWorkload *medium=[[PerfBrowsingWorkload alloc] initWithSeconds:180 medium:YES rate:50];
    XCTAssertEqual(light.count,90); XCTAssertEqual(medium.count,9000);
    XCTAssertEqual([light planned:PerfBrowsingHTTP],90);
    XCTAssertEqual([light planned:PerfBrowsingLog],69);
    XCTAssertEqual([light planned:PerfBrowsingAction],39);
    XCTAssertEqual([medium planned:PerfBrowsingLog],9000);
    XCTAssertEqual([medium planned:PerfBrowsingAction],9000);
    for (NSNumber *flag in @[@(PerfBrowsingImage),@(PerfBrowsingView),@(PerfBrowsingScroll)])
        XCTAssertEqual([light planned:flag.unsignedIntegerValue],[medium planned:flag.unsignedIntegerValue]);
    for (NSUInteger i=0;i<light.count;i++) {
        PerfBrowsingStep *step=[light step:i];
        PerfBrowsingStep *mixed=[medium step:(NSUInteger)([light offsetSeconds:i]*50)];
        XCTAssertEqual(step.flags|PerfBrowsingLog|PerfBrowsingAction,mixed.flags);
        XCTAssertEqualObjects(step.page,mixed.page); XCTAssertEqual(step.ui,mixed.ui);
    }
    XCTAssertEqual([[PerfBrowsingWorkload logMessage:9000] lengthOfBytesUsingEncoding:NSUTF8StringEncoding],256);
}
- (void)testOlderSavedProfilesRemainLegacyAndBrowsingRejectsPartialCycles {
    NSMutableDictionary *profile=[NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:PerfConfig.defaultProfile options:0 error:nil] options:NSJSONReadingMutableContainers error:nil];
    [profile removeObjectForKey:@"scenario_workload"];
    PerfConfig *legacy=[PerfConfig fromDictionary:profile error:nil]; XCTAssertNotNil(legacy); XCTAssertFalse(legacy.browsing);
    profile[@"scenario_workload"]=@{@"kind":@"browsing_v4"};
    profile[@"workload"][@"duration_seconds"]=@180; profile[@"workload"][@"warmup_seconds"]=@60;
    profile[@"workload"][@"light_rate_per_second"]=@1; profile[@"workload"][@"medium_rate_per_second"]=@50;
    XCTAssertTrue([PerfConfig fromDictionary:profile error:nil].browsing);
    profile[@"workload"][@"duration_seconds"]=@61;
    XCTAssertNil([PerfConfig fromDictionary:profile error:nil]);
}
- (void)testImageDisplayRejectsHiddenOrOffscreenScenes {
    XCTAssertTrue(NSThread.isMainThread);
    UIWindow *previous=nil;
    UIWindowScene *scene=nil;
    for (UIScene *candidate in UIApplication.sharedApplication.connectedScenes)
        if([candidate isKindOfClass:UIWindowScene.class] && candidate.activationState==UISceneActivationStateForegroundActive) scene=(UIWindowScene *)candidate;
    for (UIWindow *window in scene.windows) if(window.isKeyWindow) previous=window;
    UIWindow *window=scene ? [[UIWindow alloc] initWithWindowScene:scene] : [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    window.rootViewController=[UIViewController new]; [window makeKeyAndVisible];
    PerfBrowsingSceneView *view=[[PerfBrowsingSceneView alloc] initWithFrame:CGRectMake(16,60,window.bounds.size.width-32,300)];
    [window.rootViewController.view addSubview:view]; [window layoutIfNeeded];
    PerfBrowsingWorkload *plan=[[PerfBrowsingWorkload alloc] initWithSeconds:60 medium:NO rate:50];
    UIImage *image=[[[UIGraphicsImageRenderer alloc] initWithSize:CGSizeMake(128,64)] imageWithActions:^(UIGraphicsImageRendererContext *context) {
        [UIColor.systemBlueColor setFill]; UIRectFill(CGRectMake(0,0,128,64));
    }];
    @try {
        XCTAssertTrue([view apply:[plan step:0] image:nil]);
        XCTAssertTrue([view apply:[plan step:3] image:image]);
        view.hidden=YES; XCTAssertFalse([view apply:[plan step:3] image:image]); view.hidden=NO;
        view.superview.hidden=YES; XCTAssertFalse([view apply:[plan step:3] image:image]); view.superview.hidden=NO;
        view.frame=CGRectOffset(view.frame,0,window.bounds.size.height);
        XCTAssertFalse([view apply:[plan step:3] image:image]);
    } @finally { window.hidden=YES; [previous makeKeyWindow]; }
}
@end
