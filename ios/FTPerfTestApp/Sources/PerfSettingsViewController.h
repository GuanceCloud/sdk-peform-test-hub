#import <UIKit/UIKit.h>
#import "PerfConfig.h"

@interface PerfSettingsViewController : UITableViewController
- (instancetype)initWithConfig:(PerfConfig *)config completion:(void (^)(PerfConfig *))completion;
@end
