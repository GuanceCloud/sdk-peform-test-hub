package com.ft.perftest;

import okhttp3.Call;
import okhttp3.EventListener;
import okhttp3.Request;
import okhttp3.Response;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.IdentityHashMap;
import java.util.Map;

/** Workload clients only: network body observations exclude independent SDK uploads. */
final class WorkloadHTTPMetrics implements EventListener.Factory {
    private final Map<String, Counters> phases = new LinkedHashMap<>();
    private String phase = "setup";

    synchronized void setPhase(String value) { phase = value; }

    synchronized JSONObject snapshot() throws JSONException {
        return counters(phase).json();
    }

    private Counters counters(String key) {
        Counters counters = phases.get(key);
        if (counters == null) { counters = new Counters(); phases.put(key, counters); }
        return counters;
    }

    private final Map<Call, Observation> calls = new IdentityHashMap<>();
    private interface Update { void apply(Observation state); }
    private synchronized void record(Call call, Update update) {
        Observation state = calls.get(call);
        if (state != null) update.apply(state);
    }

    // A stateless shared sink avoids listener-instance aliasing in the pinned
    // SDK's FTFactory. Every callback is associated through its actual Call.
    private final EventListener listener = new EventListener() {
        @Override public void callStart(Call call) {
            record(call, state -> {
                if (!state.started) { counters(state.phase).tasks++; state.started = true; }
            });
        }
        @Override public void requestHeadersEnd(Call call, Request request) {
            record(call, state -> {
                if (state.requestSeen && !state.requestComplete) state.missing = true;
                state.requestSeen = true; state.requestComplete = request.body() == null;
            });
        }
        @Override public void requestBodyEnd(Call call, long byteCount) {
            record(call, state -> {
                if (byteCount < 0) state.missing = true;
                else { state.tx += byteCount; state.requestComplete = true; }
            });
        }
        @Override public void responseHeadersEnd(Call call, Response response) {
            record(call, state -> {
                if (state.responseSeen && !state.responseComplete) state.missing = true;
                state.responseSeen = true; state.responseComplete = false;
            });
        }
        @Override public void responseBodyEnd(Call call, long byteCount) {
            record(call, state -> {
                if (byteCount < 0) state.missing = true;
                else { state.rx += byteCount; state.responseComplete = true; }
            });
        }
        @Override public void requestFailed(Call call, IOException error) { record(call, state -> state.missing = true); }
        @Override public void responseFailed(Call call, IOException error) { record(call, state -> state.missing = true); }
        @Override public void callEnd(Call call) { finishCall(call, false); }
        @Override public void callFailed(Call call, IOException error) { finishCall(call, true); }
    };

    @Override public synchronized EventListener create(Call call) {
        calls.put(call, new Observation(phase));
        return listener;
    }

    synchronized void finishCall(Call call, boolean failed) {
        Observation state = calls.remove(call);
        if (state == null) return;
        // The pinned SDK does not forward callFailed. Host completion callbacks
        // supply that boundary without fabricating body measurements.
        if (!state.started) counters(state.phase).tasks++;
        counters(state.phase).complete(state.rx, state.tx, failed || !state.started ||
                state.missing || !state.responseComplete || !state.requestComplete);
    }

    private static final class Observation {
        final String phase;
        long rx, tx;
        boolean started, requestSeen, responseSeen, requestComplete, responseComplete, missing;
        Observation(String phase) { this.phase = phase; }
    }

    static final class Counters {
        long tasks, completed, missing, rx, tx;
        void complete(long rxBytes, long txBytes, boolean unavailable) {
            completed++;
            if (unavailable) missing++;
            else { rx += rxBytes; tx += txBytes; }
        }
        JSONObject json() throws JSONException {
            // Match NSURLSessionTaskMetrics' completed receipt scope. Pending
            // calls are separate evidence, not unobserved bytes added to a rate.
            return new JSONObject().put("tasks", completed).put("completed_tasks", completed)
                    .put("started_tasks", tasks).put("inflight_tasks", tasks - completed)
                    .put("missing_tasks", missing).put("rx_body_bytes", rx).put("tx_body_bytes", tx);
        }
    }

    static JSONObject observations(JSONObject now, JSONObject previous, long intervalMs) throws JSONException {
        boolean valid = now != null && previous != null && intervalMs > 0
                && now.getLong("tasks") == now.getLong("completed_tasks")
                && previous.getLong("tasks") == previous.getLong("completed_tasks")
                && now.getLong("missing_tasks") == previous.getLong("missing_tasks");
        JSONObject row = new JSONObject();
        for (String direction : new String[]{"rx", "tx"}) {
            String bodyKey = direction + "_body_bytes";
            long delta = now.getLong(bodyKey) - previous.getLong(bodyKey);
            valid &= delta >= 0;
            row.put("network_workload_" + bodyKey, now.getLong(bodyKey));
            row.put("network_workload_" + bodyKey + "_per_sec", valid ? delta * 1000.0 / intervalMs : JSONObject.NULL);
            row.put("network_workload_" + direction + "_header_bytes", JSONObject.NULL);
            row.put("network_workload_" + direction + "_bytes", JSONObject.NULL);
            row.put("network_workload_" + direction + "_bytes_per_sec", JSONObject.NULL);
        }
        if (!valid) for (String direction : new String[]{"rx", "tx"})
            row.put("network_workload_" + direction + "_body_bytes_per_sec", JSONObject.NULL);
        row.put("network_workload_bytes_per_sec", JSONObject.NULL);
        row.put("network_workload_body_bytes_per_sec", valid ?
                row.getDouble("network_workload_rx_body_bytes_per_sec") + row.getDouble("network_workload_tx_body_bytes_per_sec") : JSONObject.NULL);
        return row.put("network_workload_metrics_task_count", now.getLong("tasks"))
                .put("network_workload_completed_task_count", now.getLong("completed_tasks"))
                .put("network_workload_started_task_count", now.getLong("started_tasks"))
                .put("network_workload_inflight_task_count", now.getLong("inflight_tasks"))
                .put("network_workload_missing_task_count", now.getLong("missing_tasks"));
    }
}
