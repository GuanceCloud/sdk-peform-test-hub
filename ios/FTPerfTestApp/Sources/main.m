#import <UIKit/UIKit.h>
#import "PerfRunner.h"
#import "CompatibilityRun.h"
#import "NetworkProbeRun.h"
#import "PerfSettingsViewController.h"
#import "PerfComparison.h"
#import "PerfHistoryViewController.h"
#import "PerfBrowsingSceneView.h"

@interface PerfViewController : UIViewController
@property PerfConfig *config;
@property PerfRunner *runner;
@property PerfComparison *comparison;
@property CompatibilityRun *compatibility;
@property NetworkProbeRun *networkProbe;
@property UILabel *stateLabel, *status, *timing, *configSummary, *moduleSummary, *resultSummary, *sceneTitle;
@property UIProgressView *progress;
@property UIActivityIndicatorView *spinner;
@property UISegmentedControl *scenario, *baselineTier, *runMode;
@property UIButton *startButton, *stopButton, *resultButton, *settingsButton, *specialButton;
@property UIStackView *statusCard;
@property UIView *movingView;
@property CADisplayLink *animation;
@property NSTimer *ticker;
@property RunStore *activeStore;
@property NSDictionary *lastSummary;
@property NSURL *lastExport;
@property NSDate *uiStarted;
@property double uiStartedMonotonic;
@property BOOL active, stopping;
@property NSString *mode;
@property NSInteger generation;
@property NSNumber *launchBaselineRate;
@property PerfBrowsingSceneView *browsingView;
@end

