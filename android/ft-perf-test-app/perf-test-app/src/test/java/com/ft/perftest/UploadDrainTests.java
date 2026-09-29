package com.ft.perftest;

import org.json.JSONObject;
import org.junit.Test;
import com.ft.sdk.sessionreplay.SessionReplayFeature;
import com.ft.sdk.sessionreplay.SDKFeature;
import com.ft.sdk.sessionreplay.internal.recorder.NoOpRecorder;
import com.ft.sdk.sessionreplay.internal.recorder.SessionReplayRecorder;
import com.ft.sdk.sessionreplay.internal.async.RecordedDataQueueHandler;
import com.ft.sdk.sessionreplay.internal.storage.ConsentAwareStorage;
import java.util.Collection;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import static org.junit.Assert.*;

public class UploadDrainTests {
    private JSONObject observedEmpty() throws Exception {
        JSONObject value = new JSONObject().put("readable", true);
        for (String key : UploadDrain.EMPTY_KEYS) value.put(key, 0);
        return value;
    }

    @Test public void pendingLostAndUnobservedDataBlockContinuation() throws Exception {
        assertTrue(UploadDrain.empty(observedEmpty()));
        assertFalse(UploadDrain.empty(observedEmpty().put("readable", false)));
        for (String key : UploadDrain.EMPTY_KEYS) {
            for (Object value : new Object[]{JSONObject.NULL, 1, -1, "0", false}) {
                assertFalse(key, UploadDrain.empty(observedEmpty().put(key, value)));
            }
        }
    }

    @Test public void progressExtendsOnlyTheRecentWindowAndStopsAtHardLimit() throws Exception {
        assertTrue(NativeUploadDrain.progressAllowsExtension(120000, 30000, 300000, 100000));
        assertFalse(NativeUploadDrain.progressAllowsExtension(150000, 30000, 300000, 100000));
        assertFalse(NativeUploadDrain.progressAllowsExtension(300000, 30000, 300000, 299000));
        assertEquals(300, NativeUploadDrain.policy(120, 30, 300, 1, 3).getInt("hard_seconds"));
        try {
            NativeUploadDrain.policy(120, 30, 119, 1, 3);
            fail("Hard limit below soft limit must be rejected");
        } catch (IllegalArgumentException expected) { }
    }

    @Test public void sdkUploadProgressRemainsObservableWhileProducerBarrierIsBusy() throws Exception {
        JSONObject counters = new JSONObject().put("rum.upload_end.success", 2)
                .put("log.upload_end.success", 1).put("other.upload_end.success", 7);
        JSONObject diagnostics = new JSONObject().put("incomplete", false)
                .put("omitted_records", 0).put("last_error", JSONObject.NULL)
                .put("counters", counters);
        long before = NativeUploadDrain.successfulSdkUploads(diagnostics);
        assertEquals(3, before);
        counters.put("other.upload_end.success", 8);
        assertEquals(before, NativeUploadDrain.successfulSdkUploads(diagnostics));
        counters.put("rum.upload_end.success", 3);
        assertTrue(NativeUploadDrain.successfulSdkUploads(diagnostics) > before);
        assertTrue(NativeUploadDrain.progressAllowsExtension(120000, 30000, 300000, 110000));

        diagnostics.put("omitted_records", 1);
        try {
            NativeUploadDrain.successfulSdkUploads(diagnostics);
            fail("Incomplete transport diagnostics must not extend observation");
        } catch (IllegalStateException expected) { }
    }

    @Test public void timedOutProducerBarrierReusesItsQueuedTicket() throws Exception {
        ExecutorService worker = Executors.newSingleThreadExecutor();
        CountDownLatch release = new CountDownLatch(1);
        try {
            worker.submit(() -> { release.await(); return null; });
            Future<?>[] pending = new Future<?>[1];
            try {
                NativeUploadDrain.barrier(worker, pending, 0, 10);
                fail("A blocked producer must time out");
            } catch (TimeoutException expected) { }
            Future<?> original = pending[0];
            try {
                NativeUploadDrain.barrier(worker, pending, 0, 10);
                fail("The same blocked producer must still time out");
            } catch (TimeoutException expected) { }
            assertSame(original, pending[0]);
            release.countDown();
            NativeUploadDrain.barrier(worker, pending, 0, 1000);
            assertTrue(original.isDone());
        } finally {
            release.countDown();
            worker.shutdownNow();
            assertTrue(worker.awaitTermination(2, TimeUnit.SECONDS));
        }
    }

