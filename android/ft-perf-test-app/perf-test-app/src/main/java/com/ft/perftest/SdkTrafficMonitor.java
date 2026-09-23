package com.ft.perftest;

import android.content.Context;
import android.os.SystemClock;

import com.ft.sdk.diagnostics.FTDiagnostics;
import com.ft.sdk.diagnostics.FTDiagnosticsConfig;

import org.json.JSONObject;

import java.io.File;

/** Worker-thread diagnostics lifecycle. Never flushes or deletes business SDK data. */
final class SdkTrafficMonitor {
    private FTDiagnostics diagnostics;
    private String sessionId;
    private String error;
    private long startedElapsedMs;
    private JSONObject result;

    void start(Context context) {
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

    JSONObject finish(RunStore store) throws Exception {
        if (result != null) return result;
        JSONObject value = new JSONObject().put("schema_version", 1)
                .put("run_id", store.getRunId()).put("collector_version", BuildConfig.DIAGNOSTICS_VERSION)
                .put("scope", "sdk_transport_body_bytes_caller_process")
                .put("summary", JSONObject.NULL).put("duration_ms", JSONObject.NULL);
        // Shutdown may interrupt the runner; diagnostic queue cleanup still needs to join.
        boolean interrupted = Thread.interrupted();
        try {
            if (diagnostics != null && sessionId != null) {
                long endedElapsedMs = SystemClock.elapsedRealtime();
                value.put("summary", diagnostics.stop());
                value.put("duration_ms", endedElapsedMs - startedElapsedMs);
                diagnostics.exportSession(sessionId, new File(store.getRunDir(), "sdk-diagnostics"));
            }
        } catch (Exception e) {
            error = "collector_stop_or_export_failed";
        } finally {
            close();
            if (interrupted) Thread.currentThread().interrupt();
        }
        value.put("error", error == null ? JSONObject.NULL : error);
        store.writeJson("sdk_diagnostics.json", value);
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
