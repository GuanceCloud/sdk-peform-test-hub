#import <UIKit/UIKit.h>
#import "AppDelegate.h"

@interface AppDelegate (FTPerfSceneConnection)
- (void)ft_connectWindowScene:(UIWindowScene *)scene;
@end

@interface FTPerfHost : NSObject
+ (void)refreshTestScreenAwake;
@end

/** One UIKit scene owns the existing Creator window and C++ engine lifecycle. */
@interface FTPerfSceneDelegate : UIResponder <UIWindowSceneDelegate>
@property(nonatomic, strong) UIWindow *window;
@end

@implementation FTPerfSceneDelegate
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session
      options:(UISceneConnectionOptions *)connectionOptions {
    if (![scene isKindOfClass:UIWindowScene.class]) return;
    AppDelegate *delegate = (AppDelegate *)UIApplication.sharedApplication.delegate;
    [delegate ft_connectWindowScene:(UIWindowScene *)scene];
    self.window = delegate.window;
}

- (void)sceneWillResignActive:(UIScene *)scene {
    NSLog(@"FTPerfScene lifecycle: willResignActive");
    if (self.window) [UIApplication.sharedApplication.delegate applicationWillResignActive:UIApplication.sharedApplication];
}

- (void)sceneDidBecomeActive:(UIScene *)scene {
    NSLog(@"FTPerfScene lifecycle: didBecomeActive");
    if (self.window) [UIApplication.sharedApplication.delegate applicationDidBecomeActive:UIApplication.sharedApplication];
    [FTPerfHost refreshTestScreenAwake];
}

- (void)sceneDidEnterBackground:(UIScene *)scene {
    NSLog(@"FTPerfScene lifecycle: didEnterBackground");
    if (self.window) [UIApplication.sharedApplication.delegate applicationDidEnterBackground:UIApplication.sharedApplication];
}

- (void)sceneWillEnterForeground:(UIScene *)scene {
    NSLog(@"FTPerfScene lifecycle: willEnterForeground");
    if (self.window) [UIApplication.sharedApplication.delegate applicationWillEnterForeground:UIApplication.sharedApplication];
}
@end
