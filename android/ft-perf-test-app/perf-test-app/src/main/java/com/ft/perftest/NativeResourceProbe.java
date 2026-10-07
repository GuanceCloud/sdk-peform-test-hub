package com.ft.perftest;

import android.net.TrafficStats;
import android.content.Context;
import android.os.Debug;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.BufferedReader;
import java.io.FileReader;
import java.io.IOException;
import java.io.Reader;
import java.util.Arrays;
import java.util.ArrayDeque;
import java.util.Iterator;

/** Raw process counters shared by the native Android and Cocos hosts. */
final class NativeResourceProbe {
    static JSONObject snapshot(File runDirectory) throws JSONException {
        return snapshot(null, runDirectory);
    }

    static JSONObject snapshot(Context context, File runDirectory) throws JSONException {
        long probeStarted = System.nanoTime();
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
                .put("resource_collector", "android_native_resource_probe_v4");
        if (runDirectory != null) {
            sample.put("disk_run_dir_bytes", directorySize(runDirectory))
                    .put("disk_usable_bytes", runDirectory.getUsableSpace())
                    .put("disk_total_bytes", runDirectory.getTotalSpace());
        }
        JSONObject availability = new JSONObject();
        Long rss = null;
        try (Reader reader = new FileReader("/proc/self/status")) { rss = residentBytes(reader); }
        catch (IOException | SecurityException ignored) { }
        sample.put("memory_resident_bytes", rss == null ? JSONObject.NULL : rss);
        availability.put("memory_resident_bytes", new JSONObject()
                .put("status", rss == null ? "unavailable" : "measured")
                .put("reason", rss == null ? "VmRSS is unreadable, missing or invalid" : JSONObject.NULL)
                .put("source", "proc_self_status_VmRSS")
                .put("scope", "process resident pages including shared mappings; approximate kernel counter"));
        JSONObject database = new JSONObject();
        try {
            if (context != null) {
                // Read the pinned SDK's name only; never instantiate its database manager.
                String name = com.ft.sdk.garble.db.FTDBConfig.DATABASE_NAME;
                if (name != null && name.equals(new File(name).getName())) {
                    database = databaseSizes(new File(context.getApplicationInfo().dataDir, "databases"), name);
                }
            }
        } catch (SecurityException | LinkageError ignored) { }
        sample.put("disk_sdk_database_bytes", database.opt("total_bytes") == null ? JSONObject.NULL : database.opt("total_bytes"));
        sample.put("sdk_database_files", database);
        availability.put("disk_sdk_database_bytes", new JSONObject()
                .put("status", database.isNull("total_bytes") ? "unavailable" : "measured")
                .put("reason", database.isNull("total_bytes") ? "SDK database metadata is inaccessible or its path is unresolved" : JSONObject.NULL)
                .put("source", "stat_pinned_FTDBConfig_DATABASE_NAME")
                .put("scope", "SDK SQLite + WAL + SHM + journal logical file size; excludes Replay and memory queues"));
        JSONObject files = new JSONObject().put("total_bytes", JSONObject.NULL)
                .put("reason", "SDK FileDataStore path is unresolved");
        try {
            if (context != null) {
                // The pinned path helper constructor/getter only resolve names. Do
                // not call ensureReady or initialize a store in an SDK-off baseline.
                File root = new com.ft.sdk.garble.db.file.FTFileStorePaths(context.getFilesDir()).getRootDir();
                files = fileStoreSizes(root, 20000, 100_000_000L);
            }
        } catch (SecurityException | LinkageError ignored) { }
        JSONObject cache = eventCacheSizes(database, files);
        sample.put("disk_sdk_file_datastore_bytes", files.opt("total_bytes"));
        sample.put("disk_sdk_event_cache_bytes", cache.opt("total_bytes"));
        sample.put("sdk_event_cache_files", cache);
        for (String key : new String[]{"disk_sdk_file_datastore_bytes", "disk_sdk_event_cache_bytes"}) {
            JSONObject component = key.equals("disk_sdk_event_cache_bytes") ? cache : files;
            availability.put(key, new JSONObject()
                    .put("status", component.isNull("total_bytes") ? "unavailable" : "measured")
                    .put("reason", component.opt("reason"))
                    .put("source", "stat_pinned_FTFileStorePaths_and_FTDBConfig")
                    .put("scope", key.equals("disk_sdk_event_cache_bytes")
                            ? "SDK event cache: FileDataStore tree + SQLite and sidecars, including retained history; excludes Replay, host outputs and memory queues"
                            : "SDK FileDataStore tree, including aggregate/history/metadata files; excludes Replay and host outputs"));
        }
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
        return sample.put("metric_availability", availability)
                .put("probe_started_monotonic_ns", probeStarted)
                .put("probe_duration_ns", System.nanoTime() - probeStarted);
    }

    static Long residentBytes(Reader source) throws IOException {
        BufferedReader reader = new BufferedReader(source);
        String line;
        while ((line = reader.readLine()) != null) {
            if (!line.startsWith("VmRSS:")) continue;
            String[] fields = line.trim().split("\\s+");
            if (fields.length != 3 || !"kB".equals(fields[2])) return null;
            try {
                long kb = Long.parseLong(fields[1]);
                return kb >= 0 && kb <= Long.MAX_VALUE / 1024 ? kb * 1024 : null;
            } catch (NumberFormatException invalid) { return null; }
        }
        return null;
    }

