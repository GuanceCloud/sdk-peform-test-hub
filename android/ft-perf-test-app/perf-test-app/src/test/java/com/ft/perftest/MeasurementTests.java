package com.ft.perftest;

import org.json.JSONObject;
import org.junit.Test;
import static org.junit.Assert.*;

public class MeasurementTests {
    private void sample(ResourceSampler.ResourceStats stats, double cpu, long interval, boolean network) {
        stats.add(cpu, cpu * 4, 100, 90, 1000, 2000, 3000, 4000,
                network ? 100 : -1, network ? 200 : -1, network ? 10 : -1, network ? 20 : -1,
                -1, -1, -1, -1, 5, -1, interval);
    }

    @Test public void weightsIntervalsAndPreservesMissingCounters() throws Exception {
        ResourceSampler.ResourceStats stats = new ResourceSampler.ResourceStats();
        sample(stats, 10, 1000, true);
        sample(stats, 30, 3000, false);
        JSONObject result = stats.toJson(4);
        assertEquals(25, result.getDouble("cpu_process_pct_total_avg"), 0.0001);
        assertEquals(100, result.getDouble("cpu_process_pct_single_core_avg"), 0.0001);
        assertEquals(4000, result.getLong("coverage_ms"));
        assertEquals(2, result.getInt("sample_count"));
        assertEquals(1000, result.getLong("network_uid_coverage_ms"));
        assertEquals(10, result.getDouble("network_uid_rx_bytes_per_sec_avg"), 0.0001);
        assertTrue(result.isNull("network_total_bytes_per_sec_avg"));
        assertTrue(result.isNull("fd_count_max"));
    }

    @Test public void emptyStatisticsAreMissingNotZero() throws Exception {
        JSONObject result = new ResourceSampler.ResourceStats().toJson(4);
        assertTrue(result.isNull("cpu_process_pct_total_avg"));
        assertTrue(result.isNull("memory_pss_kb_avg"));
        assertTrue(result.isNull("network_uid_total_bytes_delta_sum"));
        assertEquals(0, result.getLong("coverage_ms"));
    }

    @Test public void nearestRankAndFailedInvocationsRetainTheirScope() throws Exception {
        DurationStats stats = new DurationStats();
        JSONObject row = new JSONObject();
        stats.write(row, "sdk_api_duration", "explicit_calls");
        assertTrue(row.isNull("sdk_api_duration_p95_ns"));
        for (int i = 1; i <= 100; i++) stats.add(i);
        stats.write(row, "sample_duration", "producer_iteration_including_http");
        assertEquals(95, row.getLong("sample_duration_p95_ns"));
        assertEquals(99, row.getLong("sample_duration_p99_ns"));
        assertEquals("nearest_rank", row.getString("sample_duration_quantile_method"));
        assertEquals(100, row.getInt("sample_duration_count"));
        DurationStats failed = new DurationStats();
        try { failed.record(() -> { throw new IllegalStateException("synthetic"); }); }
        catch (IllegalStateException expected) { }
        failed.write(row, "sdk_api_duration", "explicit_calls");
        assertEquals(1, row.getInt("sdk_api_duration_count"));
        assertFalse(row.has("http_duration_p95_ns"));
    }
}
