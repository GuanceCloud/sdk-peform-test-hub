package com.ft.perftest;

import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import com.ft.sdk.FTRUMGlobalManager;
import com.ft.sdk.FTSdk;
import com.ft.sdk.SessionReplayManager;
import com.ft.sdk.TrackLogManager;
import com.ft.sdk.garble.bean.DataType;
import com.ft.sdk.garble.db.FTDataStoreManager;
import com.ft.sdk.garble.threadpool.DataProcessThreadPool;
import com.ft.sdk.garble.threadpool.EventConsumerThreadPool;
import com.ft.sdk.garble.threadpool.LogConsumerThreadPool;
import com.ft.sdk.sessionreplay.internal.recorder.NoOpRecorder;
import com.ft.sdk.sessionreplay.internal.recorder.SessionReplayRecorder;
import org.json.JSONObject;
import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Collection;
import java.util.Iterator;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.locks.Lock;

/** Pinned SDK queue observations, not ingestion receipts or permission to clear data. */
final class NativeUploadDrain {
    interface DiagnosticsSource { JSONObject snapshot() throws Exception; }
    interface SampleSink { void append(JSONObject snapshot) throws Exception; }
    static final int TIMEOUT_SECONDS = 120;
    static final String[] EMPTY_KEYS = {"storage_record_count", "replay_pending_file_count",
            "pending_worker_count", "inflight_request_count", "discard_count", "upload_rejected_count"};

    static boolean empty(JSONObject snapshot) {
        if (!snapshot.optBoolean("readable", false)) return false;
        for (String key : EMPTY_KEYS) {
            Object value = snapshot.opt(key);
            if (!(value instanceof Number) || ((Number) value).doubleValue() != 0) return false;
        }
        return true;
    }

    static JSONObject drain(boolean replayEnabled, boolean rumEnabled, DiagnosticsSource traffic,
                            String runId, SampleSink samples) throws Exception {
        long started = SystemClock.elapsedRealtime();
        JSONObject snapshot = new JSONObject().put("readable", false);
        String status = "timeout";
        int consecutive = 0;
        long lastRetryReset = -15000;
        int retryResets = 0;
        try {
            if (!"1.7.6-alpha07".equals(FTSdk.AGENT_VERSION)) throw new IllegalStateException("Unsupported SDK queue adapter");
            stopProducers(replayEnabled, rumEnabled);
            while (SystemClock.elapsedRealtime() - started < TIMEOUT_SECONDS * 1000L) {
                // Sync producer queues before flushing, including the final view update.
                try {
                    barrier(EventConsumerThreadPool.get().getExecutor());
                    barrier(LogConsumerThreadPool.get().getExecutor());
                    barrier(DataProcessThreadPool.get().getExecutor());
                } catch (TimeoutException busy) {
                    consecutive = 0;
                    snapshot = new JSONObject().put("readable", false).put("empty", false)
                            .put("reason", "Producer barrier still busy; retry within drain deadline")
                            .put("elapsed_ms", SystemClock.elapsedRealtime() - started);
                    samples.append(snapshot);
                    continue;
                }
                // This pinned SDK's void flush does not reset an exhausted retry
                // budget. Retry only during drain, bounded by the same deadline;
                // preserve both queued data and all diagnostic failure counters.
                long elapsed = SystemClock.elapsedRealtime() - started;
                if (elapsed - lastRetryReset >= 15000) {
                    Object manager = com.ft.sdk.SyncTaskManager.get();
                    Method reset = manager.getClass().getDeclaredMethod("initRetryStates");
                    reset.setAccessible(true);
                    reset.invoke(manager);
                    lastRetryReset = elapsed;
                    retryResets++;
                }
                FTSdk.flushSyncData();
                snapshot = snapshot(replayEnabled, traffic);
                snapshot.put("elapsed_ms", SystemClock.elapsedRealtime() - started);
                snapshot.put("empty", empty(snapshot));
                samples.append(snapshot);
                if (snapshot.optLong("discard_count") > 0 || snapshot.optLong("upload_rejected_count") > 0) {
                    status = "failed";
                    break;
                }
                consecutive = empty(snapshot) ? consecutive + 1 : 0;
                if (consecutive >= 3) { status = "queue_empty"; break; }
                Thread.sleep(1000);
            }
        } catch (Exception error) {
            status = "unverified";
            snapshot.put("readable", false).put("reason", error.getClass().getSimpleName());
            samples.append(snapshot);
        }
        return new JSONObject().put("version", 3).put("run_id", runId)
                .put("policy", "preserved_storage_queue_drain_v1").put("status", status)
                .put("consecutive_empty_samples", consecutive).put("required_empty_samples", 3)
                .put("timeout_seconds", TIMEOUT_SECONDS).put("drain_duration_ms", SystemClock.elapsedRealtime() - started)
                .put("retry_budget_resets", retryResets).put("retry_policy", "pinned_sdk_reset_every_15s_during_drain_only")
                .put("queue_snapshot", snapshot).put("sdk_storage_retained", true)
                .put("safe_to_clear_sdk_storage", false).put("next_round_blocked", !"queue_empty".equals(status))
                .put("pending_event_count", JSONObject.NULL).put("acknowledged_event_count", JSONObject.NULL)
                .put("reason", "queue_empty".equals(status) ? "Observed queues settled; backend ingestion remains unknown"
                        : "Uploads did not settle; preserve uploader/storage and inspect upload-drain.jsonl");
    }

