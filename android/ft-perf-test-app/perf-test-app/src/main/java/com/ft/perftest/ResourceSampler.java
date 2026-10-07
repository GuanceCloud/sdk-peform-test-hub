package com.ft.perftest;

import android.content.Context;
import android.net.TrafficStats;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

class ResourceSampler {
    private static final long SAMPLE_INTERVAL_MS = 1000L;

    private final Context appContext;
    private final RunStore store;
    private final long startedWallMs;
    private final long startedElapsedMs;
    private final int cpuCoreCount;
    private final int uid;
    private final FrameSampler frames;
    private final WorkloadHTTPMetrics httpMetrics;
    private JSONObject previousHTTP;
    private final ScheduledExecutorService executor = Executors.newSingleThreadScheduledExecutor();
    private final Object lock = new Object();
    private final ResourceStats overallStats = new ResourceStats();
    private final LinkedHashMap<String, ResourceStats> scenarioStats = new LinkedHashMap<>();

    private String currentScenario = "setup";
    private String currentPhase = "setup";
    private long lastElapsedMs;
    private long lastProcessCpuMs;
    private long lastUidRxBytes;
    private long lastUidTxBytes;
    private long lastTotalRxBytes;
    private long lastTotalTxBytes;
    private long startUidRxBytes;
    private long startUidTxBytes;
    private long startTotalRxBytes;
    private long startTotalTxBytes;

    ResourceSampler(Context context, RunStore store, long startedWallMs) {
        this(context, store, startedWallMs, new WorkloadHTTPMetrics());
    }

    ResourceSampler(Context context, RunStore store, long startedWallMs, WorkloadHTTPMetrics httpMetrics) {
        this.appContext = context.getApplicationContext();
        this.frames = new FrameSampler(appContext);
        this.httpMetrics = httpMetrics;
        try { previousHTTP = httpMetrics.snapshot(); } catch (JSONException ignored) { }
        this.store = store;
        this.startedWallMs = startedWallMs;
        this.startedElapsedMs = SystemClock.elapsedRealtime();
        this.lastElapsedMs = startedElapsedMs;
        this.lastProcessCpuMs = Process.getElapsedCpuTime();
        this.cpuCoreCount = Math.max(1, Runtime.getRuntime().availableProcessors());
        this.uid = appContext.getApplicationInfo().uid;
        this.startUidRxBytes = supportedBytes(TrafficStats.getUidRxBytes(uid));
        this.startUidTxBytes = supportedBytes(TrafficStats.getUidTxBytes(uid));
        this.startTotalRxBytes = supportedBytes(TrafficStats.getTotalRxBytes());
        this.startTotalTxBytes = supportedBytes(TrafficStats.getTotalTxBytes());
        this.lastUidRxBytes = startUidRxBytes;
        this.lastUidTxBytes = startUidTxBytes;
        this.lastTotalRxBytes = startTotalRxBytes;
        this.lastTotalTxBytes = startTotalTxBytes;
    }

    void start() {
        frames.start();
        sample();
        executor.scheduleAtFixedRate(this::sampleSafely, SAMPLE_INTERVAL_MS, SAMPLE_INTERVAL_MS, TimeUnit.MILLISECONDS);
    }

    void setScenario(String scenario) {
        synchronized (lock) {
            sample();
            currentScenario = PerfConfig.isBlank(scenario) ? "unknown" : scenario;
            currentPhase = "setup";
            resetObservers();
            lastElapsedMs = SystemClock.elapsedRealtime();
            lastProcessCpuMs = Process.getElapsedCpuTime();
            lastUidRxBytes = supportedBytes(TrafficStats.getUidRxBytes(uid));
            lastUidTxBytes = supportedBytes(TrafficStats.getUidTxBytes(uid));
            lastTotalRxBytes = supportedBytes(TrafficStats.getTotalRxBytes());
            lastTotalTxBytes = supportedBytes(TrafficStats.getTotalTxBytes());
        }
    }

