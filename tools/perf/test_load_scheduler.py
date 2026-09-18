"""Run both production schedulers with controlled asynchronous/synchronous latency."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
IOS = ROOT / 'ios/FTPerfTestApp/Sources'
ANDROID = ROOT / 'android/ft-perf-test-app/perf-test-app/src/main/java/com/ft/perftest'


class LoadSchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        cls.commands = {}
        if sys.platform == 'darwin' and shutil.which('xcrun'):
            main = cls.folder / 'main.m'
            main.write_text(r'''#import "PerfLoadScheduler.h"
#import <QuartzCore/QuartzCore.h>
int main(int argc, char **argv) { @autoreleasepool {
    int rate=atoi(argv[1]), limit=atoi(argv[2]), mode=atoi(argv[3]);
    PerfLoadScheduler *load=[[PerfLoadScheduler alloc] initWithLimit:limit];
    double start=CACurrentMediaTime();
    [load runSeconds:2 rate:rate threads:2 cancelled:^BOOL { return mode==2 && CACurrentMediaTime()-start>.4; }
        work:^(NSUInteger index, NSUInteger producer, void (^done)(BOOL)) {
            if (mode==3) { [NSThread sleepForTimeInterval:.035]; done(YES); return; }
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW,200*NSEC_PER_MSEC),dispatch_get_global_queue(0,0), ^{
                done(mode!=1 || index%7!=0); done(NO); // Duplicate completions must not change counters.
            });
        } tick:^{}];
    NSData *data=[NSJSONSerialization dataWithJSONObject:load.snapshot options:0 error:nil];
    puts([[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding].UTF8String);
} }
''')
            result = subprocess.run(['xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', '-fblocks',
                '-framework', 'Foundation', '-framework', 'QuartzCore', '-I', str(IOS), str(main),
                str(IOS / 'PerfLoadScheduler.m'), '-o', str(cls.folder / 'native')], capture_output=True, text=True, timeout=60)
            if result.returncode: raise AssertionError(result.stderr[-4000:])
            cls.commands['ios'] = [str(cls.folder / 'native')]
        if shutil.which('javac') and shutil.which('java'):
            main = cls.folder / 'LoadHarness.java'
            main.write_text(r'''package com.ft.perftest;
import java.util.concurrent.*;
import java.util.Map;
public class LoadHarness {
 public static void main(String[] args) throws Exception {
    int rate=Integer.parseInt(args[0]), limit=Integer.parseInt(args[1]), mode=Integer.parseInt(args[2]);
    ScheduledExecutorService callbacks=Executors.newScheduledThreadPool(4);
    LoadScheduler load=new LoadScheduler(limit); long start=System.nanoTime();
    try {
      load.run(2,rate,2,()->mode==2 && System.nanoTime()-start>400000000L,(index,producer,done)->{
        if (mode==3) { Thread.sleep(35); done.done(true); return; }
        callbacks.schedule(()->{ done.done(mode!=1 || index%7!=0); done.done(false); },200,TimeUnit.MILLISECONDS);
      },()->{});
      StringBuilder json=new StringBuilder("{");
      for (Map.Entry<String,Object> e:load.snapshot().entrySet()) {
        if (json.length()>1) json.append(',');
        json.append('"').append(e.getKey()).append("\":");
        if (e.getValue() instanceof String) json.append('"').append(e.getValue()).append('"');
        else json.append(e.getValue());
      }
      System.out.println(json.append('}'));
    } finally { callbacks.shutdownNow(); }
 }
}
''')
            result = subprocess.run(['javac', '-d', str(cls.folder), str(ANDROID / 'LoadScheduler.java'), str(main)], capture_output=True, text=True, timeout=60)
            if result.returncode: raise AssertionError(result.stderr[-4000:])
            cls.commands['android'] = ['java', '-cp', str(cls.folder), 'com.ft.perftest.LoadHarness']
        if not cls.commands: raise unittest.SkipTest('Requires Java or Darwin Foundation')

    def run_load(self, platform, rate=80, limit=256, mode=0):
        result = subprocess.run(self.commands[platform]+list(map(str,(rate,limit,mode))), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        row = json.loads(result.stdout)
        self.assertEqual(row['sample_attempted_count'], row['sample_completed_count']+row['sample_failed_count'])
        self.assertEqual(row['sample_inflight_count'],0)
        self.assertEqual(row['sample_target_count'],row['sample_attempted_count']+row['sample_not_started_count'])
        self.assertLessEqual(row['sample_inflight_peak'],limit)
        return row

    def test_slow_async_samples_reach_both_targets_with_two_producers(self):
        for platform in self.commands:
            for rate in (20,80):
                with self.subTest(platform=platform,rate=rate):
                    r=self.run_load(platform,rate)
                    self.assertGreaterEqual(r['issued_rate_per_second'],rate*.95)
                    self.assertLessEqual(r['issued_rate_per_second'],rate*1.01)
                    self.assertGreater(r['sample_inflight_peak'],2)
                    self.assertEqual(r['sample_failed_count'],0)
                    self.assertEqual(r['sample_backpressure_count'],0)

    def test_bound_rejects_without_an_unbounded_queue_and_accounts_failures(self):
        for platform in self.commands:
            with self.subTest(platform=platform):
                r=self.run_load(platform,limit=4,mode=1)
                self.assertGreater(r['sample_backpressure_count'],0)
                self.assertGreater(r['sample_failed_count'],0)
                self.assertLess(r['issued_rate_per_second'],40)

    def test_stop_drains_before_return_and_does_not_fill_remaining_target(self):
        for platform in self.commands:
            with self.subTest(platform=platform):
                r=self.run_load(platform,mode=2)
                self.assertLess(r['sample_attempted_count'],60)
                self.assertLess(r['production_duration_ms'],800)
                self.assertGreater(r['sample_not_started_count'],100)

    def test_slow_synchronous_producer_resumes_without_an_extra_interval(self):
        for platform in self.commands:
            with self.subTest(platform=platform):
                r=self.run_load(platform,mode=3)
                self.assertGreater(r['issued_rate_per_second'],45)
                self.assertLess(r['issued_rate_per_second'],65)

if __name__ == '__main__': unittest.main()