    private static Object field(Object target, String name) throws Exception {
        Field field = target.getClass().getDeclaredField(name);
        field.setAccessible(true);
        return field.get(target);
    }

    /** The pinned external recorder has no native capture queue, but still uses Replay storage. */
    static Field recorderQueueField(Class<?> recorderType, boolean nativeRecorderEnabled) throws Exception {
        if (recorderType == NoOpRecorder.class && !nativeRecorderEnabled) return null;
        if (recorderType != SessionReplayRecorder.class)
            throw new IllegalStateException("Unsupported Replay recorder queue adapter");
        Field queue = recorderType.getDeclaredField("recordedDataQueueHandler");
        queue.setAccessible(true);
        return queue;
    }

    private static void barrier(ExecutorService executor) throws Exception {
        executor.submit(() -> {}).get(5, TimeUnit.SECONDS);
    }

    private static void stopProducers(boolean replayEnabled, boolean rumEnabled) throws Exception {
        if (replayEnabled) {
            Object feature = SessionReplayManager.get().getFeature("session-replay").unwrap();
            Method stop = feature.getClass().getDeclaredMethod("stopRecording");
            stop.setAccessible(true);
            CountDownLatch done = new CountDownLatch(1);
            AtomicReference<Exception> failure = new AtomicReference<>();
            Handler main = new Handler(Looper.getMainLooper());
            main.post(() -> {
                try { stop.invoke(feature); } catch (Exception error) { failure.set(error); }
                // Join any recorder stop work posted by stopRecording itself.
                main.post(done::countDown);
            });
            if (!done.await(5, TimeUnit.SECONDS)) throw new IllegalStateException("Replay stop timed out");
            if (failure.get() != null) throw failure.get();
        }
        if (rumEnabled) FTRUMGlobalManager.get().stopView();
    }

    private static JSONObject snapshot(boolean replayEnabled, DiagnosticsSource traffic) throws Exception {
        int records = FTDataStoreManager.get().queryTotalCount(DataType.values());
        if (records < 0) throw new IllegalStateException("Storage count unavailable");
        int workers = 0;
        Object logger = TrackLogManager.get();
        Lock lock = (Lock) field(logger, "bufferLock");
        lock.lock();
        try { workers += ((Collection<?>) field(logger, "logBatchBuffer")).size(); }
        finally { lock.unlock(); }
        workers += ((Collection<?>) field(logger, "logQueue")).size();
        int replayFiles = 0;
        String replayRecorder = "not_enabled";
        if (replayEnabled) {
            Object feature = SessionReplayManager.get().getFeature("session-replay").unwrap();
            if (!((AtomicBoolean) field(feature, "initialized")).get())
                throw new IllegalStateException("Replay feature is not initialized");
            Object recorder = field(feature, "sessionReplayRecorder");
            if (recorder == null) throw new IllegalStateException("Replay recorder unavailable");
            Field queueField = recorderQueueField(recorder.getClass(), (Boolean) field(feature, "enableNativeRecorder"));
            replayRecorder = queueField == null ? "external" : "native";
            if (queueField != null) {
                Object handler = queueField.get(recorder);
                barrier((ExecutorService) field(handler, "executorService"));
                synchronized (handler) { workers += ((Collection<?>) field(handler, "recordedDataQueue")).size(); }
            }
            for (String name : new String[]{"session-replay", "session-replay-resources"}) {
                Object sdkFeature = SessionReplayManager.get().getFeature(name);
                if (sdkFeature == null) throw new IllegalStateException("Replay feature unavailable");
                for (String storageName : new String[]{"storage", "webStorage"}) {
                    Object storage = field(sdkFeature, storageName);
                    if (storage == null) continue;
                    barrier((ExecutorService) field(storage, "executorService"));
                    for (String directory : new String[]{"grantedOrchestrator", "pendingOrchestrator", "errorSessionOrchestrator"}) {
                        Object orchestrator = field(storage, directory);
                        if (orchestrator == null) continue;
                        Collection<?> files = (Collection<?>) orchestrator.getClass().getMethod("getAllFiles").invoke(orchestrator);
                        for (Object file : files) if (((File) file).length() > 0) replayFiles++;
                    }
                }
            }
        }
        JSONObject diagnostics = traffic.snapshot().getJSONObject("summary");
        if (diagnostics.optBoolean("incomplete", true) || diagnostics.optLong("omitted_records", -1) != 0
                || !diagnostics.isNull("last_error")) throw new IllegalStateException("Diagnostics incomplete");
        JSONObject counters = diagnostics.getJSONObject("counters");
        long discards = 0, rejected = 0, failures = 0;
        Iterator<String> keys = counters.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            if (key.endsWith(".discard.observations")) discards += counters.getLong(key);
            if (key.endsWith(".reason.non_retryable_response")) rejected += counters.getLong(key);
            if (key.endsWith(".upload_end.failure")) failures += counters.getLong(key);
        }
        long inflight = diagnostics.getLong("in_flight_uploads");
        return new JSONObject().put("readable", inflight >= 0)
                .put("replay_recorder", replayRecorder)
                .put("storage_record_count", records).put("replay_pending_file_count", replayFiles)
                .put("pending_worker_count", workers).put("inflight_request_count", inflight)
                .put("discard_count", discards).put("upload_rejected_count", rejected)
                .put("http_400_count", JSONObject.NULL).put("upload_failure_count", failures)
                .put("diagnostics", diagnostics);
    }
}
