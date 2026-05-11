package com.ft.perftest;

import android.content.Context;
import android.net.TrafficStats;
import android.os.Debug;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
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
    private final ScheduledExecutorService executor = Executors.newSingleThreadScheduledExecutor();
    private final Object lock = new Object();
    private final ResourceStats overallStats = new ResourceStats();
    private final LinkedHashMap<String, ResourceStats> scenarioStats = new LinkedHashMap<>();

    private String currentScenario = "setup";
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
        this.appContext = context.getApplicationContext();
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
        sample();
        executor.scheduleAtFixedRate(this::sampleSafely, SAMPLE_INTERVAL_MS, SAMPLE_INTERVAL_MS, TimeUnit.MILLISECONDS);
    }

    void setScenario(String scenario) {
        synchronized (lock) {
            currentScenario = PerfConfig.isBlank(scenario) ? "unknown" : scenario;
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
        synchronized (lock) {
            JSONObject summary = overallStats.toJson(cpuCoreCount);
            try {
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
                summary.put("estimated_overhead_vs_baseline", buildOverheadJson());
            } catch (JSONException ignored) {
            }
            return summary;
        }
    }

    private JSONObject buildOverheadJson() throws JSONException {
        JSONObject json = new JSONObject();
        ResourceStats baseline = scenarioStats.get("baseline");
        if (baseline == null || baseline.sampleCount == 0) {
            return json;
        }
        for (Map.Entry<String, ResourceStats> entry : scenarioStats.entrySet()) {
            String scenario = entry.getKey();
            if ("baseline".equals(scenario)) {
                continue;
            }
            ResourceStats stats = entry.getValue();
            if (stats.sampleCount == 0) {
                continue;
            }
            JSONObject delta = new JSONObject();
            delta.put("cpu_process_pct_total_avg_delta", stats.avgCpuTotalPct() - baseline.avgCpuTotalPct());
            delta.put("cpu_process_pct_single_core_avg_delta", stats.avgCpuSingleCorePct() - baseline.avgCpuSingleCorePct());
            delta.put("memory_pss_kb_avg_delta", stats.avgPssKb() - baseline.avgPssKb());
            delta.put("memory_pss_kb_max_delta", stats.pssKbMax - baseline.pssKbMax);
            delta.put("memory_java_heap_used_bytes_max_delta", stats.javaHeapUsedBytesMax - baseline.javaHeapUsedBytesMax);
            delta.put("memory_native_heap_allocated_bytes_max_delta", stats.nativeHeapAllocatedBytesMax - baseline.nativeHeapAllocatedBytesMax);
            delta.put("network_uid_rx_bytes_per_sec_avg_delta", stats.avgUidRxBytesPerSec() - baseline.avgUidRxBytesPerSec());
            delta.put("network_uid_tx_bytes_per_sec_avg_delta", stats.avgUidTxBytesPerSec() - baseline.avgUidTxBytesPerSec());
            delta.put("network_uid_total_bytes_per_sec_avg_delta", stats.avgUidTotalBytesPerSec() - baseline.avgUidTotalBytesPerSec());
            delta.put("thread_count_max_delta", stats.threadCountMax - baseline.threadCountMax);
            delta.put("fd_count_max_delta", stats.fdCountMax - baseline.fdCountMax);
            json.put(scenario, delta);
        }
        return json;
    }

    private void sampleSafely() {
        try {
            sample();
        } catch (Throwable ignored) {
        }
    }

    private void sample() {
        long nowElapsedMs = SystemClock.elapsedRealtime();
        long nowCpuMs = Process.getElapsedCpuTime();
        long nowUidRxBytes = supportedBytes(TrafficStats.getUidRxBytes(uid));
        long nowUidTxBytes = supportedBytes(TrafficStats.getUidTxBytes(uid));
        long nowTotalRxBytes = supportedBytes(TrafficStats.getTotalRxBytes());
        long nowTotalTxBytes = supportedBytes(TrafficStats.getTotalTxBytes());

        String scenario;
        long elapsedDeltaMs;
        long cpuDeltaMs;
        long uidRxDelta;
        long uidTxDelta;
        long totalRxDelta;
        long totalTxDelta;
        synchronized (lock) {
            scenario = currentScenario;
            elapsedDeltaMs = Math.max(1L, nowElapsedMs - lastElapsedMs);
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

        Debug.MemoryInfo memoryInfo = new Debug.MemoryInfo();
        Debug.getMemoryInfo(memoryInfo);
        Runtime runtime = Runtime.getRuntime();
        long javaHeapUsedBytes = runtime.totalMemory() - runtime.freeMemory();
        long nativeHeapAllocatedBytes = Debug.getNativeHeapAllocatedSize();
        long nativeHeapSizeBytes = Debug.getNativeHeapSize();
        long runDirBytes = directorySize(store.getRunDir());
        long diskUsableBytes = store.getRunDir().getUsableSpace();
        long diskTotalBytes = store.getRunDir().getTotalSpace();
        long threadCount = countEntries(new File("/proc/self/task"));
        long fdCount = countEntries(new File("/proc/self/fd"));

        JSONObject json = new JSONObject();
        try {
            json.put("run_id", store.getRunId());
            json.put("scenario", scenario);
            json.put("time_ms", System.currentTimeMillis());
            json.put("elapsed_ms", nowElapsedMs - startedElapsedMs);
            json.put("sample_interval_ms", elapsedDeltaMs);
            json.put("started_wall_time_ms", startedWallMs);
            json.put("cpu_core_count", cpuCoreCount);
            json.put("cpu_process_ms", nowCpuMs);
            json.put("cpu_process_ms_delta", cpuDeltaMs);
            json.put("cpu_process_pct_total", cpuTotalPct);
            json.put("cpu_process_pct_single_core", cpuSingleCorePct);
            json.put("memory_pss_kb", memoryInfo.getTotalPss());
            json.put("memory_private_dirty_kb", memoryInfo.getTotalPrivateDirty());
            json.put("memory_java_heap_used_bytes", javaHeapUsedBytes);
            json.put("memory_java_heap_max_bytes", runtime.maxMemory());
            json.put("memory_native_heap_allocated_bytes", nativeHeapAllocatedBytes);
            json.put("memory_native_heap_size_bytes", nativeHeapSizeBytes);
            json.put("disk_run_dir_bytes", runDirBytes);
            json.put("disk_usable_bytes", diskUsableBytes);
            json.put("disk_total_bytes", diskTotalBytes);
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
            store.appendJsonLine("resource_samples.jsonl", json);
        } catch (JSONException | IOException ignored) {
        }

        synchronized (lock) {
            ResourceStats scenarioBucket = scenarioStats.get(scenario);
            if (scenarioBucket == null) {
                scenarioBucket = new ResourceStats();
                scenarioStats.put(scenario, scenarioBucket);
            }
            overallStats.add(cpuTotalPct, cpuSingleCorePct, memoryInfo.getTotalPss(), memoryInfo.getTotalPrivateDirty(),
                    javaHeapUsedBytes, nativeHeapAllocatedBytes, runDirBytes, diskUsableBytes,
                    uidRxDelta, uidTxDelta, uidRxBytesPerSec, uidTxBytesPerSec,
                    totalRxDelta, totalTxDelta, totalRxBytesPerSec, totalTxBytesPerSec,
                    threadCount, fdCount);
            scenarioBucket.add(cpuTotalPct, cpuSingleCorePct, memoryInfo.getTotalPss(), memoryInfo.getTotalPrivateDirty(),
                    javaHeapUsedBytes, nativeHeapAllocatedBytes, runDirBytes, diskUsableBytes,
                    uidRxDelta, uidTxDelta, uidRxBytesPerSec, uidTxBytesPerSec,
                    totalRxDelta, totalTxDelta, totalRxBytesPerSec, totalTxBytesPerSec,
                    threadCount, fdCount);
        }
    }

    private static long directorySize(File file) {
        if (file == null || !file.exists()) {
            return 0L;
        }
        if (file.isFile()) {
            return file.length();
        }
        long total = 0L;
        File[] children = file.listFiles();
        if (children == null) {
            return 0L;
        }
        for (File child : children) {
            total += directorySize(child);
        }
        return total;
    }

    private static long countEntries(File dir) {
        String[] entries = dir.list();
        return entries == null ? 0L : entries.length;
    }

    private static long supportedBytes(long value) {
        return value == TrafficStats.UNSUPPORTED ? -1L : value;
    }

    private static long deltaBytes(long previous, long current) {
        if (previous < 0 || current < 0) {
            return -1L;
        }
        return Math.max(0L, current - previous);
    }

    private static double bytesPerSecond(long bytes, long elapsedMs) {
        if (bytes < 0) {
            return -1.0;
        }
        return bytes * 1000.0 / Math.max(1L, elapsedMs);
    }

    private static class ResourceStats {
        int sampleCount;
        double cpuTotalPctSum;
        double cpuTotalPctMax;
        double cpuSingleCorePctSum;
        double cpuSingleCorePctMax;
        long pssKbSum;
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
                 long threadCount, long fdCount) {
            sampleCount++;
            cpuTotalPctSum += cpuTotalPct;
            cpuTotalPctMax = Math.max(cpuTotalPctMax, cpuTotalPct);
            cpuSingleCorePctSum += cpuSingleCorePct;
            cpuSingleCorePctMax = Math.max(cpuSingleCorePctMax, cpuSingleCorePct);
            pssKbSum += pssKb;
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
                uidRxBytesDeltaSum += uidRxDelta;
                uidTxBytesDeltaSum += uidTxDelta;
                uidRxBytesPerSecSum += uidRxBytesPerSec;
                uidTxBytesPerSecSum += uidTxBytesPerSec;
                uidTotalBytesPerSecMax = Math.max(uidTotalBytesPerSecMax, uidRxBytesPerSec + uidTxBytesPerSec);
            }
            if (totalRxDelta >= 0 && totalTxDelta >= 0) {
                totalNetworkSampleCount++;
                totalRxBytesDeltaSum += totalRxDelta;
                totalTxBytesDeltaSum += totalTxDelta;
                totalRxBytesPerSecSum += totalRxBytesPerSec;
                totalTxBytesPerSecSum += totalTxBytesPerSec;
                totalNetworkBytesPerSecMax = Math.max(totalNetworkBytesPerSecMax, totalRxBytesPerSec + totalTxBytesPerSec);
            }
            threadCountMax = Math.max(threadCountMax, threadCount);
            fdCountMax = Math.max(fdCountMax, fdCount);
        }

        JSONObject toJson(int cpuCoreCount) {
            JSONObject json = new JSONObject();
            try {
                json.put("sample_count", sampleCount);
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
                json.put("thread_count_max", threadCountMax);
                json.put("fd_count_max", fdCountMax);
            } catch (JSONException ignored) {
            }
            return json;
        }

        double avgCpuTotalPct() {
            return sampleCount == 0 ? 0 : cpuTotalPctSum / sampleCount;
        }

        double avgCpuSingleCorePct() {
            return sampleCount == 0 ? 0 : cpuSingleCorePctSum / sampleCount;
        }

        long avgPssKb() {
            return sampleCount == 0 ? 0 : pssKbSum / sampleCount;
        }

        double avgUidRxBytesPerSec() {
            return uidNetworkSampleCount == 0 ? 0 : uidRxBytesPerSecSum / uidNetworkSampleCount;
        }

        double avgUidTxBytesPerSec() {
            return uidNetworkSampleCount == 0 ? 0 : uidTxBytesPerSecSum / uidNetworkSampleCount;
        }

        double avgUidTotalBytesPerSec() {
            return avgUidRxBytesPerSec() + avgUidTxBytesPerSec();
        }

        double avgTotalRxBytesPerSec() {
            return totalNetworkSampleCount == 0 ? 0 : totalRxBytesPerSecSum / totalNetworkSampleCount;
        }

        double avgTotalTxBytesPerSec() {
            return totalNetworkSampleCount == 0 ? 0 : totalTxBytesPerSecSum / totalNetworkSampleCount;
        }

        double avgTotalNetworkBytesPerSec() {
            return avgTotalRxBytesPerSec() + avgTotalTxBytesPerSec();
        }
    }
}
