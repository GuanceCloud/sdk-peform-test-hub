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
import org.json.JSONArray;
import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Collection;
import java.util.Iterator;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.locks.Lock;

/** Pinned SDK queue observations, not ingestion receipts or permission to clear data. */
final class NativeUploadDrain {
    interface DiagnosticsSource { JSONObject snapshot() throws Exception; }
    interface SampleSink { void append(JSONObject snapshot) throws Exception; }
    static final int TIMEOUT_SECONDS = 300;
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

    /** Called with this observer's boundary; success excludes resource-check HTTP. */
    static boolean deliveryConfirmed(JSONObject boundary) {
        if (boundary == null || !"queue_empty".equals(boundary.optString("status"))
                || boundary.optInt("version") != 4 || !boundary.optBoolean("producer_closed")
                || boundary.optBoolean("next_round_blocked", true)) return false;
        JSONObject policy = boundary.optJSONObject("drain_policy");
        JSONObject queues = boundary.optJSONObject("queue_snapshot");
        if (policy == null || policy.optInt("empty_samples") < 2
                || boundary.optInt("consecutive_empty_samples") < policy.optInt("empty_samples")
                || queues == null || !queues.optBoolean("empty") || !empty(queues)) return false;
        Object successes = queues.opt("upload_success_count");
        return successes instanceof Number && ((Number) successes).longValue() > 0
                && ((Number) successes).doubleValue() == ((Number) successes).longValue();
    }

    static JSONObject drain(boolean replayEnabled, boolean rumEnabled, DiagnosticsSource traffic,
                            String runId, SampleSink samples) throws Exception {
        return drain(replayEnabled, rumEnabled, traffic, runId, samples, policy(120, 30, 300, 1, 3));
    }

    static JSONObject policy(int soft, int step, int hard, int sample, int emptySamples) throws Exception {
        if (soft < 1 || soft > 3600 || step < 1 || step > 600 || hard < soft || hard > 7200 || sample < 1 || sample > 10
                || emptySamples < 2 || emptySamples > 10) throw new IllegalArgumentException("Invalid upload drain policy");
        return new JSONObject().put("version", 1).put("soft_seconds", soft).put("step_seconds", step)
                .put("hard_seconds", hard).put("sample_seconds", sample).put("empty_samples", emptySamples);
    }

    static boolean progressAllowsExtension(long deadlineMs, long stepMs, long hardMs, long progressAtMs) {
        return deadlineMs < hardMs && progressAtMs >= Math.max(0, deadlineMs - stepMs);
    }