    void setPhase(String phase) {
        synchronized (lock) {
            sample();
            currentPhase = phase;
            resetObservers();
            lastElapsedMs = SystemClock.elapsedRealtime();
            lastProcessCpuMs = Process.getElapsedCpuTime();
            lastUidRxBytes = supportedBytes(TrafficStats.getUidRxBytes(uid));
            lastUidTxBytes = supportedBytes(TrafficStats.getUidTxBytes(uid));
            lastTotalRxBytes = supportedBytes(TrafficStats.getTotalRxBytes());
            lastTotalTxBytes = supportedBytes(TrafficStats.getTotalTxBytes());
        }
    }

    JSONObject stopAndBuildSummary() {
        executor.shutdown();
        try {
            executor.awaitTermination(2, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        sample();
        frames.stop();
        synchronized (lock) {
            JSONObject summary = overallStats.toJson(cpuCoreCount);
            try {
                summary.put("run_id", store.getRunId());
                summary.put("network_uid_supported", startUidRxBytes >= 0 && startUidTxBytes >= 0);
                summary.put("network_total_supported", startTotalRxBytes >= 0 && startTotalTxBytes >= 0);
                summary.put("network_uid_rx_bytes_start", startUidRxBytes);
                summary.put("network_uid_tx_bytes_start", startUidTxBytes);
                summary.put("network_total_rx_bytes_start", startTotalRxBytes);
                summary.put("network_total_tx_bytes_start", startTotalTxBytes);
                JSONObject scenarios = new JSONObject();
                for (Map.Entry<String, ResourceStats> entry : scenarioStats.entrySet()) {
                    scenarios.put(entry.getKey(), entry.getValue().toJson(cpuCoreCount));
                }
                summary.put("scenario_summaries", scenarios);
                summary.put("estimated_overhead_vs_baseline", new JSONObject());
                summary.put("comparison_eligibility", new JSONObject().put("eligible", false)
                        .put("reason", "Sequential same-process observations are not isolated SDK overhead"));
            } catch (JSONException ignored) {
            }
            return summary;
        }
    }

    private void sampleSafely() {
        try {
            sample();
        } catch (Throwable ignored) {
        }
    }

    private void sample() {
        synchronized (lock) { sampleLocked(); }
    }

    private void sampleLocked() {
        final JSONObject raw;
        try { raw = NativeResourceProbe.snapshot(appContext, store.getRunDir()); }
        catch (JSONException error) { return; }
        long nowElapsedMs = raw.optLong("elapsed_realtime_ms");
        long nowCpuMs = raw.optLong("cpu_process_ms");
        long nowUidRxBytes = raw.optLong("network_uid_rx_bytes", -1);
        long nowUidTxBytes = raw.optLong("network_uid_tx_bytes", -1);
        long nowTotalRxBytes = raw.optLong("network_total_rx_bytes", -1);
        long nowTotalTxBytes = raw.optLong("network_total_tx_bytes", -1);

        String scenario;
        long elapsedDeltaMs;
        long cpuDeltaMs;
        long uidRxDelta;
        long uidTxDelta;
        long totalRxDelta;
        long totalTxDelta;
        synchronized (lock) {
            scenario = currentScenario;
            elapsedDeltaMs = nowElapsedMs - lastElapsedMs;
            if (elapsedDeltaMs <= 0) return;
            cpuDeltaMs = Math.max(0L, nowCpuMs - lastProcessCpuMs);
            uidRxDelta = deltaBytes(lastUidRxBytes, nowUidRxBytes);
            uidTxDelta = deltaBytes(lastUidTxBytes, nowUidTxBytes);
            totalRxDelta = deltaBytes(lastTotalRxBytes, nowTotalRxBytes);
            totalTxDelta = deltaBytes(lastTotalTxBytes, nowTotalTxBytes);
            lastElapsedMs = nowElapsedMs;
            lastProcessCpuMs = nowCpuMs;
            lastUidRxBytes = nowUidRxBytes;
            lastUidTxBytes = nowUidTxBytes;
            lastTotalRxBytes = nowTotalRxBytes;
            lastTotalTxBytes = nowTotalTxBytes;
        }

        double cpuSingleCorePct = cpuDeltaMs * 100.0 / elapsedDeltaMs;
        double cpuTotalPct = cpuSingleCorePct / cpuCoreCount;
        double uidRxBytesPerSec = bytesPerSecond(uidRxDelta, elapsedDeltaMs);
        double uidTxBytesPerSec = bytesPerSecond(uidTxDelta, elapsedDeltaMs);
        double totalRxBytesPerSec = bytesPerSecond(totalRxDelta, elapsedDeltaMs);
        double totalTxBytesPerSec = bytesPerSecond(totalTxDelta, elapsedDeltaMs);

        long pssKb = raw.optLong("memory_pss_kb");
        long privateDirtyKb = raw.optLong("memory_private_dirty_kb");
        long javaHeapUsedBytes = raw.optLong("memory_java_heap_used_bytes");
        long nativeHeapAllocatedBytes = raw.optLong("memory_native_heap_allocated_bytes");
        long runDirBytes = raw.optLong("disk_run_dir_bytes");
        long diskUsableBytes = raw.optLong("disk_usable_bytes");
        long threadCount = raw.optLong("thread_count", -1);
        long fdCount = raw.optLong("fd_count", -1);

        JSONObject json = raw;
        try {
            json.put("run_id", store.getRunId());
            json.put("scenario", scenario);
            json.put("phase", currentPhase);
            json.put("measurement_contract_version", 1);
            json.put("time_ms", System.currentTimeMillis());
            json.put("elapsed_ms", nowElapsedMs - startedElapsedMs);
            json.put("sample_interval_ms", elapsedDeltaMs);
            json.put("started_wall_time_ms", startedWallMs);
            json.put("cpu_core_count", cpuCoreCount);
            json.put("cpu_process_ms", nowCpuMs);
            json.put("cpu_process_ms_delta", cpuDeltaMs);
            json.put("cpu_process_pct_total", cpuTotalPct);
            json.put("cpu_process_pct_single_core", cpuSingleCorePct);
            json.put("network_uid_rx_bytes", nowUidRxBytes);
            json.put("network_uid_tx_bytes", nowUidTxBytes);
            json.put("network_uid_rx_bytes_delta", uidRxDelta);
            json.put("network_uid_tx_bytes_delta", uidTxDelta);
            json.put("network_uid_rx_bytes_per_sec", uidRxBytesPerSec);
            json.put("network_uid_tx_bytes_per_sec", uidTxBytesPerSec);
            json.put("network_total_rx_bytes", nowTotalRxBytes);
            json.put("network_total_tx_bytes", nowTotalTxBytes);
            json.put("network_total_rx_bytes_delta", totalRxDelta);
            json.put("network_total_tx_bytes_delta", totalTxDelta);
            json.put("network_total_rx_bytes_per_sec", totalRxBytesPerSec);
            json.put("network_total_tx_bytes_per_sec", totalTxBytesPerSec);
            json.put("thread_count", threadCount);
            json.put("fd_count", fdCount);
            JSONObject http = httpMetrics.snapshot();
            JSONObject observations = WorkloadHTTPMetrics.observations(http, previousHTTP, elapsedDeltaMs);
            java.util.Iterator<String> observedKeys = observations.keys();
            while (observedKeys.hasNext()) { String key = observedKeys.next(); json.put(key, observations.get(key)); }
            previousHTTP = http;
            JSONObject frame = frames.snapshot().put("run_id", store.getRunId()).put("scenario", scenario)
                    .put("phase", currentPhase).put("time_ms", json.get("time_ms"))
                    .put("elapsed_ms", json.get("elapsed_ms")).put("sample_interval_ms", elapsedDeltaMs);
            store.appendJsonLine("frame_samples.jsonl", frame);
            JSONObject availability = raw.getJSONObject("metric_availability");
            availability.put("network_workload", new JSONObject().put("status", "unavailable")
                    .put("source", "OkHttp_EventListener").put("scope", "headers + encoded body")
                    .put("reason", "Encoded header byte counts are unavailable; body observations are recorded separately"));
            availability.put("network_workload_body", new JSONObject()
                    .put("status", json.isNull("network_workload_body_bytes_per_sec") ? "unavailable" : "measured")
                    .put("source", "OkHttp_EventListener_requestBodyEnd_responseBodyEnd")
                    .put("scope", "completed workload network exchanges including redirects; encoded body only; excludes headers, SDK uploads, socket/TLS overhead and in-flight bytes"));
            java.util.Iterator<String> keys = json.keys();
            while (keys.hasNext()) {
                String key = keys.next();
                if ((key.startsWith("network_") || key.equals("thread_count") || key.equals("fd_count"))
                        && json.optDouble(key, 0) < 0) {
                    json.put(key, JSONObject.NULL);
                    availability.put(key, new JSONObject().put("status", "unavailable")
                            .put("reason", "Platform counter could not be read"));
                }
            }
            json.put("metric_availability", availability);
            store.appendJsonLine("resource_samples.jsonl", json);
        } catch (JSONException | IOException ignored) {
        }

        synchronized (lock) {
            if (!"measured".equals(currentPhase)) return;
            ResourceStats scenarioBucket = scenarioStats.get(scenario);
            if (scenarioBucket == null) {
                scenarioBucket = new ResourceStats();
                scenarioStats.put(scenario, scenarioBucket);
            }
            overallStats.addObserved(json, elapsedDeltaMs);
            scenarioBucket.addObserved(json, elapsedDeltaMs);
            overallStats.add(cpuTotalPct, cpuSingleCorePct, pssKb, privateDirtyKb,
                    javaHeapUsedBytes, nativeHeapAllocatedBytes, runDirBytes, diskUsableBytes,
                    uidRxDelta, uidTxDelta, uidRxBytesPerSec, uidTxBytesPerSec,
                    totalRxDelta, totalTxDelta, totalRxBytesPerSec, totalTxBytesPerSec,
                    threadCount, fdCount, elapsedDeltaMs);
            scenarioBucket.add(cpuTotalPct, cpuSingleCorePct, pssKb, privateDirtyKb,
                    javaHeapUsedBytes, nativeHeapAllocatedBytes, runDirBytes, diskUsableBytes,
                    uidRxDelta, uidTxDelta, uidRxBytesPerSec, uidTxBytesPerSec,
                    totalRxDelta, totalTxDelta, totalRxBytesPerSec, totalTxBytesPerSec,
                    threadCount, fdCount, elapsedDeltaMs);
        }
    }

    private void resetObservers() {
        frames.resetPhase();
        httpMetrics.setPhase(currentScenario + ":" + currentPhase);
        try { previousHTTP = httpMetrics.snapshot(); } catch (JSONException ignored) { previousHTTP = null; }
    }

    private static long supportedBytes(long value) {
        return value == TrafficStats.UNSUPPORTED ? -1L : value;
    }

    static long deltaBytes(long previous, long current) {
        if (previous < 0 || current < previous) {
            return -1L;
        }
        return current - previous;
    }

    private static double bytesPerSecond(long bytes, long elapsedMs) {
        if (bytes < 0) {
            return -1.0;
        }
        return bytes * 1000.0 / Math.max(1L, elapsedMs);
    }

    static class ResourceStats {
        private final LinkedHashMap<String, double[]> observed = new LinkedHashMap<>();
        private static final String[] OBSERVED = {"memory_resident_bytes", "disk_sdk_database_bytes",
                "disk_sdk_event_cache_bytes", "disk_sdk_file_datastore_bytes",
                "network_workload_rx_body_bytes_per_sec", "network_workload_tx_body_bytes_per_sec",
                "network_workload_body_bytes_per_sec"};
        void addObserved(JSONObject row, long interval) {
            for (String key : OBSERVED) {
                Object value = row.opt(key);
                if (!(value instanceof Number) || interval <= 0) continue;
                double number = ((Number) value).doubleValue();
                if (Double.isNaN(number) || Double.isInfinite(number) || number < 0) continue;
                double[] stats = observed.get(key);
                if (stats == null) { stats = new double[4]; observed.put(key, stats); }
                stats[0] += number * interval; stats[1] += interval;
                stats[2] = Math.max(stats[2], number); stats[3]++;
            }
        }
        int sampleCount;
        long coverageMs, uidCoverageMs, totalCoverageMs, threadCoverageMs, fdCoverageMs;
        double threadSum, fdSum;
        double cpuTotalPctSum;
        double cpuTotalPctMax;
        double cpuSingleCorePctSum;
        double cpuSingleCorePctMax;
        double pssKbSum;
        long pssKbMax;
        long privateDirtyKbMax;
        long javaHeapUsedBytesMax;
        long nativeHeapAllocatedBytesMax;
        long diskRunDirBytesStart = -1L;
        long diskRunDirBytesEnd;
        long diskRunDirBytesMax;
        long diskUsableBytesMin = Long.MAX_VALUE;
        long uidRxBytesDeltaSum;
        long uidTxBytesDeltaSum;
        long totalRxBytesDeltaSum;
        long totalTxBytesDeltaSum;
        double uidRxBytesPerSecSum;
        double uidTxBytesPerSecSum;
        double uidTotalBytesPerSecMax;
        double totalRxBytesPerSecSum;
        double totalTxBytesPerSecSum;
        double totalNetworkBytesPerSecMax;
        int uidNetworkSampleCount;
        int totalNetworkSampleCount;
        long threadCountMax;
        long fdCountMax;

        void add(double cpuTotalPct, double cpuSingleCorePct, long pssKb, long privateDirtyKb,
                 long javaHeapUsedBytes, long nativeHeapAllocatedBytes, long runDirBytes, long diskUsableBytes,
                 long uidRxDelta, long uidTxDelta, double uidRxBytesPerSec, double uidTxBytesPerSec,
                 long totalRxDelta, long totalTxDelta, double totalRxBytesPerSec, double totalTxBytesPerSec,
                 long threadCount, long fdCount, long intervalMs) {
            sampleCount++;
            coverageMs += intervalMs;
            cpuTotalPctSum += cpuTotalPct * intervalMs;
            cpuTotalPctMax = Math.max(cpuTotalPctMax, cpuTotalPct);
            cpuSingleCorePctSum += cpuSingleCorePct * intervalMs;
            cpuSingleCorePctMax = Math.max(cpuSingleCorePctMax, cpuSingleCorePct);
            pssKbSum += pssKb * intervalMs;
            pssKbMax = Math.max(pssKbMax, pssKb);
            privateDirtyKbMax = Math.max(privateDirtyKbMax, privateDirtyKb);
            javaHeapUsedBytesMax = Math.max(javaHeapUsedBytesMax, javaHeapUsedBytes);
            nativeHeapAllocatedBytesMax = Math.max(nativeHeapAllocatedBytesMax, nativeHeapAllocatedBytes);
            if (diskRunDirBytesStart < 0) {
                diskRunDirBytesStart = runDirBytes;
            }
            diskRunDirBytesEnd = runDirBytes;
            diskRunDirBytesMax = Math.max(diskRunDirBytesMax, runDirBytes);
            diskUsableBytesMin = Math.min(diskUsableBytesMin, diskUsableBytes);
            if (uidRxDelta >= 0 && uidTxDelta >= 0) {
                uidNetworkSampleCount++;
                uidCoverageMs += intervalMs;
                uidRxBytesDeltaSum += uidRxDelta;
                uidTxBytesDeltaSum += uidTxDelta;
                uidRxBytesPerSecSum += uidRxBytesPerSec * intervalMs;
                uidTxBytesPerSecSum += uidTxBytesPerSec * intervalMs;
                uidTotalBytesPerSecMax = Math.max(uidTotalBytesPerSecMax, uidRxBytesPerSec + uidTxBytesPerSec);
            }
            if (totalRxDelta >= 0 && totalTxDelta >= 0) {
                totalNetworkSampleCount++;
                totalCoverageMs += intervalMs;
                totalRxBytesDeltaSum += totalRxDelta;
                totalTxBytesDeltaSum += totalTxDelta;
                totalRxBytesPerSecSum += totalRxBytesPerSec * intervalMs;
                totalTxBytesPerSecSum += totalTxBytesPerSec * intervalMs;
                totalNetworkBytesPerSecMax = Math.max(totalNetworkBytesPerSecMax, totalRxBytesPerSec + totalTxBytesPerSec);
            }
            if (threadCount >= 0) { threadCountMax = Math.max(threadCountMax, threadCount); threadSum += threadCount * intervalMs; threadCoverageMs += intervalMs; }
            if (fdCount >= 0) { fdCountMax = Math.max(fdCountMax, fdCount); fdSum += fdCount * intervalMs; fdCoverageMs += intervalMs; }
        }

        JSONObject toJson(int cpuCoreCount) {
            JSONObject json = new JSONObject();
            try {
                json.put("sample_count", sampleCount);
                json.put("coverage_ms", coverageMs);
                json.put("measurement_contract_version", 1);
                json.put("aggregation", "duration_weighted");
                json.put("phase", "measured");
                json.put("network_uid_coverage_ms", uidCoverageMs);
                json.put("network_total_coverage_ms", totalCoverageMs);
                json.put("thread_count_avg", threadCoverageMs > 0 ? threadSum / threadCoverageMs : JSONObject.NULL);
                json.put("fd_count_avg", fdCoverageMs > 0 ? fdSum / fdCoverageMs : JSONObject.NULL);
                json.put("cpu_core_count", cpuCoreCount);
                json.put("cpu_process_pct_total_avg", avgCpuTotalPct());
                json.put("cpu_process_pct_total_max", cpuTotalPctMax);
                json.put("cpu_process_pct_single_core_avg", avgCpuSingleCorePct());
                json.put("cpu_process_pct_single_core_max", cpuSingleCorePctMax);
                json.put("memory_pss_kb_avg", avgPssKb());
                json.put("memory_pss_kb_max", pssKbMax);
                json.put("memory_private_dirty_kb_max", privateDirtyKbMax);
                json.put("memory_java_heap_used_bytes_max", javaHeapUsedBytesMax);
                json.put("memory_native_heap_allocated_bytes_max", nativeHeapAllocatedBytesMax);
                json.put("disk_run_dir_bytes_start", Math.max(0, diskRunDirBytesStart));
                json.put("disk_run_dir_bytes_end", diskRunDirBytesEnd);
                json.put("disk_run_dir_bytes_max", diskRunDirBytesMax);
                json.put("disk_usable_bytes_min", diskUsableBytesMin == Long.MAX_VALUE ? 0 : diskUsableBytesMin);
                json.put("network_uid_sample_count", uidNetworkSampleCount);
                json.put("network_uid_rx_bytes_delta_sum", uidRxBytesDeltaSum);
                json.put("network_uid_tx_bytes_delta_sum", uidTxBytesDeltaSum);
                json.put("network_uid_total_bytes_delta_sum", uidRxBytesDeltaSum + uidTxBytesDeltaSum);
                json.put("network_uid_rx_bytes_per_sec_avg", avgUidRxBytesPerSec());
                json.put("network_uid_tx_bytes_per_sec_avg", avgUidTxBytesPerSec());
                json.put("network_uid_total_bytes_per_sec_avg", avgUidTotalBytesPerSec());
                json.put("network_uid_total_bytes_per_sec_max", uidTotalBytesPerSecMax);
                json.put("network_total_sample_count", totalNetworkSampleCount);
                json.put("network_total_rx_bytes_delta_sum", totalRxBytesDeltaSum);
                json.put("network_total_tx_bytes_delta_sum", totalTxBytesDeltaSum);
                json.put("network_total_bytes_delta_sum", totalRxBytesDeltaSum + totalTxBytesDeltaSum);
                json.put("network_total_rx_bytes_per_sec_avg", avgTotalRxBytesPerSec());
                json.put("network_total_tx_bytes_per_sec_avg", avgTotalTxBytesPerSec());
                json.put("network_total_bytes_per_sec_avg", avgTotalNetworkBytesPerSec());
                json.put("network_total_bytes_per_sec_max", totalNetworkBytesPerSecMax);
                json.put("fd_count_max", fdCoverageMs > 0 ? fdCountMax : JSONObject.NULL);
                json.put("thread_count_max", threadCoverageMs > 0 ? threadCountMax : JSONObject.NULL);
                java.util.Iterator<String> keys = json.keys();
                while (keys.hasNext()) {
                    String key = keys.next();
                    if ((key.startsWith("network_uid_") && !key.endsWith("count") && !key.endsWith("coverage_ms") && uidCoverageMs == 0)
                            || (key.startsWith("network_total_") && !key.endsWith("count") && !key.endsWith("coverage_ms") && totalCoverageMs == 0)
                            || (sampleCount == 0 && (key.startsWith("cpu_process_") || key.startsWith("memory_") || key.startsWith("disk_")))) {
                        json.put(key, JSONObject.NULL);
                    }
                }
                for (String key : OBSERVED) {
                    double[] values = observed.get(key);
                    json.put(key + "_avg", values == null ? JSONObject.NULL : values[0] / values[1]);
                    json.put(key + "_max", values == null ? JSONObject.NULL : values[2]);
                    json.put(key + "_coverage_ms", values == null ? 0 : (long) values[1]);
                    json.put(key + "_sample_count", values == null ? 0 : (long) values[3]);
                }
            } catch (JSONException ignored) {
            }
            return json;
        }

        double avgCpuTotalPct() {
            return sampleCount == 0 ? 0 : cpuTotalPctSum / coverageMs;
        }

        double avgCpuSingleCorePct() {
            return sampleCount == 0 ? 0 : cpuSingleCorePctSum / coverageMs;
        }

        double avgPssKb() {
            return sampleCount == 0 ? 0 : pssKbSum / coverageMs;
        }

        double avgUidRxBytesPerSec() {
            return uidNetworkSampleCount == 0 ? 0 : uidRxBytesPerSecSum / uidCoverageMs;
        }

        double avgUidTxBytesPerSec() {
            return uidNetworkSampleCount == 0 ? 0 : uidTxBytesPerSecSum / uidCoverageMs;
        }

        double avgUidTotalBytesPerSec() {
            return avgUidRxBytesPerSec() + avgUidTxBytesPerSec();
        }

        double avgTotalRxBytesPerSec() {
            return totalNetworkSampleCount == 0 ? 0 : totalRxBytesPerSecSum / totalCoverageMs;
        }

        double avgTotalTxBytesPerSec() {
            return totalNetworkSampleCount == 0 ? 0 : totalTxBytesPerSecSum / totalCoverageMs;
        }

        double avgTotalNetworkBytesPerSec() {
            return avgTotalRxBytesPerSec() + avgTotalTxBytesPerSec();
        }
    }
}
