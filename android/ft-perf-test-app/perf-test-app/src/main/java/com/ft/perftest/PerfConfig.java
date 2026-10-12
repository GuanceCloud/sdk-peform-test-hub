package com.ft.perftest;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import org.json.JSONException;
import org.json.JSONObject;

class PerfConfig {
    static final String DEFAULT_RUM_APP_ID = "perf_offline_rum_app";
    static final String DEFAULT_HTTP_REQUEST_URL = "https://example.com/";

    String datawayUrl = "";
    String clientToken = "";
    String datakitUrl = "";
    String httpRequestUrl = DEFAULT_HTTP_REQUEST_URL;
    String httpWorkloadId = "unverified";
    String rumAppId = DEFAULT_RUM_APP_ID;
    boolean enableLog = true;
    boolean enableRum = true;
    boolean enableTrace = true;
    boolean enableSessionReplay = true;
    boolean useFileDataStore = true;
    boolean autoSync = true;
    boolean enableSdkDebugLog = true;
    boolean diagnosticSampleTimings = false;
    boolean compress = true;
    boolean allowDestructive = false;
    float logSamplingRate = 1f;
    float traceSamplingRate = 1f;
    int pageSize = 10;
    int syncSleepTimeMs = 0;
    int logCacheLimitCount = 20000;
    int durationSeconds = 60;
    int warmupSeconds = 10;
    int cooldownSeconds = 15;
    int repetitions = 3;
    int baselineRatePerSecond = -1;
    String mode = "";
    String launchId = "";
    String processBoundary = "";
    String matrixCaseId;
    String baselineRunId;
    String replayControlRunId;
    Boolean targetSimulator = null;
    int lightRatePerSecond = 20;
    int mediumRatePerSecond = 80;
    int threadCount = 2;
    int uploadSoftSeconds = 120, uploadStepSeconds = 30, uploadHardSeconds = 300;
    int uploadSampleSeconds = 1, uploadEmptySamples = 3;
    String scenario = "all";
    String workloadKind = "legacy";
    boolean browsing() { return "browsing_v4".equals(workloadKind) || "browsing_v5".equals(workloadKind); }
    boolean mixedErrors() { return "browsing_v5".equals(workloadKind); }

    static PerfConfig load(Context context, Intent intent) {
        PerfConfig config = new PerfConfig();
        boolean autoRun = intent != null && intent.getBooleanExtra("auto_run", false);
        if (autoRun) config.baselineRatePerSecond = 20;
        if (!autoRun) {
            SharedPreferences sp = context.getSharedPreferences("perf_config", Context.MODE_PRIVATE);
            config.datawayUrl = sp.getString("datawayUrl", config.datawayUrl);
            config.clientToken = sp.getString("clientToken", config.clientToken);
            config.datakitUrl = sp.getString("datakitUrl", config.datakitUrl);
            config.httpRequestUrl = sp.getString("httpRequestUrl", config.httpRequestUrl);
            config.rumAppId = sp.getString("rumAppId", config.rumAppId);
            config.enableLog = sp.getBoolean("enableLog", config.enableLog);
            config.enableRum = sp.getBoolean("enableRum", config.enableRum);
            config.enableTrace = sp.getBoolean("enableTrace", config.enableTrace);
            config.enableSessionReplay = sp.getBoolean("enableSessionReplay", config.enableSessionReplay);
            config.useFileDataStore = sp.getBoolean("useFileDataStore", config.useFileDataStore);
            config.autoSync = sp.getBoolean("autoSync", config.autoSync);
            config.enableSdkDebugLog = sp.getBoolean("enableSdkDebugLog", config.enableSdkDebugLog);
            config.compress = sp.getBoolean("compress", config.compress);
            config.allowDestructive = sp.getBoolean("allowDestructive", config.allowDestructive);
            config.logSamplingRate = sp.getFloat("logSamplingRate", config.logSamplingRate);
            config.traceSamplingRate = sp.getFloat("traceSamplingRate", config.traceSamplingRate);
            config.pageSize = sp.getInt("pageSize", config.pageSize);
            config.syncSleepTimeMs = sp.getInt("syncSleepTimeMs", config.syncSleepTimeMs);
            config.logCacheLimitCount = sp.getInt("logCacheLimitCount", config.logCacheLimitCount);
            config.warmupSeconds = sp.getInt("warmupSeconds", config.warmupSeconds);
            config.durationSeconds = sp.getInt("durationSeconds", config.durationSeconds);
            config.lightRatePerSecond = sp.getInt("lightRatePerSecond", config.lightRatePerSecond);
            config.mediumRatePerSecond = sp.getInt("mediumRatePerSecond", config.mediumRatePerSecond);
            config.threadCount = sp.getInt("threadCount", config.threadCount);
            config.scenario = sp.getString("scenario", config.scenario);
            config.workloadKind = sp.getString("workloadKind", config.workloadKind);
            // Upgrade saved UI selections only; automated older revisions remain unsupported.
            if ("browsing_v1".equals(config.workloadKind) || "browsing_v2".equals(config.workloadKind)
                    || "browsing_v3".equals(config.workloadKind)) {
                config.workloadKind = "browsing_v4";
            }
        }
        config.applyIntent(intent);
        if (autoRun) {
            config.validateAutomatedRun();
        } else {
            config.normalize();
        }
        return config;
    }

