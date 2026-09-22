package com.ft.perftest;

import android.os.Debug;
import android.os.Process;
import android.os.Build;
import android.net.TrafficStats;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.SharedPreferences;
import com.cocos.lib.GlobalObject;
import org.json.JSONObject;
import org.json.JSONArray;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/** Test host metrics and append-only artifacts. Invoked once per sample interval. */
public final class FTPerfHost {
    private static File root() {
        File base = GlobalObject.getActivity().getExternalFilesDir(null);
        if (base == null) base = GlobalObject.getActivity().getFilesDir();
        File root = new File(base, "ft-perf");
        if (!root.exists() && !root.mkdirs()) throw new IllegalStateException("Cannot create run root");
        return root;
    }
    private static String safe(String name) {
        if (!name.matches("[A-Za-z0-9][A-Za-z0-9_.-]*") || name.contains("..")) throw new IllegalArgumentException("Invalid artifact path");
        return name;
    }
    private static JSONObject read(File file) throws Exception {
        try (FileInputStream stream = new FileInputStream(file)) {
            byte[] bytes = new byte[(int) file.length()];
            int offset = 0, count;
            while (offset < bytes.length && (count = stream.read(bytes, offset, bytes.length-offset)) > 0) offset += count;
            return new JSONObject(new String(bytes, 0, offset, StandardCharsets.UTF_8));
        }
    }
    public static synchronized String invoke(String message) {
        try {
            JSONObject request = new JSONObject(message), data = new JSONObject();
            String action = request.getString("action");
            if ("metrics".equals(action)) {
                Debug.MemoryInfo memory = new Debug.MemoryInfo(); Debug.getMemoryInfo(memory);
                Runtime runtime = Runtime.getRuntime();
                long rx = TrafficStats.getUidRxBytes(Process.myUid()), tx = TrafficStats.getUidTxBytes(Process.myUid());
                data.put("native_platform", "android").put("model", Build.MODEL).put("os_version", Build.VERSION.RELEASE)
                    .put("build_type", (GlobalObject.getActivity().getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0 ? "debug" : "release")
                    .put("build_identity", "FT_PERF_BUILD_ID_UNRECORDED")
                    .put("cpu_core_count", runtime.availableProcessors()).put("cpu_process_ms", Process.getElapsedCpuTime())
                    .put("memory_pss_kb", memory.getTotalPss()).put("memory_java_heap_used_bytes", runtime.totalMemory()-runtime.freeMemory())
                    .put("memory_native_heap_allocated_bytes", Debug.getNativeHeapAllocatedSize())
                    .put("network_uid_rx_bytes", rx >= 0 ? rx : JSONObject.NULL).put("network_uid_tx_bytes", tx >= 0 ? tx : JSONObject.NULL);
                String[] threads = new File("/proc/self/task").list(), fds = new File("/proc/self/fd").list();
                data.put("thread_count", threads == null ? JSONObject.NULL : threads.length).put("fd_count", fds == null ? JSONObject.NULL : fds.length);
            } else if ("launch_options".equals(action)) {
                Intent intent = GlobalObject.getActivity().getIntent();
                data.put("auto_run", intent.getBooleanExtra("ft_perf_auto_run", false));
                String mode = intent.getStringExtra("ft_perf_mode");
                data.put("mode", mode == null ? "single" : mode);
                String scenario = intent.getStringExtra("ft_perf_scenario");
                if (scenario != null) data.put("scenario", scenario);
                if (intent.hasExtra("ft_perf_replay_enabled")) data.put("replay_enabled", intent.getBooleanExtra("ft_perf_replay_enabled", true));
                if (intent.hasExtra("ft_perf_baseline_rate")) data.put("baseline_rate", intent.getIntExtra("ft_perf_baseline_rate", 0));
                String launchID = intent.getStringExtra("ft_perf_launch_id");
                if (launchID != null) data.put("launch_id", launchID);
                File runtimeFile = launchID != null && launchID.matches("[a-f0-9-]{36}")
                    ? new File(root(), "launch-runtime-" + launchID + ".json") : null;
                if (runtimeFile != null && runtimeFile.exists()) {
                    JSONObject runtime;
                    try {
                        if (!runtimeFile.isFile() || runtimeFile.length() > 65536) throw new IllegalArgumentException("Invalid runtime fields");
                        runtime = read(runtimeFile);
                    } finally {
                        if (!runtimeFile.delete()) throw new IllegalStateException("Runtime fields could not be removed");
                    }
                    for (String field : new String[]{"datakit_url", "rum_app_id", "http_url", "http_workload_id"}) {
                        if (runtime.has(field)) data.put(field, runtime.getString(field));
                    }
                }
            } else if ("load_case".equals(action)) {
                File file = new File(root(), "next-case.json");
                if (!file.exists()) data.put("available", false);
                else {
                    if (!file.isFile()) throw new IllegalArgumentException("Profile must be a file");
                    try (FileInputStream input = new FileInputStream(file); ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                        byte[] buffer = new byte[4096]; int count;
                        while ((count = input.read(buffer)) != -1) {
                            if (bytes.size() + count > 65536) throw new IllegalArgumentException("Profile too large");
                            bytes.write(buffer, 0, count);
                        }
                        data.put("available", true).put("profile", new JSONObject(bytes.toString("UTF-8")));
                    }
                }
            } else if ("gate".equals(action)) {
                File file = new File(root(), "ios-gate.json");
                data = file.exists() ? read(file) : new JSONObject().put("status", "pending").put("reason", "iOS physical-device gate evidence not installed");
            } else if ("history".equals(action) || "recover".equals(action)) {
                JSONArray runs = new JSONArray(); File[] files = root().listFiles();
                if (files != null) Arrays.sort(files, (a,b) -> b.getName().compareTo(a.getName()));
                if (files != null) for (File file : files) {
                    File summary = new File(file, "summary.json");
                    if (!summary.isFile()) continue;
                    JSONObject row = read(summary);
                    if ("recover".equals(action) && "running".equals(row.optString("status"))) {
                        row.put("status", "interrupted").put("recovered_at_ms", System.currentTimeMillis());
                        atomicWrite(summary, row.toString().getBytes(StandardCharsets.UTF_8));
                    }
                    runs.put(row);
                }
                data.put("root", root().getAbsolutePath()).put("runs", runs);
            } else {
                File directory = new File(root(), safe(request.getString("run_id")));
                if ("create".equals(action)) {
                    if (!directory.exists() && !directory.mkdirs()) throw new IllegalStateException("Cannot create run directory");
                    SharedPreferences preferences = GlobalObject.getActivity().getSharedPreferences("ft-perf-host", 0);
                    boolean used = preferences.getBoolean("has_created_run", false);
                    if (!preferences.edit().putBoolean("has_created_run", true).commit()) throw new IllegalStateException("Run marker write failed");
                    data.put("path", directory.getAbsolutePath()).put("cache_isolation", used ? "preserved" : "fresh_install");
                } else if ("export".equals(action)) {
                    File[] files = directory.listFiles();
                    if (files == null) throw new IllegalArgumentException("Run not found");
                    if ("running".equals(read(new File(directory, "summary.json")).optString("status")))
                        throw new IllegalStateException("Stop the run before export");
                    File target = new File(root(), directory.getName()+".zip"), temporary = new File(root(), directory.getName()+".zip.tmp");
                    Arrays.sort(files);
                    try (ZipOutputStream zip = new ZipOutputStream(new FileOutputStream(temporary))) {
                        byte[] buffer = new byte[16384];
                        for (File file : files) {
                            if (!file.isFile() || file.getName().endsWith(".tmp")) continue;
                            zip.putNextEntry(new ZipEntry(directory.getName()+"/"+safe(file.getName())));
                            try (FileInputStream input = new FileInputStream(file)) {
                                int count; while ((count = input.read(buffer)) > 0) zip.write(buffer, 0, count);
                            }
                            zip.closeEntry();
                        }
                    }
                    if (!temporary.renameTo(target)) throw new IllegalStateException("Export rename failed");
                    data.put("path", target.getAbsolutePath());
                } else {
                    String name = safe(request.getString("file"));
                    if (!"write".equals(action) && !"append".equals(action)) throw new IllegalArgumentException("Unknown host action");
                    File target = new File(directory, name), output = "write".equals(action) ? new File(directory, name+".tmp") : target;
                    try (FileOutputStream stream = new FileOutputStream(output, "append".equals(action))) {
                        stream.write(request.get("value").toString().getBytes(StandardCharsets.UTF_8));
                        if ("append".equals(action)) stream.write('\n');
                    }
                    if ("write".equals(action) && !output.renameTo(target)) throw new IllegalStateException("Atomic artifact rename failed");
                }
            }
            return new JSONObject().put("ok", true).put("data", data).toString();
        } catch (Exception exception) {
            return "{\"ok\":false,\"error\":\"Native host operation failed: " + exception.getClass().getSimpleName() + "\"}";
        }
    }
    private static void atomicWrite(File target, byte[] bytes) throws Exception {
        File temporary = new File(target.getParentFile(), target.getName()+".tmp");
        try (FileOutputStream stream = new FileOutputStream(temporary)) { stream.write(bytes); }
        if (!temporary.renameTo(target)) throw new IllegalStateException("Atomic artifact rename failed");
    }
}