    @Test public void uploadAcceptanceRequiresSdkSuccessAndStableEmptyQueues() throws Exception {
        JSONObject queues = observedEmpty().put("empty", true).put("upload_success_count", 441);
        JSONObject boundary = new JSONObject().put("version", 4).put("status", "queue_empty")
                .put("producer_closed", true).put("next_round_blocked", false)
                .put("drain_policy", NativeUploadDrain.policy(120, 30, 300, 1, 3))
                .put("consecutive_empty_samples", 3).put("queue_snapshot", queues);
        assertTrue(NativeUploadDrain.deliveryConfirmed(boundary));
        // Retried transport errors do not negate eventual success without losses.
        queues.put("upload_failure_count", 2);
        assertTrue(NativeUploadDrain.deliveryConfirmed(boundary));
        for (Object value : new Object[]{JSONObject.NULL, 0, -1, "441", true, 0.5}) {
            queues.put("upload_success_count", value);
            assertFalse(NativeUploadDrain.deliveryConfirmed(boundary));
        }
        queues.put("upload_success_count", 441);
        for (String key : NativeUploadDrain.EMPTY_KEYS) {
            queues.put(key, 1);
            assertFalse(key, NativeUploadDrain.deliveryConfirmed(boundary));
            queues.put(key, 0);
        }
        boundary.put("consecutive_empty_samples", 2);
        assertFalse(NativeUploadDrain.deliveryConfirmed(boundary));
        boundary.put("consecutive_empty_samples", 3).put("producer_closed", false);
        assertFalse(NativeUploadDrain.deliveryConfirmed(boundary));
        assertFalse(NativeUploadDrain.deliveryConfirmed(null));
    }

    @Test public void externalRecorderUsesActualSdkNoOpShape() throws Exception {
        // alpha06 uses this concrete class for externalRecorderMode. It has no capture queue.
        NoOpRecorder external = new NoOpRecorder();
        assertNull(NativeUploadDrain.recorderQueueField(external.getClass(), false));
        try {
            NativeUploadDrain.recorderQueueField(external.getClass(), true);
            fail("An unexpected NoOp recorder must not be interpreted as an empty native queue");
        } catch (IllegalStateException expected) { }
        try {
            NativeUploadDrain.recorderQueueField(Object.class, false);
            fail("Unknown recorder shapes must fail closed");
        } catch (IllegalStateException expected) { }
    }

    @Test public void pinnedSdkCaptureAndStorageFieldsRemainReadable() throws Exception {
        // Inspect the real linked AAR classes, not a fixture that repeats our assumptions.
        assertEquals(RecordedDataQueueHandler.class,
                NativeUploadDrain.recorderQueueField(SessionReplayRecorder.class, true).getType());
        assertEquals(boolean.class, SessionReplayFeature.class.getDeclaredField("enableNativeRecorder").getType());
        assertEquals(AtomicBoolean.class, SessionReplayFeature.class.getDeclaredField("initialized").getType());
        assertTrue(ExecutorService.class.isAssignableFrom(
                RecordedDataQueueHandler.class.getDeclaredField("executorService").getType()));
        assertTrue(Collection.class.isAssignableFrom(
                RecordedDataQueueHandler.class.getDeclaredField("recordedDataQueue").getType()));
        for (String name : new String[]{"storage", "webStorage"}) {
            assertTrue(SDKFeature.class.getDeclaredField(name).getType().isAssignableFrom(ConsentAwareStorage.class));
        }
        assertTrue(ExecutorService.class.isAssignableFrom(
                ConsentAwareStorage.class.getDeclaredField("executorService").getType()));
        for (String name : new String[]{"grantedOrchestrator", "pendingOrchestrator", "errorSessionOrchestrator"}) {
            assertTrue(Collection.class.isAssignableFrom(ConsentAwareStorage.class.getDeclaredField(name)
                    .getType().getMethod("getAllFiles").getReturnType()));
        }
    }
}
