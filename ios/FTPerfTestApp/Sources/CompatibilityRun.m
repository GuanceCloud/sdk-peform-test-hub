#import "CompatibilityRun.h"
#import "PerfCompatibilityProbes.h"
#import "SDKAdapter.h"
#import "PerfSDKDiagnostics.h"
#import <GuanceSDK/FTSDKAgent.h>
#import <GuanceSDK/FTWKWebViewHandler.h>
#import <WebKit/WebKit.h>
#import <sys/utsname.h>

@interface PerfCompatibilityPage : UIViewController
@property(nonatomic, copy) void (^appeared)(void);
@property(nonatomic, copy) void (^cancel)(void);
@property NSDictionary<NSString *, UIView *> *privacyFixtures;
- (NSDictionary *)fixtureGeometry;
@end
@implementation PerfCompatibilityPage
- (void)viewDidLoad {
    [super viewDidLoad]; self.view.backgroundColor = UIColor.systemBackgroundColor;
    self.navigationItem.rightBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"Stop" style:UIBarButtonItemStylePlain target:self action:@selector(stop)];
    UILabel *label = [UILabel new]; label.text = @"SYNTHETIC-STATIC-LABEL"; label.numberOfLines = 0;
    UITextField *plain = [UITextField new]; plain.borderStyle = UITextBorderStyleRoundedRect; plain.text = @"SYNTHETIC-PUBLIC-INPUT";
    UITextField *secure = [UITextField new]; secure.borderStyle = UITextBorderStyleRoundedRect; secure.secureTextEntry = YES; secure.text = @"SYNTHETIC-SECURE-INPUT";
    UIGraphicsImageRenderer *renderer = [[UIGraphicsImageRenderer alloc] initWithSize:CGSizeMake(72, 72)];
    UIImage *fixtureImage = [renderer imageWithActions:^(UIGraphicsImageRendererContext *context) {
        [UIColor.systemTealColor setFill]; UIRectFill(CGRectMake(0, 0, 72, 72));
        [UIColor.whiteColor setFill]; [[UIBezierPath bezierPathWithOvalInRect:CGRectMake(18, 18, 36, 36)] fill];
    }];
    UIImageView *image = [[UIImageView alloc] initWithImage:fixtureImage]; image.contentMode = UIViewContentModeScaleAspectFit;
    self.privacyFixtures = @{@"static_text":label, @"plain_input":plain, @"secure_input":secure, @"generated_image":image};
    [image.heightAnchor constraintEqualToConstant:72].active = YES;
    UIStackView *stack = [[UIStackView alloc] initWithArrangedSubviews:@[label, plain, secure, image]]; stack.axis = UILayoutConstraintAxisVertical; stack.spacing = 16; stack.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:stack];
    [NSLayoutConstraint activateConstraints:@[[stack.topAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.topAnchor constant:24], [stack.leadingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.leadingAnchor constant:20], [stack.trailingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.trailingAnchor constant:-20]]];
}
- (void)viewDidAppear:(BOOL)animated { [super viewDidAppear:animated]; if (self.appeared) self.appeared(); }
- (NSDictionary *)fixtureGeometry {
    NSMutableDictionary *rects = [NSMutableDictionary new];
    for (NSString *key in self.privacyFixtures) {
        UIView *view = self.privacyFixtures[key]; CGRect rect = [view convertRect:view.bounds toView:self.view.window];
        rects[key] = @{@"x":@(rect.origin.x), @"y":@(rect.origin.y), @"width":@(rect.size.width), @"height":@(rect.size.height)};
    }
    return @{@"fixtures":rects, @"coordinate_space":@"window_points", @"screen_name":NSStringFromClass(self.class)};
}
- (void)stop { if (self.cancel) self.cancel(); }
@end
// Distinct classes give automatic RUM view tracking distinct screen names.
@interface PerfCompatibilityHome : PerfCompatibilityPage @end
@implementation PerfCompatibilityHome @end
@interface PerfCompatibilityDetail : PerfCompatibilityPage @end
@implementation PerfCompatibilityDetail @end
@interface PerfCompatibilityWeb : PerfCompatibilityPage @end
@implementation PerfCompatibilityWeb @end

