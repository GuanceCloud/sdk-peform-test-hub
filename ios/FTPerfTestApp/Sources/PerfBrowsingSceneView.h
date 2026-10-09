#import <UIKit/UIKit.h>
#import "PerfBrowsingWorkload.h"

@interface PerfBrowsingSceneView : UIStackView
- (void)reset;
- (BOOL)apply:(PerfBrowsingStep *)step image:(UIImage *)image;
@end