@implementation PerfViewController
- (UILabel *)label:(NSString *)text style:(UIFontTextStyle)style {
    UILabel *label = [UILabel new]; label.text = text; label.font = [UIFont preferredFontForTextStyle:style];
    if ([style isEqual:UIFontTextStyleFootnote] || [style isEqual:UIFontTextStyleCaption1]) {
        label.font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleFootnote] scaledFontForFont:[UIFont systemFontOfSize:14]];
    }
    label.numberOfLines = 0; label.adjustsFontForContentSizeCategory = YES; return label;
}
- (UIButton *)button:(NSString *)title action:(SEL)action filled:(BOOL)filled {
    UIButton *button = [UIButton buttonWithType:UIButtonTypeSystem];
    UIButtonConfiguration *configuration = filled ? UIButtonConfiguration.filledButtonConfiguration : UIButtonConfiguration.tintedButtonConfiguration;
    configuration.title = title; configuration.cornerStyle = UIButtonConfigurationCornerStyleMedium;
    configuration.titleLineBreakMode = NSLineBreakByWordWrapping;
    configuration.titleTextAttributesTransformer = ^NSDictionary *(NSDictionary *attributes) {
        NSMutableDictionary *result = [attributes mutableCopy];
        result[NSFontAttributeName] = [UIFont preferredFontForTextStyle:UIFontTextStyleHeadline];
        return result;
    };
    configuration.contentInsets = NSDirectionalEdgeInsetsMake(13, 16, 13, 16); button.configuration = configuration;
    button.titleLabel.adjustsFontForContentSizeCategory = YES;
    button.titleLabel.numberOfLines = 0;
    [button addTarget:self action:action forControlEvents:UIControlEventTouchUpInside]; return button;
}
- (UIStackView *)card:(UIStackView *)parent {
    UIStackView *card = [UIStackView new]; card.axis = UILayoutConstraintAxisVertical; card.spacing = 12;
    card.backgroundColor = UIColor.secondarySystemGroupedBackgroundColor; card.layer.cornerRadius = 20;
    card.layoutMargins = UIEdgeInsetsMake(20, 18, 20, 18); card.layoutMarginsRelativeArrangement = YES;
    [parent addArrangedSubview:card]; return card;
}
- (BOOL)anyRunning { return self.comparison.running || self.runner.running || self.compatibility.running || self.networkProbe.running; }
- (void)viewDidLoad {
    [super viewDidLoad]; self.title = @"iOS Performance"; self.view.backgroundColor = UIColor.systemGroupedBackgroundColor;
    self.navigationItem.rightBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"History" style:UIBarButtonItemStylePlain target:self action:@selector(history)];
    self.mode = @"performance";
    NSDictionary *saved = [NSUserDefaults.standardUserDefaults dictionaryForKey:@"FTPerfUIProfile"];
    self.config = [PerfConfig fromDictionary:saved ?: PerfConfig.defaultProfile error:nil] ?: [PerfConfig fromDictionary:PerfConfig.defaultProfile error:nil];
    UIScrollView *scroll = [UIScrollView new]; scroll.translatesAutoresizingMaskIntoConstraints = NO; [self.view addSubview:scroll];
    // Keep the same visible Replay workload while configuration and results scroll.
    UIStackView *animationPanel = [UIStackView new]; animationPanel.axis = UILayoutConstraintAxisVertical; animationPanel.spacing = 8;
    animationPanel.translatesAutoresizingMaskIntoConstraints = NO; [self.view addSubview:animationPanel];
    UIStackView *stack = [UIStackView new]; stack.axis = UILayoutConstraintAxisVertical; stack.spacing = 16; stack.translatesAutoresizingMaskIntoConstraints = NO; [scroll addSubview:stack];
    [NSLayoutConstraint activateConstraints:@[[scroll.leadingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.leadingAnchor], [scroll.trailingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.trailingAnchor],
        [scroll.topAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.topAnchor], [scroll.bottomAnchor constraintEqualToAnchor:animationPanel.topAnchor constant:-12],
        [animationPanel.leadingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.leadingAnchor constant:16],
        [animationPanel.trailingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.trailingAnchor constant:-16],
        [animationPanel.bottomAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.bottomAnchor constant:-12],
        [stack.leadingAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.leadingAnchor constant:16], [stack.trailingAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.trailingAnchor constant:-16],
        [stack.topAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.topAnchor constant:16], [stack.bottomAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.bottomAnchor constant:-24],
        [stack.widthAnchor constraintEqualToAnchor:scroll.frameLayoutGuide.widthAnchor constant:-32]]];
    self.statusCard = [self card:stack];
    self.stateLabel = [self label:@"Ready to test" style:UIFontTextStyleTitle2];
    self.stateLabel.font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleTitle2] scaledFontForFont:[UIFont systemFontOfSize:24 weight:UIFontWeightBold]];
    self.stateLabel.accessibilityIdentifier = @"run-status";
    self.spinner = [[UIActivityIndicatorView alloc] initWithActivityIndicatorStyle:UIActivityIndicatorViewStyleMedium]; self.spinner.hidesWhenStopped = YES;
    UIStackView *heading = [[UIStackView alloc] initWithArrangedSubviews:@[self.stateLabel, self.spinner]]; heading.spacing = 10; [self.statusCard addArrangedSubview:heading];
    self.status = [self label:@"Choose a workload and review settings to start a test." style:UIFontTextStyleSubheadline]; self.status.textColor = UIColor.secondaryLabelColor; self.status.accessibilityIdentifier = @"run-detail"; [self.statusCard addArrangedSubview:self.status];
    self.progress = [UIProgressView new]; self.progress.hidden = YES; [self.statusCard addArrangedSubview:self.progress];
    self.timing = [self label:@"" style:UIFontTextStyleFootnote]; self.timing.textColor = UIColor.secondaryLabelColor; self.timing.hidden = YES; [self.statusCard addArrangedSubview:self.timing];
    self.startButton = [self button:@"Start test" action:@selector(startRun) filled:YES]; self.startButton.accessibilityIdentifier = @"start-run"; [self.statusCard addArrangedSubview:self.startButton];
    self.stopButton = [self button:@"Stop test" action:@selector(stopRun) filled:YES]; self.stopButton.tintColor = UIColor.systemRedColor; self.stopButton.hidden = YES; self.stopButton.accessibilityIdentifier = @"stop-run"; [self.statusCard addArrangedSubview:self.stopButton];
    self.resultSummary = [self label:@"" style:UIFontTextStyleSubheadline]; self.resultSummary.hidden = YES; [self.statusCard addArrangedSubview:self.resultSummary];
    self.resultButton = [self button:@"View results" action:@selector(showResult) filled:NO]; self.resultButton.hidden = YES; self.resultButton.accessibilityIdentifier = @"show-result"; [self.statusCard addArrangedSubview:self.resultButton];
    UIStackView *setup = [self card:stack]; [setup addArrangedSubview:[self label:@"Test setup" style:UIFontTextStyleHeadline]];
    self.runMode = [[UISegmentedControl alloc] initWithItems:@[@"Single run",@"Full comparison"]];
    self.runMode.accessibilityIdentifier = @"run-mode"; self.runMode.selectedSegmentIndex = [NSUserDefaults.standardUserDefaults boolForKey:@"FTPerfFullComparison"] ? 1 : 0;
    [self.runMode addTarget:self action:@selector(runModeChanged) forControlEvents:UIControlEventValueChanged]; [setup addArrangedSubview:self.runMode];
    self.scenario = [[UISegmentedControl alloc] initWithItems:@[@"SDK off",@"Light",@"Medium"]]; self.scenario.selectedSegmentIndex = 0; self.scenario.accessibilityIdentifier = @"test-scenario";
    [self.scenario addTarget:self action:@selector(selectionChanged) forControlEvents:UIControlEventValueChanged]; [setup addArrangedSubview:self.scenario];
    self.baselineTier = [[UISegmentedControl alloc] initWithItems:@[@"20/s",@"80/s"]]; self.baselineTier.selectedSegmentIndex = 0; self.baselineTier.accessibilityIdentifier = @"baseline-tier";
    [self.baselineTier addTarget:self action:@selector(selectionChanged) forControlEvents:UIControlEventValueChanged]; [setup addArrangedSubview:self.baselineTier];
    [self updateSegmentTypography];
    for (UISegmentedControl *control in @[self.scenario, self.baselineTier, self.runMode]) [control.heightAnchor constraintGreaterThanOrEqualToConstant:44].active = YES;
    self.baselineTier.accessibilityLabel = @"Baseline workload rate, samples per second";
    self.configSummary = [self label:@"" style:UIFontTextStyleBody]; [setup addArrangedSubview:self.configSummary];
    self.moduleSummary = [self label:@"" style:UIFontTextStyleFootnote]; self.moduleSummary.textColor = UIColor.secondaryLabelColor; [setup addArrangedSubview:self.moduleSummary];
    self.settingsButton = [self button:@"Test settings" action:@selector(settings) filled:NO]; self.settingsButton.accessibilityIdentifier = @"open-settings"; [setup addArrangedSubview:self.settingsButton];
    UIStackView *extras = [self card:stack];
    self.specialButton = [self button:@"UI and network checks" action:@selector(specialTests) filled:NO]; [extras addArrangedSubview:self.specialButton];
    UILabel *note = [self label:@"Open Test settings to adjust parameters or import a custom JSON profile." style:UIFontTextStyleFootnote]; note.textColor = UIColor.secondaryLabelColor; [extras addArrangedSubview:note];
    self.browsingView=[PerfBrowsingSceneView new]; self.browsingView.hidden=YES; [animationPanel addArrangedSubview:self.browsingView];
    self.sceneTitle = [self label:@"Same animation for baseline and SDK runs" style:UIFontTextStyleCaption1]; self.sceneTitle.textColor = UIColor.secondaryLabelColor; [animationPanel addArrangedSubview:self.sceneTitle];
    UIView *scene = [UIView new]; scene.backgroundColor = UIColor.tertiarySystemFillColor; scene.layer.cornerRadius = 16; [scene.heightAnchor constraintEqualToConstant:64].active = YES; [animationPanel addArrangedSubview:scene];
    self.movingView = [[UIView alloc] initWithFrame:CGRectMake(12, 16, 32, 32)]; self.movingView.backgroundColor = UIColor.systemBlueColor; self.movingView.layer.cornerRadius = 9; [scene addSubview:self.movingView];
    self.animation = [CADisplayLink displayLinkWithTarget:self selector:@selector(animate:)]; self.animation.preferredFramesPerSecond = 60; [self.animation addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
    [self loadLaunchConfiguration]; [self refreshConfig];
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(stopRun) name:UIApplicationDidEnterBackgroundNotification object:nil];
}
- (void)updateSegmentTypography {
    // Compact choices remain legible without truncation in the three-column control.
    UIFont *font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleSubheadline] scaledFontForFont:[UIFont systemFontOfSize:15 weight:UIFontWeightMedium] maximumPointSize:18 compatibleWithTraitCollection:self.traitCollection];
    for (UISegmentedControl *control in @[self.scenario, self.baselineTier, self.runMode]) {
        [control setTitleTextAttributes:@{NSFontAttributeName:font} forState:UIControlStateNormal];
        [control setTitleTextAttributes:@{NSFontAttributeName:font} forState:UIControlStateSelected];
    }
}
- (void)traitCollectionDidChange:(UITraitCollection *)previousTraitCollection {
    [super traitCollectionDidChange:previousTraitCollection];
    if (self.scenario && self.baselineTier && self.runMode) [self updateSegmentTypography];
}
- (void)loadLaunchConfiguration {
    NSArray<NSString *> *args = NSProcessInfo.processInfo.arguments; NSString *failure; NSString *path;
    NSUInteger configIndex = [args indexOfObject:@"--config"], documentIndex = [args indexOfObject:@"--config-document"];
    if (documentIndex != NSNotFound) {
        NSString *name = documentIndex+1 < args.count ? args[documentIndex+1] : @"";
        if (configIndex != NSNotFound || !name.length || ![name.lastPathComponent isEqual:name] || ![name.pathExtension isEqual:@"json"] || [name containsString:@"/"]) failure = @"Invalid profile filename. Autostart cancelled.";
        else path = [[[NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject URLByAppendingPathComponent:name] path];
    } else if (configIndex != NSNotFound) { if (configIndex+1 < args.count) path = args[configIndex+1]; else failure = @"Missing profile path. Autostart cancelled."; }
    if (path) {
        NSError *error; NSData *data = [NSData dataWithContentsOfFile:path]; id profile = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:&error] : nil;
        PerfConfig *config = profile ? [PerfConfig fromDictionary:profile error:&error] : nil;
        if (config) self.config = config; else failure = error.localizedDescription ?: @"Unable to read profile. Autostart cancelled.";
    }
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    self.config.datakitURL = env[@"FT_PERF_DATAKIT_URL"] ?: @""; self.config.datawayURL = env[@"FT_PERF_DATAWAY_URL"] ?: @"";
    self.config.clientToken = env[@"FT_PERF_CLIENT_TOKEN"] ?: @""; self.config.rumAppID = env[@"FT_PERF_RUM_APP_ID"] ?: @"perf_offline_rum_app";
    self.config.requestURL = env[@"FT_PERF_HTTP_URL"] ?: @"https://example.com/";
    NSUInteger scenarioIndex = [args indexOfObject:@"--scenario"];
    if (scenarioIndex != NSNotFound && scenarioIndex+1 < args.count) {
        NSUInteger selected = [@[@"baseline",@"sdk_light",@"sdk_medium"] indexOfObject:args[scenarioIndex+1]];
        if (selected != NSNotFound) self.scenario.selectedSegmentIndex = selected; else failure = @"Unknown scenario. Autostart cancelled.";
    }
    if ([args containsObject:@"--network-probe"]) self.mode = @"network";
    else if ([args containsObject:@"--compatibility"]) self.mode = @"compatibility";
    NSUInteger rateIndex = [args indexOfObject:@"--baseline-rate"];
    if (rateIndex != NSNotFound) {
        NSString *raw = rateIndex+1 < args.count ? args[rateIndex+1] : @"";
        NSScanner *scanner = [NSScanner scannerWithString:raw];
        long long rate = 0;
        if (![scanner scanLongLong:&rate] || !scanner.isAtEnd || rate < 1 || rate > 500)
            failure = @"Baseline rate must be a whole number in 1–500. Autostart cancelled.";
        else self.launchBaselineRate = @(rate);
    }
    if ([args containsObject:@"--autostart"]) self.runMode.selectedSegmentIndex = [args containsObject:@"--full-comparison"] ? 1 : 0;
    if (failure) [self startError:failure];
    else if ([args containsObject:@"--autostart"]) dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{ [self startRun]; });
}
- (void)animate:(CADisplayLink *)link {
    double width = MAX(1, self.movingView.superview.bounds.size.width-56);
    self.movingView.frame = CGRectMake(12 + (sin(link.timestamp*2)+1)*width/2, 16, 32, 32);
}
- (void)refreshConfig {
    NSDictionary *work = self.config.workload;
    [self.baselineTier setTitle:[NSString stringWithFormat:@"%@/s",work[@"light_rate_per_second"]] forSegmentAtIndex:0];
    [self.baselineTier setTitle:[NSString stringWithFormat:@"%@/s",work[@"medium_rate_per_second"]] forSegmentAtIndex:1];
    if (self.launchBaselineRate) [self.baselineTier setTitle:[NSString stringWithFormat:@"%@/s",self.launchBaselineRate] forSegmentAtIndex:0];
    if(self.config.browsing) {
        [self.baselineTier setTitle:@"Light · 30 steps/min" forSegmentAtIndex:0];
        [self.baselineTier setTitle:[NSString stringWithFormat:@"Medium · %@/s",work[@"medium_rate_per_second"]] forSegmentAtIndex:1];
        if(self.launchBaselineRate) self.baselineTier.selectedSegmentIndex=self.launchBaselineRate.integerValue==[work[@"medium_rate_per_second"] integerValue] ? 1 : 0;
    }
    BOOL full = self.runMode.selectedSegmentIndex == 1 && [self.mode isEqual:@"performance"];
    self.scenario.hidden = full; self.runMode.hidden = ![self.mode isEqual:@"performance"];
    self.baselineTier.hidden = full || self.scenario.selectedSegmentIndex != 0 || ![self.mode isEqual:@"performance"];
    self.configSummary.text = [NSString stringWithFormat:@"%@ s duration · %@ s warmup\nThreads: %@",work[@"duration_seconds"],work[@"warmup_seconds"],work[@"thread_count"]];
    if(self.config.browsing) self.configSummary.text=[self.configSummary.text stringByAppendingString:@"\nLight: 30 HTTP/min · 4 KiB bodies · 2 × 16 KiB images"];
    NSMutableArray *modules = [NSMutableArray new]; for (NSString *key in @[@"log",@"rum",@"trace",@"replay"]) if ([self.config.modules[key] boolValue]) [modules addObject:@{@"log":@"Log",@"rum":@"RUM",@"trace":@"Trace",@"replay":@"Replay"}[key]];
    NSString *kind = [self.mode isEqual:@"network"] ? @"Network check" : [self.mode isEqual:@"compatibility"] ? @"UI compatibility check" : @"Performance test";
    self.moduleSummary.text = [NSString stringWithFormat:@"%@\n%@",kind,self.scenario.selectedSegmentIndex == 0 && [self.mode isEqual:@"performance"] ? @"SDK off · matched workload" : [modules componentsJoinedByString:@" · "]];
    if (full) {
        self.moduleSummary.text = [NSString stringWithFormat:@"Isolated comparison · Run from computer\nRepeats: %@ · Cases: %@ · Cooldown: %@ s\nEach case needs a fresh installation and process. The computer-side runner creates the combined report.",work[@"repetitions"],@([work[@"repetitions"] integerValue]*4),work[@"cooldown_seconds"]];
    }
    if (![self.mode isEqual:@"performance"]) self.configSummary.text = @"Functional check · excluded from performance matrix";
}
- (void)runModeChanged { [NSUserDefaults.standardUserDefaults setBool:self.runMode.selectedSegmentIndex == 1 forKey:@"FTPerfFullComparison"]; [self refreshConfig]; }
- (void)selectionChanged { self.mode = @"performance"; self.launchBaselineRate = nil; [self refreshConfig]; }
- (void)settings {
    if (self.active) return;
    __weak typeof(self) weakSelf = self;
    PerfSettingsViewController *settings = [[PerfSettingsViewController alloc] initWithConfig:self.config completion:^(PerfConfig *config) {
        weakSelf.config = config; weakSelf.launchBaselineRate = nil; [NSUserDefaults.standardUserDefaults setObject:config.profile forKey:@"FTPerfUIProfile"]; [weakSelf refreshConfig];
    }];
    [self.navigationController pushViewController:settings animated:YES];
}
- (void)specialTests {
    if (self.active) return;
    UIAlertController *sheet = [UIAlertController alertControllerWithTitle:@"UI and network checks" message:@"Choose a check to load its module settings, then tap Start test. Connection values are preserved." preferredStyle:UIAlertControllerStyleActionSheet];
    [sheet addAction:[UIAlertAction actionWithTitle:@"Performance test (current settings)" style:UIAlertActionStyleDefault handler:^(UIAlertAction *action) { self.mode = @"performance"; self.launchBaselineRate = nil; [self refreshConfig]; }]];
    NSArray *names = @[@"UIKit / WKWebView",@"Log transport",@"RUM / Trace transport"];
    for (NSUInteger i = 0; i < names.count; i++) [sheet addAction:[UIAlertAction actionWithTitle:names[i] style:UIAlertActionStyleDefault handler:^(UIAlertAction *action) {
        NSString *name = @[@"native-compatibility",@"native-network",@"native-rum-network"][i];
        NSURL *url = [NSBundle.mainBundle URLForResource:name withExtension:@"json"]; NSData *data = [NSData dataWithContentsOfURL:url];
        PerfConfig *config = data ? [PerfConfig fromDictionary:[NSJSONSerialization JSONObjectWithData:data options:0 error:nil] error:nil] : nil;
        if (!config) { [self startError:@"Check profile is missing. Rebuild the app."]; return; }
        config.datakitURL = self.config.datakitURL; config.datawayURL = self.config.datawayURL; config.clientToken = self.config.clientToken;
        config.rumAppID = self.config.rumAppID; config.requestURL = self.config.requestURL; self.config = config;
        self.mode = i == 0 ? @"compatibility" : @"network"; [self refreshConfig];
    }]];
    [sheet addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]];
    sheet.popoverPresentationController.sourceView = self.specialButton; [self presentViewController:sheet animated:YES completion:nil];
}
- (void)startError:(NSString *)message {
    self.stateLabel.text = @"Unable to start"; self.stateLabel.textColor = UIColor.systemOrangeColor;
    self.status.text = message; self.startButton.hidden = NO; self.startButton.enabled = YES; self.stopButton.hidden = YES;
}
- (void)startRun {
    if (self.active || [self anyRunning]) return;
    NSString *boundaryText = NSProcessInfo.processInfo.environment[@"FT_PERF_PROCESS_BOUNDARY"];
    NSDictionary *launchBoundary = boundaryText.length ? [NSJSONSerialization JSONObjectWithData:[boundaryText dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil] : nil;
    BOOL hostBoundary = [launchBoundary isKindOfClass:NSDictionary.class]
        && [launchBoundary[@"launch_id"] isEqual:NSProcessInfo.processInfo.environment[@"FT_PERF_LAUNCH_ID"]];
    for (NSURL *directory in RunStore.history) {
        NSData *data = [NSData dataWithContentsOfURL:[directory URLByAppendingPathComponent:@"summary.json"]];
        NSDictionary *summary = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if ([summary[@"status"] isEqual:@"upload_pending"] || [summary[@"upload_completion"][@"status"] isEqual:@"unverified"] || [summary[@"upload_completion"][@"next_round_blocked"] boolValue]) {
            BOOL closed = [summary[@"workload_status"] isEqual:@"completed"] && [summary[@"upload_completion"][@"producer_closed"] boolValue];
            NSArray *settled = launchBoundary[@"settled_history_run_ids"];
            NSArray *carryover = launchBoundary[@"carryover_run_ids"];
            BOOL recovered = hostBoundary && [settled isKindOfClass:NSArray.class] && [settled containsObject:summary[@"run_id"]];
            BOOL forced = hostBoundary && [launchBoundary[@"policy"] isEqual:@"forced_preserved_process_v1"]
                && [launchBoundary[@"pending_upload_policy"] isEqual:@"force"]
                && [carryover isKindOfClass:NSArray.class] && [carryover containsObject:summary[@"run_id"]];
            if (closed && (recovered || forced)) continue;
            [self startError:@"Previous uploads are unfinished. Use the host runner with --pending-upload-policy wait to recover, or force for marked exploratory data."]; return;
        }
    }
    NSError *error; if (![self.config validateConnection:&error]) { [self startError:error.localizedDescription]; return; }
    self.comparison = nil;
    if ([self.mode isEqual:@"performance"] && self.runMode.selectedSegmentIndex == 1) { [self startComparison]; return; }
    [self.view endEditing:YES]; self.activeStore = nil; self.lastSummary = nil; self.stopping = NO; self.generation++;
    self.resultButton.hidden = YES; self.resultSummary.hidden = YES; self.progress.hidden = YES; self.timing.hidden = YES;
    NSInteger generation = self.generation; __weak typeof(self) weakSelf = self;
    void (^update)(NSString *) = ^(NSString *message) {
        if (weakSelf.generation != generation) return;
        if (!weakSelf.active && ![weakSelf anyRunning] && !weakSelf.activeStore) { [weakSelf startError:message]; return; }
        // Final presentation is based on persisted status, never guessed from a log string.
        if ([weakSelf anyRunning]) weakSelf.status.text = message;
        [weakSelf refreshRun];
    };
    if ([self.mode isEqual:@"network"]) {
        self.networkProbe = [NetworkProbeRun new]; self.networkProbe.progress = update; [self.networkProbe start:self.config]; self.activeStore = self.networkProbe.store;
    } else if ([self.mode isEqual:@"compatibility"]) {
        self.compatibility = [CompatibilityRun new]; self.compatibility.completion = update; [self.compatibility start:self.config presenter:self]; self.activeStore = self.compatibility.store;
    } else {
        NSInteger rate = [self.config.workload[self.baselineTier.selectedSegmentIndex == 0 ? @"light_rate_per_second" : @"medium_rate_per_second"] integerValue];
        if (self.launchBaselineRate) rate = self.launchBaselineRate.integerValue;
        if (rate < 1 || rate > 500) { [self startError:@"Baseline rate must be 1–500 samples/s."]; return; }
        self.browsingView.hidden=!self.config.browsing; [self.browsingView reset];
        self.runner = [PerfRunner new]; self.runner.progress = update;
        self.runner.browsingStep=^BOOL(PerfBrowsingStep *step,UIImage *image) { return [weakSelf.browsingView apply:step image:image]; };
        [self.runner start:self.config scenario:@[@"baseline",@"sdk_light",@"sdk_medium"][self.scenario.selectedSegmentIndex] baselineRate:rate]; self.activeStore = self.runner.store;
    }
    if (!self.activeStore) return;
    self.uiStarted = NSDate.date; self.uiStartedMonotonic = PerfNow(); self.active = YES;
    self.resultButton.hidden = YES; self.resultSummary.hidden = YES; self.progress.progress = 0;
    [self setControlsRunning:YES]; [self refreshRun];
    [self.ticker invalidate]; if (self.active) self.ticker = [NSTimer scheduledTimerWithTimeInterval:1 target:self selector:@selector(refreshRun) userInfo:nil repeats:YES];
}
- (void)startComparison {
    [self startError:@"Independent comparison cases require confirmed SDK delivery before each new round. The pinned SDK cannot yet provide that boundary. Use the computer-side runner to inspect a matrix plan; existing reports remain available in History."];
}
- (void)setControlsRunning:(BOOL)running {
    self.startButton.hidden = running; self.stopButton.hidden = !running; self.stopButton.enabled = !self.stopping;
    self.runMode.enabled = !running; UIApplication.sharedApplication.idleTimerDisabled = running;
    self.scenario.enabled = !running; self.baselineTier.enabled = !running; self.settingsButton.enabled = !running; self.specialButton.enabled = !running;
    self.navigationItem.rightBarButtonItem.enabled = !running;
    if (running) [self.spinner startAnimating]; else [self.spinner stopAnimating];
}
- (NSString *)clock:(NSDate *)date {
    NSDateFormatter *formatter = [NSDateFormatter new]; formatter.dateFormat = @"HH:mm:ss"; return [formatter stringFromDate:date];
}
- (void)refreshRun {
    if (!self.activeStore || !self.active) return;
    if (self.comparison.running) {
        self.stateLabel.text = self.stopping ? @"Stopping…" : @"Comparison running";
        self.stateLabel.textColor = self.stopping ? UIColor.systemOrangeColor : UIColor.systemBlueColor;
        self.status.text = self.comparison.detail; self.progress.hidden = NO; self.progress.progress = self.comparison.fraction;
        self.progress.progressTintColor = self.stateLabel.textColor;
        self.timing.hidden = NO; self.timing.text = [NSString stringWithFormat:@"Started %@ · Elapsed %.0f s",[self clock:self.uiStarted],MAX(0,PerfNow()-self.uiStartedMonotonic)]; return;
    }
    if ([self anyRunning]) {
        self.stateLabel.textColor = self.stopping ? UIColor.systemOrangeColor : UIColor.systemBlueColor;
        NSString *phase = [self.mode isEqual:@"performance"] ? self.runner.phase : @"functional";
        self.stateLabel.text = self.stopping ? @"Stopping…" : [phase isEqual:@"warmup"] ? @"Warming up" : [phase isEqual:@"measured"] ? @"Test running" : [phase isEqual:@"drain"] ? @"Waiting for uploads" : @"Check running";
        self.progress.hidden = ![self.mode isEqual:@"performance"];
        double measured = self.runner.measurementStarted > 0 ? MAX(0,PerfNow()-self.runner.measurementStarted) : 0;
        double target = [self.config.workload[@"duration_seconds"] doubleValue];
        if (!self.stopping) self.progress.progress = [phase isEqual:@"drain"] ? 1 : MIN(1, measured/MAX(1,target));
        self.progress.progressTintColor = self.stateLabel.textColor;
        if ([phase isEqual:@"warmup"]) self.status.text = @"Measurement starts automatically after warmup. Warmup data is excluded.";
        else if ([phase isEqual:@"measured"]) self.status.text = [NSString stringWithFormat:@"Measured %.0f / %.0f s", MIN(measured,target), target];
        else if ([phase isEqual:@"drain"]) self.status.text = @"Workload ended. Waiting up to 120 seconds for SDK upload queues to empty.";
        self.timing.hidden = NO; self.timing.text = [NSString stringWithFormat:@"Started %@ · Elapsed %.0f s",[self clock:self.uiStarted],MAX(0,PerfNow()-self.uiStartedMonotonic)];
        return;
    }
    [self.ticker invalidate]; self.ticker = nil; self.active = NO; [self setControlsRunning:NO];
    NSData *data = [NSData dataWithContentsOfURL:[self.activeStore.directory URLByAppendingPathComponent:@"summary.json"]];
    NSDictionary *summary = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil; self.lastSummary = summary;
    NSString *status = summary[@"status"];
    BOOL completed = [status isEqual:@"completed"], stopped = [status isEqual:@"stopped"];
    self.stateLabel.text = completed ? @"Test completed" : stopped ? @"Test stopped" : @"Test incomplete";
    self.stateLabel.textColor = completed ? UIColor.systemGreenColor : stopped ? UIColor.systemOrangeColor : UIColor.systemRedColor;
    self.progress.progressTintColor = self.stateLabel.textColor;
    self.status.text = completed ? @"The run has finished. Results are saved." : stopped ? @"The run was stopped. Partial results are ready to view or export." : @"Review the run details. This run is not valid performance evidence.";
    self.progress.hidden = NO; if (completed) self.progress.progress = 1;
    self.timing.hidden = NO; self.timing.text = [NSString stringWithFormat:@"Started %@\nEnded %@",[self clock:self.uiStarted],[self clock:NSDate.date]];
    self.resultSummary.hidden = NO; self.resultSummary.text = summary[@"stress_generated_count"] ? [NSString stringWithFormat:@"%@ workload samples generated",summary[@"stress_generated_count"]] : @"Check results saved. View details or export.";
    if (self.comparison) {
        self.stateLabel.text = completed ? @"Comparison completed" : stopped ? @"Comparison stopped" : @"Comparison incomplete";
        self.resultSummary.text = [NSString stringWithFormat:@"%@ / %@ cases completed. %@",summary[@"completed_cases"] ?: @0,summary[@"total_cases"] ?: @0,summary[@"report_error"] ?: @"Comparison report is ready."];
        if (!completed) self.progress.progress = self.comparison.fraction;
    }
    NSUInteger uploadErrors = [summary[@"upload_completion"][@"http_400_count"] unsignedIntegerValue];
    if (uploadErrors > 0) {
        self.resultSummary.text = [self.resultSummary.text stringByAppendingFormat:@"\n%lu SDK HTTP 400 responses; response details are saved in the report.", (unsigned long)uploadErrors];
    }
    self.resultButton.hidden = NO;
    NSDictionary *uploadBoundary = summary[@"upload_completion"];
    if ([status isEqual:@"upload_pending"] || [uploadBoundary[@"next_round_blocked"] boolValue]) {
        self.stateLabel.text = [uploadBoundary[@"status"] isEqual:@"failed"] ? @"Upload failed" : @"Upload drain incomplete";
        self.stateLabel.textColor = UIColor.systemOrangeColor;
        self.status.text = uploadBoundary[@"reason"] ?: @"Workload ended, but SDK uploads did not settle. Storage is retained; inspect the upload drain and HTTP error records.";
        self.startButton.enabled = NO;
    }
    if ([summary[@"carryover_warning"] isKindOfClass:NSString.class]) {
        self.resultSummary.text = [self.resultSummary.text stringByAppendingFormat:@"\n%@", summary[@"carryover_warning"]];
    }
    UIButtonConfiguration *configuration = self.startButton.configuration; configuration.title = @"Start another test"; self.startButton.configuration = configuration;
    UIAccessibilityPostNotification(UIAccessibilityAnnouncementNotification,self.stateLabel.text);
}
- (void)stopRun {
    if (![self anyRunning] || self.stopping) return;
    self.stopping = YES; self.stopButton.enabled = NO; [self.comparison stop]; [self.runner stop]; [self.compatibility stop]; [self.networkProbe stop]; [self refreshRun];
}
- (void)showResult {
    if (!self.activeStore || self.active) return;
    if ([NSFileManager.defaultManager fileExistsAtPath:[self.activeStore.directory URLByAppendingPathComponent:@"comparison.json"].path]) {
        __weak typeof(self) weakSelf = self; PerfOpenReport(self.navigationController,self.activeStore.directory,^(NSURL *url) { [weakSelf exportRun:url]; }); return;
    }
    UIAlertController *alert = [UIAlertController alertControllerWithTitle:self.stateLabel.text message:[NSString stringWithFormat:@"%@\n\nRun ID\n%@", self.resultSummary.text,self.activeStore.runID] preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"Export results" style:UIAlertActionStyleDefault handler:^(UIAlertAction *action) { [self exportRun:self.activeStore.directory]; }]];
    [alert addAction:[UIAlertAction actionWithTitle:@"Close" style:UIAlertActionStyleCancel handler:nil]]; [self presentViewController:alert animated:YES completion:nil];
}
- (void)history {
    if (self.active) return;
    PerfHistoryViewController *history = [PerfHistoryViewController new]; __weak typeof(self) weakSelf = self;
    history.exportRun = ^(NSURL *url) { [weakSelf exportRun:url]; };
    history.didDelete = ^{
        if (weakSelf.activeStore && ![NSFileManager.defaultManager fileExistsAtPath:weakSelf.activeStore.directory.path]) {
            weakSelf.activeStore = nil; weakSelf.lastSummary = nil; weakSelf.comparison = nil;
            weakSelf.resultButton.hidden = YES; weakSelf.resultSummary.hidden = YES; weakSelf.progress.hidden = YES; weakSelf.timing.hidden = YES;
            weakSelf.stateLabel.text = @"Ready to test"; weakSelf.stateLabel.textColor = UIColor.labelColor; weakSelf.status.text = @"The saved result was deleted.";
        }
    };
    [self.navigationController pushViewController:history animated:YES];
}
- (void)exportRun:(NSURL *)url {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        NSError *reportError;
        if ([NSFileManager.defaultManager fileExistsAtPath:[url URLByAppendingPathComponent:@"comparison.json"].path] && ![PerfComparison writeReportAtURL:url error:&reportError]) {
            dispatch_async(dispatch_get_main_queue(), ^{ self.status.text = reportError.localizedDescription ?: @"Report generation failed"; });
            return;
        }
        NSFileCoordinator *coordinator = [[NSFileCoordinator alloc] initWithFilePresenter:nil];
        NSError *error; __block NSURL *output; __block NSError *copyError;
        [coordinator coordinateReadingItemAtURL:url options:NSFileCoordinatorReadingForUploading error:&error byAccessor:^(NSURL *archiveURL) {
            output = [RunStore.exportCache URLByAppendingPathComponent:[url.lastPathComponent stringByAppendingString:@".zip"]];
            [NSFileManager.defaultManager removeItemAtURL:output error:nil];
            if (![NSFileManager.defaultManager copyItemAtURL:archiveURL toURL:output error:&copyError]) output = nil;
        }];
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!output || error) { self.status.text = (error ?: copyError).localizedDescription ?: @"Export failed"; return; }
            self.lastExport = output;
            UIActivityViewController *share = [[UIActivityViewController alloc] initWithActivityItems:@[output] applicationActivities:nil];
            share.popoverPresentationController.sourceView = self.view; share.popoverPresentationController.sourceRect = CGRectMake(20,80,1,1);
            [self.navigationController.topViewController presentViewController:share animated:YES completion:nil];
        });
    });
}
@end

@interface AppDelegate : UIResponder <UIApplicationDelegate>
@end
@implementation AppDelegate
- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)options {
    [RunStore recoverInterruptedRuns];
    return YES;
}
@end

@interface PerfSceneDelegate : UIResponder <UIWindowSceneDelegate>
@property(nonatomic, strong) UIWindow *window;
@end
@implementation PerfSceneDelegate
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session options:(UISceneConnectionOptions *)options {
    if (![scene isKindOfClass:UIWindowScene.class]) return;
    self.window = [[UIWindow alloc] initWithWindowScene:(UIWindowScene *)scene];
    self.window.rootViewController = [[UINavigationController alloc] initWithRootViewController:[PerfViewController new]];
    [self.window makeKeyAndVisible];
}
@end
int main(int argc, char *argv[]) { @autoreleasepool { return UIApplicationMain(argc, argv, nil, NSStringFromClass(AppDelegate.class)); } }