    void save(Context context) {
        context.getSharedPreferences("perf_config", Context.MODE_PRIVATE)
                .edit()
                .putString("datawayUrl", datawayUrl)
                .putString("clientToken", clientToken)
                .putString("datakitUrl", datakitUrl)
                .putString("httpRequestUrl", httpRequestUrl)
                .putString("rumAppId", rumAppId)
                .putBoolean("enableLog", enableLog)
                .putBoolean("enableRum", enableRum)
                .putBoolean("enableTrace", enableTrace)
                .putBoolean("enableSessionReplay", enableSessionReplay)
                .putBoolean("useFileDataStore", useFileDataStore)
                .putBoolean("autoSync", autoSync)
                .putBoolean("enableSdkDebugLog", enableSdkDebugLog)
                .putBoolean("compress", compress)
                .putBoolean("allowDestructive", allowDestructive)
                .putFloat("logSamplingRate", logSamplingRate)
                .putFloat("traceSamplingRate", traceSamplingRate)
                .putInt("pageSize", pageSize)
                .putInt("syncSleepTimeMs", syncSleepTimeMs)
                .putInt("logCacheLimitCount", logCacheLimitCount)
                .putInt("warmupSeconds", warmupSeconds)
                .putInt("durationSeconds", durationSeconds)
                .putInt("lightRatePerSecond", lightRatePerSecond)
                .putInt("mediumRatePerSecond", mediumRatePerSecond)
                .putInt("threadCount", threadCount)
                .putString("scenario", scenario)
                .putString("workloadKind", workloadKind)
                .apply();
    }

    static PerfConfig defaults() {
        return new PerfConfig();
    }

