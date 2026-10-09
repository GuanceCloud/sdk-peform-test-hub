#import "PerfReport.h"
#import "PerfReportSections.h"
#import "PerfReportPresentation.h"
#import "PerfReportCore.h"
#import <math.h>

static BOOL Numeric(id value) {
    return [value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value) != CFBooleanGetTypeID() && isfinite([value doubleValue]);
}
static NSString *Escape(id value) {
    NSString *text = !value || value == NSNull.null ? @"N/A" : [value description];
    for (NSArray *pair in @[@[@"&",@"&amp;"],@[@"<",@"&lt;"],@[@">",@"&gt;"],@[@"\"",@"&quot;"],@[@"'",@"&#39;"]]) text = [text stringByReplacingOccurrencesOfString:pair[0] withString:pair[1]];
    return text;
}
static id Redact(id value) {
    if ([value isKindOfClass:NSDictionary.class]) {
        NSMutableDictionary *result = [NSMutableDictionary new];
        for (NSString *key in value) {
            NSString *normalized = [key.lowercaseString stringByReplacingOccurrencesOfString:@"_" withString:@""];
            BOOL private = NO;
            for (NSString *word in @[@"token",@"appid",@"requesturl",@"datakiturl",@"datawayurl",@"headers",@"body"]) if ([normalized containsString:word]) private = YES;
            result[key] = private && ![key hasSuffix:@"_present"] && ![key hasSuffix:@"_bytes"] ? @"[redacted]" : Redact(value[key]);
        }
        return result;
    }
    if ([value isKindOfClass:NSArray.class]) {
        NSMutableArray *result = [NSMutableArray new]; for (id item in value) [result addObject:Redact(item)]; return result;
    }
    return value ?: NSNull.null;
}
static NSString *JSON(id value) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:Redact(value ?: @{}) options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:nil];
    return Escape(data ? [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] : nil);
}
static NSString *Number(id value, double scale) {
    return Numeric(value) ? [NSString stringWithFormat:@"%.2f", [value doubleValue]/scale] : @"N/A";
}
static NSString *Card(NSString *label, id value, NSString *detail) {
    return [NSString stringWithFormat:@"<div class='metric-card'><div class='metric-label'>%@</div><div class='metric-value'>%@</div><div class='metric-detail'>%@</div></div>",Escape(label),Escape(value),Escape(detail)];
}
static NSString *Table(NSArray *rows, NSArray *columns) {
    if (!rows.count) return @"<p class='muted'>N/A — no evidence recorded.</p>";
    NSMutableString *html = [NSMutableString stringWithString:@"<div class='scroll'><table><thead><tr>"];
    for (NSArray *column in columns) [html appendFormat:@"<th>%@</th>",Escape(column[1])];
    [html appendString:@"</tr></thead><tbody>"];
    for (NSDictionary *row in rows) {
        [html appendString:@"<tr>"];
        for (NSArray *column in columns) {
            id value = row[column[0]];
            NSString *text = column.count > 2 ? Number(value,[column[2] doubleValue]) : ([value isKindOfClass:NSDictionary.class] || [value isKindOfClass:NSArray.class] ? JSON(value) : Escape(value));
            if ([column[0] hasSuffix:@"_bytes"] && Numeric(value)) text = [NSString stringWithFormat:@"%@ bytes (%@)",Escape(value),[column[0] hasPrefix:@"disk_"] || [column[0] hasPrefix:@"network_"] || [column[0] hasPrefix:@"http_"] ? PerfReportTrafficValue([value doubleValue],NO) : [NSString stringWithFormat:@"%@ MiB",Number(value,1048576)]];
            [html appendFormat:@"<td>%@</td>",text];
        }
        [html appendString:@"</tr>"];
    }
    [html appendString:@"</tbody></table></div>"]; return html;
}
// Match Android's SVG geometry, palette, legends and chart notes. Segments use
// an aligned measured clock; paths always break at native run boundaries.
static NSString *Axis(double value, NSString *unit) {
    if ([unit isEqual:@" B/s"] || [unit isEqual:@" B"]) return PerfReportTrafficValue(value,[unit isEqual:@" B/s"]);
    if ([@[@" KB",@" MB",@" GB",@" TB",@" PB",@" EB",@" KiB",@" GiB",@" TiB",@" PiB",@" EiB"] containsObject:unit] || (0 < fabs(value) && fabs(value) < .1))
        return [NSString stringWithFormat:0 < fabs(value) && fabs(value) < .01 ? @"%.3g%@" : @"%.2f%@",value,unit];
    return [NSString stringWithFormat:[unit isEqual:@" MiB"] ? @"%.1f%@" : @"%.0f%@",value,unit];
}
static NSString *Chart(NSDictionary *spec, NSArray *rows, BOOL timeline) {
    BOOL cpu = timeline, legacy = NO;
    NSMutableArray *cpuKeys = [NSMutableArray new];
    for (NSDictionary *item in spec[@"series"]) {
        if (![@[@"cpu_process_pct_total",@"cpu_process_pct_single_core"] containsObject:item[@"key"]]) cpu = NO;
        [cpuKeys addObject:item[@"key"]];
    }
    if (cpu) {
        rows = PerfReportCPUWindows(rows, cpuKeys, &legacy);
        if (legacy) { NSMutableDictionary *copy = spec.mutableCopy;
            copy[@"note"] = [spec[@"note"] stringByAppendingString:@" Legacy interval samples: recorded window timing unavailable."]; spec = copy; }
    }
    NSString *title=spec[@"title"], *unit=spec[@"unit"];
    NSArray *series=spec[@"series"];
    BOOL rate = timeline && [unit isEqual:@" B/s"];
    NSDictionary *rateMetrics = nil;
    if (rate) {
        NSMutableSet *identities = [NSMutableSet new]; NSMutableArray *keys = [NSMutableArray new];
        for (NSDictionary *row in rows) [identities addObject:row[@"segment_id"] ?: row[@"run_id"] ?: row[@"scenario"] ?: @"single"];
        for (NSDictionary *item in series) [keys addObject:item[@"key"]];
        if (identities.count <= 1) rateMetrics = [PerfReportCore weightedMetrics:rows keys:keys error:nil];
        NSMutableDictionary *copy = spec.mutableCopy;
        copy[@"note"] = [spec[@"note"] stringByAppendingString:@" Rate legends show per-run duration-weighted measured means; multi-run series use labels only. Zero-transfer intervals remain zero, and missing observations remain gaps."];
        spec = copy;
    }
    if ([unit isEqual:@"storage_bytes"] || [unit isEqual:@" MiB"]) {
        NSMutableArray *values = [NSMutableArray new];
        for (NSDictionary *row in rows) if (!timeline || Numeric(row[@"elapsed_ms"]))
            for (NSDictionary *item in series) if (Numeric(row[item[@"key"]])) [values addObject:@([row[item[@"key"]] doubleValue]*[item[@"scale"] doubleValue])];
        double factor = 1; unit = PerfReportChartUnit(unit,values,&factor);
        NSMutableArray *displaySeries = [NSMutableArray new];
        for (NSDictionary *item in series) { NSMutableDictionary *copy = item.mutableCopy; copy[@"scale"] = @([item[@"scale"] doubleValue]*factor); [displaySeries addObject:copy]; }
        series = displaySeries;
    }
    double low=0, high=0, maxTime=1;
    for (NSDictionary *row in rows) {
        if (timeline && !Numeric(row[@"elapsed_ms"])) continue;
        if (timeline) maxTime=MAX(maxTime,[row[@"segment_end_ms"] doubleValue]);
        for (NSDictionary *item in series) if (Numeric(row[item[@"key"]]) && (!rate || [row[item[@"key"]] doubleValue]>=0)) {
            double value=[row[item[@"key"]] doubleValue]*[item[@"scale"] doubleValue]; low=MIN(low,value); high=MAX(high,value);
        }
    }
    if (low==high) high=low+1;
    double padding=(high-low)*.08; high+=padding; if (low<0) low-=padding;
    double canvasWidth=timeline ? 640 : MAX(640,rows.count*190);
    double left=timeline ? 72 : 76, top=timeline ? 34 : 38, width=canvasWidth-left-24, height=timeline ? 222 : 214;
    double (^ypos)(double)=^double(double value){ return top+height-(value-low)/(high-low)*height; };
    NSString *plotStyle=canvasWidth>640 ? [NSString stringWithFormat:@" style='min-width:%.0fpx'",canvasWidth] : @"";
    NSMutableString *html=[NSMutableString stringWithFormat:@"<div class='chart-card'><h4>%@</h4><svg viewBox='0 0 %.0f %d' role='img' aria-label='%@'%@>",Escape(title),canvasWidth,timeline ? 300 : 330,Escape(title),plotStyle];
    if (timeline) {
        NSMutableSet *seen=[NSMutableSet new];
        for (NSDictionary *row in rows) {
            NSString *identifier=row[@"segment_id"]; if (!identifier || [seen containsObject:identifier]) continue; [seen addObject:identifier];
            double x=left+[row[@"segment_start_ms"] doubleValue]/maxTime*width, band=([row[@"segment_end_ms"] doubleValue]-[row[@"segment_start_ms"] doubleValue])/maxTime*width;
            NSString *color=@{@"baseline":@"#f4fbf7",@"sdk_light":@"#fff5f7",@"sdk_medium":@"#f8f7ff"}[row[@"scenario"]] ?: @"#f8fbff";
            [html appendFormat:@"<rect x='%.1f' y='%.1f' width='%.1f' height='%.1f' fill='%@'/><text x='%.1f' y='%.1f' font-size='10' fill='#7a8088' text-anchor='middle'>%@</text>",x,top,MAX(2,band),height,color,x+MIN(band/2,58),top+14,Escape(row[@"scenario"])];
        }
    }
    for (int tick=0;tick<5;tick++) {
        double value=low+(high-low)*tick/4,y=ypos(value);
        [html appendFormat:@"<line x1='%.1f' y1='%.1f' x2='%.1f' y2='%.1f' stroke='#edf0f3'/><text x='%.1f' y='%.1f' text-anchor='end' font-size='11' fill='#5f6368'>%@</text>",left,y,canvasWidth-24,y,left-8,y+4,Escape(Axis(value,unit))];
    }
    [html appendFormat:@"<line x1='%.1f' y1='%.1f' x2='%.1f' y2='%.1f' stroke='#c9ced6'/><line x1='%.1f' y1='%.1f' x2='%.1f' y2='%.1f' stroke='#c9ced6'/>",left,ypos(0),canvasWidth-24,ypos(0),left,top,left,top+height];
    BOOL showValues = [spec[@"show_values"] boolValue];
    double gap = showValues ? 14 : 6;
    double slot=width/MAX(1,rows.count), barWidth=MAX(5,MIN(showValues ? 40 : 30,(slot-18)/MAX(1,series.count)-gap));
    double totalWidth=series.count*barWidth+(series.count-1)*gap;
    for (NSUInteger s=0;s<series.count;s++) {
        NSDictionary *item=series[s]; NSMutableString *points=[NSMutableString new]; NSString *previous=nil;
        for (NSUInteger i=0;i<rows.count;i++) {
            NSDictionary *row=rows[i];
            BOOL valid=Numeric(row[item[@"key"]]) && (!timeline || Numeric(row[@"elapsed_ms"])) && (!rate || [row[item[@"key"]] doubleValue]>=0);
            BOOL boundary=timeline && previous && ![previous isEqual:row[@"segment_id"]];
            if (timeline && (!valid || boundary) && points.length) { [html appendFormat:@"<polyline points='%@' fill='none' stroke='%@' stroke-width='2.3'/>",points,item[@"color"]]; [points setString:@""]; }
            previous=row[@"segment_id"];
            double x=timeline ? left+[row[@"elapsed_ms"] doubleValue]/maxTime*width : left+slot*i+(slot-totalWidth)/2+s*(barWidth+gap);
            if (!valid) { if (!timeline) [html appendFormat:@"<text x='%.1f' y='%.1f' text-anchor='middle' font-size='10' fill='#5f6368'>N/A</text>",x+barWidth/2,ypos(0)-5]; continue; }
            double value=[row[item[@"key"]] doubleValue]*[item[@"scale"] doubleValue], y=ypos(value);
            if (timeline) {
                [points appendFormat:@"%.1f,%.1f ",x,y];
                NSString *tooltip = [unit isEqual:@" B/s"] || [unit isEqual:@" B"] ? Axis(value,unit) : [NSString stringWithFormat:@"%.2f%@",value,unit];
                [html appendFormat:@"<circle cx='%.1f' cy='%.1f' r='1.5' fill='%@'><title>%@</title></circle>",x,y,item[@"color"],Escape(tooltip)];
            } else {
                [html appendFormat:@"<rect x='%.1f' y='%.1f' width='%.1f' height='%.1f' rx='2' fill='%@'><title>%@: %.2f%@</title></rect>",x,MIN(y,ypos(0)),barWidth,MAX(1,fabs(y-ypos(0))),item[@"color"],Escape(row[@"chart_id"]),value,Escape(unit)];
                if (showValues) [html appendFormat:@"<text x='%.1f' y='%.1f' text-anchor='middle' font-size='11' fill='#3c4043'>%.2f</text>",x+barWidth/2,value >= 0 ? y-7 : y+15,value];
            }
        }
        if (timeline && points.length) [html appendFormat:@"<polyline points='%@' fill='none' stroke='%@' stroke-width='2.3'/>",points,item[@"color"]];
    }
    if (timeline) {
        for (int tick=0;tick<5;tick++) [html appendFormat:@"<text x='%.1f' y='%.1f' text-anchor='middle' font-size='11' fill='#5f6368'>%.1fs</text>",left+width*tick/4,top+height+24,maxTime*tick/4000];
    } else for (NSUInteger i=0;i<rows.count;i++) {
        [html appendFormat:@"<text x='%.1f' y='%.1f' text-anchor='middle' font-size='11' fill='#3c4043'>%@</text>",left+slot*(i+.5),top+height+27,Escape(rows[i][@"chart_id"])];
        if (rows[i][@"chart_detail"]) [html appendFormat:@"<text x='%.1f' y='%.1f' text-anchor='middle' font-size='10' fill='#5f6368'>%@</text>",left+slot*(i+.5),top+height+44,Escape(rows[i][@"chart_detail"])];
    }
    [html appendString:@"</svg><div class='legend'>"];
    for (NSDictionary *item in series) {
        id last=nil; for (NSDictionary *row in rows) if (Numeric(row[item[@"key"]]) && (!rate || [row[item[@"key"]] doubleValue]>=0)) last=row[item[@"key"]];
        NSString *value=last ? (timeline && !(cpu || rate) ? [@" " stringByAppendingString:Axis([last doubleValue]*[item[@"scale"] doubleValue],unit)] : @"") : @" N/A";
        if (rate && rateMetrics) {
            id mean = rateMetrics[item[@"key"]][@"avg"];
            value = Numeric(mean) ? [@" " stringByAppendingString:Axis([mean doubleValue]*[item[@"scale"] doubleValue],unit)] : @" N/A";
        }
        [html appendFormat:@"<span><i style='background:%@'></i>%@%@<strong>%@</strong></span>",item[@"color"],Escape(item[@"label"]),rateMetrics ? @"<small>Measured mean</small>" : @"",Escape(value)];
    }
    [html appendFormat:@"</div><p class='chart-note'>%@</p></div>",Escape(spec[@"note"])]; return html;
}
static NSString *ChartGrid(NSArray *specs, NSArray *rows, BOOL timeline) {
    NSMutableString *html=[NSMutableString stringWithString:@"<div class='chart-grid'>"];
    for (NSDictionary *spec in specs) [html appendString:Chart(spec,rows,timeline)];
    [html appendString:@"</div>"]; return html;
}
static NSArray *ReadRows(NSURL *directory, NSDictionary *entry, NSString *name) {
    if (![entry[@"path"] isKindOfClass:NSString.class]) return @[];
    NSURL *run = [directory URLByAppendingPathComponent:entry[@"path"]];
    if (![run.URLByResolvingSymlinksInPath.path hasPrefix:[[directory.URLByResolvingSymlinksInPath.path stringByAppendingPathComponent:@"runs"] stringByAppendingString:@"/"]]) return @[];
    NSString *text=[NSString stringWithContentsOfURL:[run URLByAppendingPathComponent:name] encoding:NSUTF8StringEncoding error:nil];
    NSMutableArray *rows=[NSMutableArray new];
    for (NSString *line in [text componentsSeparatedByString:@"\n"]) {
        id row=[NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
        if ([row isKindOfClass:NSDictionary.class]) [rows addObject:row];
    }
    if ([name isEqual:@"resource_samples.jsonl"]) {
        NSDictionary *metadata = [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:[run URLByAppendingPathComponent:@"run.json"]] ?: [NSData data] options:0 error:nil];
        if ([metadata[@"platform"] isEqual:@"ios"] && [metadata[@"measurement_contract"][@"version"] integerValue] == 1)
            return PerfReportWindowTiming(rows, metadata[@"requested_config"][@"measurement"][@"sample_interval_ms"]);
    }
    return rows;
}

