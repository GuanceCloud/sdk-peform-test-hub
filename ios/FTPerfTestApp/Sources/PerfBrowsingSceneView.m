#import "PerfBrowsingSceneView.h"

@interface PerfBrowsingSceneView ()
@property UILabel *heading, *placeholder;
@property UIImageView *imageView;
@property UIScrollView *scroll;
@property UIStackView *rows;
@property NSString *page;
@property UIImage *listImage, *detailImage;
@end
@implementation PerfBrowsingSceneView
- (instancetype)initWithFrame:(CGRect)frame {
    if((self=[super initWithFrame:frame])) {
        self.axis=UILayoutConstraintAxisVertical; self.spacing=6;
        UILabel *caption=[UILabel new]; caption.text=@"WORKLOAD PREVIEW";
        caption.font=[UIFont systemFontOfSize:10]; caption.textColor=UIColor.secondaryLabelColor;
        [self addArrangedSubview:caption];
        self.heading=[UILabel new]; self.heading.font=[UIFont boldSystemFontOfSize:16];
        [self addArrangedSubview:self.heading];
        UIView *imageFrame=[UIView new]; imageFrame.backgroundColor=UIColor.tertiarySystemFillColor;
        imageFrame.layer.cornerRadius=12; imageFrame.clipsToBounds=YES;
        [imageFrame.heightAnchor constraintEqualToConstant:96].active=YES;
        self.imageView=[UIImageView new]; self.imageView.contentMode=UIViewContentModeScaleAspectFit;
        self.imageView.accessibilityIdentifier=@"browsing-network-image";
        self.placeholder=[UILabel new]; self.placeholder.text=@"Network images appear during the run";
        self.placeholder.font=[UIFont systemFontOfSize:12]; self.placeholder.textAlignment=NSTextAlignmentCenter;
        self.placeholder.textColor=UIColor.secondaryLabelColor;
        for(UIView *child in @[self.imageView,self.placeholder]) {
            child.translatesAutoresizingMaskIntoConstraints=NO; [imageFrame addSubview:child];
            [NSLayoutConstraint activateConstraints:@[[child.leadingAnchor constraintEqualToAnchor:imageFrame.leadingAnchor],
                [child.trailingAnchor constraintEqualToAnchor:imageFrame.trailingAnchor],
                [child.topAnchor constraintEqualToAnchor:imageFrame.topAnchor], [child.bottomAnchor constraintEqualToAnchor:imageFrame.bottomAnchor]]];
        }
        [self addArrangedSubview:imageFrame];
        self.scroll=[UIScrollView new]; [self.scroll.heightAnchor constraintEqualToConstant:120].active=YES;
        self.rows=[UIStackView new]; self.rows.axis=UILayoutConstraintAxisVertical;
        self.rows.translatesAutoresizingMaskIntoConstraints=NO; [self.scroll addSubview:self.rows];
        [NSLayoutConstraint activateConstraints:@[[self.rows.leadingAnchor constraintEqualToAnchor:self.scroll.contentLayoutGuide.leadingAnchor],
            [self.rows.trailingAnchor constraintEqualToAnchor:self.scroll.contentLayoutGuide.trailingAnchor],
            [self.rows.topAnchor constraintEqualToAnchor:self.scroll.contentLayoutGuide.topAnchor],
            [self.rows.bottomAnchor constraintEqualToAnchor:self.scroll.contentLayoutGuide.bottomAnchor],
            [self.rows.widthAnchor constraintEqualToAnchor:self.scroll.frameLayoutGuide.widthAnchor]]];
        [self addArrangedSubview:self.scroll]; [self reset];
    }
    return self;
}
- (void)renderPage:(NSString *)page {
    self.page=page;
    self.heading.text=[page isEqual:@"detail"] ? @"Item details" : @"Browse items";
    self.imageView.image=[page isEqual:@"detail"] ? self.detailImage : self.listImage;
    self.placeholder.hidden=self.imageView.image!=nil;
    for(UIView *row in self.rows.arrangedSubviews.copy) { [self.rows removeArrangedSubview:row]; [row removeFromSuperview]; }
    for(NSUInteger i=0;i<24;i++) {
        UILabel *row=[UILabel new]; row.font=[UIFont systemFontOfSize:14];
        row.text=[NSString stringWithFormat:@"  %@ %lu",[page isEqual:@"detail"] ? @"Detail paragraph" : @"List item",(unsigned long)i+1];
        [row.heightAnchor constraintEqualToConstant:34].active=YES; [self.rows addArrangedSubview:row];
    }
    [self.scroll layoutIfNeeded]; [self.scroll setContentOffset:CGPointZero animated:NO];
}
- (void)reset { self.listImage=nil; self.detailImage=nil; [self renderPage:@"list"]; }
- (BOOL)visible:(UIView *)view {
    UIWindow *window=view.window; if(!window) return NO;
    for(UIView *ancestor=view;ancestor;ancestor=ancestor.superview)
        if(ancestor.hidden || ancestor.alpha<=0) return NO;
    CGRect bounds=[view convertRect:view.bounds toView:window];
    return !CGRectIsEmpty(bounds) && CGRectContainsRect(window.bounds,bounds);
}
- (BOOL)apply:(PerfBrowsingStep *)step image:(UIImage *)image {
    NSAssert(NSThread.isMainThread,@"Browsing views require the main thread");
    [self.window layoutIfNeeded];
    if(![self visible:self] || UIApplication.sharedApplication.applicationState!=UIApplicationStateActive) return NO;
    if([step has:PerfBrowsingView]) [self renderPage:step.page];
    if(step.businessAction) self.heading.text=[NSString stringWithFormat:@"%@ · selection %lu",[self.page isEqual:@"detail"] ? @"Item details" : @"Browse items",(unsigned long)step.second];
    if([step has:PerfBrowsingScroll]) {
        [self.scroll layoutIfNeeded];
        CGFloat max=MAX(0,self.scroll.contentSize.height-self.scroll.bounds.size.height);
        [self.scroll setContentOffset:CGPointMake(0,max*(step.second%5+1)/6.0) animated:NO];
    }
    if(image) {
        if([step.page isEqual:@"detail"]) self.detailImage=image; else self.listImage=image;
        if(![self.page isEqual:step.page]) return NO;
        self.imageView.image=image; self.placeholder.hidden=YES;
        return [self visible:self.imageView];
    }
    return YES;
}
@end
