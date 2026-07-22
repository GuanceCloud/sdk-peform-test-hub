package com.ft.perftest;

import android.content.Context;
import android.os.SystemClock;
import android.util.Log;

import com.ft.sdk.DeviceMetricsMonitorType;
import com.ft.sdk.ErrorMonitorType;
import com.ft.sdk.FTLoggerConfig;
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
import java.util.Collections;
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
        STRESS
    }

    interface Listener {
        void onRunStarted(String runId, File runDir);

        void onProgress(String message);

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

    PerfTestRunner(Context context, PerfConfig config, Listener listener) {
        this.appContext = context.getApplicationContext();
        this.config = config;
        this.listener = listener;
    }

    boolean isRunning() {
        return currentRun != null && !currentRun.isDone();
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
    }

    void shutdown() {
        stop();
        executor.shutdownNow();
    }

    private void run(Mode mode) {
        RunStore store = null;
        ResourceSampler resourceSampler = null;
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
            store = new RunStore(appContext, runId);
            listener.onRunStarted(runId, store.getRunDir());
            writeRunStart(store, mode, startMs);

            LogUtils.registerInnerLogCacheToFile(store.innerLogFile());
            resourceSampler = new ResourceSampler(appContext, store, startMs);
            resourceSampler.start();
            safeShutdownSdk();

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

            if (!stopRequested.get() && (mode == Mode.ALL || mode == Mode.STRESS)) {
                listener.onProgress("Running stress scenarios");
                int[] stress = runStress(store, resourceSampler);
                stressScenarios = stress[0];
                stressGenerated = stress[1];
            }

            resourceSampler.setScenario("finishing");
            long endMs = System.currentTimeMillis();
            JSONObject resourceSummary = resourceSampler.stopAndBuildSummary();
            store.writeJson("resource_summary.json", resourceSummary);
            JSONObject summary = new JSONObject();
            summary.put("run_id", store.getRunId());
            summary.put("status", stopRequested.get() ? "stopped" : "completed");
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
            summary.put("result_files", store.fileList());
            store.writeJson("summary.json", summary);
            safeShutdownSdk();
            listener.onRunFinished(store.getRunId(), store.getRunDir(), summary);
        } catch (Throwable throwable) {
            if (resourceSampler != null) {
                resourceSampler.stopAndBuildSummary();
            }
            safeShutdownSdk();
            String runId = store == null ? "" : store.getRunId();
            listener.onRunFailed("Run failed " + runId + ": " + throwable.getMessage(), throwable);
        }
    }

    private void writeRunStart(RunStore store, Mode mode, long startMs) throws Exception {
        JSONObject run = new JSONObject();
        run.put("run_id", store.getRunId());
        run.put("mode", mode.name().toLowerCase(Locale.US));
        run.put("package", appContext.getPackageName());
        run.put("app_version", "0.1.0");
        run.put("sdk_version", FTSdk.AGENT_VERSION);
        run.put("native_version", FTSdk.NATIVE_VERSION);
        run.put("session_replay_version", FTSdk.SESSION_REPLAY_VERSION);
        run.put("plugin_version", FTSdk.PLUGIN_VERSION);
        run.put("start_time_ms", startMs);
        run.put("device", DeviceSnapshot.collect(appContext));
        run.put("environment", DeviceSnapshot.environment(appContext));
        run.put("config", config.toJson());
        store.writeJson("run.json", run);
    }

    private int[] runCompatibility(RunStore store) throws IOException {
        CompatibilityCounters counters = new CompatibilityCounters();
        runCase(store, counters, "compat.sdk.install", "SDK base install", () -> {
            installSdk(store);
            return details("sdk_version", FTSdk.AGENT_VERSION);
        });
        runCase(store, counters, "compat.log.custom", "Log custom write", () -> {
            ensureSdk(store);
            if (!config.enableLog) {
                throw new SkippedCaseException("Log is disabled for this run", details("enable_log", false));
            }
            Log.i(TAG, "perf compatibility log case_id=compat.log.custom");
            return details("generated", 1);
        });
        runCase(store, counters, "compat.rum.view", "RUM View write", () -> {
            ensureSdk(store);
            HashMap<String, Object> viewTags = tags("case_id", "compat.rum.view");
            viewTags.put("run_id", store.getRunId());
            FTRUMGlobalManager.get().startView("PerfCompatibilityView", viewTags);
            FTRUMGlobalManager.get().stopView(tags("case_id", "compat.rum.view"));
            startPerfRunView(store, "compat.rum.view.restore");
            return details("generated", 1);
        });
        runCase(store, counters, "compat.rum.action", "RUM Action write", () -> {
            ensureSdk(store);
            FTRUMGlobalManager.get().addAction("PerfCompatibilityAction", "tap", tags("case_id", "compat.rum.action"));
            return details("generated", 1);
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
            FTRUMGlobalManager.get().addError("PerfCompatibilityError", "Synthetic non-crash error", ErrorType.JAVA, AppState.RUN, tags("case_id", "compat.rum.error"));
            return details("generated", 1);
        });
        runCase(store, counters, "compat.trace.header", "Trace header generation", () -> {
            ensureSdk(store);
            HashMap<String, String> headers = FTTraceManager.get().getTraceHeader(config.httpRequestUrl);
            JSONObject json = details("header_count", headers.size());
            json.put("headers", new JSONObject(headers));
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

    private int[] runStress(RunStore store, ResourceSampler resourceSampler) throws Exception {
        int scenarios = 0;
        int generated = 0;
        safeShutdownSdk();
        generated += runScenario(store, resourceSampler, "baseline", false, config.lightRatePerSecond, Math.max(1, config.threadCount));
        scenarios++;
        if (stopRequested.get()) {
            return new int[]{scenarios, generated};
        }
        installSdk(store);
        generated += runScenario(store, resourceSampler, "sdk_light", true, config.lightRatePerSecond, config.threadCount);
        scenarios++;
        if (stopRequested.get()) {
            return new int[]{scenarios, generated};
        }
        generated += runScenario(store, resourceSampler, "sdk_medium", true, config.mediumRatePerSecond, config.threadCount);
        scenarios++;
        return new int[]{scenarios, generated};
    }

    private int runScenario(RunStore store, ResourceSampler resourceSampler, String scenario, boolean useSdk, int ratePerSecond, int threadCount) throws Exception {
        resourceSampler.setScenario(scenario);
        if (useSdk) {
            startPerfRunView(store, "stress." + scenario);
        }
        listener.onProgress("Scenario " + scenario + " started");
        JSONObject start = stressEvent(store.getRunId(), scenario, "start", "scenario.started", 1);
        start.put("tags", scenarioTags(ratePerSecond, threadCount));
        store.appendJsonLine("stress.jsonl", start);

        long started = SystemClock.elapsedRealtime();
        long startedNs = SystemClock.elapsedRealtimeNanos();
        long deadlineNs = startedNs + TimeUnit.SECONDS.toNanos(config.durationSeconds);
        AtomicInteger generated = new AtomicInteger();
        AtomicInteger errors = new AtomicInteger();
        AtomicInteger logGenerated = new AtomicInteger();
        AtomicInteger rumActionGenerated = new AtomicInteger();
        AtomicInteger rumResourceGenerated = new AtomicInteger();
        AtomicInteger rumErrorGenerated = new AtomicInteger();
        AtomicLong lastSample = new AtomicLong(started);
        List<Long> latenciesNs = Collections.synchronizedList(new ArrayList<>());
        ExecutorService producers = Executors.newFixedThreadPool(threadCount);
        List<Future<?>> futures = new ArrayList<>();
        long intervalNs = Math.max(1L, Math.round(TimeUnit.SECONDS.toNanos(1) * (double) threadCount / ratePerSecond));
        for (int i = 0; i < threadCount; i++) {
            final int producerIndex = i;
            futures.add(producers.submit(() -> {
                long nextProduceNs = startedNs + Math.round(intervalNs * (double) producerIndex / threadCount);
                while (!stopRequested.get()) {
                    long nowNs = SystemClock.elapsedRealtimeNanos();
                    if (nowNs >= deadlineNs) {
                        break;
                    }
                    if (nowNs < nextProduceNs) {
                        sleepUntil(Math.min(nextProduceNs, deadlineNs));
                        continue;
                    }
                    long before = System.nanoTime();
                    try {
                        int index = generated.incrementAndGet();
                        if (useSdk) {
                            ProducedCounters produced = produceSdkEvent(scenario, producerIndex, index);
                            logGenerated.addAndGet(produced.logCount);
                            rumActionGenerated.addAndGet(produced.rumActionCount);
                            rumResourceGenerated.addAndGet(produced.rumResourceCount);
                            rumErrorGenerated.addAndGet(produced.rumErrorCount);
                        } else {
                            produceBaselineEvent(scenario, producerIndex, index);
                        }
                    } catch (Throwable throwable) {
                        errors.incrementAndGet();
                    } finally {
                        latenciesNs.add(System.nanoTime() - before);
                    }
                    maybeWriteStressSample(store, scenario, ratePerSecond, threadCount, generated.get(), errors.get(),
                            logGenerated.get(), rumActionGenerated.get(), rumResourceGenerated.get(), rumErrorGenerated.get(), lastSample);
                    nextProduceNs += intervalNs;
                    long afterNs = SystemClock.elapsedRealtimeNanos();
                    if (nextProduceNs < afterNs) {
                        nextProduceNs = afterNs;
                    }
                }
            }));
        }
        for (Future<?> future : futures) {
            future.get();
        }
        producers.shutdownNow();

        long elapsedMs = Math.max(1, SystemClock.elapsedRealtime() - started);
        int count = generated.get();
        JSONObject complete = stressEvent(store.getRunId(), scenario, "complete", "scenario.completed", count);
        complete.put("tags", scenarioTags(ratePerSecond, threadCount));
        complete.put("actual_rate_per_second", count * 1000.0 / elapsedMs);
        complete.put("duration_ms", elapsedMs);
        complete.put("error_count", errors.get());
        complete.put("log_count", logGenerated.get());
        complete.put("rum_action_count", rumActionGenerated.get());
        complete.put("rum_resource_count", rumResourceGenerated.get());
        complete.put("rum_error_count", rumErrorGenerated.get());
        complete.put("api_call_avg_ns", average(latenciesNs));
        complete.put("api_call_p95_ns", percentile(latenciesNs, 95));
        complete.put("api_call_p99_ns", percentile(latenciesNs, 99));
        store.appendJsonLine("stress.jsonl", complete);
        listener.onProgress("Scenario " + scenario + " completed, generated=" + count + ", errors=" + errors.get());
        return count;
    }

    private static void sleepUntil(long targetNs) {
        long remainingNs = targetNs - SystemClock.elapsedRealtimeNanos();
        if (remainingNs <= 0) {
            return;
        }
        long sleepMs = Math.min(100L, Math.max(1L, TimeUnit.NANOSECONDS.toMillis(remainingNs)));
        SystemClock.sleep(sleepMs);
    }

    private void maybeWriteStressSample(RunStore store, String scenario, int ratePerSecond, int threadCount, int generated, int errors,
                                        int logGenerated, int rumActionGenerated, int rumResourceGenerated, int rumErrorGenerated,
                                        AtomicLong lastSample) {
        long now = SystemClock.elapsedRealtime();
        long previous = lastSample.get();
        if (now - previous < 1000 || !lastSample.compareAndSet(previous, now)) {
            return;
        }
        try {
            JSONObject sample = stressEvent(store.getRunId(), scenario, "produce", "scenario.sample.generated", generated);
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

    private ProducedCounters produceSdkEvent(String scenario, int producerIndex, int index) throws IOException {
        ProducedCounters counters = new ProducedCounters();
        HashMap<String, Object> tags = new HashMap<>();
        tags.put("scenario", scenario);
        tags.put("producer", String.valueOf(producerIndex));
        tags.put("index", String.valueOf(index));
        if (config.enableLog) {
            Log.i(TAG, "perf " + scenario + " log " + index + " producer=" + producerIndex);
            counters.logCount = 1;
        }
        if (config.enableRum) {
            FTRUMGlobalManager.get().addAction("PerfStressAction", "stress", 0, tags);
            counters.rumActionCount = 1;
            performHttpRequest("stress-" + scenario + "-" + producerIndex + "-" + index, true);
            counters.rumResourceCount = 1;
            if (index % 50 == 0) {
                FTRUMGlobalManager.get().addError("PerfStressError", "Synthetic mixed error", ErrorType.JAVA, AppState.RUN, tags);
                counters.rumErrorCount = 1;
            }
        }
        return counters;
    }

    private void produceBaselineEvent(String scenario, int producerIndex, int index) throws IOException {
        String value = scenario + "-" + producerIndex + "-" + index + "-" + UUID.randomUUID();
        if (value.length() == 0) {
            throw new IllegalStateException("Impossible baseline value");
        }
        if (config.enableLog) {
            Log.i(TAG, "perf " + scenario + " log " + index + " producer=" + producerIndex);
        }
        if (config.enableRum) {
            performHttpRequest("baseline-" + scenario + "-" + producerIndex + "-" + index, false);
        }
    }

    private void installSdk(RunStore store) throws Exception {
        safeShutdownSdk();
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
        sdkConfig.setDebug(true)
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
                    .setLogCacheLimitCount(100000));
        }
        if (config.enableRum) {
            FTSdk.initRUMWithConfig(new FTRUMConfig()
                    .setSamplingRate(1f)
                    .setSessionErrorSampleRate(1f)
                    .setRumAppId(config.rumAppId)
                    .setEnableTraceUserAction(true)
                    .setEnableTraceUserView(true)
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
        if (config.enableSessionReplay) {
            if (!config.enableRum) {
                listener.onProgress("Session Replay init skipped: RUM disabled");
            } else {
                try {
                    Object sessionReplayConfig = Class.forName("com.ft.sdk.sessionreplay.FTSessionReplayConfig").newInstance();
                    FTSdk.initSessionReplayConfig(sessionReplayConfig);
                } catch (Throwable throwable) {
                    listener.onProgress("Session Replay init skipped: " + throwable.getMessage());
                }
            }
        }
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
            line.put("reason", reason == null ? "" : reason);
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
        try (Response response = httpClient(useSdkClient).newCall(request).execute()) {
            long responseBytes = drainResponse(response.body());
            return new HttpResult(response.code(), responseBytes, SystemClock.elapsedRealtime() - started);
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
                client = new OkHttpClient.Builder()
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

    private static long average(List<Long> values) {
        if (values.isEmpty()) {
            return 0;
        }
        long sum = 0;
        synchronized (values) {
            for (Long value : values) {
                sum += value;
            }
        }
        return sum / values.size();
    }

    private static long percentile(List<Long> values, int percentile) {
        if (values.isEmpty()) {
            return 0;
        }
        List<Long> copy;
        synchronized (values) {
            copy = new ArrayList<>(values);
        }
        Collections.sort(copy);
        int index = (int) Math.ceil(percentile / 100.0 * copy.size()) - 1;
        return copy.get(Math.max(0, Math.min(copy.size() - 1, index)));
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

    private static void safeShutdownSdk() {
        try {
            FTSdk.shutDown();
        } catch (Throwable ignored) {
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
