#import "PerfReportSections.h"

static NSString *EscapeSectionText(NSString *value) {
    NSString *text=value ?: @"";
    for (NSArray *pair in @[@[@"&",@"&amp;"],@[@"<",@"&lt;"],@[@">",@"&gt;"],@[@"\"",@"&quot;"],@[@"'",@"&#39;"]])
        text=[text stringByReplacingOccurrencesOfString:pair[0] withString:pair[1]];
    return text;
}

@implementation PerfReportSections
+ (NSString *)renderGroups:(NSDictionary<NSString *, NSString *> *)groups error:(NSError **)error {
    NSURL *url=[NSBundle.mainBundle URLForResource:@"sections" withExtension:@"json"];
    NSData *data=url ? [NSData dataWithContentsOfURL:url options:0 error:error] : nil;
    NSArray *catalog=data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:error] : nil;
    if (![catalog isKindOfClass:NSArray.class] || catalog.count != 8) {
        if (error && !*error) *error=[NSError errorWithDomain:@"FTPerfReportSections" code:1
            userInfo:@{NSLocalizedDescriptionKey:@"Shared eight-section catalog is unavailable"}];
        return nil;
    }
    NSMutableSet *keys=[NSMutableSet new]; NSMutableString *nav=[NSMutableString stringWithString:@"<nav class='report-sections-nav'>"];
    NSMutableString *sections=[NSMutableString new];
    for (NSDictionary *item in catalog) {
        NSString *key=[item isKindOfClass:NSDictionary.class] ? item[@"key"] : nil;
        NSString *title=[item isKindOfClass:NSDictionary.class] ? item[@"en"] : nil;
        if (![key isKindOfClass:NSString.class] || ![title isKindOfClass:NSString.class] || !key.length || !title.length || [keys containsObject:key]) {
            if (error) *error=[NSError errorWithDomain:@"FTPerfReportSections" code:2
                userInfo:@{NSLocalizedDescriptionKey:@"Shared report section catalog contains invalid entries"}];
            return nil;
        }
        [keys addObject:key];
        NSString *anchor=[@"section-" stringByAppendingString:key];
        [nav appendFormat:@"<a href='#%@'>%@</a>",EscapeSectionText(anchor),EscapeSectionText(title)];
        NSString *content=groups[key];
        if (![content isKindOfClass:NSString.class] || !content.length)
            content=@"<p class='muted'>N/A — no applicable or verified data.</p>";
        [sections appendFormat:@"<section class='report-section' id='%@'><h2>%@</h2>%@</section>",
            EscapeSectionText(anchor),EscapeSectionText(title),content];
    }
    for (NSString *key in groups) if (![keys containsObject:key]) {
        if (error) *error=[NSError errorWithDomain:@"FTPerfReportSections" code:3
            userInfo:@{NSLocalizedDescriptionKey:@"Unknown report section supplied"}];
        return nil;
    }
    [nav appendString:@"</nav>"];
    return [nav stringByAppendingString:sections];
}
@end
