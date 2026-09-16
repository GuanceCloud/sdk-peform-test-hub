#import "PerfReportPresentation.h"
#import <math.h>

BOOL PerfReportNumber(id value) {
    return [value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value) != CFBooleanGetTypeID() && isfinite([value doubleValue]);
}
NSString *PerfReportEscape(id value) {
    if (!value || value == NSNull.null) return @"N/A";
    NSString *text = [value description];
    for (NSArray *pair in @[@[@"&",@"&amp;"],@[@"<",@"&lt;"],@[@">",@"&gt;"],@[@"\"",@"&quot;"]])
        text = [text stringByReplacingOccurrencesOfString:pair[0] withString:pair[1]];
    return text;
}
static NSString *Number(id value, double divisor) {
    return PerfReportNumber(value) ? [NSString stringWithFormat:@"%.2f",[value doubleValue]/divisor] : @"N/A";
}
NSString *PerfReportTable(NSArray<NSDictionary *> *rows, NSArray<NSArray *> *columns) {
    if (!rows.count) return @"<p class='muted'>N/A — no valid measurements recorded.</p>";
    NSMutableString *html = [NSMutableString stringWithString:@"<div class='scroll' tabindex='0' role='region' aria-label='Scrollable data table'><table><thead><tr>"];
    for (NSArray *column in columns) [html appendFormat:@"<th scope='col'>%@</th>",PerfReportEscape(column[1])];
    [html appendString:@"</tr></thead><tbody>"];
    for (NSDictionary *row in rows) {
        [html appendString:@"<tr>"];
        for (NSArray *column in columns) {
            NSString *key = column[0];
            NSString *value = column.count > 2 ? Number(row[key], [column[2] doubleValue]) : PerfReportEscape(row[key]);
            NSDictionary *stats = row[@"statistics"][key];
            if (column.count > 2 && PerfReportNumber(stats[@"median"])) {
                value = [NSString stringWithFormat:@"%@<small class='range'>%@–%@ · n=%@</small>",value,
                         Number(stats[@"min"],[column[2] doubleValue]),Number(stats[@"max"],[column[2] doubleValue]),PerfReportEscape(stats[@"count"])];
            }
            [html appendFormat:@"<td class='stat'>%@</td>", value];
        }
        [html appendString:@"</tr>"];
    }
    [html appendString:@"</tbody></table></div>"];
    return html;
}
NSString *PerfReportBars(NSString *title, NSArray<NSDictionary *> *rows, NSArray<NSArray *> *columns) {
    if (!rows.count) return @"";
    NSArray *colors = @[@"#2563eb",@"#f97316",@"#059669",@"#7c3aed"];
    double maximum = 0;
    for (NSDictionary *row in rows) for (NSArray *column in columns)
        if (PerfReportNumber(row[column[0]])) maximum = MAX(maximum,[row[column[0]] doubleValue]/[column[2] doubleValue]);
    double height = 40 + rows.count * (24 + columns.count*20);
    NSMutableString *html = [NSMutableString stringWithFormat:@"<div class='chart-card'><h4>%@</h4><svg role='img' aria-label='%@' viewBox='0 0 640 %.0f'>",PerfReportEscape(title),PerfReportEscape(title),height];
    double y = 22;
    for (NSDictionary *row in rows) {
        [html appendFormat:@"<text x='8' y='%.0f' font-size='12' fill='#334155'>%@</text>",y,PerfReportEscape(row[@"label"])];
        y += 8;
        for (NSUInteger i=0;i<columns.count;i++) {
            NSArray *column = columns[i]; id raw = row[column[0]];
            double value = PerfReportNumber(raw) ? [raw doubleValue]/[column[2] doubleValue] : 0;
            double width = maximum > 0 ? MAX(0,value)/maximum * 320 : 0;
            [html appendFormat:@"<text x='8' y='%.0f' font-size='11' fill='#64748b'>%@</text><rect x='175' y='%.0f' width='%.2f' height='12' rx='2' fill='%@'/><text x='510' y='%.0f' font-size='11'>%@</text>",y+13,PerfReportEscape(column[1]),y+2,width,colors[i%colors.count],y+13,Number(raw,[column[2] doubleValue])];
            y += 20;
        }
        y += 16;
    }
    [html appendString:@"</svg></div>"]; return html;
}
NSString *PerfReportTrend(NSString *title, NSArray<NSDictionary *> *rows, NSString *key, double divisor) {
    NSMutableArray *measured = [NSMutableArray new];
    for (NSDictionary *row in rows) if ([row[@"phase"] isEqual:@"measured"] && PerfReportNumber(row[@"elapsed_ms"])) [measured addObject:row];
    [measured sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) { return [a[@"elapsed_ms"] compare:b[@"elapsed_ms"]]; }];
    if (!measured.count) return @"<p class='muted'>N/A — no measured samples with recorded elapsed times.</p>";
    double first = [measured.firstObject[@"elapsed_ms"] doubleValue], last = [measured.lastObject[@"elapsed_ms"] doubleValue], maximum = 0;
    BOOL available = NO;
    for (NSDictionary *row in measured) if (PerfReportNumber(row[key]) && [row[key] doubleValue] >= 0) {
        maximum = MAX(maximum, [row[key] doubleValue]/divisor); available = YES;
    }
    if (!available) return [NSString stringWithFormat:@"<div class='chart-card'><h4>%@</h4><p>N/A</p></div>",PerfReportEscape(title)];
    NSMutableString *path = [NSMutableString new]; BOOL penDown = NO;
    for (NSDictionary *row in measured) {
        if (!PerfReportNumber(row[key]) || [row[key] doubleValue] < 0) { penDown = NO; continue; }
        double x = 55 + ([row[@"elapsed_ms"] doubleValue]-first)/MAX(1,last-first)*540;
        double y = 165 - ([row[key] doubleValue]/divisor)/MAX(1,maximum)*140;
        [path appendFormat:@"%@%.2f %.2f ",penDown ? @"L" : @"M",x,y]; penDown = YES;
    }
    return [NSString stringWithFormat:@"<div class='chart-card'><h4>%@</h4><svg role='img' aria-label='%@' viewBox='0 0 640 205'><path d='M55 20 V165 H595' fill='none' stroke='#cbd5e1'/><text x='2' y='26' font-size='11'>%.2f</text><text x='30' y='165' font-size='11'>0</text><path d='%@' fill='none' stroke='#2563eb' stroke-width='2'/><text x='55' y='190' font-size='11'>%.2f s</text><text x='550' y='190' font-size='11'>%.2f s</text></svg></div>",PerfReportEscape(title),PerfReportEscape(title),maximum,path,first/1000,last/1000];
}
NSString *PerfReportDocument(NSString *body, NSString *language, NSError **error) {
    NSMutableArray *assets = [NSMutableArray new];
    for (NSArray *file in @[@[@"report",@"css"],@[@"translations",@"json"],@[@"report",@"js"]]) {
        NSURL *url = [NSBundle.mainBundle URLForResource:file[0] withExtension:file[1]];
        NSString *text = url ? [NSString stringWithContentsOfURL:url encoding:NSUTF8StringEncoding error:error] : nil;
        if (!text) {
            if (error && !*error) *error = [NSError errorWithDomain:@"PerfReport" code:1 userInfo:@{NSLocalizedDescriptionKey:@"Shared report asset missing from app bundle"}];
            return nil;
        }
        [assets addObject:text];
    }
    return [NSString stringWithFormat:@"<!doctype html><html lang='%@'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>SDK Performance Report</title><style>%@</style></head><body><main><div class='language-switch' aria-label='Report language'><button type='button' data-lang='en'>English</button><button type='button' data-lang='zh'>中文</button></div>%@</main><script type='application/json' id='report-translations'>%@</script><script type='text/javascript'>%@</script></body></html>",
            [language isEqual:@"zh"] ? @"zh" : @"en",assets[0],body,[assets[1] stringByReplacingOccurrencesOfString:@"<" withString:@"\\u003c"],assets[2]];
}
