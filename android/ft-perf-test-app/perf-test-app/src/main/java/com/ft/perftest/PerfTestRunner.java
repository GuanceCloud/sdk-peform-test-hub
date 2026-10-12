package com.ft.perftest;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.SystemClock;
import android.util.Log;

import com.ft.sdk.DeviceMetricsMonitorType;
import com.ft.sdk.ErrorMonitorType;
import com.ft.sdk.FTLoggerConfig;
import com.ft.sdk.FTLogger;
import com.ft.sdk.garble.bean.ResourceParams;
import com.ft.sdk.garble.bean.NetStatusBean;
import com.ft.sdk.FTRUMConfig;
import com.ft.sdk.FTRUMGlobalManager;
import com.ft.sdk.FTSDKConfig;
import com.ft.sdk.FTSdk;
import com.ft.sdk.FTTraceConfig;
import com.ft.sdk.FTTraceManager;
import com.ft.sdk.TraceType;
import com.ft.sdk.garble.bean.AppState;
import com.ft.sdk.garble.bean.ErrorType;
import com.ft.sdk.garble.utils.LogUtils;

import okhttp3.OkHttpClient;
import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.Dispatcher;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.ResponseBody;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

class PerfTestRunner {
    private static final String PERF_RUN_VIEW = "FTPerfTestRun";
    private static final String TAG = "FTPerfTest";
    private static final int HTTP_TIMEOUT_SECONDS = 10;

    enum Mode {
        ALL,
        COMPATIBILITY,
        RECOVERY,
        COMPARE,
        SINGLE,
        STRESS
    }

    interface Listener {
        void onRunStarted(String runId, File runDir);

        void onProgress(String message);

        void onBrowsingStep(BrowsingWorkload.Step step, Bitmap image, LoadScheduler.Completion complete);

        void onRunFinished(String runId, File runDir, JSONObject summary);

        void onRunFailed(String message, Throwable throwable);
    }

    private final Context appContext;
    private final PerfConfig config;
    private final Listener listener;
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final AtomicBoolean stopRequested = new AtomicBoolean(false);
    private Future<?> currentRun;
    private volatile OkHttpClient baselineHttpClient;
    private volatile OkHttpClient sdkHttpClient;
    private PerfScenarioPlan.Case activeCase;
    private SdkTrafficMonitor sdkTraffic;
    private boolean sdkDeliveryPending;
    private boolean priorDeliveryBlocked;
    private boolean recovering;
    private static final AtomicInteger PROCESS_RUNS = new AtomicInteger();
    private final String processLaunchId = java.util.UUID.randomUUID().toString();
    private JSONObject processBoundary;
    private JSONObject uploadCompletion;
    private volatile RunStore lastStore;
    private volatile String recoveryAttempt;
    private volatile boolean recoveryRunning;
    private final java.util.Set<String> imageBodyHashes = java.util.Collections.synchronizedSet(new java.util.HashSet<>());
    private final java.util.Set<String> imagePixelHashes = java.util.Collections.synchronizedSet(new java.util.HashSet<>());

    PerfTestRunner(Context context, PerfConfig config, Listener listener) {
        this.appContext = context.getApplicationContext();
        this.config = config;
        this.listener = listener;
    }

    boolean isRunning() {
        return currentRun != null && !currentRun.isDone();
    }

    boolean isRecoveringUploads() {
        return recoveryRunning;
    }

    void start(Mode mode) {
        if (isRunning()) {
            return;
        }
        stopRequested.set(false);
        currentRun = executor.submit(() -> run(mode));
    }

    void stop() {
        stopRequested.set(true);
        if (baselineHttpClient != null) baselineHttpClient.dispatcher().cancelAll();
        if (sdkHttpClient != null) sdkHttpClient.dispatcher().cancelAll();
    }

    void shutdown() {
        stop();
        executor.shutdownNow();
    }

    private final WorkloadHTTPMetrics workloadHTTPMetrics = new WorkloadHTTPMetrics();

    private void run(Mode mode) {
        RunStore store = null;
        ResourceSampler resourceSampler = null;
        sdkDeliveryPending = false;
        recovering = mode == Mode.RECOVERY;
        priorDeliveryBlocked = false;
        uploadCompletion = null;
        long startMs = System.currentTimeMillis();
        int compatibilityTotal = 0;
        int compatibilityPassed = 0;
        int compatibilityFailed = 0;
        int compatibilityUnsupported = 0;
        int compatibilitySkipped = 0;
        int stressScenarios = 0;
        int stressGenerated = 0;
        try {
            String runId = newRunId();
            if (!PerfConfig.isBlank(config.launchId)) {
                if (!config.launchId.matches("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")) throw new IllegalArgumentException("Invalid launch_id");
                runId = config.launchId;
            }
            store = new RunStore(appContext, runId);
            lastStore = store;
            if (mode == Mode.ALL || mode == Mode.STRESS || mode == Mode.COMPARE) {
                throw new IllegalStateException("Use the host --mode compare workflow for fresh-process paired rounds");
            }
            try {
                if (!recovering) RunStore.requireNoPendingSdkDelivery(appContext, config);
            } catch (IOException pending) {
                priorDeliveryBlocked = true;
                throw pending;
            }
            if (PROCESS_RUNS.incrementAndGet() != 1 || FTSdk.get() != null) {
                throw new IllegalStateException("An SDK instance is still active; its previous-round delivery cannot be verified");
            }
            processBoundary = recovering ? store.beginRecovery(appContext, config)
                    : store.beginRound(appContext, processLaunchId, config);
            listener.onRunStarted(runId, store.getRunDir());
            writeRunStart(store, mode, startMs);

            LogUtils.registerInnerLogCacheToFile(store.innerLogFile());
            resourceSampler = new ResourceSampler(appContext, store, startMs, workloadHTTPMetrics);
            resourceSampler.start();

            sdkTraffic = new SdkTrafficMonitor();
            sdkTraffic.start(appContext);
            listener.onProgress(sdkTraffic.isActive() ? "SDK traffic diagnostics enabled (HTTP body bytes)"
                    : "SDK traffic diagnostics unavailable; see sdk_diagnostics.json");

            if (recovering) installSdk(store);

            if (mode == Mode.ALL || mode == Mode.COMPATIBILITY) {
                resourceSampler.setScenario("compatibility");
                listener.onProgress("Running compatibility cases");
                int[] counts = runCompatibility(store);
                compatibilityTotal = counts[0];
                compatibilityPassed = counts[1];
                compatibilityFailed = counts[2];
                compatibilityUnsupported = counts[3];
                compatibilitySkipped = counts[4];
            }

            if (!stopRequested.get() && (mode == Mode.ALL || mode == Mode.STRESS || mode == Mode.COMPARE || mode == Mode.SINGLE)) {
                listener.onProgress("Running stress scenarios");
                int[] stress = runStress(store, resourceSampler, mode);
                stressScenarios = stress[0];
                stressGenerated = stress[1];
            }

            resourceSampler.setPhase("drain");
            JSONObject drainTrafficStart = sdkTraffic.snapshot();
            listener.onProgress("Workload ended; observing SDK queues (up to " + config.uploadHardSeconds + " seconds)");
            uploadCompletion = sdkDeliveryPending ? UploadDrain.drain(config, sdkTraffic, store)
                    : new JSONObject().put("version", 4).put("run_id", store.getRunId())
                        .put("policy", "progress_aware_queue_drain_v1")
                        .put("drain_policy", NativeUploadDrain.policy(config.uploadSoftSeconds,
                                config.uploadStepSeconds, config.uploadHardSeconds,
                                config.uploadSampleSeconds, config.uploadEmptySamples))
                        .put("status", "not_required")
                        .put("sdk_storage_retained", true).put("safe_to_clear_sdk_storage", false)
                        .put("next_round_blocked", false).put("reason", "SDK was not initialized for this baseline");
            if (activeCase != null) {
                JSONObject drain = stressEvent(store.getRunId(), activeCase.scenario, "drain_complete",
                        "scenario.upload_drain.completed", 0);
                drain.put("measurement_phase", "drain");
                drain.put("sdk_traffic_window", new JSONObject().put("start", drainTrafficStart)
                        .put("end", sdkTraffic.snapshot()));
                drain.put("upload_status", uploadCompletion.optString("status"));
                store.appendJsonLine("stress.jsonl", drain);
            }
            activeCase = null;
            store.finishRound(appContext, sdkDeliveryPending, uploadCompletion);
            resourceSampler.setScenario("finishing");
            long endMs = System.currentTimeMillis();
            JSONObject resourceSummary = resourceSampler.stopAndBuildSummary();
            store.writeJson("resource_summary.json", resourceSummary);
            JSONObject summary = new JSONObject();
            summary.put("run_id", store.getRunId());
            summary.put("status", stopRequested.get() ? "stopped" : uploadsSettled() ? "completed" : "upload_pending");
            summary.put("workload_status", stopRequested.get() ? "stopped" : "completed");
            addDeliveryBoundary(summary);
            summary.put("start_time_ms", startMs);
            summary.put("end_time_ms", endMs);
            summary.put("duration_ms", endMs - startMs);
            summary.put("compatibility_total", compatibilityTotal);
            summary.put("compatibility_passed", compatibilityPassed);
            summary.put("compatibility_failed", compatibilityFailed);
            summary.put("compatibility_unsupported", compatibilityUnsupported);
            summary.put("compatibility_skipped", compatibilitySkipped);
            summary.put("stress_scenarios", stressScenarios);
            summary.put("stress_generated_count", stressGenerated);
            summary.put("resource_summary", resourceSummary);
            summary.put("sdk_diagnostics", sdkTraffic.finish(store));
            summary.put("result_files", store.fileList());
            store.writeJson("summary.json", summary);
            listener.onRunFinished(store.getRunId(), store.getRunDir(), summary);
        } catch (Throwable throwable) {
            if (resourceSampler != null) {
                resourceSampler.stopAndBuildSummary();
            }
            if (store != null) {
                try {
                    if (sdkTraffic != null) sdkTraffic.finish(store);
                    JSONObject failure = new JSONObject().put("run_id", store.getRunId()).put("status", "failed")
                            .put("workload_status", "failed").put("execution_started", !priorDeliveryBlocked)
                            .put("reason", priorDeliveryBlocked
                                    ? "Previous SDK round has unconfirmed delivery; new run was blocked before execution"
                                    : "Execution failed; inspect app diagnostics");
                    addDeliveryBoundary(failure);
                    store.writeJson("summary.json", failure);
                } catch (Exception ignored) { }
            }
            String runId = store == null ? "" : store.getRunId();
            listener.onRunFailed("Run failed " + runId + ": " + throwable.getMessage(), throwable);
        } finally {
            sdkTraffic = null;
        }
    }

