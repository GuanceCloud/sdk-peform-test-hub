package com.ft.perftest;

import android.net.TrafficStats;
import android.os.Debug;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.util.Iterator;

/** Raw process counters shared by the native Android and Cocos hosts. */
final class NativeResourceProbe {
    static JSONObject snapshot(File runDirectory) throws JSONException {
        Debug.MemoryInfo memory = new Debug.MemoryInfo();
        Debug.getMemoryInfo(memory);
        Runtime runtime = Runtime.getRuntime();
        int uid = Process.myUid();
        JSONObject sample = new JSONObject()
                .put("elapsed_realtime_ms", SystemClock.elapsedRealtime())
                .put("cpu_core_count", Math.max(1, runtime.availableProcessors()))
                .put("cpu_process_ms", Process.getElapsedCpuTime())
                .put("memory_pss_kb", memory.getTotalPss())
                .put("memory_private_dirty_kb", memory.getTotalPrivateDirty())
                .put("memory_java_heap_used_bytes", runtime.totalMemory() - runtime.freeMemory())
                .put("memory_java_heap_max_bytes", runtime.maxMemory())
                .put("memory_native_heap_allocated_bytes", Debug.getNativeHeapAllocatedSize())
                .put("memory_native_heap_size_bytes", Debug.getNativeHeapSize())
                .put("network_uid_rx_bytes", TrafficStats.getUidRxBytes(uid))
                .put("network_uid_tx_bytes", TrafficStats.getUidTxBytes(uid))
                .put("network_total_rx_bytes", TrafficStats.getTotalRxBytes())
                .put("network_total_tx_bytes", TrafficStats.getTotalTxBytes())
                .put("thread_count", countEntries(new File("/proc/self/task")))
                .put("fd_count", countEntries(new File("/proc/self/fd")))
                .put("resource_collector", "android_native_resource_probe_v1");
        if (runDirectory != null) {
            sample.put("disk_run_dir_bytes", directorySize(runDirectory))
                    .put("disk_usable_bytes", runDirectory.getUsableSpace())
                    .put("disk_total_bytes", runDirectory.getTotalSpace());
        }
        JSONObject availability = new JSONObject();
        Iterator<String> keys = sample.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            if ((key.startsWith("network_") || key.equals("thread_count") || key.equals("fd_count"))
                    && sample.optDouble(key, 0) < 0) {
                sample.put(key, JSONObject.NULL);
                availability.put(key, new JSONObject().put("status", "unavailable")
                        .put("reason", "Platform counter could not be read"));
            }
        }
        return sample.put("metric_availability", availability);
    }

    private static long directorySize(File file) {
        if (file == null || !file.exists()) return 0L;
        if (file.isFile()) return file.length();
        long total = 0L;
        File[] children = file.listFiles();
        if (children != null) for (File child : children) total += directorySize(child);
        return total;
    }

    private static long countEntries(File directory) {
        String[] entries = directory.list();
        return entries == null ? -1L : entries.length;
    }
}