@implementation PerfReport
+ (NSString *)groupedBars:(NSString *)title rows:(NSArray *)rows columns:(NSArray *)columns unit:(NSString *)unit {
    if (!rows.count || !columns.count) return @"";
    NSArray *colors = @[@"#2563eb",@"#f97316",@"#059669",@"#7c3aed"];
    NSMutableArray *series = [NSMutableArray new], *labels = [NSMutableArray new];
    for (NSUInteger i=0; i<columns.count; i++) {
        NSArray *column = columns[i];
        NSString *color = [column[0] isEqual:@"rate"] ? @"#64748b" : [column[0] isEqual:@"actual_rate"] ? @"#2563eb" : colors[i%colors.count];
        [series addObject:@{@"key":column[0],@"label":column[1],@"scale":@(1/[column[2] doubleValue]),@"color":color}];
    }
    for (NSDictionary *row in rows) {
        NSMutableDictionary *label = row.mutableCopy;
        label[@"chart_id"] = row[@"scenario"] ?: row[@"label"] ?: @"N/A";
        if (Numeric(row[@"rate"])) label[@"chart_detail"] = [NSString stringWithFormat:@"%@ · %@ sample/s",row[@"tier"] ?: @"load",row[@"rate"]];
        [labels addObject:label];
    }
    return Chart(@{@"title":title,@"unit":unit,@"series":series,@"show_values":@YES,
        @"note":@"Each group keeps its scenario and target load. Missing values are N/A."},labels,NO);
}
+ (NSString *)scenarioCharts:(NSString *)section result:(NSDictionary *)result charts:(NSDictionary *)charts {
    NSMutableArray *scenarios = [NSMutableArray new];
    for (NSString *name in @[@"baseline",@"sdk_light",@"sdk_medium"]) {
        NSMutableArray *matches = [NSMutableArray new];
        for (NSDictionary *group in result[@"groups"]) if ([group[@"scenario"] isEqual:name] && (![name isEqual:@"baseline"] || [group[@"tier"] isEqual:@"light"])) [matches addObject:group];
        NSMutableDictionary *row = matches.count == 1 ? [matches[0] mutableCopy] : [NSMutableDictionary new];
        row[@"chart_id"] = name; [scenarios addObject:row];
    }
    return ChartGrid(charts[section], [section isEqual:@"overhead"] ? [scenarios subarrayWithRange:NSMakeRange(1,2)] : scenarios, NO);
}
+ (NSString *)alignedTimelines:(NSDictionary *)result directory:(NSURL *)directory charts:(NSDictionary *)charts {
    NSMutableString *html = [NSMutableString new];
    NSMutableSet *repeats=[NSMutableSet new];
    for (NSDictionary *entry in result[@"cases"]) {
        [repeats addObject:Numeric(entry[@"repetition"]) ? entry[@"repetition"] : @1];
    }
    if (!repeats.count) [repeats addObject:@1];
    NSUInteger index=0;
    for (NSNumber *repeat in [repeats.allObjects sortedArrayUsingSelector:@selector(compare:)]) {
        NSMutableArray *aligned=[NSMutableArray new], *sources=[NSMutableArray new]; double cursor=0;
        for (NSString *scenario in @[@"baseline",@"sdk_light",@"sdk_medium"]) {
            for (NSDictionary *entry in result[@"cases"]) {
                NSNumber *rep=Numeric(entry[@"repetition"]) ? entry[@"repetition"] : @1;
                if (![rep isEqual:repeat] || ![entry[@"scenario"] isEqual:scenario] || ![entry[@"status"] isEqual:@"completed"] || ([scenario isEqual:@"baseline"] && ![entry[@"tier"] isEqual:@"light"])) continue;
                NSMutableArray *samples=[NSMutableArray new];
                for (NSDictionary *row in ReadRows(directory,entry,@"resource_samples.jsonl")) if ([row[@"phase"] isEqual:@"measured"] && Numeric(row[@"elapsed_ms"]) && (!row[@"run_id"] || [row[@"run_id"] isEqual:entry[@"run_id"]])) [samples addObject:row];
                [samples sortUsingComparator:^NSComparisonResult(NSDictionary *a,NSDictionary *b){ return [a[@"elapsed_ms"] compare:b[@"elapsed_ms"]]; }];
                if (!samples.count) continue;
                double first=[samples[0][@"elapsed_ms"] doubleValue], interval=Numeric(samples[0][@"sample_interval_ms"]) ? [samples[0][@"sample_interval_ms"] doubleValue] : 0;
                double start=MAX(0,first-MAX(0,interval)), duration=MAX(1,[samples.lastObject[@"elapsed_ms"] doubleValue]-start);
                for (NSDictionary *row in samples) {
                    NSMutableDictionary *copy=row.mutableCopy; copy[@"elapsed_ms"]=@(cursor+[row[@"elapsed_ms"] doubleValue]-start);
                    copy[@"segment_id"]=entry[@"run_id"] ?: entry[@"case_id"]; copy[@"scenario"]=scenario; copy[@"segment_start_ms"]=@(cursor); copy[@"segment_end_ms"]=@(cursor+duration); [aligned addObject:copy];
                }
                [sources addObject:@{@"scenario":scenario,@"run_id":entry[@"run_id"] ?: @"N/A"}]; cursor+=duration; break;
            }
        }
        [html appendFormat:@"<details %@><summary>Repetition %@ · aligned measured phases</summary>",index++==0 ? @"open" : @"",Escape(repeat)];
        [html appendString:Table(sources,@[@[@"scenario",@"Scenario"],@[@"run_id",@"Source run"]])];
        [html appendString:ChartGrid(charts[@"timelines"],aligned,YES)]; [html appendString:@"</details>"];
    }
    return html;
}

