package com.ft.perftest;

import android.content.Context;
import android.os.SystemClock;

import com.ft.sdk.diagnostics.FTDiagnostics;
import com.ft.sdk.diagnostics.FTDiagnosticsConfig;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

/** Shared native diagnostics lifecycle for Android and framework test hosts. */
final class NativeSdkMonitor {
    private final String collectorVersion;
    private FTDiagnostics diagnostics;
    private String sessionId;
    private String error;
    private long startedElapsedMs;
    private JSONObject result;

    NativeSdkMonitor(String collectorVersion) {
        this.collectorVersion = collectorVersion;
    }

    void start(Context context) {
        if (diagnostics != null || sessionId != null || result != null) {
            throw new IllegalStateException("Diagnostics monitor already used");
        }
        try {
            diagnostics = new FTDiagnostics(new File(context.getNoBackupFilesDir(),
                    "ft-diagnostics/perf-main"), new FTDiagnosticsConfig());
            sessionId = diagnostics.start();
            startedElapsedMs = SystemClock.elapsedRealtime();
        } catch (Exception e) {
            error = "collector_start_failed";
            close();
        }
    }

    JSONObject snapshot() throws Exception {
        return new JSONObject().put("elapsed_realtime_ms", SystemClock.elapsedRealtime())
                .put("summary", sessionId == null || diagnostics == null ? JSONObject.NULL : diagnostics.status());
    }

    boolean isActive() {
        return diagnostics != null && sessionId != null;
    }

    JSONObject finish(String runId, File runDirectory) throws Exception {
        if (result != null) return result;
        JSONObject value = new JSONObject().put("schema_version", 1)
                .put("run_id", runId).put("collector_version", collectorVersion)
                .put("scope", "sdk_transport_body_bytes_caller_process")
                .put("summary", JSONObject.NULL).put("duration_ms", JSONObject.NULL);
        // Shutdown may interrupt the runner; diagnostic queue cleanup still needs to join.
        boolean interrupted = Thread.interrupted();
        try {
            if (diagnostics != null && sessionId != null) {
                long endedElapsedMs = SystemClock.elapsedRealtime();
                value.put("summary", diagnostics.stop());
                value.put("duration_ms", endedElapsedMs - startedElapsedMs);
                diagnostics.exportSession(sessionId, new File(runDirectory, "sdk-diagnostics"));
            }
        } catch (Exception e) {
            error = "collector_stop_or_export_failed";
        } finally {
            close();
            if (interrupted) Thread.currentThread().interrupt();
        }
        value.put("error", error == null ? JSONObject.NULL : error);
        File temporary = new File(runDirectory, "sdk_diagnostics.json.tmp");
        try (FileOutputStream output = new FileOutputStream(temporary)) {
            output.write(value.toString().getBytes(StandardCharsets.UTF_8));
        }
        if (!temporary.renameTo(new File(runDirectory, "sdk_diagnostics.json"))) {
            throw new IllegalStateException("Diagnostics artifact rename failed");
        }
        result = value;
        return value;
    }

    private void close() {
        if (diagnostics == null) return;
        try { diagnostics.close(); }
        catch (Exception e) { error = "collector_close_failed"; }
        diagnostics = null;
    }
}
