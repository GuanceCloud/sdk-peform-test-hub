#import <UIKit/UIKit.h>
@interface PerfHistoryViewController : UITableViewController
@property(nonatomic, copy) void (^exportRun)(NSURL *);
@property(nonatomic, copy) void (^didDelete)(void);
@end
FOUNDATION_EXPORT void PerfOpenReport(UINavigationController *navigation, NSURL *directory, void (^exportRun)(NSURL *));
