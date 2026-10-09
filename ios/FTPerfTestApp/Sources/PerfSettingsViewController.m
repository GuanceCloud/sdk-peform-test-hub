#import "PerfSettingsViewController.h"
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

@interface PerfJSONEditor : UIViewController
@property NSString *json;
@property UITextView *text;
@property(copy) BOOL (^apply)(NSString *);
@end
@implementation PerfJSONEditor
- (void)viewDidLoad {
    [super viewDidLoad]; self.title = @"Advanced JSON"; self.view.backgroundColor = UIColor.systemBackgroundColor;
    self.navigationItem.rightBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"Apply" style:UIBarButtonItemStyleDone target:self action:@selector(applyJSON)];
    self.text = [UITextView new]; self.text.text = self.json;
    self.text.font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleBody] scaledFontForFont:[UIFont monospacedSystemFontOfSize:15 weight:UIFontWeightRegular]];
    self.text.adjustsFontForContentSizeCategory = YES;
    self.text.autocorrectionType = UITextAutocorrectionTypeNo; self.text.smartQuotesType = UITextSmartQuotesTypeNo; self.text.smartDashesType = UITextSmartDashesTypeNo;
    self.text.accessibilityIdentifier = @"json-profile-editor"; self.text.translatesAutoresizingMaskIntoConstraints = NO; [self.view addSubview:self.text];
    [NSLayoutConstraint activateConstraints:@[[self.text.leadingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.leadingAnchor constant:16],
        [self.text.trailingAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.trailingAnchor constant:-16],
        [self.text.topAnchor constraintEqualToAnchor:self.view.safeAreaLayoutGuide.topAnchor],
        [self.text.bottomAnchor constraintEqualToAnchor:self.view.keyboardLayoutGuide.topAnchor]]];
}
- (void)applyJSON { if (self.apply(self.text.text)) [self.navigationController popViewControllerAnimated:YES]; }
@end