    static JSONObject drain(boolean replayEnabled, boolean rumEnabled, DiagnosticsSource traffic,
                            String runId, SampleSink samples, JSONObject policy) throws Exception {
        int softSeconds = policy.getInt("soft_seconds"), stepSeconds = policy.getInt("step_seconds");
        int hardSeconds = policy.getInt("hard_seconds"), sampleSeconds = policy.getInt("sample_seconds");
        int requiredEmpty = policy.getInt("empty_samples");
        long started = SystemClock.elapsedRealtime();
        JSONObject snapshot = new JSONObject().put("readable", false);
        String status = "timeout";
        int consecutive = 0;
        long lastRetryReset = -15000;
        int retryResets = 0;
        long deadline = softSeconds * 1000L;
        long progressAt = -1;
        long priorPending = Long.MAX_VALUE, priorSuccess = -1;
        Future<?>[] producerBarriers = new Future<?>[3];
        try {
            if (!"1.7.6-alpha08".equals(FTSdk.AGENT_VERSION)) throw new IllegalStateException("Unsupported SDK queue adapter");
            stopProducers(replayEnabled, rumEnabled);
            while (SystemClock.elapsedRealtime() - started < hardSeconds * 1000L) {
                long now = SystemClock.elapsedRealtime() - started;
                if (now >= deadline) {
                    if (!progressAllowsExtension(deadline, stepSeconds * 1000L, hardSeconds * 1000L, progressAt)) break;
                    deadline = Math.min(hardSeconds * 1000L, deadline + stepSeconds * 1000L);
                }
                // Sync producer queues before flushing, including the final view update.
                String producerBarrier = "event_consumer";
                try {
                    barrier(EventConsumerThreadPool.get().getExecutor(), producerBarriers, 0, 5000);
                    producerBarrier = "log_consumer";
                    barrier(LogConsumerThreadPool.get().getExecutor(), producerBarriers, 1, 5000);
                    producerBarrier = "data_process";
                    barrier(DataProcessThreadPool.get().getExecutor(), producerBarriers, 2, 5000);
                } catch (TimeoutException busy) {
                    consecutive = 0;
                    snapshot = new JSONObject().put("readable", false).put("empty", false)
                            .put("reason", "Producer barrier still busy; retry within drain deadline")
                            .put("producer_barrier", producerBarrier)
                            .put("elapsed_ms", SystemClock.elapsedRealtime() - started)
                            .put("deadline_ms", deadline).put("version", 4).put("run_id", runId)
                            .put("producer_closed", true).put("useful_progress", false);
                    // Transport diagnostics are independent of the producer queues.
                    // Their successful SDK uploads can extend observation, but can
                    // never establish that the unobserved queues are empty.
                    try {
                        long successes = successfulSdkUploads(traffic.snapshot().getJSONObject("summary"));
                        if (priorSuccess >= 0 && successes < priorSuccess)
                            throw new IllegalStateException("Upload success counter regressed");
                        boolean progress = priorSuccess >= 0 && successes > priorSuccess;
                        priorSuccess = successes;
                        if (progress) progressAt = SystemClock.elapsedRealtime() - started;
                        snapshot.put("upload_success_count", successes).put("useful_progress", progress);
                    } catch (Exception unavailable) {
                        snapshot.put("transport_progress_unavailable", unavailable.getClass().getSimpleName());
                    }
                    samples.append(snapshot);
                    Thread.sleep(sampleSeconds * 1000L);
                    continue;
                }
                // Reuse timed-out tickets until they complete; only start another
                // barrier round after all three producer queues have caught up.
                producerBarriers = new Future<?>[3];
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
                elapsed = SystemClock.elapsedRealtime() - started;
                long pending = snapshot.getLong("storage_record_count") + snapshot.getLong("replay_pending_file_count")
                        + snapshot.getLong("pending_worker_count") + snapshot.getLong("inflight_request_count");
                long success = snapshot.optLong("upload_success_count", 0);
                boolean progress = pending < priorPending || (priorSuccess >= 0 && success > priorSuccess);
                if (progress) progressAt = elapsed;
                priorPending = pending; priorSuccess = success;
                snapshot.put("elapsed_ms", elapsed).put("deadline_ms", deadline)
                        .put("useful_progress", progress).put("producer_closed", true)
                        .put("run_id", runId).put("version", 4);
                snapshot.put("empty", empty(snapshot));
                samples.append(snapshot);
                if (snapshot.optLong("discard_count") > 0 || snapshot.optLong("upload_rejected_count") > 0) {
                    status = "failed";
                    break;
                }
                consecutive = empty(snapshot) ? consecutive + 1 : 0;
                if (consecutive >= requiredEmpty) { status = "queue_empty"; break; }
                Thread.sleep(sampleSeconds * 1000L);
            }
        } catch (Exception error) {
            status = "unverified";
            snapshot.put("readable", false).put("reason", error.getClass().getSimpleName());
            samples.append(snapshot);
        }
        return new JSONObject().put("version", 4).put("run_id", runId)
                .put("policy", "progress_aware_queue_drain_v1").put("drain_policy", policy).put("status", status)
                .put("consecutive_empty_samples", consecutive).put("required_empty_samples", requiredEmpty)
                .put("timeout_seconds", hardSeconds).put("drain_duration_ms", SystemClock.elapsedRealtime() - started)
                .put("retry_budget_resets", retryResets).put("retry_policy", "pinned_sdk_reset_every_15s_during_drain_only")
                .put("queue_snapshot", snapshot).put("sdk_storage_retained", true)
                .put("producer_closed", true)
                .put("queue_coverage", new JSONArray().put("aggregate_sdk_database")
                        .put("replay_resource_files").put("inflight_sdk_requests").put("producer_workers"))
                .put("safe_to_clear_sdk_storage", false).put("next_round_blocked", !"queue_empty".equals(status))
                .put("pending_event_count", JSONObject.NULL).put("acknowledged_event_count", JSONObject.NULL)
                .put("reason", "queue_empty".equals(status) ? "Observed queues settled; confirm SDK upload success separately; backend ingestion is outside test scope"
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

    static void barrier(ExecutorService executor, Future<?>[] pending, int index, long timeoutMs) throws Exception {
        if (pending[index] == null) pending[index] = executor.submit(() -> {});
        pending[index].get(timeoutMs, TimeUnit.MILLISECONDS);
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
        long successes = successfulSdkUploads(diagnostics);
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
                .put("upload_success_count", successes)
                .put("diagnostics", diagnostics);
    }

    static long successfulSdkUploads(JSONObject diagnostics) throws Exception {
        if (diagnostics.optBoolean("incomplete", true) || diagnostics.optLong("omitted_records", -1) != 0
                || !diagnostics.isNull("last_error")) throw new IllegalStateException("Diagnostics incomplete");
        JSONObject counters = diagnostics.getJSONObject("counters");
        long successes = 0;
        Iterator<String> keys = counters.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            // The "other" bucket can contain Replay resource checks.
            if (key.endsWith(".upload_end.success") && !key.startsWith("other.")) {
                long count = counters.getLong(key);
                if (count < 0) throw new IllegalStateException("Negative upload success count");
                successes = Math.addExact(successes, count);
            }
        }
        return successes;
    }
}