    private void applyIntent(Intent intent) {
        if (intent == null || intent.getExtras() == null) {
            return;
        }
        datawayUrl = intent.getStringExtra("dataway_url") != null ? intent.getStringExtra("dataway_url") : datawayUrl;
        clientToken = intent.getStringExtra("client_token") != null ? intent.getStringExtra("client_token") : clientToken;
        datakitUrl = intent.getStringExtra("datakit_url") != null ? intent.getStringExtra("datakit_url") : datakitUrl;
        String intentHttpUrl = intent.getStringExtra("http_request_url");
        if (intentHttpUrl == null) {
            intentHttpUrl = intent.getStringExtra("http_url");
        }
        httpRequestUrl = intentHttpUrl != null ? intentHttpUrl : httpRequestUrl;
        String intentWorkloadId = intent.getStringExtra("http_workload_id");
        if (intentWorkloadId != null && intentWorkloadId.matches("[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")) {
            httpWorkloadId = intentWorkloadId;
        }
        rumAppId = intent.getStringExtra("rum_app_id") != null ? intent.getStringExtra("rum_app_id") : rumAppId;
        scenario = intent.getStringExtra("scenario") != null ? intent.getStringExtra("scenario") : scenario;
        mode = intent.getStringExtra("mode") != null ? intent.getStringExtra("mode") : mode;
        matrixCaseId = intent.getStringExtra("matrix_case_id");
        baselineRunId = intent.getStringExtra("baseline_run_id");
        replayControlRunId = intent.getStringExtra("replay_control_run_id");
        processBoundary = intent.getStringExtra("process_boundary") != null ? intent.getStringExtra("process_boundary") : "";
        launchId = intent.getStringExtra("launch_id") != null ? intent.getStringExtra("launch_id") : launchId;
        if (intent.hasExtra("target_simulator")) {
            targetSimulator = intent.getBooleanExtra("target_simulator", false);
        }
        if ("single".equals(mode) && !intent.hasExtra("scenario")) scenario = "sdk_light";
        if (intent.hasExtra("workload_kind")) workloadKind = intent.getStringExtra("workload_kind");
        repetitions = getIntExtra(intent, "repetitions", repetitions);
        cooldownSeconds = getIntExtra(intent, "cooldown_seconds", cooldownSeconds);
        baselineRatePerSecond = getIntExtra(intent, "baseline_rate_per_second", baselineRatePerSecond);
        enableLog = intent.getBooleanExtra("enable_log", enableLog);
        enableRum = intent.getBooleanExtra("enable_rum", enableRum);
        enableTrace = intent.getBooleanExtra("enable_trace", enableTrace);
        enableSessionReplay = intent.getBooleanExtra("enable_session_replay", enableSessionReplay);
        useFileDataStore = intent.getBooleanExtra("enable_file_datastore", useFileDataStore);
        autoSync = intent.getBooleanExtra("auto_sync", autoSync);
        enableSdkDebugLog = intent.getBooleanExtra("enable_sdk_debug_log", enableSdkDebugLog);
        diagnosticSampleTimings = intent.getBooleanExtra("diagnostic_sample_timings", false);
        compress = intent.getBooleanExtra("compress", compress);
        allowDestructive = intent.getBooleanExtra("allow_destructive", allowDestructive);
        logSamplingRate = getFloatExtra(intent, "log_sampling_rate", logSamplingRate);
        traceSamplingRate = getFloatExtra(intent, "trace_sampling_rate", traceSamplingRate);
        pageSize = getIntExtra(intent, "page_size", pageSize);
        syncSleepTimeMs = getIntExtra(intent, "sync_sleep_time_ms", syncSleepTimeMs);
        logCacheLimitCount = getIntExtra(intent, "log_cache_limit_count", logCacheLimitCount);
        warmupSeconds = getIntExtra(intent, "warmup_seconds", warmupSeconds);
        durationSeconds = getIntExtra(intent, "duration_seconds", durationSeconds);
        lightRatePerSecond = getIntExtra(intent, "light_rate_per_second", lightRatePerSecond);
        mediumRatePerSecond = getIntExtra(intent, "medium_rate_per_second", mediumRatePerSecond);
        int flatRate = getIntExtra(intent, "rate_per_second", -1);
        if (intent.hasExtra("rate_per_second")) {
            if ((intent.hasExtra("light_rate_per_second") && lightRatePerSecond != flatRate)
                    || (intent.hasExtra("medium_rate_per_second") && mediumRatePerSecond != flatRate)) {
                throw new IllegalArgumentException("rate_per_second conflicts with explicit tier rates");
            }
            lightRatePerSecond = flatRate;
            mediumRatePerSecond = flatRate;
        }
        threadCount = getIntExtra(intent, "thread_count", threadCount);
        uploadSoftSeconds = getIntExtra(intent, "upload_soft_seconds", uploadSoftSeconds);
        uploadStepSeconds = getIntExtra(intent, "upload_step_seconds", uploadStepSeconds);
        uploadHardSeconds = getIntExtra(intent, "upload_hard_seconds", uploadHardSeconds);
        uploadSampleSeconds = getIntExtra(intent, "upload_sample_seconds", uploadSampleSeconds);
        uploadEmptySamples = getIntExtra(intent, "upload_empty_samples", uploadEmptySamples);
    }

