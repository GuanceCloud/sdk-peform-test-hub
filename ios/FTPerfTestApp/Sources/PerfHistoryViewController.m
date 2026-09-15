#import "PerfHistoryViewController.h"
#import "RunStore.h"
#import "PerfComparison.h"
#import <WebKit/WebKit.h>

@interface PerfReportViewController : UIViewController
@property NSURL *directory;
@property(copy) void (^exportRun)(NSURL *);
@end
@implementation PerfReportViewController
- (void)viewDidLoad {
    [super viewDidLoad]; self.title = @"Comparison report";
    WKWebViewConfiguration *configuration = [WKWebViewConfiguration new]; configuration.defaultWebpagePreferences.allowsContentJavaScript = NO;
    configuration.websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore;
    WKWebView *web = [[WKWebView alloc] initWithFrame:CGRectZero configuration:configuration]; self.view = web;
    [web loadFileURL:[self.directory URLByAppendingPathComponent:@"report.html"] allowingReadAccessToURL:self.directory];
    self.navigationItem.rightBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"Export" style:UIBarButtonItemStylePlain target:self action:@selector(export)];
}
- (void)export { if (self.exportRun) self.exportRun(self.directory); }
@end
void PerfOpenReport(UINavigationController *navigation, NSURL *directory, void (^exportRun)(NSURL *)) {
    if ([NSFileManager.defaultManager fileExistsAtPath:[directory URLByAppendingPathComponent:@"comparison.json"].path]) {
        NSError *error;
        if (![PerfComparison writeReportAtURL:directory error:&error]) {
            UIAlertController *alert = [UIAlertController alertControllerWithTitle:@"Report unavailable" message:error.localizedDescription preferredStyle:UIAlertControllerStyleAlert];
            [alert addAction:[UIAlertAction actionWithTitle:@"Close" style:UIAlertActionStyleCancel handler:nil]]; [navigation.topViewController presentViewController:alert animated:YES completion:nil]; return;
        }
    }
    PerfReportViewController *controller = [PerfReportViewController new]; controller.directory = directory; controller.exportRun = exportRun;
    [navigation pushViewController:controller animated:YES];
}
@interface PerfHistoryViewController ()
@property NSArray<NSURL *> *entries;
@end
@implementation PerfHistoryViewController
- (instancetype)init { return [super initWithStyle:UITableViewStyleInsetGrouped]; }
- (void)viewDidLoad {
    [super viewDidLoad]; self.title = @"History and storage";
    self.tableView.rowHeight = UITableViewAutomaticDimension; self.tableView.estimatedRowHeight = 88;
    self.navigationItem.rightBarButtonItem = [[UIBarButtonItem alloc] initWithTitle:@"Clear all" style:UIBarButtonItemStylePlain target:self action:@selector(clearAll)];
    self.navigationItem.rightBarButtonItem.tintColor = UIColor.systemRedColor;
}
- (void)viewWillAppear:(BOOL)animated { [super viewWillAppear:animated]; [self reload]; }
- (void)reload { self.entries = RunStore.history; [self.tableView reloadData]; }
- (NSInteger)numberOfSectionsInTableView:(UITableView *)tableView { return 2; }
- (NSInteger)tableView:(UITableView *)tableView numberOfRowsInSection:(NSInteger)section { return section == 0 ? 1 : self.entries.count; }
- (NSString *)tableView:(UITableView *)tableView titleForHeaderInSection:(NSInteger)section {
    if (section == 0) return @"Temporary exports";
    return [NSString stringWithFormat:@"%lu saved results · %@",(unsigned long)self.entries.count,[NSByteCountFormatter stringFromByteCount:[RunStore bytesAtURL:RunStore.root] countStyle:NSByteCountFormatterCountStyleFile]];
}
- (NSString *)tableView:(UITableView *)tableView titleForFooterInSection:(NSInteger)section {
    return section == 0 ? @"Clear ZIP copies created for sharing. Saved test results and settings are kept. Files exported outside this app are managed separately." : (self.entries.count ? @"Select a result to view, export or delete. A comparison includes every case and its raw data. Clear all removes saved results and temporary ZIPs; settings and SDK upload caches are kept." : @"No saved results.");
}
- (UITableViewCell *)tableView:(UITableView *)tableView cellForRowAtIndexPath:(NSIndexPath *)indexPath {
    UITableViewCell *cell = [[UITableViewCell alloc] initWithStyle:UITableViewCellStyleSubtitle reuseIdentifier:nil];
    cell.textLabel.font = [UIFont preferredFontForTextStyle:UIFontTextStyleBody]; cell.detailTextLabel.font = [UIFont preferredFontForTextStyle:UIFontTextStyleSubheadline];
    cell.textLabel.adjustsFontForContentSizeCategory = cell.detailTextLabel.adjustsFontForContentSizeCategory = YES;
    cell.textLabel.numberOfLines = cell.detailTextLabel.numberOfLines = 0; cell.accessoryType = UITableViewCellAccessoryDisclosureIndicator;
    if (indexPath.section == 0) {
        cell.textLabel.text = @"Clear export cache"; cell.detailTextLabel.text = [NSByteCountFormatter stringFromByteCount:RunStore.exportBytes countStyle:NSByteCountFormatterCountStyleFile]; cell.textLabel.textColor = UIColor.systemRedColor;
    } else {
        NSURL *url = self.entries[indexPath.row]; NSData *data = [NSData dataWithContentsOfURL:[url URLByAppendingPathComponent:@"summary.json"]];
        NSDictionary *summary = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        cell.textLabel.text = [NSString stringWithFormat:@"%@ · %@",[summary[@"kind"] isEqual:@"comparison"] || [url.lastPathComponent containsString:@"-comparison-"] ? @"Full comparison" : @"Single run",[summary[@"status"] capitalizedString] ?: @"Incomplete"];
        cell.detailTextLabel.text = [NSString stringWithFormat:@"%@\n%@",url.lastPathComponent,[NSByteCountFormatter stringFromByteCount:[RunStore bytesAtURL:url] countStyle:NSByteCountFormatterCountStyleFile]];
    } return cell;
}
- (void)confirm:(NSString *)title message:(NSString *)message operation:(BOOL (^)(NSError **))operation {
    UIAlertController *alert = [UIAlertController alertControllerWithTitle:title message:message preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]];
    [alert addAction:[UIAlertAction actionWithTitle:@"Delete" style:UIAlertActionStyleDestructive handler:^(UIAlertAction *action) {
        NSError *error; BOOL success = operation(&error); if (self.didDelete) self.didDelete(); [self reload];
        if (!success) { UIAlertController *failure = [UIAlertController alertControllerWithTitle:@"Cleanup incomplete" message:error.localizedDescription preferredStyle:UIAlertControllerStyleAlert]; [failure addAction:[UIAlertAction actionWithTitle:@"Close" style:UIAlertActionStyleCancel handler:nil]]; [self presentViewController:failure animated:YES completion:nil]; }
    }]]; [self presentViewController:alert animated:YES completion:nil];
}
- (void)clearAll { [self confirm:@"Delete all saved results?" message:@"All test records, comparison reports and temporary export ZIPs in this app will be permanently deleted. Test settings and SDK upload caches are kept." operation:^BOOL(NSError **error) { return [RunStore clearHistory:error]; }]; }
- (void)tableView:(UITableView *)tableView didSelectRowAtIndexPath:(NSIndexPath *)indexPath {
    [tableView deselectRowAtIndexPath:indexPath animated:YES];
    if (indexPath.section == 0) { [self confirm:@"Clear export cache?" message:@"Delete temporary ZIP copies. Saved test results are kept." operation:^BOOL(NSError **error) { return [RunStore clearExportCache:error]; }]; return; }
    NSURL *url = self.entries[indexPath.row];
    UIAlertController *sheet = [UIAlertController alertControllerWithTitle:@"Saved result" message:url.lastPathComponent preferredStyle:UIAlertControllerStyleActionSheet];
    if ([NSFileManager.defaultManager fileExistsAtPath:[url URLByAppendingPathComponent:@"report.html"].path] || [NSFileManager.defaultManager fileExistsAtPath:[url URLByAppendingPathComponent:@"comparison.json"].path]) {
        [sheet addAction:[UIAlertAction actionWithTitle:@"View report" style:UIAlertActionStyleDefault handler:^(UIAlertAction *action) { PerfOpenReport(self.navigationController,url,self.exportRun); }]];
    }
    [sheet addAction:[UIAlertAction actionWithTitle:@"Export" style:UIAlertActionStyleDefault handler:^(UIAlertAction *action) { if (self.exportRun) self.exportRun(url); }]];
    [sheet addAction:[UIAlertAction actionWithTitle:@"Delete result" style:UIAlertActionStyleDestructive handler:^(UIAlertAction *action) { [self confirm:@"Delete this result?" message:@"The report, all included cases, raw data and its temporary ZIP will be permanently deleted." operation:^BOOL(NSError **error) { return [RunStore deleteHistoryAtURL:url error:error]; }]; }]];
    [sheet addAction:[UIAlertAction actionWithTitle:@"Cancel" style:UIAlertActionStyleCancel handler:nil]];
    sheet.popoverPresentationController.sourceView = [tableView cellForRowAtIndexPath:indexPath]; [self presentViewController:sheet animated:YES completion:nil];
}
@end