+ (NSString *)comparison:(NSDictionary *)result run:(NSDictionary *)run directory:(NSURL *)directory style:(NSString *)style charts:(NSDictionary *)charts {
    NSMutableArray *groups=[NSMutableArray new]; NSUInteger completed=0, pairs=0;
    for (NSDictionary *group in result[@"groups"]) {
        NSMutableDictionary *row=group.mutableCopy; row[@"chart_id"]=[NSString stringWithFormat:@"C%lu",(unsigned long)groups.count+1]; [groups addObject:row];
    }
    NSMutableArray *scenarios=[NSMutableArray new];
    for (NSString *name in @[@"baseline",@"sdk_light",@"sdk_medium"]) {
        BOOL recorded=NO;
        for (NSDictionary *group in groups) if ([group[@"scenario"] isEqual:name]) { recorded=YES; break; }
        if (!recorded) continue;
        NSMutableDictionary *selected=[NSMutableDictionary new];
        for (NSDictionary *group in groups) if ([group[@"scenario"] isEqual:name] && (![name isEqual:@"baseline"] || [group[@"tier"] isEqual:@"light"])) {
            [selected addEntriesFromDictionary:group]; selected[@"source_chart_id"]=group[@"chart_id"]; break;
        }
        selected[@"chart_id"]=name; [scenarios addObject:selected];
    }
    for (NSDictionary *row in result[@"cases"]) { if ([row[@"status"] isEqual:@"completed"]) completed++; if (Numeric(row[@"delta_cpu_pct"]) || Numeric(row[@"delta_footprint_bytes"]) || Numeric(row[@"delta_fps"])) pairs++; }
    NSMutableString *summarySection=[NSMutableString stringWithFormat:@"<h1>FT Perf Data Report</h1><p class='muted'>iOS · Full comparison · %@ · Status: %@</p>",Escape(result[@"run_id"]),Escape(result[@"status"])];
    NSMutableString *environmentSection=[NSMutableString new], *casesSection=[NSMutableString new];
    NSMutableString *performanceSection=[NSMutableString new], *comparisonsSection=[NSMutableString new];
    NSMutableString *specializedSection=[NSMutableString new], *correctnessSection=[NSMutableString new], *evidenceSection=[NSMutableString new];
    NSMutableString *html=summarySection;
    [html appendString:@"<div class='data-note'>Same-process comparison with preserved SDK caches. Results are exploratory, not G1 acceptance. Warmup and incomplete runs are excluded from aggregates. Missing measurements are N/A. API returns and workload HTTP success do not prove SDK ingestion.</div><div class='metric-grid'>"];
    [html appendString:Card(@"Completed runs",@(completed),[NSString stringWithFormat:@"%@ planned cases",@([result[@"cases"] count])])];
    [html appendString:Card(@"Configurations",@(groups.count),@"Chart IDs map to the configurations below")];
    [html appendString:Card(@"Exploratory baseline pairs",@(pairs),@"Same-process deltas; not accepted overhead")];
    [html appendString:Card(@"Run status",result[@"status"],@"Completion does not establish performance acceptance")];
    [html appendString:@"</div>"];
    [html appendString:PerfReportAssessment(result[@"report_status"] ?: @{}, @"#section-evidence")];
    html=environmentSection;
    [html appendString:Table(@[run ?: @{}],@[@[@"platform",@"Platform"],@[@"framework",@"Framework"],@[@"device_model",@"Device"],@[@"os_version",@"OS"],@[@"build_type",@"Build"],@[@"sdk_version",@"SDK"]])];
    html=casesSection;
    [html appendString:@"<h3>Configuration Overview</h3>"];
    [html appendString:Table(groups,@[@[@"chart_id",@"Chart ID"],@[@"scenario",@"Mode"],@[@"tier",@"Load tier"],@[@"rate",@"Target sample/s"],@[@"completed_runs",@"Completed runs"]])];
    [html appendFormat:@"<details><summary>Requested configuration</summary><pre>%@</pre></details>",JSON(result[@"configuration"])];
    NSMutableArray *caseOverview=[NSMutableArray new];
    for (NSDictionary *entry in result[@"cases"]) {
        NSMutableDictionary *row=entry.mutableCopy;
        if (!row[@"target_rate"]) row[@"target_rate"]=row[@"rate"] ?: NSNull.null;
        [caseOverview addObject:row];
    }
    [html appendString:Table(caseOverview,@[@[@"case_id",@"Case"],@[@"scenario",@"Scenario"],@[@"target_rate",@"Target sample/s"],@[@"status",@"Recorded status"]])];
    [html appendString:@"<p class='muted'>Main charts show recorded scenarios in comparison order. Baseline uses light-load SDK-off runs when available; other baseline loads remain in the detail tables and matched-pair deltas.</p>"];
    html=performanceSection;
    [html appendString:@"<h3>Stress Evidence</h3>"];
    [html appendString:ChartGrid(charts[@"stress"],scenarios,NO)];
    [html appendString:Table(groups,@[@[@"chart_id",@"Chart ID"],@[@"sample_target_count",@"Planned",@1],@[@"sample_attempted_count",@"Issued",@1],@[@"sample_completed_count",@"Completed",@1],@[@"sample_failed_count",@"Failed",@1],@[@"sample_not_started_count",@"Not started",@1],@[@"sample_backpressure_count",@"Capacity rejected",@1],@[@"sample_inflight_count",@"In flight",@1],@[@"sample_inflight_peak",@"Peak in flight",@1],@[@"max_inflight_samples",@"In-flight limit",@1],@[@"issued_rate_per_second",@"Issued sample/s",@1],@[@"production_duration_ms",@"Production ms",@1]])];
    NSMutableArray *budgetRows=[NSMutableArray new];
    NSArray *budgetKeys=@[@"steps",@"logs",@"actions",@"views",@"scrolls",@"http",@"images"];
    for (NSDictionary *entry in result[@"cases"]) if (entry[@"workload_budgets"][@"errors"]) { budgetKeys=[budgetKeys arrayByAddingObject:@"errors"]; break; }
    for (NSDictionary *entry in result[@"cases"]) if (entry[@"workload_budgets"]) {
        NSMutableDictionary *row=[@{@"case_id":entry[@"case_id"]} mutableCopy];
        for (NSString *key in budgetKeys) {
            NSDictionary *fact=entry[@"workload_budgets"][key];
            row[key]=fact[@"completed"] && fact[@"planned"] ? [NSString stringWithFormat:@"%@ / %@",fact[@"completed"],fact[@"planned"]] : @"N/A";
        }
        [budgetRows addObject:row];
    }
    if (budgetRows.count) {
        [html appendString:@"<h3>Scripted inputs: completed / planned</h3><p class='muted'>Completion is bounded by every input budget, including decoded and displayed images.</p>"];
        NSMutableArray *columns=[@[@[@"case_id",@"Case"]] mutableCopy];
        for (NSString *key in budgetKeys) [columns addObject:@[key,key.capitalizedString]];
        [html appendString:Table(budgetRows,columns)];
    }
    [html appendString:@"<h3>Resource Evidence</h3><h3>Scenario Comparison</h3>"];
    [html appendString:ChartGrid(charts[@"resources"],scenarios,NO)];
    html=comparisonsSection;
    [html appendString:@"<h3>Estimated Overhead vs Baseline</h3><p class='muted'>Exploratory same-process deltas only. Each SDK run is matched to its recorded SDK-off case at the same load. CPU uses all active cores. Fresh-install performance eligibility is not established.</p>"];
    NSMutableArray *sdkScenarios=[NSMutableArray new];
    for (NSDictionary *scenario in scenarios) if (![scenario[@"chart_id"] isEqual:@"baseline"]) [sdkScenarios addObject:scenario];
    [html appendString:ChartGrid(charts[@"overhead"],sdkScenarios,NO)];
    [html appendString:@"<h3>Comparison summary</h3>"];
    [html appendString:Table(groups,@[@[@"chart_id",@"Chart ID"],@[@"cpu_total_pct",@"CPU mean % / all cores",@1],@[@"cpu_total_pct_peak",@"CPU peak % / all cores",@1],@[@"cpu_pct",@"CPU mean % / one core",@1],@[@"delta_cpu_pct",@"CPU delta pp",@1],@[@"footprint_bytes",@"Footprint mean"],@[@"footprint_peak_bytes",@"Footprint peak"],@[@"delta_footprint_bytes",@"Footprint delta"],@[@"fps",@"Callback FPS",@1],@[@"delta_fps",@"FPS delta",@1],@[@"actual_rate",@"Actual sample/s",@1]])];
    html=performanceSection;
    [html appendString:@"<h3>Time Series</h3><p class='muted'>Aligned measured phases, one panel per repetition, follow the recorded scenario order. Warmup, cooldown and gaps are omitted; the x-axis is not wall-clock time. Each segment preserves a run's samples and no line connects separate runs. Missing counters stay N/A.</p>"];
    NSMutableArray *compatibility=[NSMutableArray new]; NSMutableSet *repeats=[NSMutableSet new];
    for (NSDictionary *entry in result[@"cases"]) {
        [repeats addObject:Numeric(entry[@"repetition"]) ? entry[@"repetition"] : @1];
        for (NSDictionary *row in ReadRows(directory,entry,@"compatibility.jsonl")) { NSMutableDictionary *copy=[Redact(row) mutableCopy]; copy[@"source_case"]=entry[@"case_id"]; [compatibility addObject:copy]; }
    }
    if (!repeats.count) [repeats addObject:@1];
    NSUInteger index=0;
    for (NSNumber *repeat in [repeats.allObjects sortedArrayUsingSelector:@selector(compare:)]) {
        NSMutableArray *aligned=[NSMutableArray new], *sources=[NSMutableArray new]; double cursor=0;
        for (NSString *scenario in @[@"baseline",@"sdk_light",@"sdk_medium"]) {
            for (NSDictionary *entry in result[@"cases"]) {
                NSNumber *rep=Numeric(entry[@"repetition"]) ? entry[@"repetition"] : @1;
                if (![rep isEqual:repeat] || ![entry[@"scenario"] isEqual:scenario] || ![entry[@"status"] isEqual:@"completed"] || ([scenario isEqual:@"baseline"] && ![entry[@"tier"] isEqual:@"light"])) continue;
                NSMutableArray *samples=[NSMutableArray new];
                for (NSDictionary *row in ReadRows(directory,entry,@"resource_samples.jsonl")) if ([row[@"phase"] isEqual:@"measured"] && Numeric(row[@"elapsed_ms"]) && (!row[@"run_id"] || [row[@"run_id"] isEqual:entry[@"run_id"]])) [samples addObject:row];
                [samples sortUsingComparator:^NSComparisonResult(NSDictionary *a,NSDictionary *b){ return [a[@"elapsed_ms"] compare:b[@"elapsed_ms"]]; }];
                if (!samples.count) continue;
                double first=[samples[0][@"elapsed_ms"] doubleValue], interval=Numeric(samples[0][@"sample_interval_ms"]) ? [samples[0][@"sample_interval_ms"] doubleValue] : 0;
                double start=MAX(0,first-MAX(0,interval)), duration=MAX(1,[samples.lastObject[@"elapsed_ms"] doubleValue]-start);
                for (NSDictionary *row in samples) {
                    NSMutableDictionary *copy=row.mutableCopy; copy[@"elapsed_ms"]=@(cursor+[row[@"elapsed_ms"] doubleValue]-start);
                    copy[@"segment_id"]=entry[@"run_id"] ?: entry[@"case_id"]; copy[@"scenario"]=scenario; copy[@"segment_start_ms"]=@(cursor); copy[@"segment_end_ms"]=@(cursor+duration); [aligned addObject:copy];
                }
                [sources addObject:@{@"scenario":scenario,@"run_id":entry[@"run_id"] ?: @"N/A"}]; cursor+=duration; break;
            }
        }
        [html appendFormat:@"<details %@><summary>Repetition %@ · aligned measured phases</summary>",index++==0 ? @"open" : @"",Escape(repeat)];
        [html appendString:Table(sources,@[@[@"scenario",@"Scenario"],@[@"run_id",@"Source run"]])];
        [html appendString:ChartGrid(charts[@"timelines"],aligned,YES)]; [html appendString:@"</details>"];
    }
    html=specializedSection;
    [html appendString:@"<h3>SDK Inner Log Signals</h3><p class='muted'>N/A — no structured SDK log signal summary is recorded by this native adapter.</p>"];
    html=correctnessSection;
    NSMutableArray *statusColumns = [@[@[@"case_id",@"Case"],@[@"workload_status",@"Execution"],@[@"measurement_status",@"Measurement"],@[@"delivery_status",@"Delivery"]] mutableCopy];
    if ([result[@"report_status"][@"assessment_scope"] isEqual:@"engineering"] ||
        [result[@"report_status"][@"assessment_scope"] isEqual:@"acceptance"])
        [statusColumns addObject:@[@"verdict",@"Verdict"]];
    [html appendString:Table(result[@"cases"],statusColumns)];
    [html appendString:@"<h3>Compatibility</h3>"];
    NSDictionary *commonCompatibility = [PerfReportCore compatibilityCases:compatibility error:nil];
    if (commonCompatibility) compatibility = [commonCompatibility[@"cases"] mutableCopy];
    [html appendString:Table(compatibility,@[@[@"source_case",@"Source case"],@[@"case_id",@"Case"],@[@"status",@"Status"],@[@"common_case_id",@"Common probe"],@[@"evidence_scope",@"Evidence scope"],@[@"pass_criterion",@"Pass criterion"],@[@"delivery_status",@"Delivery status"],@[@"reason",@"Evidence / limitation"],@[@"details",@"Observed values"]])];
    html=evidenceSection;
    [html appendString:@"<h3>All cases</h3>"];
    [html appendString:Table(result[@"cases"],@[@[@"case_id",@"Case"],@[@"status",@"Status"],@[@"samples",@"Samples"],@[@"http_failures",@"HTTP failures"],@[@"api_p95_ns",@"API P95 ns"],@[@"api_p99_ns",@"API P99 ns"],@[@"run_id",@"Run ID"]])];
    [html appendFormat:@"<h3>Raw JSON</h3><details><summary>Comparison summary</summary><pre>%@</pre></details><details><summary>Run</summary><pre>%@</pre></details><p class='muted'>Export includes this report, comparison_summary.json, the plan and raw per-case files. All charts work offline.</p>",JSON(result),JSON(run)];
    NSString *sections=[PerfReportSections renderGroups:@{@"summary":summarySection,@"environment":environmentSection,
        @"cases":casesSection,@"performance":performanceSection,@"comparisons":comparisonsSection,
        @"specialized":specializedSection,@"correctness":correctnessSection,@"evidence":evidenceSection} error:nil];
    if (!sections) return nil;
    return PerfReportDocument(sections, @"en", nil);
}
@end