@interface CompatibilityRun () <WKNavigationDelegate>
@property(nonatomic) BOOL running;
@property(nonatomic) RunStore *store;
@property SDKAdapter *adapter;
@property PerfConfig *config;
@property UITabBarController *tabs;
@property UINavigationController *nativeNavigation;
@property PerfCompatibilityWeb *webPage;
@property WKWebView *webView;
@property NSMutableArray<NSDictionary *> *cases;
@property NSMutableDictionary *metadata;
@property(nonatomic, weak) UIViewController *presenter;
@property NSInteger homeAppearances, webLoads;
@property double started;
@property BOOL observationsComplete, manualViewStopped;
@end

@implementation CompatibilityRun
- (void)record:(NSString *)caseID status:(NSString *)status reason:(NSString *)reason details:(NSDictionary *)details {
    if (!self.running) return;
    NSDictionary *row = @{@"run_id":self.store.runID, @"case_id":caseID, @"status":status, @"reason":reason,
        @"start_time_ms":PerfWallTime(), @"elapsed_ms":@((PerfNow()-self.started)*1000),
        @"compatibility_contract_version":@1, @"details":details ?: @{}};
    [self.cases addObject:row]; [self.store append:@"compatibility.jsonl" object:row];
}
- (void)after:(NSTimeInterval)seconds perform:(void (^)(CompatibilityRun *run))block {
    __weak typeof(self) weakSelf = self;
    NSString *runID = self.store.runID;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, seconds*NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        CompatibilityRun *run = weakSelf; if (run.running && [run.store.runID isEqual:runID]) block(run);
    });
}
- (void)start:(PerfConfig *)config presenter:(UIViewController *)presenter {
    NSAssert(NSThread.isMainThread, @"Compatibility UI must start on main thread");
    if (self.running) return;
    NSError *error;
    if (![config validateConnection:&error] || ![config.modules[@"rum"] boolValue]) {
        if (self.completion) self.completion(error.localizedDescription ?: @"UIKit/WebView compatibility requires the RUM module"); return;
    }
    self.running = YES; self.started = PerfNow(); self.config = config; self.presenter = presenter;
    self.cases = [NSMutableArray new]; self.homeAppearances = self.webLoads = 0;
    self.observationsComplete = self.manualViewStopped = NO;
    self.store = [[RunStore alloc] initWithRunID:[NSString stringWithFormat:@"%@-%@", PerfWallTime(), NSUUID.UUID.UUIDString.lowercaseString]];
    struct utsname system; uname(&system);
#if DEBUG
    NSString *build = @"debug";
#else
    NSString *build = @"release";
#endif
    self.metadata = [@{@"schema_version":@2, @"run_id":self.store.runID, @"platform":@"ios", @"native_platform":@"ios",
        @"scenario":@"compatibility_ui", @"run_kind":@"compatibility", @"start_time_ms":PerfWallTime(),
        @"sdk_version":PerfSDKDiagnostics.SDKVersion, @"session_replay_version":PerfSDKDiagnostics.SDKVersion, @"build_type":build,
        @"performance_eligible":@NO, @"requested_config":config.redacted,
        @"transport_observation_seconds":@20,
        @"device":@{@"model":[NSString stringWithUTF8String:system.machine], @"os_version":UIDevice.currentDevice.systemVersion, @"simulator":TARGET_OS_SIMULATOR ? @YES : @NO},
        @"evidence_scope":@"UIKit lifecycle and local WKWebView JS invocation. No performance measurement or SDK ingestion assertion."} mutableCopy];
    [self.store write:@"run.json" object:self.metadata];
    [self.store write:@"summary.json" object:@{@"run_id":self.store.runID, @"status":@"running"}];
    self.adapter = [SDKAdapter new];
    @try {
        [self.adapter start:config]; self.metadata[@"effective_config"] = self.adapter.effective;
        // Public run-scoped context lets the collector distinguish this UI run
        // without exposing private app/session configuration.
        [FTSDKAgent appendRUMGlobalContext:@{@"perf_ui_run_id":self.store.runID}];
        self.metadata[@"probe_context"] = @{@"perf_ui_run_id":self.store.runID};
        [self.store write:@"run.json" object:self.metadata];
        [self record:@"sdk.init" status:@"passed" reason:@"Public initialization returned; ingestion is not inferred" details:nil];
        for (NSDictionary *probe in [PerfCompatibilityProbes runWithAdapter:self.adapter config:config runID:self.store.runID]) {
            [self.cases addObject:probe]; [self.store append:@"compatibility.jsonl" object:probe];
        }
        if (![config.sdk[@"FTRumConfig"][@"enableTraceUserView"] boolValue]) [self.adapter startView:@"compatibility_ui" runID:self.store.runID];
    } @catch (NSException *exception) {
        [self record:@"sdk.init" status:@"failed" reason:exception.name details:nil]; [self finish:@"failed"]; return;
    }
    __weak typeof(self) weakSelf = self;
    PerfCompatibilityHome *home = [PerfCompatibilityHome new]; home.title = @"UIKit fixtures";
    home.cancel = ^{ [weakSelf stop]; }; home.appeared = ^{ [weakSelf homeAppeared]; };
    self.nativeNavigation = [[UINavigationController alloc] initWithRootViewController:home];
    self.nativeNavigation.tabBarItem.title = @"UIKit";
    self.webPage = [PerfCompatibilityWeb new]; self.webPage.title = @"WKWebView bridge";
    self.webPage.cancel = ^{ [weakSelf stop]; }; self.webPage.appeared = ^{ [weakSelf webAppeared]; };
    UINavigationController *webNavigation = [[UINavigationController alloc] initWithRootViewController:self.webPage]; webNavigation.tabBarItem.title = @"WebView";
    self.tabs = [UITabBarController new]; self.tabs.viewControllers = @[self.nativeNavigation, webNavigation]; self.tabs.modalPresentationStyle = UIModalPresentationFullScreen;
    // Prevent user navigation from racing the deterministic sequence; Stop remains available.
    self.tabs.tabBar.userInteractionEnabled = NO;
    [presenter presentViewController:self.tabs animated:YES completion:nil];
    [self after:45 perform:^(CompatibilityRun *run) {
        [run record:@"ui.timeout" status:@"failed" reason:@"UIKit/WebKit sequence or transport observation exceeded its deadline" details:nil]; [run finish:@"failed"];
    }];
}
- (void)homeAppeared {
    if (!self.running) return;
    self.homeAppearances++;
    if (self.homeAppearances == 1) {
        [self record:@"uikit.root_appeared" status:@"passed" reason:@"Root viewDidAppear observed after SDK initialization" details:[(PerfCompatibilityPage *)self.nativeNavigation.topViewController fixtureGeometry]];
        [self after:1 perform:^(CompatibilityRun *run) {
            PerfCompatibilityDetail *detail = [PerfCompatibilityDetail new]; detail.title = @"Pushed UIKit scene"; detail.navigationItem.hidesBackButton = YES;
            __weak CompatibilityRun *weakRun = run;
            detail.cancel = ^{ [weakRun stop]; };
            detail.appeared = ^{
                CompatibilityRun *active = weakRun;
                [active record:@"uikit.push" status:@"passed" reason:@"Pushed viewDidAppear observed" details:[(PerfCompatibilityPage *)active.nativeNavigation.topViewController fixtureGeometry]];
                [active after:1 perform:^(CompatibilityRun *r) { [r.nativeNavigation popViewControllerAnimated:YES]; }];
            };
            run.nativeNavigation.interactivePopGestureRecognizer.enabled = NO;
            [run.nativeNavigation pushViewController:detail animated:YES];
        }];
    } else if (self.homeAppearances == 2) {
        [self record:@"uikit.pop" status:@"passed" reason:@"Root viewDidAppear observed after pop" details:[(PerfCompatibilityPage *)self.nativeNavigation.topViewController fixtureGeometry]];
        [self after:1 perform:^(CompatibilityRun *run) { run.tabs.selectedIndex = 1; }];
    }
}
- (void)webAppeared {
    if (!self.running || self.webView) return;
    [self record:@"uikit.tab_switch" status:@"passed" reason:@"Web tab viewDidAppear observed after tab selection" details:nil];
    WKWebViewConfiguration *configuration = [WKWebViewConfiguration new]; configuration.websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore;
    self.webView = [[WKWebView alloc] initWithFrame:CGRectZero configuration:configuration]; self.webView.navigationDelegate = self; self.webView.translatesAutoresizingMaskIntoConstraints = NO;
    // Public API must be called before loading the first page.
    [[FTWKWebViewHandler sharedInstance] enableWebView:self.webView];
    [self.webPage.view addSubview:self.webView];
    [NSLayoutConstraint activateConstraints:@[[self.webView.leadingAnchor constraintEqualToAnchor:self.webPage.view.leadingAnchor], [self.webView.trailingAnchor constraintEqualToAnchor:self.webPage.view.trailingAnchor], [self.webView.topAnchor constraintEqualToAnchor:self.webPage.view.safeAreaLayoutGuide.topAnchor], [self.webView.bottomAnchor constraintEqualToAnchor:self.webPage.view.safeAreaLayoutGuide.bottomAnchor]]];
    [self loadPage];
}
- (void)loadPage {
    [self.webView loadHTMLString:@"<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'></head><body style='font:18px system-ui;padding:20px'><h1>WKWebView fixture</h1><p>Synthetic local content. Bridge injection and invocation are checked on two document loads.</p><input value='SYNTHETIC-WEB-INPUT'><input type='password' value='SYNTHETIC-WEB-SECRET'></body></html>" baseURL:nil];
}
- (void)webView:(WKWebView *)webView didFinishNavigation:(WKNavigation *)navigation {
    if (!self.running) return;
    self.webLoads++;
    NSString *caseID = self.webLoads == 1 ? @"webview.first_document" : @"webview.second_document";
    [self record:caseID status:@"passed" reason:@"WKNavigationDelegate didFinishNavigation observed for local HTML" details:nil];
    NSString *webViewID = NSUUID.UUID.UUIDString;
    NSDictionary *event = @{@"name":@"rum", @"data":@{@"measurement":@"view", @"time":PerfWallTime(),
        @"tags":@{@"view_id":webViewID, @"view_name":caseID, @"service":@"ft-perf-web-fixture", @"run_id":self.store.runID},
        @"fields":@{@"time_spent":@1000000, @"is_active":@YES, @"view_action_count":@0, @"view_resource_count":@0, @"view_error_count":@0}}};
    NSString *json = [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:event options:0 error:nil] encoding:NSUTF8StringEncoding];
    // Matches the pinned SDK's sample.html protocol. sendEvent has no native acknowledgement.
    NSString *script = [NSString stringWithFormat:@"(()=>{const available=typeof FTWebViewJavascriptBridge !== 'undefined' && typeof FTWebViewJavascriptBridge.sendEvent === 'function'; if(!available)return {bridge_present:false,invoked:false}; FTWebViewJavascriptBridge.sendEvent(JSON.stringify(%@)); return {bridge_present:true,invoked:true};})()", json];
    __weak typeof(self) weakSelf = self;
    [webView evaluateJavaScript:script completionHandler:^(id result, NSError *error) {
        CompatibilityRun *run = weakSelf; if (!run.running) return;
        BOOL passed = !error && [result isKindOfClass:NSDictionary.class] && [result[@"bridge_present"] boolValue] && [result[@"invoked"] boolValue];
        [run record:[caseID stringByAppendingString:@".bridge"] status:passed ? @"passed" : @"failed"
            reason:passed ? @"Injected bridge exists and JS sendEvent returned without exception; native handling and ingestion are unverified" : @"Bridge injection or JS invocation failed"
            details:@{@"bridge_present":([result isKindOfClass:NSDictionary.class] && [result[@"bridge_present"] boolValue]) ? @YES : @NO, @"invoked":@(passed), @"web_view_id":webViewID, @"error_domain":error.domain ?: NSNull.null, @"error_code":error ? @(error.code) : NSNull.null}];
        if (!passed) { [run finish:@"failed"]; return; }
        if (run.webLoads == 1) [run after:1 perform:^(CompatibilityRun *r) { [r loadPage]; }];
        else [run after:1 perform:^(CompatibilityRun *r) { [r completeObservations]; }];
    }];
}
- (void)webView:(WKWebView *)webView didFailNavigation:(WKNavigation *)navigation withError:(NSError *)error { [self navigationFailed:error]; }
- (void)webView:(WKWebView *)webView didFailProvisionalNavigation:(WKNavigation *)navigation withError:(NSError *)error { [self navigationFailed:error]; }
- (void)webViewWebContentProcessDidTerminate:(WKWebView *)webView { [self navigationFailed:nil]; }
- (void)navigationFailed:(NSError *)error {
    if (!self.running) return;
    [self record:@"webview.navigation" status:@"failed" reason:@"WebKit load failed or content process terminated" details:@{@"error_domain":error.domain ?: @"WebContentProcess", @"error_code":error ? @(error.code) : NSNull.null}]; [self finish:@"failed"];
}
- (void)completeObservations {
    if (!self.running || self.observationsComplete) return;
    self.observationsComplete = YES;
    BOOL replay = [self.config.modules[@"replay"] boolValue];
    [self record:@"replay.context" status:replay ? @"observed" : @"skipped" reason:replay ? @"Public currentExternalRUMContext presence sampled; presence alone does not prove recording or privacy" : @"Replay module disabled" details:replay ? @{@"context_present":@([self.adapter hasReplayContext])} : nil];
    [self record:@"uikit.rum_association" status:@"pending" reason:@"Review emitted RUM views against root/push/pop/tab lifecycle; callbacks alone do not prove SDK tracking" details:nil];
    [self record:@"webview.rum_association" status:@"pending" reason:@"Verify emitted web events and native session/view association using independent SDK/backend evidence" details:nil];
    [self record:@"replay.privacy" status:replay ? @"pending" : @"skipped" reason:replay ? @"Review recorded UIKit and WebView synthetic text, secure inputs and image with the requested privacy settings" : @"Replay module disabled" details:nil];
    // Let automatic tracking observe the final Web controller disappearance while
    // the SDK is alive. Keep connection fields hidden until shutdown completes.
    __weak typeof(self) weakSelf = self;
    [self.presenter dismissViewControllerAnimated:YES completion:^{
        CompatibilityRun *run = weakSelf; if (!run.running) return;
        [run record:@"uikit.dismiss" status:@"passed" reason:@"Compatibility controller dismissal completed while SDK tracking was enabled" details:nil];
        if (![run.config.sdk[@"FTRumConfig"][@"enableTraceUserView"] boolValue]) {
            [run.adapter stopView]; run.manualViewStopped = YES;
        }
        [run after:0.5 perform:^(CompatibilityRun *r) {
            [r.adapter flush];
            // Replay assets have their own file-age/upload scheduler. A RUM flush
            // is not a synchronous Replay asset flush; retain the normal scheduler.
            // Keep enabled/disabled controls on the same observation window.
            NSTimeInterval observation = 20;
            [r record:@"sdk.flush" status:@"passed" reason:@"Public flushSyncData returned; observing transport without inferring Replay flush or backend ingestion" details:@{@"observation_seconds":@(observation)}];
            [r after:observation perform:^(CompatibilityRun *finished) { [finished finish:@"completed"]; }];
        }];
    }];
}
- (void)stop { if (self.running) [self finish:@"stopped"]; }
- (void)finish:(NSString *)status {
    if (!self.running) return;
    self.running = NO; self.webView.navigationDelegate = nil; [self.webView stopLoading];
    @try {
        if (![self.config.sdk[@"FTRumConfig"][@"enableTraceUserView"] boolValue] && !self.manualViewStopped) [self.adapter stopView];
        [self.adapter shutdown];
    } @catch (NSException *exception) { status = @"failed"; }
    // Save terminal status before dismissing; lifecycle callbacks cannot append after finalization.
    if (self.store.writeError) status = @"failed";
    [self.store write:@"summary.json" object:@{@"run_id":self.store.runID, @"status":status, @"end_time_ms":PerfWallTime(),
        @"duration_ms":@((PerfNow()-self.started)*1000), @"run_kind":@"compatibility", @"performance_eligible":@NO,
        @"acceptance_status":@"pending", @"compatibility":self.cases, @"write_error":self.store.writeError ?: NSNull.null}];
    NSString *message = [NSString stringWithFormat:@"Compatibility %@ · %@ · acceptance pending", status, self.store.runID];
    void (^cleanup)(void) = ^{
        // Release the WebKit scene after dismissal so a later SDK-on workload does
        // not retain an offscreen compatibility document or its content process.
        self.webView = nil; self.webPage = nil; self.tabs = nil; self.nativeNavigation = nil;
        self.presenter = nil; self.adapter = nil;
        if (self.completion) self.completion(message);
    };
    if (self.tabs.presentingViewController) [self.presenter dismissViewControllerAnimated:YES completion:cleanup];
    else cleanup();
}
@end