@interface PerfSettingsViewController () <UIDocumentPickerDelegate>
@property PerfConfig *config;
@property NSMutableDictionary *draft;
@property NSArray<NSArray<NSDictionary *> *> *sections;
@property NSMutableDictionary<NSString *, UIControl *> *controls;
@property(copy) void (^completion)(PerfConfig *);
@end
@implementation PerfSettingsViewController
- (instancetype)initWithConfig:(PerfConfig *)config completion:(void (^)(PerfConfig *))completion {
    if ((self = [super initWithStyle:UITableViewStyleInsetGrouped])) {
        _config = [PerfConfig fromDictionary:config.profile error:nil];
        _config.datakitURL = config.datakitURL; _config.datawayURL = config.datawayURL; _config.clientToken = config.clientToken;
        _config.rumAppID = config.rumAppID; _config.requestURL = config.requestURL;
        _completion = [completion copy]; [self resetDraft:config.profile];
    }
    return self;
}
- (void)resetDraft:(NSDictionary *)profile {
    self.draft = [NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:profile options:0 error:nil] options:NSJSONReadingMutableContainers error:nil];
    self.controls = [NSMutableDictionary new];
    // Explicit field paths keep the form tied to the same validated contract as JSON imports.
    self.sections = @[
        @[@{@"title":@"Datakit URL", @"path":@"connection.datakit", @"kind":@"private"},
          @{@"title":@"Dataway URL", @"path":@"connection.dataway", @"kind":@"private"},
          @{@"title":@"Client Token", @"path":@"connection.token", @"kind":@"private"},
          @{@"title":@"RUM App ID", @"path":@"connection.rum", @"kind":@"private"},
          @{@"title":@"HTTP workload URL", @"path":@"connection.http", @"kind":@"private"}],
        @[@{@"title":@"Input plan", @"path":@"scenario_workload.kind", @"kind":@"choice", @"names":@[@"Legacy mixed samples",@"Browsing v4 · no errors",@"Scripted browsing · 1% mixed errors"], @"values":@[@"legacy",@"browsing_v4",@"browsing_v5"]},
          @{@"title":@"Duration · seconds", @"path":@"workload.duration_seconds", @"hint":@"1–1800"},
          @{@"title":@"Light load · samples/s", @"path":@"workload.light_rate_per_second", @"hint":@"1–500"},
          @{@"title":@"Medium load · samples/s", @"path":@"workload.medium_rate_per_second", @"hint":@"1–500"},
          @{@"title":@"Producer threads", @"path":@"workload.thread_count", @"hint":@"1–8"},
          @{@"title":@"Warmup · seconds", @"path":@"workload.warmup_seconds", @"hint":@"0–60"},
          @{@"title":@"Metrics interval · ms", @"path":@"measurement.sample_interval_ms", @"hint":@"1000–5000"},
          @{@"title":@"Comparison repetitions", @"path":@"workload.repetitions", @"hint":@"1–20"},
          @{@"title":@"Comparison cooldown · seconds", @"path":@"workload.cooldown_seconds", @"hint":@"0–120"}],
        @[@{@"title":@"Log", @"path":@"modules.log", @"kind":@"switch"},
          @{@"title":@"RUM", @"path":@"modules.rum", @"kind":@"switch"},
          @{@"title":@"Trace", @"path":@"modules.trace", @"kind":@"switch"},
          @{@"title":@"Session Replay", @"path":@"modules.replay", @"kind":@"switch"}],
        @[@{@"title":@"Auto sync", @"path":@"sdk_config.FTSDKConfig.autoSync", @"kind":@"switch"},
          @{@"title":@"Compress uploads", @"path":@"sdk_config.FTSDKConfig.compressIntakeRequests", @"kind":@"switch"},
          @{@"title":@"Batch size", @"path":@"sdk_config.FTSDKConfig.syncPageSize", @"hint":@"5–10000"},
          @{@"title":@"Sync interval · ms", @"path":@"sdk_config.FTSDKConfig.syncSleepTime", @"hint":@"0–5000"}],
        @[@{@"title":@"Log · %", @"path":@"sdk_config.FTLoggerConfig.sampleRate", @"hint":@"0–100"},
          @{@"title":@"RUM · %", @"path":@"sdk_config.FTRumConfig.sampleRate", @"hint":@"0–100"},
          @{@"title":@"Trace · %", @"path":@"sdk_config.FTTraceConfig.sampleRate", @"hint":@"0–100"},
          @{@"title":@"Replay · %", @"path":@"sdk_config.FTSessionReplayConfig.sampleRate", @"hint":@"0–100"}],
        @[@{@"title":@"Touch", @"path":@"sdk_config.FTSessionReplayConfig.touchPrivacy", @"kind":@"choice", @"names":@[@"Hide",@"Show"], @"values":@[@"FTTouchPrivacyLevelHide",@"FTTouchPrivacyLevelShow"]},
          @{@"title":@"Text and input", @"path":@"sdk_config.FTSessionReplayConfig.textAndInputPrivacy", @"kind":@"choice", @"names":@[@"Mask all",@"Mask all inputs",@"Mask sensitive inputs"], @"values":@[@"FTTextAndInputPrivacyLevelMaskAll",@"FTTextAndInputPrivacyLevelMaskAllInputs",@"FTTextAndInputPrivacyLevelMaskSensitiveInputs"]},
          @{@"title":@"Images", @"path":@"sdk_config.FTSessionReplayConfig.imagePrivacy", @"kind":@"choice", @"names":@[@"Mask all",@"Mask non-bundled images",@"No masking"], @"values":@[@"FTImagePrivacyLevelMaskAll",@"FTImagePrivacyLevelMaskNonBundledOnly",@"FTImagePrivacyLevelMaskNone"]}],
        @[@{@"title":@"Import JSON file", @"kind":@"import"}, @{@"title":@"Edit full JSON", @"kind":@"json"}]
    ];
    NSDictionary *privateValues = @{@"connection.datakit":self.config.datakitURL ?: @"", @"connection.dataway":self.config.datawayURL ?: @"", @"connection.token":self.config.clientToken ?: @"", @"connection.rum":self.config.rumAppID ?: @"", @"connection.http":self.config.requestURL ?: @""};
    for (NSArray *section in self.sections) for (NSDictionary *row in section) {
        NSString *path = row[@"path"], *kind = row[@"kind"]; if (!path || [kind isEqual:@"choice"]) continue;
        id value = [kind isEqual:@"private"] ? privateValues[path] : [self.draft valueForKeyPath:path];
        if ([kind isEqual:@"switch"]) {
            UISwitch *control = [UISwitch new]; control.on = [value boolValue]; control.accessibilityIdentifier = path;
            [control addTarget:self action:@selector(moduleChanged:) forControlEvents:UIControlEventValueChanged]; self.controls[path] = control;
        } else {
            UITextField *field = [UITextField new]; field.text = [value description]; field.placeholder = row[@"hint"] ?: @"Optional";
            field.accessibilityIdentifier = path; field.accessibilityLabel = row[@"title"]; field.textAlignment = NSTextAlignmentRight;
            field.font = [UIFont preferredFontForTextStyle:UIFontTextStyleBody]; field.adjustsFontForContentSizeCategory = YES;
            field.keyboardType = [kind isEqual:@"private"] ? UIKeyboardTypeURL : UIKeyboardTypeNumberPad;
            field.autocorrectionType = UITextAutocorrectionTypeNo; field.autocapitalizationType = UITextAutocapitalizationTypeNone;
            field.secureTextEntry = [kind isEqual:@"private"] && ![path isEqual:@"connection.http"];
            self.controls[path] = field;
        }
    }
}
- (void)viewDidLoad {
    [super viewDidLoad]; self.title = @"Test Settings"; self.tableView.keyboardDismissMode = UIScrollViewKeyboardDismissModeOnDrag;
    self.tableView.rowHeight = UITableViewAutomaticDimension; self.tableView.estimatedRowHeight = 76;
    self.tableView.sectionHeaderHeight = UITableViewAutomaticDimension; self.tableView.estimatedSectionHeaderHeight = 44;
    self.tableView.sectionFooterHeight = UITableViewAutomaticDimension; self.tableView.estimatedSectionFooterHeight = 64;
    self.navigationItem.rightBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"Save" style:UIBarButtonItemStyleDone target:self action:@selector(saveSettings)];
    self.navigationItem.leftBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"Cancel" style:UIBarButtonItemStylePlain target:self action:@selector(cancel)];
}
- (void)cancel { [self.navigationController popViewControllerAnimated:YES]; }
- (NSInteger)numberOfSectionsInTableView:(UITableView *)tableView { return self.sections.count; }
- (NSInteger)tableView:(UITableView *)tableView numberOfRowsInSection:(NSInteger)section { return self.sections[section].count; }
- (NSString *)tableView:(UITableView *)tableView titleForHeaderInSection:(NSInteger)section { return @[@"Connection",@"Workload",@"SDK modules",@"Sync and upload",@"Sampling rates",@"Replay privacy",@"Advanced"][section]; }
- (NSString *)tableView:(UITableView *)tableView titleForFooterInSection:(NSInteger)section {
    return @[@"Use Datakit or Dataway; leave both empty for offline mode. Connection values stay in memory. The HTTP URL generates workload requests.",
             @"Scripted browsing matches Android v5: Light has 30 requests/min; Medium adds mixed samples at its total rate. Use a controlled v4 HTTP fixture, complete 60-second cycles, and warmup 0 or 60 seconds. Run comparisons from the computer.",
             @"Baseline keeps the SDK off. Enabling Replay also enables its required RUM module.",
             @"Controls the iOS SDK upload settings. Verify delivery at the collection endpoint.",
             @"Enter whole percentages from 0 to 100. Additional sampling options are available in JSON.",
             @"Use synthetic test content. Password inputs are always masked.",
             @"Import updates the form. Save validates all settings and preserves custom fields not shown here."][section];
}
- (UITableViewCell *)tableView:(UITableView *)tableView cellForRowAtIndexPath:(NSIndexPath *)indexPath {
    NSDictionary *row = self.sections[indexPath.section][indexPath.row]; NSString *path = row[@"path"], *kind = row[@"kind"];
    UITableViewCell *cell = [[UITableViewCell alloc] initWithStyle:UITableViewCellStyleSubtitle reuseIdentifier:nil];
    cell.textLabel.text = [path isEqual:@"workload.light_rate_per_second"] && [@[@"browsing_v4",@"browsing_v5"] containsObject:self.draft[@"scenario_workload"][@"kind"]] ? @"Light plan · 30 steps/min (fixed)" : row[@"title"]; cell.textLabel.font = [UIFont preferredFontForTextStyle:UIFontTextStyleBody]; cell.textLabel.adjustsFontForContentSizeCategory = YES;
    cell.textLabel.numberOfLines = 0; cell.selectionStyle = UITableViewCellSelectionStyleNone;
    UIControl *control = path ? self.controls[path] : nil;
    if ([control isKindOfClass:UISwitch.class]) cell.accessoryView = control;
    else if (control) {
        // Put connection values on their own line so URLs do not squeeze labels.
        cell.textLabel.text = nil;
        UILabel *label = [UILabel new];
        BOOL fixedLight = [path isEqual:@"workload.light_rate_per_second"] && [@[@"browsing_v4",@"browsing_v5"] containsObject:self.draft[@"scenario_workload"][@"kind"]];
        label.text = fixedLight ? @"Light plan · 30 steps/min (fixed)" : row[@"title"];
        control.enabled = !fixedLight;
        label.font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleSubheadline] scaledFontForFont:[UIFont systemFontOfSize:15 weight:UIFontWeightMedium]];
        label.adjustsFontForContentSizeCategory = YES; label.numberOfLines = 0; label.textColor = UIColor.secondaryLabelColor;
        UIStackView *stack = [[UIStackView alloc] initWithArrangedSubviews:fixedLight ? @[label] : @[label, control]]; stack.axis = UILayoutConstraintAxisVertical; stack.spacing = 5; stack.translatesAutoresizingMaskIntoConstraints = NO;
        [cell.contentView addSubview:stack]; [NSLayoutConstraint activateConstraints:@[[stack.leadingAnchor constraintEqualToAnchor:cell.contentView.layoutMarginsGuide.leadingAnchor], [stack.trailingAnchor constraintEqualToAnchor:cell.contentView.layoutMarginsGuide.trailingAnchor], [stack.topAnchor constraintEqualToAnchor:cell.contentView.topAnchor constant:10], [stack.bottomAnchor constraintEqualToAnchor:cell.contentView.bottomAnchor constant:-10]]];
        if(!fixedLight) [control.heightAnchor constraintGreaterThanOrEqualToConstant:30].active=YES;
        ((UITextField *)control).textAlignment = NSTextAlignmentLeft;
    } else {
        cell.accessoryType = UITableViewCellAccessoryDisclosureIndicator; cell.selectionStyle = UITableViewCellSelectionStyleDefault;
        if ([kind isEqual:@"choice"]) {
            NSUInteger i = [row[@"values"] indexOfObject:[self.draft valueForKeyPath:path]];
            cell.detailTextLabel.text = i == NSNotFound ? @"Custom" : row[@"names"][i];
            cell.detailTextLabel.font = [UIFont preferredFontForTextStyle:UIFontTextStyleSubheadline];
            cell.detailTextLabel.adjustsFontForContentSizeCategory = YES; cell.detailTextLabel.numberOfLines = 0;
            cell.detailTextLabel.textColor = UIColor.secondaryLabelColor;
        }
        else cell.textLabel.textColor = UIColor.systemBlueColor;
    }
    return cell;
}
- (UIView *)tableView:(UITableView *)tableView viewForHeaderInSection:(NSInteger)section {
    UITableViewHeaderFooterView *header = [[UITableViewHeaderFooterView alloc] initWithReuseIdentifier:nil];
    UIListContentConfiguration *content = UIListContentConfiguration.groupedHeaderConfiguration;
    content.text = [self tableView:tableView titleForHeaderInSection:section];
    content.textProperties.font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleSubheadline] scaledFontForFont:[UIFont systemFontOfSize:15 weight:UIFontWeightSemibold]];
    content.textProperties.adjustsFontForContentSizeCategory = YES; content.textProperties.numberOfLines = 0;
    header.contentConfiguration = content; return header;
}
- (UIView *)tableView:(UITableView *)tableView viewForFooterInSection:(NSInteger)section {
    UITableViewHeaderFooterView *footer = [[UITableViewHeaderFooterView alloc] initWithReuseIdentifier:nil];
    UIListContentConfiguration *content = UIListContentConfiguration.groupedFooterConfiguration;
    content.text = [self tableView:tableView titleForFooterInSection:section];
    content.textProperties.font = [[UIFontMetrics metricsForTextStyle:UIFontTextStyleFootnote] scaledFontForFont:[UIFont systemFontOfSize:14]];
    content.textProperties.adjustsFontForContentSizeCategory = YES; content.textProperties.numberOfLines = 0;
    footer.contentConfiguration = content; return footer;
}
- (void)moduleChanged:(UISwitch *)sender {
    if ([sender.accessibilityIdentifier isEqual:@"modules.replay"] && sender.on) ((UISwitch *)self.controls[@"modules.rum"]).on = YES;
    if ([sender.accessibilityIdentifier isEqual:@"modules.rum"] && !sender.on) ((UISwitch *)self.controls[@"modules.replay"]).on = NO;
}
- (void)showError:(NSString *)message {
    UIAlertController *alert = [UIAlertController alertControllerWithTitle:@"Settings not applied" message:message preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"Review settings" style:UIAlertActionStyleDefault handler:nil]];
    [self.navigationController.topViewController presentViewController:alert animated:YES completion:nil];
}
- (PerfConfig *)validatedForm {
    [self.view endEditing:YES];
    NSMutableDictionary *value = [NSJSONSerialization JSONObjectWithData:[NSJSONSerialization dataWithJSONObject:self.draft options:0 error:nil] options:NSJSONReadingMutableContainers error:nil];
    for (NSArray *section in self.sections) for (NSDictionary *row in section) {
        NSString *path = row[@"path"], *kind = row[@"kind"]; if (!path || [kind isEqual:@"private"] || [kind isEqual:@"choice"]) continue;
        UIControl *control = self.controls[path]; NSNumber *number;
        if ([control isKindOfClass:UISwitch.class]) number = @(((UISwitch *)control).on);
        else {
            if(!control) continue;
            NSString *text = [((UITextField *)control).text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
            NSScanner *scanner = [NSScanner scannerWithString:text]; long long integer;
            if (![scanner scanLongLong:&integer] || !scanner.isAtEnd) { [self showError:[NSString stringWithFormat:@"%@: enter a whole number (%@).", row[@"title"], row[@"hint"]]]; return nil; }
            number = @(integer);
        }
        [value setValue:number forKeyPath:path];
    }
    NSError *error; PerfConfig *config = [PerfConfig fromDictionary:value error:&error];
    if (!config) { [self showError:error.localizedDescription]; return nil; }
    config.datakitURL = ((UITextField *)self.controls[@"connection.datakit"]).text ?: @"";
    config.datawayURL = ((UITextField *)self.controls[@"connection.dataway"]).text ?: @"";
    config.clientToken = ((UITextField *)self.controls[@"connection.token"]).text ?: @"";
    config.rumAppID = ((UITextField *)self.controls[@"connection.rum"]).text ?: @"";
    config.requestURL = ((UITextField *)self.controls[@"connection.http"]).text ?: @"";
    return config;
}
- (void)saveSettings {
    PerfConfig *config = [self validatedForm]; if (!config) return;
    NSError *error; if (![config validateConnection:&error]) { [self showError:error.localizedDescription]; return; }
    self.completion(config); [self.navigationController popViewControllerAnimated:YES];
}
- (BOOL)applyJSON:(NSString *)text {
    NSError *error; NSData *data = [text dataUsingEncoding:NSUTF8StringEncoding];
    if (data.length > 65536) { [self showError:@"JSON files must be 64 KiB or smaller."]; return NO; }
    id value = [NSJSONSerialization JSONObjectWithData:data options:0 error:&error];
    PerfConfig *config = value ? [PerfConfig fromDictionary:value error:&error] : nil;
    if (!config) { [self showError:error.localizedDescription ?: @"Invalid JSON configuration."]; return NO; }
    // Imports replace only the profile, retaining the user's unsaved private fields.
    self.config.datakitURL = ((UITextField *)self.controls[@"connection.datakit"]).text ?: @"";
    self.config.datawayURL = ((UITextField *)self.controls[@"connection.dataway"]).text ?: @"";
    self.config.clientToken = ((UITextField *)self.controls[@"connection.token"]).text ?: @"";
    self.config.rumAppID = ((UITextField *)self.controls[@"connection.rum"]).text ?: @"";
    self.config.requestURL = ((UITextField *)self.controls[@"connection.http"]).text ?: @"";
    [self resetDraft:config.profile]; [self.tableView reloadData]; return YES;
}
- (void)tableView:(UITableView *)tableView didSelectRowAtIndexPath:(NSIndexPath *)indexPath {
    [tableView deselectRowAtIndexPath:indexPath animated:YES]; NSDictionary *row = self.sections[indexPath.section][indexPath.row]; NSString *kind = row[@"kind"];
    if ([kind isEqual:@"import"]) {
        [self.view endEditing:YES]; UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[UTTypeJSON] asCopy:YES]; picker.delegate = self; [self presentViewController:picker animated:YES completion:nil];
    } else if ([kind isEqual:@"json"]) {
        PerfConfig *config = [self validatedForm]; if (!config) return;
        PerfJSONEditor *editor = [PerfJSONEditor new]; editor.json = [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:config.profile options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:nil] encoding:NSUTF8StringEncoding];
        __weak typeof(self) weakSelf = self; editor.apply = ^BOOL(NSString *text) { return [weakSelf applyJSON:text]; }; [self.navigationController pushViewController:editor animated:YES];
    } else if ([kind isEqual:@"choice"]) {
        UIAlertController *sheet = [UIAlertController alertControllerWithTitle:row[@"title"] message:nil preferredStyle:UIAlertControllerStyleActionSheet];
        [row[@"names"] enumerateObjectsUsingBlock:^(NSString *name, NSUInteger i, BOOL *stop) {
            [sheet addAction:[UIAlertAction actionWithTitle:name style:UIAlertActionStyleDefault handler:^(UIAlertAction *action) {
                if([row[@"path"] isEqual:@"scenario_workload.kind"]) {
                    PerfConfig *form=[self validatedForm]; if(!form) return;
                    self.config=form; [self resetDraft:form.profile];
                }
                [self.draft setValue:row[@"values"][i] forKeyPath:row[@"path"]];
                if([row[@"path"] isEqual:@"scenario_workload.kind"]) {
                    BOOL browsing=[@[@"browsing_v4",@"browsing_v5"] containsObject:row[@"values"][i]];
                    self.draft[@"workload"][@"duration_seconds"]=browsing ? @180 : @60;
                    self.draft[@"workload"][@"warmup_seconds"]=browsing ? @60 : @10;
                    self.draft[@"workload"][@"light_rate_per_second"]=browsing ? @1 : @20;
                    self.draft[@"workload"][@"medium_rate_per_second"]=browsing ? @50 : @80;
                    self.draft[@"sdk_config"][@"FTSessionReplayConfig"][@"imagePrivacy"]=browsing ? @"FTImagePrivacyLevelMaskNone" : @"FTImagePrivacyLevelMaskAll";
                    [self resetDraft:self.draft]; [self.tableView reloadData];
                } else [self.tableView reloadRowsAtIndexPaths:@[indexPath] withRowAnimation:UITableViewRowAnimationNone]; }]];
        }];
        [sheet addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]]; sheet.popoverPresentationController.sourceView = [tableView cellForRowAtIndexPath:indexPath]; [self presentViewController:sheet animated:YES completion:nil];
    }
}
- (void)documentPicker:(UIDocumentPickerViewController *)controller didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls {
    NSURL *url = urls.firstObject; BOOL access = [url startAccessingSecurityScopedResource];
    NSFileHandle *file = [NSFileHandle fileHandleForReadingFromURL:url error:nil]; NSData *data;
    @try { data = [file readDataOfLength:65537]; } @finally { [file closeFile]; if (access) [url stopAccessingSecurityScopedResource]; }
    if (!data || data.length > 65536) { [self showError:@"Unable to read the file, or it exceeds 64 KiB."]; return; }
    [self applyJSON:[[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @""];
}
@end
