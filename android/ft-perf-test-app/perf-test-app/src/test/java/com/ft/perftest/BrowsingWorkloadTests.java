package com.ft.perftest;

import org.junit.Test;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.Assert.*;

public class BrowsingWorkloadTests {
    @Test public void mediumErrorsReplaceSyntheticActionsWithoutIncreasingInputCount() {
        for (int rate : new int[]{2, 3, 7, 50, 101}) {
            BrowsingWorkload plan = new BrowsingWorkload(180, true, rate, true);
            int errors = 0, actions = 0, business = 0;
            for (int i = 0; i < plan.size(); i++) {
                BrowsingWorkload.Step step = plan.step(i);
                assertTrue(step.has(BrowsingWorkload.LOG));
                assertTrue(step.has(BrowsingWorkload.HTTP));
                assertNotEquals(step.has(BrowsingWorkload.ACTION), step.has(BrowsingWorkload.ERROR));
                if (step.businessAction) { business++; assertFalse(step.has(BrowsingWorkload.ERROR)); }
                if (step.has(BrowsingWorkload.ERROR)) errors++;
                if (step.has(BrowsingWorkload.ACTION)) actions++;
            }
            assertEquals(39, business); assertEquals(180 * rate, errors + actions);
            assertEquals(errors, plan.planned(BrowsingWorkload.ERROR));
            assertEquals(actions, plan.planned(BrowsingWorkload.ACTION));
            if (rate == 50) { assertEquals(90, errors); assertEquals(8910, actions); }
        }
        assertEquals(0, new BrowsingWorkload(180, false, 50, true).planned(BrowsingWorkload.ERROR));
        assertEquals(0, new BrowsingWorkload(180, true, 50).planned(BrowsingWorkload.ERROR));
    }
    @Test public void lightHasBusinessBudgetsAndDoesNotCountReadingAsSamples() {
        BrowsingWorkload plan = new BrowsingWorkload(180, false, 50);
        assertEquals(90, plan.size());
        assertEquals(69, plan.planned(BrowsingWorkload.LOG));
        assertEquals(39, plan.planned(BrowsingWorkload.ACTION));
        assertEquals(90, plan.planned(BrowsingWorkload.HTTP));
        assertEquals(6, plan.planned(BrowsingWorkload.IMAGE));
        assertEquals(9, plan.planned(BrowsingWorkload.VIEW));
        assertEquals(24, plan.planned(BrowsingWorkload.SCROLL));
        assertEquals(172_000_000_000L, plan.offsetNanos(plan.size() - 1));
        assertEquals(256, BrowsingWorkload.logMessage(90000).length());
    }

    @Test public void lightStepsAreMeaningfulAndImagesKeepTheirFixedCadence() {
        BrowsingWorkload plan = new BrowsingWorkload(60, false, 50);
        assertEquals(30, plan.size());
        assertEquals(30, plan.planned(BrowsingWorkload.HTTP));
        int images = 0;
        int responseBytes = 0;
        for (int i = 0; i < plan.size(); i++) {
            BrowsingWorkload.Step step = plan.step(i);
            assertTrue(step.has(BrowsingWorkload.HTTP));
            responseBytes += step.has(BrowsingWorkload.IMAGE)
                    ? BrowsingWorkload.IMAGE_BYTES : BrowsingWorkload.RESPONSE_BYTES;
            assertTrue(step.ui() || step.has(BrowsingWorkload.LOG | BrowsingWorkload.HTTP));
            if (step.has(BrowsingWorkload.IMAGE)) {
                assertEquals(images == 0 ? 3 : 28, step.second);
                assertEquals(images == 0 ? "list" : "detail", step.page);
                images++;
            }
        }
        assertEquals(2, images);
        assertEquals(144 * 1024, responseBytes);
        assertEquals(4096, BrowsingWorkload.RESPONSE_BYTES);
        assertEquals(16384, BrowsingWorkload.IMAGE_BYTES);
    }

    @Test public void mediumReplacesBrowsingRequestsAndPreservesTheUiSchedule() {
        BrowsingWorkload light = new BrowsingWorkload(60, false, 50);
        BrowsingWorkload medium = new BrowsingWorkload(60, true, 50);
        assertEquals(3000, medium.size());
        assertEquals(3000, medium.planned(BrowsingWorkload.LOG));
        assertEquals(3000, medium.planned(BrowsingWorkload.ACTION));
        assertEquals(3000, medium.planned(BrowsingWorkload.HTTP));
        assertEquals(2, medium.planned(BrowsingWorkload.IMAGE));
        int mediumUi = 0, lightUi = 0, business = 0;
        for (int i = 0; i < medium.size(); i++) {
            BrowsingWorkload.Step step = medium.step(i);
            if (step.ui()) mediumUi++;
            if (step.businessAction) business++;
        }
        for (int i = 0; i < light.size(); i++) {
            BrowsingWorkload.Step step = light.step(i);
            if (step.ui()) {
                lightUi++;
                int j = (int)(light.offsetNanos(i) / 20_000_000L);
                assertTrue(medium.step(j).ui());
                assertEquals(step.page, medium.step(j).page);
            }
        }
        assertEquals(lightUi, mediumUi);
        assertEquals(13, business);
    }

    @Test public void expiredSlotsAreSkippedAndDuplicateCompletionsDoNotInflateCounts() throws Exception {
        LoadScheduler scheduler = new LoadScheduler(2);
        LoadScheduler.Schedule plan = new LoadScheduler.Schedule() {
            public int size() { return 12; }
            public long offsetNanos(int index) { return index * 50_000_000L; }
        };
        AtomicInteger calls = new AtomicInteger();
        scheduler.runSchedule(.7, 1, plan, () -> false, (index, producer, done) -> {
            calls.incrementAndGet();
            if (index == 1) Thread.sleep(350);
            done.done(true); done.done(false);
        }, () -> {});
        assertTrue(((Number)scheduler.snapshot().get("schedule_late_count")).intValue() > 0);
        assertEquals(calls.get(), scheduler.snapshot().get("sample_completed_count"));
        assertEquals(0, scheduler.snapshot().get("sample_failed_count"));
        assertEquals(0, scheduler.snapshot().get("sample_inflight_count"));
        assertEquals(12, calls.get() + ((Number)scheduler.snapshot().get("sample_not_started_count")).intValue());
    }

    @Test public void browsingConfigRejectsPartialCyclesAndAmbiguousBaseline() {
        PerfConfig config = PerfConfig.defaults();
        config.workloadKind = "browsing_v4"; config.lightRatePerSecond = 1; config.mediumRatePerSecond = 50;
        config.durationSeconds = 180; config.warmupSeconds = 60; config.baselineRatePerSecond = 1;
        config.validateAutomatedRun();
        config.baselineRatePerSecond = 50; config.validateAutomatedRun();
        config.baselineRatePerSecond = 20;
        try { config.validateAutomatedRun(); fail("Ambiguous baseline accepted"); } catch (IllegalArgumentException expected) {}
        config.baselineRatePerSecond = 1; config.durationSeconds = 61;
        try { config.validateAutomatedRun(); fail("Partial cycle accepted"); } catch (IllegalArgumentException expected) {}
        config.durationSeconds = 180; config.workloadKind = "browsing_v3";
        try { config.validateAutomatedRun(); fail("Historical workload accepted as current"); } catch (IllegalArgumentException expected) {}
    }
}
