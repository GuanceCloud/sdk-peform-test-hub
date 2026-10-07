package com.ft.perftest;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.view.Choreographer;
import android.view.WindowManager;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.util.ArrayList;

/** Foreground Choreographer observations; these are not presented-frame counts. */
final class FrameSampler implements Choreographer.FrameCallback {
    private static boolean foreground;
    private static FrameSampler active;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Window window = new Window();
    private final double displayHz;
    private final double maximumHz;
    private boolean running;

    FrameSampler(Context context) {
        WindowManager manager = (WindowManager) context.getSystemService(Context.WINDOW_SERVICE);
        displayHz = manager == null ? 0 : manager.getDefaultDisplay().getRefreshRate();
        maximumHz = manager == null ? 0 : maximumRefreshRate(manager.getDefaultDisplay().getSupportedRefreshRates());
    }

    static synchronized void setForeground(boolean value) {
        foreground = value;
        if (active != null) active.window.foreground(value, System.nanoTime());
    }

    void start() {
        main.post(() -> {
            synchronized (FrameSampler.class) {
                running = true; active = this;
                window.foreground(foreground, System.nanoTime());
            }
            Choreographer.getInstance().postFrameCallback(this);
        });
    }

    void stop() {
        main.post(() -> {
            synchronized (FrameSampler.class) {
                running = false;
                if (active == this) active = null;
                window.foreground(false, System.nanoTime());
            }
            Choreographer.getInstance().removeFrameCallback(this);
        });
    }

    void resetPhase() { window.reset(System.nanoTime()); }

    JSONObject snapshot() throws JSONException {
        return window.snapshot(System.nanoTime())
                .put("source", "Choreographer_callback")
                .put("display_refresh_rate_hz", displayHz > 0 ? displayHz : JSONObject.NULL)
                .put("display_maximum_fps", maximumHz > 0 ? maximumHz : JSONObject.NULL)
                .put("display_cadence_source", "Display_getRefreshRate_getSupportedRefreshRates")
                .put("render_target_fps", JSONObject.NULL)
                .put("cadence_policy", "display_callback; no fixed FPS request")
                .put("scope", "foreground callback intervals; not rendered or presented frames");
    }

    @Override public void doFrame(long frameTimeNanos) {
        synchronized (FrameSampler.class) {
            if (!running) return;
            window.frame(frameTimeNanos);
        }
        Choreographer.getInstance().postFrameCallback(this);
    }

    static double maximumRefreshRate(float[] rates) {
        double maximum = 0;
        if (rates != null) for (float rate : rates)
            if (!Float.isNaN(rate) && !Float.isInfinite(rate) && rate > maximum) maximum = rate;
        return maximum;
    }

    /** Pure window accumulator also used by host JVM regression tests. */
    static final class Window {
        private final ArrayList<Double> intervals = new ArrayList<>();
        private boolean foreground, overflow;
        private long foregroundStart, foregroundNs, previousFrame;
        private long count, slow;

        synchronized void foreground(boolean value, long now) {
            if (foreground == value) return;
            if (foreground) foregroundNs += Math.max(0, now - foregroundStart);
            foreground = value; foregroundStart = now; previousFrame = 0;
        }

        synchronized void frame(long timestamp) {
            if (!foreground) { previousFrame = 0; return; }
            if (previousFrame > 0 && timestamp > previousFrame) {
                double interval = (timestamp - previousFrame) / 1e6;
                count++;
                if (interval > 25) slow++;
                if (intervals.size() < 12000) intervals.add(interval);
                else overflow = true;
            }
            previousFrame = timestamp;
        }

        synchronized void reset(long now) {
            intervals.clear(); count = slow = foregroundNs = previousFrame = 0;
            foregroundStart = now; overflow = false;
        }

        synchronized JSONObject snapshot(long now) throws JSONException {
            long duration = foregroundNs + (foreground ? Math.max(0, now - foregroundStart) : 0);
            double callbackDuration = 0;
            for (double interval : intervals) callbackDuration += interval;
            JSONObject row = new JSONObject().put("foreground_duration_ms", overflow ? JSONObject.NULL : callbackDuration)
                    .put("foreground_active_duration_ms", duration / 1e6)
                    .put("fps_duration_scope", "sum_of_foreground_callback_intervals")
                    .put("frame_count", overflow ? JSONObject.NULL : count)
                    .put("slow_frame_count", overflow ? JSONObject.NULL : slow)
                    .put("slow_frame_threshold_ms", 25)
                    .put("frame_times_ms", overflow ? new JSONArray() : new JSONArray(intervals))
                    .put("status", overflow ? "unavailable" : "measured");
            if (overflow) row.put("reason", "Frame observation buffer limit exceeded");
            // Keep the previous callback across resource samples, but reset it on
            // phase and foreground boundaries so those gaps never become frames.
            intervals.clear(); count = slow = foregroundNs = 0;
            foregroundStart = now; overflow = false;
            return row;
        }
    }
}
