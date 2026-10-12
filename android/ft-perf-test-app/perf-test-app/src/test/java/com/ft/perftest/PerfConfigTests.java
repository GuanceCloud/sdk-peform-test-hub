package com.ft.perftest;

import org.junit.Test;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.fail;

public class PerfConfigTests {
    @Test public void automatedDefaultsAndSamplingBoundariesAreAccepted() {
        PerfConfig config = PerfConfig.defaults();
        config.baselineRatePerSecond = 20;
        config.validateAutomatedRun();
        assertEquals(2, config.threadCount);
        assertEquals(20000, config.logCacheLimitCount);
        for (float rate : new float[]{0f, 0.25f, 1f}) {
            config.logSamplingRate = rate;
            config.traceSamplingRate = rate;
            config.validateAutomatedRun();
        }
        config.durationSeconds = 1800;
        config.warmupSeconds = 60;
        config.cooldownSeconds = 120;
        config.repetitions = 20;
        config.lightRatePerSecond = 500;
        config.mediumRatePerSecond = 500;
        config.baselineRatePerSecond = 500;
        config.threadCount = 8;
        config.validateAutomatedRun();
    }

    @Test public void automatedRunRejectsEveryOutOfRangeCommonField() {
        String[] fields = {"duration_seconds", "warmup_seconds", "cooldown_seconds", "repetitions",
                "baseline_rate_per_second", "light_rate_per_second", "medium_rate_per_second", "thread_count",
                "log_sampling_rate", "trace_sampling_rate", "log_cache_limit_count"};
        for (String field : fields) {
            PerfConfig config = PerfConfig.defaults();
            config.baselineRatePerSecond = 20;
            switch (field) {
                case "duration_seconds": config.durationSeconds = 1801; break;
                case "warmup_seconds": config.warmupSeconds = -1; break;
                case "cooldown_seconds": config.cooldownSeconds = 121; break;
                case "repetitions": config.repetitions = 0; break;
                case "baseline_rate_per_second": config.baselineRatePerSecond = -1; break;
                case "light_rate_per_second": config.lightRatePerSecond = 501; break;
                case "medium_rate_per_second": config.mediumRatePerSecond = 0; break;
                case "thread_count": config.threadCount = 9; break;
                case "log_sampling_rate": config.logSamplingRate = -0.01f; break;
                case "trace_sampling_rate": config.traceSamplingRate = 1.01f; break;
                case "log_cache_limit_count": config.logCacheLimitCount = 999; break;
                default: fail(field);
            }
            try {
                config.validateAutomatedRun();
                fail("Accepted " + field);
            } catch (IllegalArgumentException expected) {
                if (!expected.getMessage().contains(field)) fail(expected.getMessage());
            }
        }
    }

    @Test public void logCacheCapacityIsValidatedAndExported() throws Exception {
        PerfConfig config = PerfConfig.defaults();
        config.baselineRatePerSecond = 20;
        for (int count : new int[]{1000, 20000, Integer.MAX_VALUE}) {
            config.logCacheLimitCount = count;
            config.validateAutomatedRun();
            assertEquals(count, config.toJson().getInt("log_cache_limit_count"));
        }
    }

    @Test public void automatedRunRejectsUnrepresentableAndNonFiniteSampling() {
        for (float rate : new float[]{0.251f, Float.NaN, Float.POSITIVE_INFINITY}) {
            PerfConfig config = PerfConfig.defaults();
            config.baselineRatePerSecond = 20;
            config.logSamplingRate = rate;
            try {
                config.validateAutomatedRun();
                fail("Accepted sampling fraction " + rate);
            } catch (IllegalArgumentException expected) {
                if (!expected.getMessage().contains("log_sampling_rate")) fail(expected.getMessage());
            }
        }
    }
}
