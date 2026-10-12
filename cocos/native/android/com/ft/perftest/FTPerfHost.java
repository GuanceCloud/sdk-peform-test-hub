package com.ft.perftest;

import android.os.Build;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.SharedPreferences;
import com.cocos.lib.GlobalObject;
import com.ft.sdk.FTSdk;
import org.json.JSONObject;
import org.json.JSONArray;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.lang.reflect.Field;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/** Test host metrics and append-only artifacts. Invoked once per sample interval. */
public final class FTPerfHost {
    private static final String DIAGNOSTICS_VERSION = "FT_PERF_DIAGNOSTICS_VERSION_UNRECORDED";
    private static NativeSdkMonitor monitoring;
    private static String monitoringRunId;
    private static boolean monitoredSdkEnabled;
    private static volatile String monitoringState = "not_started";
    private static volatile String monitoringError;
    private static volatile JSONObject queueSnapshot;
    private static volatile JSONObject uploadCompletion;
    private static volatile JSONObject finishedDiagnostics;
    private static JSONObject lastTrafficSnapshot;
    private static String recoveryAttemptId;
    private static volatile String recoveryState = "idle";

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
                data = NativeResourceProbe.snapshot(GlobalObject.getActivity().getApplicationContext(),
                    monitoringRunId == null ? null : new File(root(), monitoringRunId));
                data.put("native_platform", "android").put("model", Build.MODEL).put("os_version", Build.VERSION.RELEASE)
                    .put("build_type", (GlobalObject.getActivity().getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0 ? "debug" : "release")
                    .put("build_identity", "FT_PERF_BUILD_ID_UNRECORDED")
                    .put("native_sdk_versions", new JSONObject().put("sdk", FTSdk.AGENT_VERSION)
                        .put("diagnostics", DIAGNOSTICS_VERSION)
                        .put("session_replay", "FT_PERF_REPLAY_VERSION_UNRECORDED")
                        .put("native", "FT_PERF_NATIVE_VERSION_UNRECORDED")
                        .put("ft-plugin", "FT_PERF_PLUGIN_VERSION_UNRECORDED"))
                    .put("native_sdk_versions_source", "runtime_core_build_resolved_auxiliary");
            } else if ("monitoring_start".equals(action)) {
                String runId = safe(request.getString("run_id"));
                if (monitoring != null) throw new IllegalStateException("A diagnostics run already owns this process");
                if (!new File(root(), runId).isDirectory()) throw new IllegalArgumentException("Run not found");
                monitoringRunId = runId;
                monitoredSdkEnabled = request.getBoolean("sdk_enabled");
                monitoring = new NativeSdkMonitor(DIAGNOSTICS_VERSION);
                monitoring.start(GlobalObject.getActivity().getApplicationContext());
                monitoringState = monitoring.isActive() ? "active" : "failed";
                monitoringError = monitoring.isActive() ? null : "collector_start_failed";
                data = monitoringStatus();
            } else if ("monitoring_status".equals(action) || "monitoring_drain".equals(action)
                    || "monitoring_finish".equals(action)) {
                String runId = safe(request.getString("run_id"));
                if (monitoring == null || !runId.equals(monitoringRunId))
                    throw new IllegalStateException("Diagnostics run owner mismatch");
                if ("monitoring_drain".equals(action) && "active".equals(monitoringState)) {
                    final boolean replayEnabled = request.getBoolean("replay_enabled");
                    final boolean rumEnabled = request.getBoolean("rum_enabled");
                    final JSONObject requestedPolicy = request.optJSONObject("upload_drain");
                    final JSONObject drainPolicy = requestedPolicy == null
                        ? NativeUploadDrain.policy(120, 30, 300, 1, 3)
                        : NativeUploadDrain.policy(requestedPolicy.getInt("soft_seconds"), requestedPolicy.getInt("step_seconds"),
                            requestedPolicy.getInt("hard_seconds"), requestedPolicy.getInt("sample_seconds"),
                            requestedPolicy.getInt("empty_samples"));
                    final File runDirectory = new File(root(), runId);
                    monitoringState = "draining";
                    new Thread(() -> {
                        try {
                            if (monitoredSdkEnabled && replayEnabled) awaitReplayImageJobs();
                            uploadCompletion = monitoredSdkEnabled
                                ? NativeUploadDrain.drain(replayEnabled, rumEnabled, monitoring::snapshot,
                                    runId, sample -> {
                                        appendJsonLine(new File(runDirectory, "upload-drain.jsonl"), sample);
                                        queueSnapshot = new JSONObject(sample.toString());
                                    }, drainPolicy)
                                : new JSONObject().put("version", 4).put("run_id", runId)
                                    .put("policy", "progress_aware_queue_drain_v1").put("drain_policy", drainPolicy)
                                    .put("status", "not_required")
                                    .put("sdk_storage_retained", true).put("safe_to_clear_sdk_storage", false)
                                    .put("next_round_blocked", false)
                                    .put("reason", "SDK was not initialized for this baseline");
                            atomicWrite(new File(runDirectory, "upload_completion.json"),
                                uploadCompletion.toString().getBytes(StandardCharsets.UTF_8));
                            monitoringState = "drained";
                        } catch (Exception error) {
                            monitoringError = "upload_drain_failed:" + error.getClass().getSimpleName();
                            monitoringState = "failed";
                        }
                    }, "ft-perf-upload-drain").start();
                } else if ("monitoring_finish".equals(action)
                        && !"finishing".equals(monitoringState) && !"finished".equals(monitoringState)) {
                    if ("draining".equals(monitoringState)) throw new IllegalStateException("Upload drain is still active");
                    final File runDirectory = new File(root(), runId);
                    lastTrafficSnapshot = monitoring.snapshot();
                    monitoringState = "finishing";
                    new Thread(() -> {
                        try {
                            finishedDiagnostics = monitoring.finish(runId, runDirectory);
                            monitoringState = finishedDiagnostics.isNull("error") ? "finished" : "failed";
                        } catch (Exception error) {
                            monitoringError = "diagnostics_finish_failed:" + error.getClass().getSimpleName();
                            monitoringState = "failed";
                        }
                    }, "ft-perf-diagnostics-export").start();
                }
                data = monitoringStatus();
            } else if ("upload_recovery_poll".equals(action)) {
                data = pollUploadRecovery();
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
                    for (String field : new String[]{"datakit_url", "dataway_url", "client_token", "rum_app_id", "http_url", "http_workload_id"}) {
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
                    // Creating a host run does not clear or verify the SDK cache.
                    data.put("path", directory.getAbsolutePath()).put("cache_isolation", "preserved")
                            .put("first_run_in_host_storage", !used);
                } else if ("export".equals(action)) {
                    File[] files = directory.listFiles();
                    if (files == null) throw new IllegalArgumentException("Run not found");
                    if ("running".equals(read(new File(directory, "summary.json")).optString("status")))
                        throw new IllegalStateException("Stop the run before export");
                    File target = new File(root(), directory.getName()+".zip"), temporary = new File(root(), directory.getName()+".zip.tmp");
                    Arrays.sort(files);
                    try (ZipOutputStream zip = new ZipOutputStream(new FileOutputStream(temporary))) {
                        zipDirectory(directory, directory.getName(), zip);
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
    private static void awaitReplayImageJobs() throws Exception {
        // Cocos stopCapture prevents future saves; join the bridge's one already queued image
        // before the shared collector joins Replay storage executors and observes their files.
        Class<?> jobs = Class.forName("com.ft.sdk.cocos.FTCocosReplayImageJobs");
        Field worker = jobs.getDeclaredField("worker");
        worker.setAccessible(true);
        ((ExecutorService) worker.get(null)).submit(() -> {}).get(5, TimeUnit.SECONDS);
    }
    private static JSONObject pollUploadRecovery() throws Exception {
        if (monitoringRunId == null) return new JSONObject().put("state", "idle");
        File directory = new File(root(), monitoringRunId);
        File requestFile = new File(directory, "upload-recovery-request.json");
        if (!requestFile.isFile()) return new JSONObject().put("state", recoveryState);
        JSONObject request = read(requestFile);
        String attempt = safe(request.getString("attempt_id"));
        if (attempt.equals(recoveryAttemptId)) return new JSONObject().put("state", recoveryState);
        if (!"finished".equals(monitoringState) || !"upload_pending".equals(read(new File(directory, "summary.json")).optString("status"))
                || !monitoringRunId.equals(request.getString("run_id")) || !monitoredSdkEnabled)
            throw new IllegalStateException("Recovery requires the original pending run in this process");
        JSONObject original = read(new File(directory, "run.json"));
        if (!FTSdk.AGENT_VERSION.equals(original.optJSONObject("native_sdk_versions").optString("sdk")))
            throw new IllegalStateException("SDK identity differs from original run");
        JSONObject flags = original.getJSONObject("config");
        JSONObject requested = request.getJSONObject("upload_drain");
        JSONObject policy = NativeUploadDrain.policy(requested.getInt("soft_seconds"), requested.getInt("step_seconds"),
                requested.getInt("hard_seconds"), requested.getInt("sample_seconds"), requested.getInt("empty_samples"));
        recoveryAttemptId = attempt;
        recoveryState = "draining";
        new Thread(() -> {
            JSONObject row = new JSONObject();
            try {
                NativeSdkMonitor observer = new NativeSdkMonitor(DIAGNOSTICS_VERSION);
                observer.start(GlobalObject.getActivity().getApplicationContext());
                if (!observer.isActive()) throw new IllegalStateException("Recovery diagnostics unavailable");
                JSONObject boundary = NativeUploadDrain.drain(flags.optBoolean("enable_session_replay"),
                        flags.optBoolean("enable_rum"), observer::snapshot, monitoringRunId, sample -> {
                            sample.put("attempt_id", attempt);
                            appendJsonLine(new File(directory, "upload-recovery-drain.jsonl"), sample);
                        }, policy);
                File evidence = new File(directory, "upload-recovery/" + attempt);
                if (!evidence.exists() && !evidence.mkdirs()) throw new IllegalStateException("Recovery evidence directory unavailable");
                observer.finish(monitoringRunId, evidence);
                row.put("run_id", monitoringRunId).put("attempt_id", attempt).put("version", 1)
                        .put("status", "queue_empty".equals(boundary.optString("status")) ? "completed" : "pending")
                        .put("process_mode", "same_process").put("identity_verified", true)
                        .put("config_verified", true).put("storage_owner_verified", true)
                        .put("upload_completion", boundary);
                recoveryState = row.getString("status");
            } catch (Exception error) {
                try { row.put("run_id", monitoringRunId).put("attempt_id", attempt).put("version", 1)
                    .put("status", "failed").put("reason", error.getClass().getSimpleName()); } catch (Exception ignored) { }
                recoveryState = "failed";
            }
            try { appendJsonLine(new File(directory, "upload-recovery.jsonl"), row); }
            catch (Exception ignored) { recoveryState = "failed"; }
        }, "ft-perf-upload-recovery").start();
        return new JSONObject().put("state", recoveryState).put("attempt_id", attempt);
    }
    private static JSONObject monitoringStatus() throws Exception {
        String state = monitoringState;
        if (!"finishing".equals(state) && !"finished".equals(state) && finishedDiagnostics == null)
            lastTrafficSnapshot = monitoring.snapshot();
        JSONObject snapshot = lastTrafficSnapshot == null ? new JSONObject()
            : new JSONObject(lastTrafficSnapshot.toString());
        return snapshot.put("snapshot", new JSONObject(snapshot.toString()))
            .put("run_id", monitoringRunId).put("state", state)
            .put("collector_active", monitoring.isActive()).put("sdk_enabled", monitoredSdkEnabled)
            .put("error", monitoringError == null ? JSONObject.NULL : monitoringError)
            .put("sdk_diagnostics", finishedDiagnostics == null ? JSONObject.NULL : finishedDiagnostics)
            .put("upload_completion", uploadCompletion == null ? JSONObject.NULL : uploadCompletion)
            .put("queue_snapshot", queueSnapshot == null ? new JSONObject().put("readable", false)
                .put("reason", "No native drain observation yet") : queueSnapshot);
    }
    private static void appendJsonLine(File file, JSONObject value) throws Exception {
        try (FileOutputStream output = new FileOutputStream(file, true)) {
            output.write((value.toString() + "\n").getBytes(StandardCharsets.UTF_8));
        }
    }
    private static void zipDirectory(File directory, String relative, ZipOutputStream zip) throws Exception {
        File[] files = directory.listFiles();
        if (files == null) throw new IllegalStateException("Artifact directory could not be read");
        Arrays.sort(files);
        byte[] buffer = new byte[16384];
        for (File file : files) {
            if (file.getName().endsWith(".tmp")) continue;
            // Run artifacts may contain SDK diagnostic subdirectories. Reject links
            // that would export files outside the run's owned artifact tree.
            if (!file.getCanonicalFile().getParentFile().equals(directory.getCanonicalFile()))
                throw new IllegalArgumentException("Artifact path escaped its directory");
            String path = relative + "/" + safe(file.getName());
            if (file.isDirectory()) zipDirectory(file, path, zip);
            else if (file.isFile()) {
                zip.putNextEntry(new ZipEntry(path));
                try (FileInputStream input = new FileInputStream(file)) {
                    int count; while ((count = input.read(buffer)) > 0) zip.write(buffer, 0, count);
                }
                zip.closeEntry();
            }
        }
    }
    private static void atomicWrite(File target, byte[] bytes) throws Exception {
        File temporary = new File(target.getParentFile(), target.getName()+".tmp");
        try (FileOutputStream stream = new FileOutputStream(temporary)) { stream.write(bytes); }
        if (!temporary.renameTo(target)) throw new IllegalStateException("Atomic artifact rename failed");
    }
}
