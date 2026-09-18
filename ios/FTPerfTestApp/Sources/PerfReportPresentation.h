#import <Foundation/Foundation.h>
FOUNDATION_EXPORT BOOL PerfReportNumber(id value);
FOUNDATION_EXPORT NSString *PerfReportEscape(id value);
FOUNDATION_EXPORT NSString *PerfReportTable(NSArray<NSDictionary *> *rows, NSArray<NSArray *> *columns);
FOUNDATION_EXPORT NSString *PerfReportBars(NSString *title, NSArray<NSDictionary *> *rows, NSArray<NSArray *> *columns, NSString *unit);
FOUNDATION_EXPORT NSString *PerfReportTrend(NSString *title, NSArray<NSDictionary *> *rows, NSString *key, double divisor);
FOUNDATION_EXPORT NSString *PerfReportDocument(NSString *body, NSString *language, NSError **error);
