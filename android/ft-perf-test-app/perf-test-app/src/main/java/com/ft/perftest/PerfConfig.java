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
    String rumAppId = DEFAULT_RUM_APP_ID;
    boolean enableLog = true;
    boolean enableRum = true;
    boolean enableTrace = true;
    boolean enableSessionReplay = true;
    boolean useFileDataStore = true;
    boolean autoSync = true;
    boolean compress = true;
    boolean allowDestructive = false;
    float logSamplingRate = 1f;
    float traceSamplingRate = 1f;
    int pageSize = 10;
    int syncSleepTimeMs = 0;
    int durationSeconds = 60;
    int warmupSeconds = 10;
    int cooldownSeconds = 15;
    int repetitions = 3;
    int baselineRatePerSecond = -1;
    String mode = "";
    String launchId = "";
    int lightRatePerSecond = 20;
    int mediumRatePerSecond = 80;
    int threadCount = 8;
    String scenario = "all";

    static PerfConfig load(Context context, Intent intent) {
        PerfConfig config = new PerfConfig();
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
        config.compress = sp.getBoolean("compress", config.compress);
        config.allowDestructive = sp.getBoolean("allowDestructive", config.allowDestructive);
        config.logSamplingRate = sp.getFloat("logSamplingRate", config.logSamplingRate);
        config.traceSamplingRate = sp.getFloat("traceSamplingRate", config.traceSamplingRate);
        config.pageSize = sp.getInt("pageSize", config.pageSize);
        config.syncSleepTimeMs = sp.getInt("syncSleepTimeMs", config.syncSleepTimeMs);
        config.warmupSeconds = sp.getInt("warmupSeconds", config.warmupSeconds);
        config.durationSeconds = sp.getInt("durationSeconds", config.durationSeconds);
        config.lightRatePerSecond = sp.getInt("lightRatePerSecond", config.lightRatePerSecond);
        config.mediumRatePerSecond = sp.getInt("mediumRatePerSecond", config.mediumRatePerSecond);
        config.threadCount = sp.getInt("threadCount", config.threadCount);
        config.scenario = sp.getString("scenario", config.scenario);
        config.applyIntent(intent);
        config.normalize();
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
                .putBoolean("compress", compress)
                .putBoolean("allowDestructive", allowDestructive)
                .putFloat("logSamplingRate", logSamplingRate)
                .putFloat("traceSamplingRate", traceSamplingRate)
                .putInt("pageSize", pageSize)
                .putInt("syncSleepTimeMs", syncSleepTimeMs)
                .putInt("warmupSeconds", warmupSeconds)
                .putInt("durationSeconds", durationSeconds)
                .putInt("lightRatePerSecond", lightRatePerSecond)
                .putInt("mediumRatePerSecond", mediumRatePerSecond)
                .putInt("threadCount", threadCount)
                .putString("scenario", scenario)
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
        rumAppId = intent.getStringExtra("rum_app_id") != null ? intent.getStringExtra("rum_app_id") : rumAppId;
        scenario = intent.getStringExtra("scenario") != null ? intent.getStringExtra("scenario") : scenario;
        mode = intent.getStringExtra("mode") != null ? intent.getStringExtra("mode") : mode;
        launchId = intent.getStringExtra("launch_id") != null ? intent.getStringExtra("launch_id") : launchId;
        if ("single".equals(mode) && !intent.hasExtra("scenario")) scenario = "sdk_light";
        repetitions = intent.getIntExtra("repetitions", repetitions);
        cooldownSeconds = intent.getIntExtra("cooldown_seconds", cooldownSeconds);
        baselineRatePerSecond = intent.getIntExtra("baseline_rate_per_second", baselineRatePerSecond);
        enableLog = intent.getBooleanExtra("enable_log", enableLog);
        enableRum = intent.getBooleanExtra("enable_rum", enableRum);
        enableTrace = intent.getBooleanExtra("enable_trace", enableTrace);
        enableSessionReplay = intent.getBooleanExtra("enable_session_replay", enableSessionReplay);
        useFileDataStore = intent.getBooleanExtra("enable_file_datastore", useFileDataStore);
        autoSync = intent.getBooleanExtra("auto_sync", autoSync);
        compress = intent.getBooleanExtra("compress", compress);
        allowDestructive = intent.getBooleanExtra("allow_destructive", allowDestructive);
        logSamplingRate = getFloatExtra(intent, "log_sampling_rate", logSamplingRate);
        traceSamplingRate = getFloatExtra(intent, "trace_sampling_rate", traceSamplingRate);
        pageSize = intent.getIntExtra("page_size", pageSize);
        syncSleepTimeMs = intent.getIntExtra("sync_sleep_time_ms", syncSleepTimeMs);
        warmupSeconds = intent.getIntExtra("warmup_seconds", warmupSeconds);
        durationSeconds = intent.getIntExtra("duration_seconds", durationSeconds);
        lightRatePerSecond = intent.getIntExtra("light_rate_per_second", lightRatePerSecond);
        mediumRatePerSecond = intent.getIntExtra("medium_rate_per_second", mediumRatePerSecond);
        int flatRate = intent.getIntExtra("rate_per_second", -1);
        if (flatRate > 0) {
            lightRatePerSecond = flatRate;
            mediumRatePerSecond = flatRate;
        }
        threadCount = intent.getIntExtra("thread_count", threadCount);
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
        json.put("rum_app_id", rumAppId);
        json.put("enable_log", enableLog);
        json.put("log_sampling_rate", logSamplingRate);
        json.put("enable_rum", enableRum);
        json.put("enable_trace", enableTrace);
        json.put("trace_sampling_rate", traceSamplingRate);
        json.put("enable_session_replay", enableSessionReplay);
        json.put("use_file_datastore", useFileDataStore);
        json.put("auto_sync", autoSync);
        json.put("page_size", pageSize);
        json.put("sync_sleep_time_ms", syncSleepTimeMs);
        json.put("compress", compress);
        json.put("duration_seconds", durationSeconds);
        json.put("warmup_seconds", warmupSeconds);
        json.put("light_rate_per_second", lightRatePerSecond);
        json.put("medium_rate_per_second", mediumRatePerSecond);
        json.put("thread_count", threadCount);
        json.put("allow_destructive", allowDestructive);
        json.put("scenario", scenario);
        json.put("mode", mode);
        json.put("repetitions", repetitions);
        json.put("cooldown_seconds", cooldownSeconds);
        json.put("baseline_rate_per_second", baselineRatePerSecond);
        return json;
    }

    String summaryText() {
        return "Log=" + enableLog
                + ", RUM=" + enableRum
                + ", Trace=" + enableTrace
                + ", logSamplingRate=" + logSamplingRate
                + ", traceSamplingRate=" + traceSamplingRate
                + ", FileDataStore=" + useFileDataStore
                + ", autoSync=" + autoSync
                + ", HTTP=" + (isBlank(httpRequestUrl) ? "empty" : "configured")
                + ", duration=" + durationSeconds + "s"
                + ", rates=" + lightRatePerSecond + "/" + mediumRatePerSecond + "/s"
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
            if (isBlank(value)) {
                return fallback;
            }
            try {
                return Float.parseFloat(value);
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        try {
            return intent.getFloatExtra(key, fallback);
        } catch (ClassCastException ignored) {
            return fallback;
        }
    }

    private static float clampSamplingRate(float value) {
        if (Float.isNaN(value)) {
            return 1f;
        }
        return Math.max(0f, Math.min(1f, value));
    }
}
