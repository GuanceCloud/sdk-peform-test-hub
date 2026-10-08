#import "PerfReportPresentation.h"
#import "PerfReport.h"
#import "PerfReportCore.h"
#import <math.h>

BOOL PerfReportNumber(id value) {
    return [value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value) != CFBooleanGetTypeID() && isfinite([value doubleValue]);
}
NSString *PerfReportTrafficValue(double value, BOOL rate) {
    if (!isfinite(value)) return @"N/A";
    NSArray *units = @[@"B", @"KB", @"MB", @"GB", @"TB", @"PB", @"EB"];
    NSUInteger unit = 0;
    while (fabs(value) >= 1000 && unit + 1 < units.count) { value /= 1000; unit++; }
    NSString *number = 0 < fabs(value) && fabs(value) < .01 ? [NSString stringWithFormat:@"%.3g",value] : [NSString stringWithFormat:@"%.2f",value];
    return [NSString stringWithFormat:@"%@ %@%@",number,units[unit],rate ? @"/s" : @""];
}
NSString *PerfReportChartUnit(NSString *unit, NSArray<NSNumber *> *values, double *factor) {
    *factor = 1;
    BOOL memory = [unit isEqual:@" MiB"], storage = [unit isEqual:@"storage_bytes"];
    if (!memory && !storage) return unit;
    double peak = 0; BOOL known = NO;
    for (id value in values) if (PerfReportNumber(value)) { peak = MAX(peak,fabs([value doubleValue])); known = YES; }
    if (memory && (!known || peak == 0)) return unit;
    double base = memory ? 1024 : 1000, sourceBytes = memory ? 1048576 : 1;
    peak *= sourceBytes;
    NSArray *units = memory ? @[@"B",@"KiB",@"MiB",@"GiB",@"TiB",@"PiB",@"EiB"] : @[@"B",@"KB",@"MB",@"GB",@"TB",@"PB",@"EB"];
    NSUInteger index = 0;
    while (peak >= base && index + 1 < units.count) { peak /= base; index++; }
    *factor = sourceBytes / pow(base,index);
    return [@" " stringByAppendingString:units[index]];
}
NSString *PerfReportEscape(id value) {
    if (!value || value == NSNull.null) return @"N/A";
    NSString *text = [value description];
    for (NSArray *pair in @[@[@"&",@"&amp;"],@[@"<",@"&lt;"],@[@">",@"&gt;"],@[@"\"",@"&quot;"]])
        text = [text stringByReplacingOccurrencesOfString:pair[0] withString:pair[1]];
    return text;
}
NSString *PerfReportAssessment(NSDictionary *status, NSString *evidenceHref) {
    NSDictionary *view = [PerfReportCore reportAssessment:status error:nil];
    if (!view) return @"<section class='assessment-card assessment-neutral'><h3>Workload and report validity</h3><p>Report validity needs more evidence</p><p>Shared analysis is unavailable</p></section>";
    BOOL workload = [view[@"assessment_scope"] isEqual:@"workload"];
    NSMutableString *html = [NSMutableString stringWithFormat:
        @"<section class='assessment-card assessment-%@' aria-labelledby='performance-assessment-title'><div class='assessment-heading'><h3 id='performance-assessment-title'>%@</h3><span class='assessment-badge'>%@</span></div><dl class='assessment-status'><div><dt>%@</dt><dd>%@</dd></div><div><dt>%@</dt><dd>%@</dd></div></dl>",
        PerfReportEscape(view[@"tone"]), workload ? @"Workload and report validity" : @"Performance conclusion",
        PerfReportEscape(view[@"headline"]), workload ? @"Report validity" : @"Acceptance status", PerfReportEscape(view[@"gate"]),
        workload ? @"Workload achievement" : @"Performance verdict", PerfReportEscape(view[@"conclusion"])];
    if (!workload) [html appendFormat:@"<p><strong>Formal physical-device acceptance</strong>: <span>%@</span></p>", PerfReportEscape(view[@"formal_conclusion"])];
    [html appendFormat:@"<p class='assessment-scope'>%@</p>", PerfReportEscape(view[@"scope_note"])];
    if ([view[@"rule"] isKindOfClass:NSString.class] && [view[@"rule"] length])
        [html appendFormat:@"<p class='assessment-rule'><span>Rule version</span>: <span data-no-i18n>%@</span></p>", PerfReportEscape(view[@"rule"])];
    if ([view[@"uses_project_defaults"] boolValue])
        [html appendString:@"<p class='muted'>Project defaults assess completed workload throughput and evidence validity. Resource values and baseline differences are left to user judgment.</p>"];
    [html appendFormat:@"<p class='assessment-reason'><span>Reason</span>: <span>%@</span></p><p class='muted'>%@</p>",
        PerfReportEscape(view[@"primary_reason"]), PerfReportEscape(view[@"usage"])];
    NSMutableArray *findings = [NSMutableArray new];
    for (NSDictionary *rule in view[@"rule_rows"]) if ([@[@"outside_limit",@"crosses_limit"] containsObject:rule[@"observed_relation"] ?: @""])
        [findings addObject:rule];
    if (findings.count) {
        [html appendString:@"<div class='assessment-findings'><strong>Observed metric findings</strong><ul>"];
        for (NSDictionary *rule in findings) {
            NSDictionary *row = rule[@"display"];
            [html appendFormat:@"<li><span data-no-i18n>%@</span> · <span>%@</span>: %@ (<span>Threshold</span> %@) · <span>%@</span></li>",
                PerfReportEscape(rule[@"case_id"]),PerfReportEscape(row[@"metric"]),PerfReportEscape(row[@"median"]),
                PerfReportEscape(row[@"limit"]),PerfReportEscape(row[@"observation"])];
        }
        [html appendString:@"</ul></div>"];
    }
    [html appendFormat:@"<div class='assessment-links'><a href=\"%@\">View metrics and source evidence</a><a href='#assessment-details'>View assessment details</a></div><details id='assessment-details'><summary>Assessment details</summary>", PerfReportEscape(evidenceHref)];
    if ([view[@"rule_rows"] count]) {
        NSMutableArray *rows = [NSMutableArray new];
        for (NSDictionary *rule in view[@"rule_rows"]) {
            NSMutableDictionary *row = [rule[@"display"] mutableCopy];
            row[@"case"] = rule[@"case_id"];
            [rows addObject:row];
        }
        [html appendString:@"<h4>Threshold rule results</h4>"];
        [html appendString:PerfReportTable(rows, @[@[@"case",@"Case"],@[@"metric",@"Metric"],@[@"limit",@"Threshold"],
            @[@"median",@"Measured median"],@[@"range",@"Observed range"],@[@"repetitions",@"Valid / required repetitions"],
            @[@"coverage",@"Minimum / required coverage"],@[@"observation",@"Value comparison"],@[@"result",@"Rule result"]])];
    }
    if ([view[@"validity_checks"] count]) {
        NSMutableArray *rows = [NSMutableArray new];
        for (NSDictionary *check in view[@"validity_checks"]) {
            NSMutableDictionary *row = [check[@"display"] mutableCopy];
            row[@"case"] = check[@"case_id"];
            [rows addObject:row];
        }
        [html appendString:@"<h4>Core metric evidence validity</h4>"];
        [html appendString:PerfReportTable(rows, @[@[@"case",@"Case"],@[@"metric",@"Metric"],
            @[@"repetitions",@"Valid / required repetitions"],@[@"coverage",@"Minimum / required coverage"],@[@"result",@"Evidence result"]])];
    }
    if ([view[@"reasons"] count]) {
        [html appendString:@"<ul>"];
        for (NSString *reason in view[@"reasons"]) [html appendFormat:@"<li>%@</li>", PerfReportEscape(reason)];
        [html appendString:@"</ul>"];
    } else [html appendFormat:@"<p>%@</p>", PerfReportEscape(view[@"primary_reason"])];
    [html appendString:@"<h4>Next steps</h4><ol>"];
    for (NSString *step in view[@"next_steps"]) [html appendFormat:@"<li>%@</li>", PerfReportEscape(step)];
    [html appendString:@"</ol></details></section>"];
    return html;
}
static NSString *Number(id value, id divisor) {
    if ([divisor isEqual:@"storage_bytes"]) return PerfReportNumber(value) ? PerfReportTrafficValue([value doubleValue],NO) : @"N/A";
    return PerfReportNumber(value) ? [NSString stringWithFormat:@"%.2f",[value doubleValue]/[divisor doubleValue]] : @"N/A";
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
            NSString *value = column.count > 2 ? Number(row[key], column[2]) : PerfReportEscape(row[key]);
            NSDictionary *stats = row[@"statistics"][key];
            if (column.count > 2 && PerfReportNumber(stats[@"median"])) {
                value = [NSString stringWithFormat:@"%@<small class='range'>%@–%@ · n=%@</small>",value,
                         Number(stats[@"min"],column[2]),Number(stats[@"max"],column[2]),PerfReportEscape(stats[@"count"])];
            }
            [html appendFormat:@"<td class='stat'>%@</td>", value];
        }
        [html appendString:@"</tr>"];
    }
    [html appendString:@"</tbody></table></div>"];
    return html;
}
NSString *PerfReportBars(NSString *title, NSArray<NSDictionary *> *rows, NSArray<NSArray *> *columns, NSString *unit) {
    return [PerfReport groupedBars:title rows:rows columns:columns unit:unit];
}
NSArray<NSDictionary *> *PerfReportWindowTiming(NSArray<NSDictionary *> *rows, id interval) {
    if (!PerfReportNumber(interval) || [interval doubleValue] <= 0) return rows;
    for (NSDictionary *row in rows) if (!PerfReportNumber(row[@"elapsed_ms"])) return rows;
    NSMutableArray *result = [NSMutableArray new];
    for (NSDictionary *row in rows) {
        NSMutableDictionary *copy = row.mutableCopy;
        if (!copy[@"cpu_peak_window_ms"]) copy[@"cpu_peak_window_ms"] = interval;
        [result addObject:copy];
    }
    return result;
}
NSArray<NSDictionary *> *PerfReportCPUWindows(NSArray<NSDictionary *> *rows, NSArray<NSString *> *keys, BOOL *legacy) {
    NSMutableDictionary *segments = [NSMutableDictionary new];
    NSMutableArray *order = [NSMutableArray new], *projected = [NSMutableArray new];
    if (legacy) *legacy = NO;
    for (NSDictionary *row in rows) {
        id identity = row[@"segment_id"] ?: row[@"run_id"] ?: @"single";
        if (!segments[identity]) { segments[identity] = [NSMutableArray new]; [order addObject:identity]; }
        [segments[identity] addObject:row];
    }
    for (id identity in order) {
        NSArray *samples = segments[identity];
        NSDictionary *view = [PerfReportCore cpuTimeline:samples keys:keys error:nil];
        NSMutableDictionary *points = [NSMutableDictionary new];
        for (NSString *key in keys) {
            NSDictionary *metric = view[key];
            if (legacy && [metric[@"peak_aggregation"] isEqual:@"legacy_interval_max"]) *legacy = YES;
            for (NSDictionary *sample in metric[@"samples"]) {
                NSNumber *time = sample[@"elapsed_ms"];
                NSMutableDictionary *point = points[time];
                if (!point) {
                    point = [NSMutableDictionary new];
                    for (NSString *field in @[@"run_id",@"scenario",@"case_label",@"segment_id",@"segment_start_ms",@"segment_end_ms"])
                        if (samples.firstObject[field]) point[field] = samples.firstObject[field];
                    point[@"elapsed_ms"] = time;
                    point[@"phase"] = @"measured"; point[@"sample_interval_ms"] = sample[@"sample_interval_ms"] ?: NSNull.null;
                    for (NSString *key in keys) point[key] = NSNull.null;
                    points[time] = point;
                }
                point[key] = sample[@"value"] ?: NSNull.null;
            }
        }
        for (NSNumber *time in [points.allKeys sortedArrayUsingSelector:@selector(compare:)]) [projected addObject:points[time]];
    }
    return projected;
}
NSString *PerfReportTrend(NSString *title, NSArray<NSDictionary *> *rows, NSString *key, double divisor) {
    BOOL cpu = [@[@"cpu_process_pct_total",@"cpu_process_pct_single_core"] containsObject:key], legacy = NO;
    BOOL networkRate = [key hasPrefix:@"network_"] && [key hasSuffix:@"_bytes_per_sec"];
    NSDictionary *rateMetric = networkRate ? [PerfReportCore weightedMetrics:rows keys:@[key] error:nil][key] : nil;
    if (cpu) rows = PerfReportCPUWindows(rows, @[key], &legacy);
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
    NSString *unit = [key hasPrefix:@"disk_"] ? @"storage_bytes" : ([key hasPrefix:@"memory_"] && divisor == 1048576 ? @" MiB" : @"");
    double factor = 1;
    unit = PerfReportChartUnit(unit,@[@(maximum * ([key hasPrefix:@"disk_"] ? divisor : 1))],&factor);
    if ([key hasPrefix:@"disk_"]) factor *= divisor;
    divisor /= factor; maximum *= factor;
    NSMutableString *path = [NSMutableString new]; BOOL penDown = NO;
    for (NSDictionary *row in measured) {
        if (!PerfReportNumber(row[key]) || [row[key] doubleValue] < 0) { penDown = NO; continue; }
        double x = 55 + ([row[@"elapsed_ms"] doubleValue]-first)/MAX(1,last-first)*540;
        double y = 165 - ([row[key] doubleValue]/divisor)/MAX(1,maximum)*140;
        [path appendFormat:@"%@%.2f %.2f ",penDown ? @"L" : @"M",x,y]; penDown = YES;
    }
    NSString *note = cpu ? (legacy ? @"Legacy interval samples: recorded window timing unavailable." : @"CPU curve uses complete sampling windows; raw boundary samples remain in evidence.") : @"";
    NSString *legend = @"";
    if (networkRate) {
        id mean = rateMetric[@"avg"];
        legend = [NSString stringWithFormat:@"<div class='legend'><span><small>Measured mean</small> <strong>%@</strong></span></div>",PerfReportNumber(mean) ? PerfReportTrafficValue([mean doubleValue],YES) : @"N/A"];
        note = @"Rate legends show per-run duration-weighted measured means; multi-run series use labels only. Zero-transfer intervals remain zero, and missing observations remain gaps.";
    }
    return [NSString stringWithFormat:@"<div class='chart-card'><h4>%@</h4><svg role='img' aria-label='%@' viewBox='0 0 640 205'><path d='M55 20 V165 H595' fill='none' stroke='#cbd5e1'/><text x='2' y='26' font-size='11'>%@</text><text x='30' y='165' font-size='11'>0</text><path d='%@' fill='none' stroke='#2563eb' stroke-width='2'/><text x='55' y='190' font-size='11'>%.2f s</text><text x='550' y='190' font-size='11'>%.2f s</text></svg>%@<p class='chart-note'>%@</p></div>",PerfReportEscape(title),PerfReportEscape(title),[NSString stringWithFormat:@"%.2f%@",maximum,unit],path,first/1000,last/1000,legend,PerfReportEscape(note)];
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