    private static int getIntExtra(Intent intent, String key, int fallback) {
        if (!intent.hasExtra(key)) return fallback;
        Object raw = intent.getExtras().get(key);
        if (!(raw instanceof Integer)) {
            throw new IllegalArgumentException(key + " must be an integer Intent extra");
        }
        return (Integer) raw;
    }

    void validateAutomatedRun() {
        if (!"legacy".equals(workloadKind) && !browsing()) throw new IllegalArgumentException("Unknown workload kind");
        if (browsing() && (lightRatePerSecond != 1 || mediumRatePerSecond < 2
                || durationSeconds % 60 != 0 || warmupSeconds != 0 && warmupSeconds != 60
                || baselineRatePerSecond != 1 && baselineRatePerSecond != mediumRatePerSecond))
            throw new IllegalArgumentException("Browsing requires complete cycles, light baseline=1 and a distinct medium rate");
        if (uploadSoftSeconds < 1 || uploadStepSeconds < 1 || uploadHardSeconds < uploadSoftSeconds
                || uploadHardSeconds > 7200 || uploadSampleSeconds < 1 || uploadSampleSeconds > 10
                || uploadEmptySamples < 2 || uploadEmptySamples > 10)
            throw new IllegalArgumentException("Invalid upload drain policy");
        requireRange("duration_seconds", durationSeconds, 1, 1800);
        requireRange("warmup_seconds", warmupSeconds, 0, 60);
        requireRange("cooldown_seconds", cooldownSeconds, 0, 120);
        requireRange("repetitions", repetitions, 1, 20);
        requireRange("light_rate_per_second", lightRatePerSecond, 1, 500);
        requireRange("medium_rate_per_second", mediumRatePerSecond, 1, 500);
        requireRange("thread_count", threadCount, 1, 8);
        requireRange("baseline_rate_per_second", baselineRatePerSecond, 1, 500);
        requireRange("page_size", pageSize, 5, 10000);
        requireRange("sync_sleep_time_ms", syncSleepTimeMs, 0, 5000);
        requireRange("log_cache_limit_count", logCacheLimitCount, 1000, Integer.MAX_VALUE);
        requireSampling("log_sampling_rate", logSamplingRate);
        requireSampling("trace_sampling_rate", traceSamplingRate);
        if (enableSessionReplay && !enableRum) {
            throw new IllegalArgumentException("Session Replay requires RUM");
        }
    }

    private static void requireRange(String key, int value, int low, int high) {
        if (value < low || value > high) {
            throw new IllegalArgumentException(key + " must be in " + low + ".." + high);
        }
    }

    private static void requireSampling(String key, float value) {
        float percent = value * 100f;
        if (!Float.isFinite(percent) || percent < 0f || percent > 100f
                || Math.abs(percent - Math.round(percent)) > 0.0001f) {
            throw new IllegalArgumentException(key + " must represent an integer percentage in 0..100");
        }
    }

    void normalize() {
        if (rumAppId == null || rumAppId.trim().isEmpty()) {
            rumAppId = DEFAULT_RUM_APP_ID;
        }
        if (httpRequestUrl == null || httpRequestUrl.trim().isEmpty()) {
            httpRequestUrl = DEFAULT_HTTP_REQUEST_URL;
        } else {
            httpRequestUrl = httpRequestUrl.trim();
        }
        pageSize = Math.max(1, pageSize);
        syncSleepTimeMs = Math.max(0, Math.min(5000, syncSleepTimeMs));
        requireRange("log_cache_limit_count", logCacheLimitCount, 1000, Integer.MAX_VALUE);
        warmupSeconds = Math.max(0, warmupSeconds);
        durationSeconds = Math.max(1, durationSeconds);
        lightRatePerSecond = Math.max(1, lightRatePerSecond);
        mediumRatePerSecond = Math.max(1, mediumRatePerSecond);
        threadCount = Math.max(1, Math.min(8, threadCount));
        repetitions = Math.max(1, Math.min(20, repetitions));
        cooldownSeconds = Math.max(0, Math.min(120, cooldownSeconds));
        if (baselineRatePerSecond < 1) baselineRatePerSecond = lightRatePerSecond;
        logSamplingRate = clampSamplingRate(logSamplingRate);
        traceSamplingRate = clampSamplingRate(traceSamplingRate);
    }