    static JSONObject databaseSizes(File directory, String name) throws JSONException {
        JSONObject result = new JSONObject();
        // A readable parent establishes genuine absence without creating a database.
        File parent = directory.getParentFile();
        String[] entries = directory.list();
        boolean absent = !directory.exists() && parent != null && parent.list() != null;
        if (entries == null && !absent) return result.put("total_bytes", JSONObject.NULL);
        long total = 0;
        for (String suffix : new String[]{"", "-wal", "-shm", "-journal"}) {
            String fileName = name + suffix;
            File file = new File(directory, fileName);
            boolean present = entries != null && Arrays.asList(entries).contains(fileName);
            if (present && (!file.isFile() || !file.canRead())) return result.put("total_bytes", JSONObject.NULL);
            long bytes = present ? file.length() : 0;
            result.put(suffix.isEmpty() ? "database_bytes" : suffix.substring(1) + "_bytes", bytes);
            total += bytes;
        }
        return result.put("total_bytes", total).put("snapshot_atomic", false);
    }

    static JSONObject eventCacheSizes(JSONObject database, JSONObject files) throws JSONException {
        Object db = database.opt("total_bytes"), fs = files.opt("total_bytes");
        boolean valid = db instanceof Number && fs instanceof Number;
        return new JSONObject().put("sqlite", database).put("file_datastore", files)
                .put("storage_types", new org.json.JSONArray().put("sqlite").put("file_datastore"))
                .put("total_bytes", valid ? ((Number) db).longValue() + ((Number) fs).longValue() : JSONObject.NULL)
                .put("reason", valid ? JSONObject.NULL : "Incomplete SQLite or FileDataStore metadata coverage")
                .put("retained_history_included", true).put("snapshot_atomic", false);
    }

    static JSONObject fileStoreSizes(File root, int maxEntries, long maxNanos) throws JSONException {
        JSONObject result = new JSONObject().put("relative_path", "files/ft_data_store")
                .put("snapshot_atomic", false).put("entry_limit", maxEntries)
                .put("time_limit_ms", maxNanos / 1_000_000.0);
        long started = System.nanoTime(), total = 0;
        int visited = 0, count = 0, removed = 0;
        String reason = null;
        ArrayDeque<File> pending = new ArrayDeque<>();
        if (root != null) pending.add(root);
        else reason = "SDK FileDataStore path is unresolved";
        try {
            while (reason == null && !pending.isEmpty()) {
                if (++visited > maxEntries || System.nanoTime() - started > maxNanos) {
                    reason = "FileDataStore metadata scan exceeded its bounded entry/time budget";
                    break;
                }
                File file = pending.removeLast(), parent = file.getParentFile();
                if (!file.exists()) {
                    if (confirmedAbsent(file)) { removed++; continue; }
                    reason = "FileDataStore metadata is inaccessible or changed during sampling";
                    break;
                }
                // Reject symlinks: never follow files outside this SDK-owned tree.
                if (parent == null || !file.getCanonicalFile().equals(new File(parent.getCanonicalFile(), file.getName()))) {
                    reason = "FileDataStore contains an unresolved or symbolic path";
                    break;
                }
                if (file.equals(root) && !file.isDirectory()) {
                    reason = "FileDataStore root is not a directory";
                    break;
                }
                if (file.isDirectory()) {
                    File[] children = file.listFiles();
                    if (children == null || children.length > maxEntries - visited - pending.size()) {
                        reason = "FileDataStore directory is unreadable or exceeds the entry limit";
                        break;
                    }
                    for (File child : children) pending.add(child);
                } else if (file.isFile() && file.canRead()) {
                    long bytes = file.length();
                    if (!file.exists()) {
                        if (confirmedAbsent(file)) { removed++; continue; }
                        reason = "FileDataStore file changed without readable absence evidence";
                    } else { total += bytes; count++; }
                } else if (!file.exists() && confirmedAbsent(file)) removed++;
                else reason = "FileDataStore entry metadata is unreadable or not a regular file";
            }
        } catch (IOException | SecurityException inaccessible) {
            reason = "FileDataStore metadata is inaccessible";
        }
        if (reason == null && System.nanoTime() - started > maxNanos)
            reason = "FileDataStore metadata scan exceeded its bounded time budget";
        return result.put("total_bytes", reason == null ? total : JSONObject.NULL)
                .put("reason", reason == null ? JSONObject.NULL : reason)
                .put("observed_file_count", count).put("visited_entries", visited)
                .put("confirmed_absent_entries", removed)
                .put("collector_duration_ms", (System.nanoTime() - started) / 1_000_000.0);
    }

    private static boolean confirmedAbsent(File file) {
        // Uploaders can unlink a file after directory enumeration. A successful
        // fresh parent listing proves absence; an unreadable parent or dangling
        // symlink must still be unavailable. The whole snapshot stays non-atomic.
        File parent = file.getParentFile();
        String[] entries = parent == null ? null : parent.list();
        return entries != null && !Arrays.asList(entries).contains(file.getName());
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