    private boolean uploadsSettled() {
        return uploadCompletion != null && ("queue_empty".equals(uploadCompletion.optString("status"))
                || "not_required".equals(uploadCompletion.optString("status")));
    }

    void pollUploadRecovery() {
        RunStore original = lastStore;
        if (original == null || isRunning() || recoveryRunning) return;
        File requestFile = new File(original.getRunDir(), "upload-recovery-request.json");
        if (!requestFile.isFile()) return;
        try {
            JSONObject request = RunStore.readState(requestFile);
            String attempt = request.getString("attempt_id");
            if (!attempt.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,127}") || attempt.equals(recoveryAttempt)
                    || !original.getRunId().equals(request.getString("run_id"))) return;
            recoveryAttempt = attempt; recoveryRunning = true;
            executor.submit(() -> recoverUploadAttempt(original, request, attempt));
        } catch (Exception ignored) { }
    }

    private void recoverUploadAttempt(RunStore original, JSONObject request, String attempt) {
        JSONObject evidence = new JSONObject();
        try {
            JSONObject run = RunStore.readState(new File(original.getRunDir(), "run.json"));
            JSONObject summary = RunStore.readState(new File(original.getRunDir(), "summary.json"));
            JSONObject oldConfig = run.getJSONObject("config");
            if (!original.getRunId().equals(run.getString("run_id")) || !"completed".equals(summary.optString("workload_status"))
                    || !summary.optJSONObject("upload_completion").optBoolean("next_round_blocked")
                    || !FTSdk.AGENT_VERSION.equals(run.optString("sdk_version"))
                    || !buildIdentity().equals(run.optString("build_identity"))
                    || oldConfig.optBoolean("enable_log") != config.enableLog
                    || oldConfig.optBoolean("enable_rum") != config.enableRum
                    || oldConfig.optBoolean("enable_trace") != config.enableTrace
                    || oldConfig.optBoolean("enable_session_replay") != config.enableSessionReplay
                    || oldConfig.optBoolean("dataway_url_present") != !PerfConfig.isBlank(config.datawayUrl)
                    || oldConfig.optBoolean("datakit_url_present") != !PerfConfig.isBlank(config.datakitUrl))
                throw new IllegalStateException("Original uploader identity or configuration mismatch");
            JSONObject requested = request.getJSONObject("upload_drain");
            JSONObject policy = NativeUploadDrain.policy(requested.getInt("soft_seconds"), requested.getInt("step_seconds"),
                    requested.getInt("hard_seconds"), requested.getInt("sample_seconds"), requested.getInt("empty_samples"));
            SdkTrafficMonitor monitor = new SdkTrafficMonitor();
            monitor.start(appContext);
            if (!monitor.isActive()) throw new IllegalStateException("Recovery diagnostics unavailable");
            JSONObject boundary = NativeUploadDrain.drain(config.enableSessionReplay, config.enableRum, monitor::snapshot,
                    original.getRunId(), sample -> {
                        sample.put("attempt_id", attempt);
                        original.appendJsonLine("upload-recovery-drain.jsonl", sample);
                    }, policy);
            File directory = new File(original.getRunDir(), "upload-recovery/" + attempt);
            if (!directory.exists() && !directory.mkdirs()) throw new IllegalStateException("Recovery evidence unavailable");
            monitor.finishTo(original.getRunId(), directory);
            evidence.put("version", 1).put("run_id", original.getRunId()).put("attempt_id", attempt)
                    .put("status", "queue_empty".equals(boundary.optString("status")) ? "completed" : "pending")
                    .put("process_mode", "same_process").put("identity_verified", true)
                    .put("config_verified", true).put("storage_owner_verified", true)
                    .put("upload_completion", boundary);
            if ("completed".equals(evidence.optString("status"))) original.finishRound(appContext, true, boundary);
        } catch (Exception error) {
            try { evidence.put("version", 1).put("run_id", original.getRunId()).put("attempt_id", attempt)
                    .put("status", "failed").put("reason", error.getClass().getSimpleName()); } catch (Exception ignored) { }
        } finally {
            try { original.appendJsonLine("upload-recovery.jsonl", evidence); } catch (Exception ignored) { }
            recoveryRunning = false;
        }
    }

    private void addDeliveryBoundary(JSONObject summary) throws JSONException {
        if (processBoundary != null && "forced_preserved_process_v1".equals(processBoundary.optString("policy"))) {
            summary.put("carryover_warning", "Previous SDK uploads may affect this run; excluded from isolated overhead and acceptance");
        }
        summary.put("measurement_status", "exploratory");
        summary.put("delivery_status", sdkDeliveryPending
                ? (NativeUploadDrain.deliveryConfirmed(uploadCompletion) ? "confirmed" : uploadsSettled() ? "unknown" : "pending")
                : "not_required");
        summary.put("verdict", sdkDeliveryPending || summary.has("carryover_warning") ? "inconclusive" : "not_applicable");
        summary.put("sdk_storage_retained", true);
        summary.put("upload_settled", uploadsSettled());
        summary.put("upload_completion", uploadCompletion != null ? uploadCompletion : new JSONObject()
                .put("version", 3).put("run_id", summary.getString("run_id"))
                .put("status", "unverified").put("next_round_blocked", true)
                .put("reason", "Run failed before queue settlement; preserve uploader and storage"));
    }

    private Object buildIdentity() {
        try (java.io.InputStream input = new java.io.FileInputStream(appContext.getApplicationInfo().sourceDir)) {
            java.security.MessageDigest digest = java.security.MessageDigest.getInstance("SHA-256");
            byte[] bytes = new byte[65536]; int read;
            while ((read = input.read(bytes)) != -1) digest.update(bytes, 0, read);
            StringBuilder hash = new StringBuilder();
            for (byte b : digest.digest()) hash.append(String.format(Locale.US, "%02x", b & 255));
            return "sha256:" + hash;
        } catch (Exception e) { return JSONObject.NULL; }
    }

    private void writeRunStart(RunStore store, Mode mode, long startMs) throws Exception {
        JSONObject run = new JSONObject();
        run.put("run_id", store.getRunId());
        run.put("schema_version", 3);
        run.put("build_identity", buildIdentity());
        run.put("build_type", BuildConfig.DEBUG ? "debug" : "release");
        run.put("platform", "android");
        run.put("native_platform", "android");
        run.put("measurement_contract", new JSONObject()
                .put("version", 1).put("collector_version", "android-p0-v2")
                .put("diagnostics_activation", "baseline_and_sdk_on")
                .put("frame_observation", "Choreographer_callback")
                .put("cpu_total_denominator", "cpu_core_count")
                .put("resource_phase", "measured").put("resource_aggregation", "duration_weighted")
                .put("scheduler", LoadScheduler.IDENTITY)
                .put("sample_unit", "producer_iteration_attempt")
                .put("event_count_scope", "generated_calls_not_delivery")
                .put("throughput_window", "measured_including_inflight_completion")
                .put("warmup_seconds", config.warmupSeconds).put("drain_seconds", config.uploadHardSeconds)
                .put("workload_revision", "android-native-async-v2").put("max_inflight_samples", 256)
                .put("http_fixture", config.httpWorkloadId));
        run.put("http_workload_id", config.httpWorkloadId);
        run.put("workload_definition", new JSONObject()
                .put("schema_version", 1).put("implementation_id", "android-native-async-v2")
                .put("sample_unit", "producer_iteration_attempt")
                .put("target_rate_scope", "total_across_producers")
                .put("scheduler", LoadScheduler.IDENTITY)
                .put("producer_threads", config.threadCount).put("max_inflight_samples", 256)
                .put("http_fixture_id", config.httpWorkloadId).put("http_method", "GET")
                .put("http_request_body_bytes", 0).put("http_timeout_ms", HTTP_TIMEOUT_SECONDS * 1000)
                .put("http_response_body_policy", "drain_and_count")
                .put("sdk_error_index_modulus", 50)
                .put("log_operation", "android_logcat_auto_capture_when_sdk_on")
                .put("action_operation", "manual_rum_action_when_sdk_on")
                .put("resource_operation", "okhttp_auto_resource_when_sdk_on")
                .put("error_operation", "manual_rum_error_after_http_completion_when_index_multiple_of_50")
                .put("phase_policy", "separate_warmup_and_measured"));
        if (config.browsing()) {
            boolean medium = "sdk_medium".equals(config.scenario)
                    || "baseline".equals(config.scenario) && config.baselineRatePerSecond == config.mediumRatePerSecond;
            BrowsingWorkload plan = new BrowsingWorkload(config.durationSeconds, medium, config.mediumRatePerSecond, config.mixedErrors());
            JSONObject contract = run.getJSONObject("measurement_contract");
            contract.put("scheduler", BrowsingWorkload.SCHEDULER).put("sample_unit", "planned_business_step")
                    .put("workload_revision", plan.identity());
            run.put("workload_definition", new JSONObject().put("schema_version", 1)
                    .put("implementation_id", plan.identity()).put("tier", medium ? "medium" : "light")
                    .put("sample_unit", "planned_business_step").put("scheduler", BrowsingWorkload.SCHEDULER)
                    .put("cycle_seconds", 60).put("producer_threads", config.threadCount).put("max_inflight_samples", 256)
                    .put("target_rate_scope", medium ? "total_mixed_samples_across_producers" : "fixed_script_budget")
                    .put("planned_sample_count", plan.size()).put("planned_duration_ms", config.durationSeconds * 1000L)
                    .put("http_fixture_id", config.httpWorkloadId).put("http_response_body_bytes", BrowsingWorkload.RESPONSE_BYTES)
                    .put("image_response_body_bytes", BrowsingWorkload.IMAGE_BYTES)
                    .put("http_request_body_bytes", 0).put("http_method", "GET")
                    .put("http_timeout_ms", HTTP_TIMEOUT_SECONDS * 1000).put("http_response_body_policy", "read_validate_decode_and_display_images")
                    .put("log_payload_bytes", BrowsingWorkload.LOG_BYTES).put("sdk_error_index_modulus", config.mixedErrors() && medium ? 100 : JSONObject.NULL)
                    .put("input_plan_id", config.mixedErrors() ? "native-browsing-v5" : "native-browsing-v4")
                    .put("error_operation", config.mixedErrors() ? "replace_synthetic_action_every_100_samples_preserve_business_actions" : "no_synthetic_errors")
                    .put("image_dimensions", "128x64").put("image_format", "PNG")
                    .put("image_content_policy", "paired_identity_phase_cycle_variant_unique_pixels_v1")
                    .put("image_cache_policy", "no_store_no_http_client_cache")
                    .put("ui_policy", "same_60_second_browsing_script_at_both_loads")
                    .put("log_operation", "android_logcat_auto_capture_when_sdk_on")
                    .put("action_operation", medium ? "business_and_synthetic_actions_when_sdk_on" : "business_actions_when_sdk_on")
                    .put("resource_operation", "okhttp_auto_resource_when_sdk_on")
                    .put("phase_policy", "separate_warmup_and_measured"));
        }
        run.put("cache_isolation", "preserved");
        run.put("purpose", recovering ? "storage_recovery" : "measurement");
        run.put("matrix_case_id", config.matrixCaseId);
        run.put("baseline_run_id", config.baselineRunId);
        run.put("replay_control_run_id", config.replayControlRunId);
        run.put("process_boundary", processBoundary);
        run.put("isolation_evidence", new JSONObject().put("version", 1).put("launch_id", processLaunchId)
                .put("process_id", android.os.Process.myPid())
                .put("sdk_initialized_before_run", false).put("performance_runs_in_process", PROCESS_RUNS.get()));
        run.put("requested_config", new JSONObject().put("measurement", new JSONObject().put("sample_interval_ms", 1000)));
        run.put("comparison_eligibility", new JSONObject().put("eligible", false)
                .put("reason", mode == Mode.SINGLE
                        ? "Pairing requires a linked same-load baseline; preserved caches never establish strict overhead acceptance"
                        : "Functional or sequential scenarios do not establish an isolated SDK overhead comparison"));
        run.put("mode", mode.name().toLowerCase(Locale.US));
        run.put("package", appContext.getPackageName());
        run.put("app_version", "0.1.0");
        run.put("sdk_version", FTSdk.AGENT_VERSION);
        run.put("native_version", FTSdk.NATIVE_VERSION);
        run.put("session_replay_version", FTSdk.SESSION_REPLAY_VERSION);
        run.put("plugin_version", BuildConfig.PLUGIN_VERSION);
        run.put("diagnostics_version", BuildConfig.DIAGNOSTICS_VERSION);
        run.put("sdk_traffic_collection", "enabled; completion-attributed HTTP bodies; caller process; includes collector overhead");
        run.put("start_time_ms", startMs);
        JSONObject device = DeviceSnapshot.collect(appContext);
        if (config.targetSimulator != null) {
            device.put("simulator", config.targetSimulator);
            device.put("simulator_evidence", "host_adb_ro.kernel.qemu");
        }
        run.put("device", device);
        run.put("environment", DeviceSnapshot.environment(appContext));
        run.put("config", config.toJson());
        store.writeJson("run.json", run);
    }

    private void requireRum() throws SkippedCaseException, JSONException {
        if (!config.enableRum) throw new SkippedCaseException("RUM is disabled for this run", details("enable_rum", false));
    }

    private int[] runCompatibility(RunStore store) throws IOException {
        CompatibilityCounters counters = new CompatibilityCounters();
        runCase(store, counters, "compat.sdk.install", "SDK base install", () -> {
            installSdk(store);
            return details("sdk_version", FTSdk.AGENT_VERSION);
        });
        runCase(store, counters, "compat.log.api", "Log public API", () -> {
            ensureSdk(store);
            if (!config.enableLog) {
                throw new SkippedCaseException("Log is disabled for this run", details("enable_log", false));
            }
            FTLogger.getInstance().logBackground("Synthetic compatibility event", "info", tags("case_id", "compat.log.api"));
            return details("generated", 1);
        });
        runCase(store, counters, "compat.rum.view", "RUM View write", () -> {
            ensureSdk(store);
            requireRum();
            HashMap<String, Object> viewTags = tags("case_id", "compat.rum.view");
            viewTags.put("run_id", store.getRunId());
            FTRUMGlobalManager.get().startView("PerfCompatibilityView", viewTags);
            FTRUMGlobalManager.get().stopView(tags("case_id", "compat.rum.view"));
            startPerfRunView(store, "compat.rum.view.restore");
            return details("generated", 1);
        });
        runCase(store, counters, "compat.rum.action", "RUM Action write", () -> {
            ensureSdk(store);
            requireRum();
            FTRUMGlobalManager.get().addAction("PerfCompatibilityAction", "tap", tags("case_id", "compat.rum.action"));
            return details("generated", 1);
        });
        runCase(store, counters, "compat.rum.resource.api", "RUM Resource public API", () -> {
            ensureSdk(store); requireRum();
            String key = store.getRunId() + "-resource-api";
            ResourceParams params = new ResourceParams();
            params.url = "https://fixture.invalid/perf-api-probe";
            params.resourceMethod = "GET"; params.resourceStatus = 200;
            params.responseContentLength = 9; params.responseBody = "synthetic";
            FTRUMGlobalManager.get().startResource(key);
            FTRUMGlobalManager.get().addResource(key, params, new NetStatusBean());
            FTRUMGlobalManager.get().stopResource(key);
            JSONObject observed = details("synthetic_resource", true);
            return observed.put("network_request_sent", false);
        });
        runCase(store, counters, "compat.rum.resource", "RUM Resource write", () -> {
            ensureSdk(store);
            if (!config.enableRum) {
                throw new SkippedCaseException("RUM is disabled for this run", details("enable_rum", false));
            }
            HttpResult result = performHttpRequest("compat-resource", true);
            JSONObject details = details("generated", 1);
            details.put("status_code", result.statusCode);
            details.put("duration_ms", result.durationMs);
            details.put("response_bytes", result.responseBytes);
            return details;
        });
        runCase(store, counters, "compat.rum.error", "RUM Error write", () -> {
            ensureSdk(store);
            requireRum();
            FTRUMGlobalManager.get().addError("PerfCompatibilityError", "Synthetic non-crash error", ErrorType.JAVA, AppState.RUN, tags("case_id", "compat.rum.error"));
            return details("generated", 1);
        });
        runCase(store, counters, "compat.trace.header", "Trace header generation", () -> {
            ensureSdk(store);
            if (!config.enableTrace) throw new SkippedCaseException("Trace is disabled for this run", details("enable_trace", false));
            HashMap<String, String> headers = FTTraceManager.get().getTraceHeader("https://fixture.invalid/perf-api-probe");
            if (headers == null || headers.isEmpty()) throw new IllegalStateException("Enabled Trace API returned no headers");
            JSONObject json = details("header_count", headers.size());

            return json;
        });
        runCase(store, counters, "compat.session_replay.module", "Session Replay module presence", () -> {
            JSONObject details = new JSONObject();
            details.put("core", classAvailable("com.ft.sdk.sessionreplay.FTSessionReplayConfig"));
            details.put("material", classAvailable("com.ft.sdk.sessionreplay.material.MaterialExtensionSupport"));
            details.put("compose", classAvailable("com.ft.sdk.sessionreplay.compose.ComposeExtensionSupport"));
            if (!details.optBoolean("core")) {
                throw new UnsupportedCaseException("Session Replay core module is not on runtime classpath", details);
            }
            return details;
        });
        runCase(store, counters, "compat.webview.system", "System WebView availability", () -> {
            JSONObject device = DeviceSnapshot.collect(appContext);
            String webView = device.optString("webview_version", "");
            if (PerfConfig.isBlank(webView)) {
                throw new UnsupportedCaseException("System WebView package not available", details("webview_version", webView));
            }
            return details("webview_version", webView);
        });
        runCase(store, counters, "compat.webview.tbs", "TBS WebView dependency presence", () -> {
            if (!classAvailable("com.tencent.smtt.sdk.WebView")) {
                throw new UnsupportedCaseException("TBS WebView dependency is absent", details("dependency", "com.tencent.smtt.sdk.WebView"));
            }
            return details("dependency", "com.tencent.smtt.sdk.WebView");
        });
        runCase(store, counters, "compat.webview.dc", "DC WebView dependency presence", () -> {
            if (!classAvailable("io.dcloud.common.adapter.ui.webview.DCWebView")) {
                throw new UnsupportedCaseException("DC WebView dependency is absent", details("dependency", "io.dcloud.common.adapter.ui.webview.DCWebView"));
            }
            return details("dependency", "io.dcloud.common.adapter.ui.webview.DCWebView");
        });
        runCase(store, counters, "compat.device.metrics", "Device metric snapshot", () -> DeviceSnapshot.collect(appContext));
        runCase(store, counters, "compat.destructive.defaults", "Crash/ANR destructive trigger default", () -> {
            JSONObject json = new JSONObject();
            json.put("crash_trigger", config.allowDestructive ? "allowed" : "skipped");
            json.put("anr_trigger", config.allowDestructive ? "allowed" : "skipped");
            if (!config.allowDestructive) {
                throw new SkippedCaseException("Destructive Crash/ANR trigger is disabled by default", json);
            }
            return json;
        });
        return counters.toArray();
    }

    private int[] runStress(RunStore store, ResourceSampler resourceSampler, Mode mode) throws Exception {
        int scenarios = 0;
        int generated = 0;
        String selection = mode == Mode.COMPARE ? "compare" : mode == Mode.ALL ? "all" : mode == Mode.STRESS ? "stress" : config.scenario.toLowerCase(Locale.US);
        List<PerfScenarioPlan.Case> plan = PerfScenarioPlan.create(selection, config.lightRatePerSecond,
                config.mediumRatePerSecond, config.baselineRatePerSecond, config.repetitions);
        boolean installed = false;
        for (PerfScenarioPlan.Case testCase : plan) {
            if (stopRequested.get()) break;
            if (mode == Mode.COMPARE && scenarios > 0) {
                resourceSampler.setPhase("cooldown");
                long until = SystemClock.elapsedRealtime() + config.cooldownSeconds * 1000L;
                while (!stopRequested.get() && SystemClock.elapsedRealtime() < until) Thread.sleep(100);
                if (stopRequested.get()) break;
            }
            activeCase = testCase;
            if (testCase.usesSdk() && !installed) { installSdk(store); installed = true; }
            generated += runScenario(store, resourceSampler, testCase.scenario, testCase.usesSdk(), testCase.rate, config.threadCount);
            scenarios++;
        }
        // Keep the final measured case identity until its upload boundary is exported.
        return new int[]{scenarios, generated};
    }

    private int runScenario(RunStore store, ResourceSampler resourceSampler, String scenario, boolean useSdk, int ratePerSecond, int threadCount) throws Exception {
        resourceSampler.setScenario(activeCase != null ? activeCase.id : scenario);
        if (useSdk) startPerfRunView(store, "stress." + scenario);
        if (config.warmupSeconds > 0) {
            runScenarioPhase(store, resourceSampler, scenario, useSdk, ratePerSecond, threadCount, "warmup", config.warmupSeconds);
        }
        if (stopRequested.get()) return 0;
        return runScenarioPhase(store, resourceSampler, scenario, useSdk, ratePerSecond, threadCount, "measured", config.durationSeconds);
    }

    private int runScenarioPhase(RunStore store, ResourceSampler resourceSampler, String scenario, boolean useSdk,
                                 int ratePerSecond, int threadCount, String measurementPhase, int seconds) throws Exception {
        if (config.browsing()) return runBrowsingPhase(store, resourceSampler, scenario, useSdk,
                ratePerSecond, threadCount, measurementPhase, seconds);
        resourceSampler.setPhase(measurementPhase);
        listener.onProgress("Scenario " + scenario + " started");
        JSONObject start = stressEvent(store.getRunId(), scenario, "start", "scenario.started", 1);
        start.put("measurement_phase", measurementPhase);
        start.put("tags", scenarioTags(ratePerSecond, threadCount));
        store.appendJsonLine("stress.jsonl", start);

        JSONObject trafficStart = sdkTraffic.snapshot();
        long started = SystemClock.elapsedRealtime();
        AtomicInteger generated = new AtomicInteger();
        AtomicInteger errors = new AtomicInteger();
        AtomicInteger logGenerated = new AtomicInteger();
        AtomicInteger rumActionGenerated = new AtomicInteger();
        AtomicInteger rumResourceGenerated = new AtomicInteger();
        AtomicInteger rumErrorGenerated = new AtomicInteger();
        AtomicLong lastSample = new AtomicLong(started);
        DurationStats sampleDuration = new DurationStats();
        DurationStats sdkDuration = new DurationStats();
        DurationStats httpDuration = new DurationStats();
        AtomicInteger httpSuccess = new AtomicInteger(), httpFailures = new AtomicInteger();
        AtomicLong httpBytes = new AtomicLong();
        LoadScheduler load = new LoadScheduler(256);
        WorkloadSampleTrace timings = new WorkloadSampleTrace(config.diagnosticSampleTimings, measurementPhase, scenario);
        load.run(seconds, ratePerSecond, threadCount, stopRequested::get, (index, producerIndex, done) -> {
            generated.incrementAndGet();
            long before = System.nanoTime();
            WorkloadSampleTrace.Record timing = timings.begin(index, producerIndex, before);
            ProducedCounters produced = new ProducedCounters();
            LoadScheduler.Completion complete = success -> {
                long sampleEnded = System.nanoTime();
                sampleDuration.add(sampleEnded-before);
                timings.finish(timing, sampleEnded, success);
                logGenerated.addAndGet(produced.logCount);
                rumActionGenerated.addAndGet(produced.rumActionCount);
                rumResourceGenerated.addAndGet(produced.rumResourceCount);
                rumErrorGenerated.addAndGet(produced.rumErrorCount);
                done.done(success);
            };
            try {
                produceStressSample(scenario, producerIndex, index, useSdk, sdkDuration, httpDuration,
                        produced, httpSuccess, httpFailures, httpBytes, errors, complete, timing);
            } catch (Throwable throwable) { errors.incrementAndGet(); complete.done(false); }
        }, () -> maybeWriteStressSample(store, scenario, ratePerSecond, threadCount, generated.get(), errors.get(),
                logGenerated.get(), rumActionGenerated.get(), rumResourceGenerated.get(), rumErrorGenerated.get(),
                lastSample, measurementPhase, load));
        JSONObject trafficEnd = sdkTraffic.snapshot();
        long elapsedMs = Math.max(1, SystemClock.elapsedRealtime() - started);
        resourceSampler.setPhase("drain");
        int count = generated.get();
        JSONObject complete = stressEvent(store.getRunId(), scenario, "measured".equals(measurementPhase) ? "complete" : "warmup_complete", "measured".equals(measurementPhase) ? "scenario.completed" : "scenario.warmup.completed", count);
        complete.put("tags", scenarioTags(ratePerSecond, threadCount));
        complete.put("actual_rate_per_second", count * 1000.0 / elapsedMs);
        complete.put("duration_ms", elapsedMs);
        complete.put("sdk_traffic_window", new JSONObject().put("start", trafficStart).put("end", trafficEnd));
        complete.put("error_count", errors.get());
        complete.put("log_count", logGenerated.get());
        complete.put("rum_action_count", rumActionGenerated.get());
        complete.put("rum_resource_count", rumResourceGenerated.get());
        complete.put("rum_error_count", rumErrorGenerated.get());
        complete.put("measurement_phase", measurementPhase);
        complete.put("measurement_contract_version", 1);
        complete.put("scheduler", LoadScheduler.IDENTITY);
        complete.put("sample_count", count);
        for (java.util.Map.Entry<String, Object> entry : load.snapshot().entrySet()) complete.put(entry.getKey(), entry.getValue());
        complete.put("http_success_count", httpSuccess.get());
        complete.put("http_failure_count", httpFailures.get());
        complete.put("http_response_body_bytes", httpBytes.get());
        complete.put("uploaded_count", JSONObject.NULL);
        complete.put("event_count_scope", "generated_calls_not_delivery");
        sampleDuration.write(complete, "sample_duration", "producer_iteration_including_http");
        sdkDuration.write(complete, "sdk_api_duration", "android_log_and_explicit_rum_calls_excluding_http_callbacks");
        httpDuration.write(complete, "http_duration", "request_execution_through_response_body");
        complete.put("sample_timing_evidence", timings.evidence());
        // Deprecated alias retains its original sample scope.
        sampleDuration.write(complete, "api_call", "producer_iteration_including_http");
        store.appendJsonLine("stress.jsonl", complete);
        timings.write(store);
        listener.onProgress("Scenario " + scenario + " completed, generated=" + count + ", errors=" + errors.get());
        return count;
    }

    private void maybeWriteStressSample(RunStore store, String scenario, int ratePerSecond, int threadCount, int generated, int errors,
                                        int logGenerated, int rumActionGenerated, int rumResourceGenerated, int rumErrorGenerated,
                                        AtomicLong lastSample, String measurementPhase, LoadScheduler load) {
        long now = SystemClock.elapsedRealtime();
        long previous = lastSample.get();
        if (now - previous < 1000 || !lastSample.compareAndSet(previous, now)) {
            return;
        }
        try {
            JSONObject sample = stressEvent(store.getRunId(), scenario, "produce", "scenario.sample.generated", generated);
            sample.put("measurement_phase", measurementPhase);
            for (java.util.Map.Entry<String, Object> entry : load.snapshot().entrySet()) sample.put(entry.getKey(), entry.getValue());
            sample.put("error_count", errors);
            sample.put("log_count", logGenerated);
            sample.put("rum_action_count", rumActionGenerated);
            sample.put("rum_resource_count", rumResourceGenerated);
            sample.put("rum_error_count", rumErrorGenerated);
            sample.put("tags", scenarioTags(ratePerSecond, threadCount));
            store.appendJsonLine("stress.jsonl", sample);
        } catch (Exception ignored) {
        }
    }

    private void produceStressSample(String scenario, int producer, int index, boolean useSdk,
                                     DurationStats sdkDuration, DurationStats httpDuration, ProducedCounters counters,
                                     AtomicInteger httpSuccess, AtomicInteger httpFailures, AtomicLong httpBytes, AtomicInteger errors,
                                     LoadScheduler.Completion done, WorkloadSampleTrace.Record timing) {
        HashMap<String, Object> tags = new HashMap<>();
        tags.put("scenario", scenario); tags.put("producer", String.valueOf(producer)); tags.put("index", String.valueOf(index));
        if (config.enableLog) {
            if (useSdk) {
                long sdkStarted = System.nanoTime();
                try { sdkDuration.record(() -> Log.i(TAG, "perf " + scenario + " log " + index + " producer=" + producer)); }
                finally { if (timing != null) timing.logNs = System.nanoTime()-sdkStarted; }
                counters.logCount = 1;
            } else Log.i(TAG, "perf " + scenario + " log " + index + " producer=" + producer);
        }
        if (!config.enableRum) { done.done(true); return; }
        if (useSdk) {
            long sdkStarted = System.nanoTime();
            try { sdkDuration.record(() -> FTRUMGlobalManager.get().addAction("PerfStressAction", "stress", 0, tags)); }
            finally { if (timing != null) timing.actionNs = System.nanoTime()-sdkStarted; }
            counters.rumActionCount = 1;
        }
        Request request = new Request.Builder().url(config.httpRequestUrl).get()
                .header("x-ft-perf", "true").header("x-ft-perf-request-id", scenario+"-"+producer+"-"+index).build();
        long before = System.nanoTime();
        if (timing != null) timing.httpStartNs = before;
        Call call = httpClient(useSdk).newCall(request);
        // stop() can race creation after cancelAll(); cancel this newly admitted call too.
        if (stopRequested.get()) call.cancel();
        call.enqueue(new Callback() {
            @Override public void onFailure(Call call, IOException error) {
                if (timing != null) timing.callbackNs = System.nanoTime();
                long metricsStarted = System.nanoTime();
                workloadHTTPMetrics.finishCall(call, true);
                long httpEnded = System.nanoTime();
                if (timing != null) { timing.httpMetricsNs = httpEnded-metricsStarted; timing.httpEndNs = httpEnded; }
                httpDuration.add(httpEnded-before); httpFailures.incrementAndGet(); done.done(false);
            }
            @Override public void onResponse(Call call, Response response) {
                if (timing != null) timing.callbackNs = System.nanoTime();
                boolean success = false, observedBody = false;
                try (Response body = response) {
                    httpBytes.addAndGet(drainResponse(body.body()));
                    observedBody = true;
                    success = body.code() >= 200 && body.code() < 400;
                } catch (Throwable failure) { errors.incrementAndGet(); success = false; }
                finally {
                    long metricsStarted = System.nanoTime();
                    if (timing != null) timing.bodyEndNs = metricsStarted;
                    workloadHTTPMetrics.finishCall(call, !observedBody);
                    long httpEnded = System.nanoTime();
                    if (timing != null) { timing.httpMetricsNs = httpEnded-metricsStarted; timing.httpEndNs = httpEnded; }
                    httpDuration.add(httpEnded-before);
                }
                if (success) httpSuccess.incrementAndGet(); else httpFailures.incrementAndGet();
                try {
                    if (useSdk) {
                        counters.rumResourceCount = 1;
                        if (index % 50 == 0) {
                            long sdkStarted = System.nanoTime();
                            if (timing != null) { timing.syntheticError = true; timing.startError(); }
                            try { sdkDuration.record(() -> FTRUMGlobalManager.get().addError("PerfStressError", "Synthetic mixed error", ErrorType.JAVA, AppState.RUN, tags)); }
                            finally { if (timing != null) { timing.errorNs = System.nanoTime()-sdkStarted; timing.endError(); } }
                            counters.rumErrorCount = 1;
                        }
                    }
                } catch (Throwable failure) { errors.incrementAndGet(); success = false; }
                finally { done.done(success); }
            }
        });
        if (stopRequested.get()) call.cancel();
    }

    private int runBrowsingPhase(RunStore store, ResourceSampler sampler, String scenario, boolean useSdk,
                                 int rate, int threads, String phase, int seconds) throws Exception {
        boolean medium = "sdk_medium".equals(scenario) || "baseline".equals(scenario) && rate == config.mediumRatePerSecond;
        BrowsingWorkload plan = new BrowsingWorkload(seconds, medium, config.mediumRatePerSecond, config.mixedErrors());
        sampler.setPhase(phase);
        JSONObject start = stressEvent(store.getRunId(), scenario, "start", "scenario.started", 1);
        start.put("measurement_phase", phase).put("tags", scenarioTags(rate, threads));
        store.appendJsonLine("stress.jsonl", start);
        JSONObject trafficStart = sdkTraffic.snapshot();
        long started = SystemClock.elapsedRealtime();
        AtomicInteger logs = new AtomicInteger(), actions = new AtomicInteger(), views = new AtomicInteger();
        AtomicInteger inputErrors = new AtomicInteger();
        AtomicInteger scrolls = new AtomicInteger(), images = new AtomicInteger(), httpSuccess = new AtomicInteger();
        AtomicInteger httpFailures = new AtomicInteger(), errors = new AtomicInteger(), businessActions = new AtomicInteger();
        AtomicLong httpBytes = new AtomicLong(), lastSample = new AtomicLong(started);
        DurationStats sampleDuration = new DurationStats(), sdkDuration = new DurationStats(), httpDuration = new DurationStats();
        LoadScheduler load = new LoadScheduler(256);
        String imageIdentity = PerfConfig.isBlank(config.baselineRunId) ? store.getRunId() : config.baselineRunId;
        load.runSchedule(seconds, threads, plan, stopRequested::get, (index, producer, done) -> {
            BrowsingWorkload.Step step = plan.step(index - 1);
            long sampleStarted = System.nanoTime();
            LoadScheduler.Completion completed = success -> {
                sampleDuration.add(System.nanoTime() - sampleStarted); done.done(success);
            };
            HashMap<String, Object> properties = tags("workload", plan.identity());
            properties.put("index", index); properties.put("producer", producer); properties.put("phase", phase);
            try {
                if (step.ui()) {
                    if (!applyBrowsingUi(step, null)) { errors.incrementAndGet(); completed.done(false); return; }
                    if (step.has(BrowsingWorkload.SCROLL)) scrolls.incrementAndGet();
                    if (step.businessAction) businessActions.incrementAndGet();
                    if (step.has(BrowsingWorkload.VIEW)) {
                        if (useSdk && config.enableRum)
                            sdkDuration.record(() -> FTRUMGlobalManager.get().startView("Browsing." + step.page, properties));
                        views.incrementAndGet();
                    }
                }
                if (step.has(BrowsingWorkload.LOG)) {
                    String message = BrowsingWorkload.logMessage(index);
                    if (useSdk && config.enableLog) sdkDuration.record(() -> Log.i(TAG, message));
                    else Log.i(TAG, message);
                    logs.incrementAndGet();
                }
                if (step.has(BrowsingWorkload.ACTION)) {
                    // The host prepares identical business data with the SDK disabled.
                    String action = step.businessAction ? "BrowsingClick" : "SyntheticMixedInput";
                    if (useSdk && config.enableRum)
                        sdkDuration.record(() -> FTRUMGlobalManager.get().addAction(action, step.businessAction ? "click" : "stress", 0, properties));
                    actions.incrementAndGet();
                }
                if (step.has(BrowsingWorkload.ERROR)) {
                    String message = "Synthetic mixed error";
                    if (useSdk && config.enableRum)
                        sdkDuration.record(() -> FTRUMGlobalManager.get().addError("PerfStressError", message, ErrorType.JAVA, AppState.RUN, properties));
                    inputErrors.incrementAndGet();
                }
                if (!step.has(BrowsingWorkload.HTTP)) { completed.done(true); return; }
                okhttp3.HttpUrl.Builder url = okhttp3.HttpUrl.get(config.httpRequestUrl).newBuilder();
                if (step.has(BrowsingWorkload.IMAGE)) {
                    url.addQueryParameter("image", "detail".equals(step.page) ? "1" : "0")
                            .addQueryParameter("identity", imageIdentity).addQueryParameter("phase", phase)
                            .addQueryParameter("cycle", String.valueOf(step.cycle));
                }
                Request request = new Request.Builder().url(url.build()).get().header("Cache-Control", "no-cache")
                        .header("x-ft-perf", "true").header("x-ft-perf-request-id", phase + "-" + index).build();
                long httpStarted = System.nanoTime();
                Call call = httpClient(useSdk).newCall(request);
                if (stopRequested.get()) call.cancel();
                call.enqueue(new Callback() {
                    @Override public void onFailure(Call ignored, IOException error) {
                        workloadHTTPMetrics.finishCall(call, true);
                        httpDuration.add(System.nanoTime() - httpStarted);
                        httpFailures.incrementAndGet(); completed.done(false);
                    }
                    @Override public void onResponse(Call ignored, Response response) {
                        boolean success = false, read = false;
                        try (Response result = response) {
                            byte[] body = result.body() == null ? new byte[0] : result.body().bytes();
                            read = true; httpBytes.addAndGet(body.length);
                            success = result.code() == 200 && body.length == (step.has(BrowsingWorkload.IMAGE)
                                    ? BrowsingWorkload.IMAGE_BYTES : BrowsingWorkload.RESPONSE_BYTES);
                            if (success && step.has(BrowsingWorkload.IMAGE)) {
                                String bodyHash = sha256(body);
                                BitmapFactory.Options bounds = new BitmapFactory.Options(); bounds.inJustDecodeBounds = true;
                                BitmapFactory.decodeByteArray(body, 0, body.length, bounds);
                                Bitmap bitmap = bounds.outWidth == 128 && bounds.outHeight == 64
                                        ? BitmapFactory.decodeByteArray(body, 0, body.length) : null;
                                String pixelHash = null;
                                if (bitmap != null) {
                                    int[] pixels = new int[128 * 64]; bitmap.getPixels(pixels, 0, 128, 0, 0, 128, 64);
                                    java.nio.ByteBuffer pixelBytes = java.nio.ByteBuffer.allocate(pixels.length * 4);
                                    for (int pixel : pixels) pixelBytes.putInt(pixel);
                                    pixelHash = sha256(pixelBytes.array());
                                }
                                boolean uniqueBody = imageBodyHashes.add(bodyHash);
                                boolean uniquePixels = pixelHash != null && imagePixelHashes.add(pixelHash);
                                success = bitmap != null && uniqueBody && uniquePixels && applyBrowsingUi(step, bitmap);
                                if (success) images.incrementAndGet();
                                store.appendJsonLine("network-images.jsonl", new JSONObject().put("run_id", store.getRunId())
                                        .put("phase", phase).put("cycle", step.cycle).put("page", step.page)
                                        .put("body_bytes", body.length).put("content_sha256", bodyHash)
                                        .put("argb_pixels_sha256", pixelHash == null ? JSONObject.NULL : pixelHash)
                                        .put("unique_body", uniqueBody).put("unique_pixels", uniquePixels)
                                        .put("decoded", bitmap != null).put("displayed", success));
                            }
                        } catch (Throwable failure) { errors.incrementAndGet(); success = false; }
                        finally {
                            workloadHTTPMetrics.finishCall(call, !read);
                            httpDuration.add(System.nanoTime() - httpStarted);
                        }
                        if (success) httpSuccess.incrementAndGet(); else httpFailures.incrementAndGet();
                        completed.done(success);
                    }
                });
                if (stopRequested.get()) call.cancel();
            } catch (Throwable failure) { errors.incrementAndGet(); completed.done(false); }
        }, () -> maybeWriteStressSample(store, scenario, rate, threads,
                ((Number)load.snapshot().get("sample_attempted_count")).intValue(), errors.get(),
                useSdk && config.enableLog ? logs.get() : 0, useSdk && config.enableRum ? actions.get() : 0,
                useSdk && config.enableRum ? httpSuccess.get() : 0, useSdk && config.enableRum ? inputErrors.get() : 0, lastSample, phase, load));
        long duration = Math.max(1, SystemClock.elapsedRealtime() - started);
        JSONObject end = stressEvent(store.getRunId(), scenario, "measured".equals(phase) ? "complete" : "warmup_complete",
                "scenario.completed", ((Number)load.snapshot().get("sample_attempted_count")).intValue());
        end.put("measurement_phase", phase).put("measurement_contract_version", 1)
                .put("tags", scenarioTags(rate, threads)).put("duration_ms", duration)
                .put("target_rate_per_second", plan.size() / (double)seconds)
                .put("load_basis", "scripted_budget_v1").put("planned_duration_ms", seconds * 1000L)
                .put("workload_revision", plan.identity()).put("scheduler", BrowsingWorkload.SCHEDULER)
                .put("error_count", errors.get()).put("log_count", useSdk && config.enableLog ? logs.get() : 0)
                .put("rum_action_count", useSdk && config.enableRum ? actions.get() : 0)
                .put("rum_resource_count", useSdk && config.enableRum ? httpSuccess.get() : 0).put("rum_error_count", useSdk && config.enableRum ? inputErrors.get() : 0)
                .put("synthetic_error_count", inputErrors.get())
                .put("business_action_count", businessActions.get()).put("synthetic_action_count", medium ? actions.get() - businessActions.get() : 0)
                .put("http_success_count", httpSuccess.get()).put("http_failure_count", httpFailures.get())
                .put("http_response_body_bytes", httpBytes.get()).put("network_image_displayed_count", images.get())
                .put("uploaded_count", JSONObject.NULL).put("event_count_scope", "generated_calls_not_delivery")
                .put("sdk_traffic_window", new JSONObject().put("start", trafficStart).put("end", sdkTraffic.snapshot()));
        for (java.util.Map.Entry<String, Object> entry : load.snapshot().entrySet()) end.put(entry.getKey(), entry.getValue());
        JSONObject budgets = new JSONObject();
        budgets.put("steps", budget(plan.size(), ((Number)load.snapshot().get("sample_completed_count")).intValue()));
        budgets.put("logs", budget(plan.planned(BrowsingWorkload.LOG), logs.get()));
        budgets.put("actions", budget(plan.planned(BrowsingWorkload.ACTION), actions.get()));
        budgets.put("views", budget(plan.planned(BrowsingWorkload.VIEW), views.get()));
        budgets.put("scrolls", budget(plan.planned(BrowsingWorkload.SCROLL), scrolls.get()));
        budgets.put("http", budget(plan.planned(BrowsingWorkload.HTTP), httpSuccess.get()));
        budgets.put("images", budget(plan.planned(BrowsingWorkload.IMAGE), images.get()));
        if (config.mixedErrors()) budgets.put("errors", budget(plan.planned(BrowsingWorkload.ERROR), inputErrors.get()));
        end.put("workload_budgets", budgets);
        sampleDuration.write(end, "sample_duration", "business_step_including_ui_and_http");
        sdkDuration.write(end, "sdk_api_duration", config.mixedErrors()
                ? "explicit_log_action_error_view_calls_excluding_http_callbacks"
                : "explicit_log_action_view_calls_excluding_http_callbacks");
        httpDuration.write(end, "http_duration", "request_body_decode_and_image_display");
        store.appendJsonLine("stress.jsonl", end);
        sampler.setPhase("drain");
        listener.onProgress("Browsing " + phase + " completed; images displayed=" + images.get());
        return ((Number)load.snapshot().get("sample_attempted_count")).intValue();
    }

    private JSONObject budget(int planned, int completed) throws JSONException {
        return new JSONObject().put("planned", planned).put("completed", completed);
    }

    private String sha256(byte[] bytes) throws java.security.NoSuchAlgorithmException {
        StringBuilder hash = new StringBuilder();
        for (byte value : java.security.MessageDigest.getInstance("SHA-256").digest(bytes))
            hash.append(String.format(Locale.US, "%02x", value & 255));
        return hash.toString();
    }

    private boolean applyBrowsingUi(BrowsingWorkload.Step step, Bitmap image) throws InterruptedException {
        CountDownLatch applied = new CountDownLatch(1);
        AtomicBoolean success = new AtomicBoolean();
        listener.onBrowsingStep(step, image, result -> { success.set(result); applied.countDown(); });
        applied.await();
        return success.get();
    }

    private void installSdk(RunStore store) throws Exception {
        if (FTSdk.get() != null) {
            throw new IllegalStateException("An SDK instance is already active; refusing to mix round data");
        }
        if (!recovering) RunStore.markSdkDeliveryPending(appContext, store.getRunId(), config);
        sdkDeliveryPending = true;
        sdkHttpClient = null;
        LogUtils.registerInnerLogCacheToFile(store.innerLogFile());
        FTSDKConfig sdkConfig;
        if (!PerfConfig.isBlank(config.datawayUrl) && !PerfConfig.isBlank(config.clientToken)) {
            sdkConfig = FTSDKConfig.builder(config.datawayUrl, config.clientToken);
        } else if (!PerfConfig.isBlank(config.datakitUrl)) {
            sdkConfig = FTSDKConfig.builder(config.datakitUrl);
        } else {
            sdkConfig = FTSDKConfig.builder();
        }
        sdkConfig.setDebug(config.enableSdkDebugLog)
                .setAutoSync(config.autoSync)
                .setCustomSyncPageSize(config.pageSize)
                .setSyncSleepTime(config.syncSleepTimeMs)
                .setCompressIntakeRequests(config.compress)
                .setOnlySupportMainProcess(true)
                .setUseFileDataStore(config.useFileDataStore)
                .setEnableOkhttpRequestTag(true)
                .setServiceName("ft-perf-test")
                .addGlobalContext("perf_test", "true")
                .addGlobalContext("run_id", store.getRunId());
        FTSdk.install(sdkConfig);

        if (config.enableLog) {
            FTSdk.initLogWithConfig(new FTLoggerConfig()
                    .setSamplingRate(config.logSamplingRate)
                    .setEnableCustomLog(true)
                    .setEnableConsoleLog(true)
                    .setEnableLinkRumData(config.enableRum)
                    .setPrintCustomLogToConsole(false)
                    .setLogCacheLimitCount(config.logCacheLimitCount));
        }
        if (config.enableRum) {
            FTSdk.initRUMWithConfig(new FTRUMConfig()
                    .setSamplingRate(1f)
                    .setSessionErrorSampleRate(1f)
                    .setRumAppId(config.rumAppId)
                    .setEnableTraceUserAction(!config.browsing())
                    .setEnableTraceUserView(!config.browsing())
                    .setEnableTraceUserResource(true)
                    .setEnableTrackAppUIBlock(true, 1000)
                    .setEnableTrackAppCrash(false)
                    .setEnableTrackAppANR(false)
                    .setRumCacheLimitCount(100000)
                    .setDeviceMetricsMonitorType(DeviceMetricsMonitorType.ALL.getValue())
                    .setExtraMonitorTypeWithError(ErrorMonitorType.ALL.getValue())
                    .addGlobalContext("run_id", store.getRunId()));
            startPerfRunView(store, "sdk.init");
        }
        if (config.enableTrace) {
            FTSdk.initTraceWithConfig(new FTTraceConfig()
                    .setSamplingRate(config.traceSamplingRate)
                    .setEnableAutoTrace(true)
                    .setEnableLinkRUMData(config.enableRum)
                    .setTraceType(TraceType.DDTRACE));
        }
        boolean replayInitialized = false;
        String replayFailure = null;
        Float replaySamplingRate = null;
        String replayImagePrivacy = null;
        if (config.enableSessionReplay) {
            if (!config.enableRum) {
                listener.onProgress("Session Replay init skipped: RUM disabled");
                replayFailure = "rum_disabled";
            } else {
                try {
                    Object sessionReplayConfig = Class.forName("com.ft.sdk.sessionreplay.FTSessionReplayConfig").newInstance();
                    sessionReplayConfig.getClass().getMethod("setSampleRate", float.class)
                            .invoke(sessionReplayConfig, 1f);
                    replaySamplingRate = ((Number) sessionReplayConfig.getClass()
                            .getMethod("getSampleRate").invoke(sessionReplayConfig)).floatValue();
                    if (config.browsing()) {
                        Class<?> imagePrivacy = Class.forName("com.ft.sdk.sessionreplay.ImagePrivacy");
                        sessionReplayConfig.getClass().getMethod("setImagePrivacy", imagePrivacy)
                                .invoke(sessionReplayConfig, imagePrivacy.getField("MASK_NONE").get(null));
                        replayImagePrivacy = sessionReplayConfig.getClass().getMethod("getImagePrivacy")
                                .invoke(sessionReplayConfig).toString();
                    }
                    FTSdk.initSessionReplayConfig(sessionReplayConfig);
                    replayInitialized = true;
                } catch (Throwable throwable) {
                    listener.onProgress("Session Replay init skipped: " + throwable.getMessage());
                    replayFailure = "initialization_failed";
                }
            }
        }
        JSONObject applied = new JSONObject()
                .put("schema_version", 1).put("run_id", store.getRunId())
                .put("status", "public_initialization_returned")
                .put("evidence_level", "api_calls_returned_no_sdk_internal_readback")
                .put("whole_round_delivery_confirmed", false)
                .put("connection", new JSONObject()
                        .put("mode", !PerfConfig.isBlank(config.datawayUrl) ? "dataway"
                                : !PerfConfig.isBlank(config.datakitUrl) ? "datakit" : "offline")
                        .put("client_token_present", !PerfConfig.isBlank(config.clientToken)))
                .put("FTSDKConfig", new JSONObject()
                        .put("debug", config.enableSdkDebugLog).put("autoSync", config.autoSync)
                        .put("syncPageSize", config.pageSize).put("syncSleepTimeMs", config.syncSleepTimeMs)
                        .put("compressIntakeRequests", config.compress)
                        .put("onlySupportMainProcess", true).put("useFileDataStore", config.useFileDataStore)
                        .put("enableOkhttpRequestTag", true).put("serviceName", "ft-perf-test")
                        .put("run_id_context_present", true))
                .put("modules", new JSONObject()
                        .put("log_initialized", config.enableLog).put("rum_initialized", config.enableRum)
                        .put("trace_initialized", config.enableTrace)
                        .put("replay_initialized", replayInitialized)
                        .put("replay_failure", replayFailure == null ? JSONObject.NULL : replayFailure));
        if (config.enableLog) applied.put("FTLoggerConfig", new JSONObject()
                .put("sampleRate", config.logSamplingRate).put("enableCustomLog", true)
                .put("enableConsoleLog", true).put("enableLinkRumData", config.enableRum)
                .put("printCustomLogToConsole", false).put("logCacheLimitCount", config.logCacheLimitCount));
        if (config.enableRum) applied.put("FTRUMConfig", new JSONObject()
                .put("sampleRate", 1).put("sessionErrorSampleRate", 1)
                .put("rumAppIdPresent", !PerfConfig.isBlank(config.rumAppId))
                .put("enableTraceUserAction", !config.browsing()).put("enableTraceUserView", !config.browsing())
                .put("enableTraceUserResource", true).put("enableTrackAppUIBlock", true)
                .put("enableTrackAppCrash", false).put("enableTrackAppANR", false)
                .put("rumCacheLimitCount", 100000));
        if (config.enableTrace) applied.put("FTTraceConfig", new JSONObject()
                .put("sampleRate", config.traceSamplingRate).put("enableAutoTrace", true)
                .put("enableLinkRUMData", config.enableRum).put("traceType", "DDTRACE"));
        if (replayInitialized) applied.put("FTSessionReplayConfig", new JSONObject()
                .put("sampleRate", replaySamplingRate)
                .put("imagePrivacy", replayImagePrivacy == null ? JSONObject.NULL : replayImagePrivacy)
                .put("evidence_level", "public_config_readback_before_initialization"));
        store.writeJson("sdk_applied_config.json", applied);
    }

    private void ensureSdk(RunStore store) throws Exception {
        if (FTSdk.get() == null) {
            installSdk(store);
        }
    }

    private void startPerfRunView(RunStore store, String phase) {
        if (!config.enableRum) {
            return;
        }
        HashMap<String, Object> property = tags("run_id", store.getRunId());
        property.put("phase", phase);
        property.put("manual_view", "true");
        FTRUMGlobalManager.get().startView(PERF_RUN_VIEW, property);
    }

    private void runCase(RunStore store, CompatibilityCounters counters, String caseId, String name, CaseBlock block) throws IOException {
        if (stopRequested.get()) {
            writeCompatibility(store, counters, caseId, name, "skipped", "Run stopped", new JSONObject(), 0);
            return;
        }
        long start = System.currentTimeMillis();
        try {
            JSONObject details = block.run();
            writeCompatibility(store, counters, caseId, name, "passed", "", details, System.currentTimeMillis() - start);
        } catch (SkippedCaseException skipped) {
            writeCompatibility(store, counters, caseId, name, "skipped", skipped.getMessage(), skipped.details, System.currentTimeMillis() - start);
        } catch (UnsupportedCaseException unsupported) {
            writeCompatibility(store, counters, caseId, name, "unsupported", unsupported.getMessage(), unsupported.details, System.currentTimeMillis() - start);
        } catch (Throwable throwable) {
            JSONObject details = new JSONObject();
            try {
                details.put("exception", throwable.getClass().getName());
            } catch (JSONException ignored) {
            }
            writeCompatibility(store, counters, caseId, name, "failed", throwable.getMessage(), details, System.currentTimeMillis() - start);
        }
    }

    private void writeCompatibility(RunStore store, CompatibilityCounters counters, String caseId, String name, String status, String reason, JSONObject details, long durationMs) throws IOException {
        counters.add(status);
        try {
            JSONObject line = new JSONObject();
            line.put("run_id", store.getRunId());
            line.put("case_id", caseId);
            line.put("name", name);
            line.put("status", status);
            line.put("compatibility_contract_version", 1);
            line.put("reason", reason == null || reason.isEmpty() ? "Probe returned without exception; generation and delivery not inferred" : reason);
            line.put("start_time_ms", System.currentTimeMillis() - durationMs);
            line.put("duration_ms", durationMs);
            line.put("details", details == null ? new JSONObject() : details);
            store.appendJsonLine("compatibility.jsonl", line);
            listener.onProgress(caseId + " -> " + status);
        } catch (JSONException e) {
            throw new IOException(e);
        }
    }

    private HttpResult performHttpRequest(String requestId, boolean useSdkClient) throws IOException {
        return performHttpRequest(requestId, useSdkClient, null);
    }

    private HttpResult performHttpRequest(String requestId, boolean useSdkClient, DurationStats duration) throws IOException {
        Request request;
        try {
            request = new Request.Builder()
                    .url(config.httpRequestUrl)
                    .get()
                    .header("x-ft-perf", "true")
                    .header("x-ft-perf-request-id", requestId)
                    .build();
        } catch (IllegalArgumentException e) {
            throw new IOException("Invalid HTTP request URL: " + config.httpRequestUrl, e);
        }
        long started = SystemClock.elapsedRealtime();
        long startedNs = System.nanoTime();
        Call call = httpClient(useSdkClient).newCall(request);
        boolean observedBody = false;
        try (Response response = call.execute()) {
            long responseBytes = drainResponse(response.body());
            observedBody = true;
            return new HttpResult(response.code(), responseBytes, SystemClock.elapsedRealtime() - started);
        } finally {
            workloadHTTPMetrics.finishCall(call, !observedBody);
            if (duration != null) duration.add(System.nanoTime() - startedNs);
        }
    }

    private OkHttpClient httpClient(boolean useSdkClient) {
        OkHttpClient client = useSdkClient ? sdkHttpClient : baselineHttpClient;
        if (client != null) {
            return client;
        }
        synchronized (this) {
            client = useSdkClient ? sdkHttpClient : baselineHttpClient;
            if (client == null) {
                Dispatcher dispatcher = new Dispatcher();
                dispatcher.setMaxRequests(256); dispatcher.setMaxRequestsPerHost(256);
                client = new OkHttpClient.Builder().dispatcher(dispatcher).eventListenerFactory(workloadHTTPMetrics)
                        .connectTimeout(HTTP_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                        .readTimeout(HTTP_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                        .writeTimeout(HTTP_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                        .callTimeout(HTTP_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                        .build();
                if (useSdkClient) {
                    sdkHttpClient = client;
                } else {
                    baselineHttpClient = client;
                }
            }
            return client;
        }
    }

    private static long drainResponse(ResponseBody body) throws IOException {
        if (body == null) {
            return 0;
        }
        long total = 0;
        byte[] buffer = new byte[4096];
        InputStream inputStream = body.byteStream();
        int read;
        while ((read = inputStream.read(buffer)) != -1) {
            total += read;
        }
        return total;
    }

    private JSONObject stressEvent(String runId, String scenario, String phase, String metric, int value) throws JSONException {
        JSONObject json = new JSONObject();
        json.put("run_id", runId);
        json.put("scenario", scenario);
        if (activeCase != null) {
            json.put("case_id", activeCase.id);
            json.put("repetition", activeCase.repetition);
            json.put("baseline_case_id", activeCase.baselineCaseId == null ? JSONObject.NULL : activeCase.baselineCaseId);
        }
        json.put("phase", phase);
        json.put("time_ms", System.currentTimeMillis());
        json.put("metric", metric);
        json.put("value", value);
        return json;
    }

    private JSONObject scenarioTags(int ratePerSecond, int threadCount) throws JSONException {
        JSONObject tags = new JSONObject();
        tags.put("rate_per_sec", String.valueOf(ratePerSecond));
        tags.put("thread_count", String.valueOf(threadCount));
        return tags;
    }

    private static HashMap<String, Object> tags(String key, String value) {
        HashMap<String, Object> tags = new HashMap<>();
        tags.put(key, value);
        return tags;
    }

    private static JSONObject details(String key, Object value) throws JSONException {
        JSONObject details = new JSONObject();
        details.put(key, value);
        return details;
    }

    private static boolean classAvailable(String name) {
        try {
            Class.forName(name);
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static class ProducedCounters {
        int logCount;
        int rumActionCount;
        int rumResourceCount;
        int rumErrorCount;
    }

    private static class HttpResult {
        final int statusCode;
        final long responseBytes;
        final long durationMs;

        HttpResult(int statusCode, long responseBytes, long durationMs) {
            this.statusCode = statusCode;
            this.responseBytes = responseBytes;
            this.durationMs = durationMs;
        }
    }

    private static String newRunId() {
        SimpleDateFormat format = new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US);
        format.setTimeZone(TimeZone.getDefault());
        return format.format(new Date()) + "-" + UUID.randomUUID().toString().substring(0, 6);
    }

    private interface CaseBlock {
        JSONObject run() throws Exception;
    }

    private static class CompatibilityCounters {
        int total;
        int passed;
        int failed;
        int unsupported;
        int skipped;

        void add(String status) {
            total++;
            if ("passed".equals(status)) {
                passed++;
            } else if ("failed".equals(status)) {
                failed++;
            } else if ("unsupported".equals(status)) {
                unsupported++;
            } else if ("skipped".equals(status)) {
                skipped++;
            }
        }

        int[] toArray() {
            return new int[]{total, passed, failed, unsupported, skipped};
        }
    }

    private static class UnsupportedCaseException extends Exception {
        final JSONObject details;

        UnsupportedCaseException(String message, JSONObject details) {
            super(message);
            this.details = details;
        }
    }

    private static class SkippedCaseException extends Exception {
        final JSONObject details;

        SkippedCaseException(String message, JSONObject details) {
            super(message);
            this.details = details;
        }
    }
}