    JSONObject toJson() throws JSONException {
        JSONObject json = new JSONObject();
        json.put("dataway_url_present", !isBlank(datawayUrl));
        json.put("client_token_present", !isBlank(clientToken));
        json.put("datakit_url_present", !isBlank(datakitUrl));
        json.put("http_request_url_present", !isBlank(httpRequestUrl));
        json.put("http_workload_id", httpWorkloadId);
        json.put("rum_app_id", rumAppId);
        json.put("enable_log", enableLog);
        json.put("log_sampling_rate", logSamplingRate);
        json.put("enable_rum", enableRum);
        json.put("enable_trace", enableTrace);
        json.put("trace_sampling_rate", traceSamplingRate);
        json.put("enable_session_replay", enableSessionReplay);
        json.put("use_file_datastore", useFileDataStore);
        json.put("auto_sync", autoSync);
        json.put("enable_sdk_debug_log", enableSdkDebugLog);
        json.put("android_diagnostics", new JSONObject().put("sample_timings", diagnosticSampleTimings));
        json.put("page_size", pageSize);
        json.put("sync_sleep_time_ms", syncSleepTimeMs);
        json.put("log_cache_limit_count", logCacheLimitCount);
        json.put("compress", compress);
        json.put("duration_seconds", durationSeconds);
        json.put("warmup_seconds", warmupSeconds);
        json.put("light_rate_per_second", lightRatePerSecond);
        json.put("medium_rate_per_second", mediumRatePerSecond);
        json.put("thread_count", threadCount);
        json.put("allow_destructive", allowDestructive);
        json.put("scenario", scenario);
        json.put("scenario_workload", new JSONObject().put("kind", workloadKind));
        json.put("mode", mode);
        json.put("repetitions", repetitions);
        json.put("cooldown_seconds", cooldownSeconds);
        json.put("baseline_rate_per_second", baselineRatePerSecond);
        json.put("upload_drain", new JSONObject().put("version", 1)
                .put("soft_seconds", uploadSoftSeconds).put("step_seconds", uploadStepSeconds)
                .put("hard_seconds", uploadHardSeconds).put("sample_seconds", uploadSampleSeconds)
                .put("empty_samples", uploadEmptySamples));
        return json;
    }

    String summaryText() {
        return "Log=" + enableLog
                + ", RUM=" + enableRum
                + ", Trace=" + enableTrace
                + ", logSamplingRate=" + logSamplingRate
                + ", logCacheLimitCount=" + logCacheLimitCount
                + ", traceSamplingRate=" + traceSamplingRate
                + ", FileDataStore=" + useFileDataStore
                + ", autoSync=" + autoSync
                + ", HTTP=" + (isBlank(httpRequestUrl) ? "empty" : "configured")
                + ", duration=" + durationSeconds + "s"
                + (browsing() ? ", Light=browsing script, Medium=" + mediumRatePerSecond + " mixed samples/s"
                             : ", rates=" + lightRatePerSecond + "/" + mediumRatePerSecond + "/s")
                + ", threads=" + threadCount;
    }

    static boolean isBlank(String value) {
        return value == null || value.trim().isEmpty();
    }

    private static float getFloatExtra(Intent intent, String key, float fallback) {
        if (!intent.hasExtra(key)) {
            return fallback;
        }
        Object raw = intent.getExtras() == null ? null : intent.getExtras().get(key);
        if (raw instanceof Number) {
            return ((Number) raw).floatValue();
        }
        if (raw instanceof String) {
            String value = ((String) raw).trim();
            if (isBlank(value)) throw new IllegalArgumentException(key + " must be a sampling fraction");
            try {
                return Float.parseFloat(value);
            } catch (NumberFormatException error) {
                throw new IllegalArgumentException(key + " must be a sampling fraction", error);
            }
        }
        try {
            return intent.getFloatExtra(key, fallback);
        } catch (ClassCastException error) {
            throw new IllegalArgumentException(key + " must be a sampling fraction", error);
        }
    }

    private static float clampSamplingRate(float value) {
        if (Float.isNaN(value)) {
            return 1f;
        }
        return Math.max(0f, Math.min(1f, value));
    }
}
