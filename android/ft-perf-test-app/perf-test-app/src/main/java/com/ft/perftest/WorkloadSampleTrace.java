package com.ft.perftest;

import org.json.JSONException;
import org.json.JSONObject;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;

/** Optional causal evidence. No JSON or file writes occur on measured callbacks. */
final class WorkloadSampleTrace {
    private static final int LIMIT = 10000;
    private final boolean enabled;
    private final String phase, scenario;
    private final List<Record> completed = new ArrayList<>();
    private final ScheduledExecutorService watchdog;
    private int admitted, omitted;

    static final class Record {
        final int index, producer;
        final long startNs;
        long endNs, httpStartNs, httpEndNs, callbackNs, bodyEndNs;
        long logNs, actionNs, errorNs, httpMetricsNs;
        boolean success, syntheticError;
        volatile boolean errorRunning;
        volatile StackTraceElement[] slowErrorStack;
        final WorkloadSampleTrace owner;
        ScheduledFuture<?> errorWatch;
        Record(WorkloadSampleTrace owner, int index, int producer, long startNs) {
            this.owner = owner;
            this.index = index; this.producer = producer; this.startNs = startNs;
        }
        void startError() {
            errorRunning = true;
            Thread caller = Thread.currentThread();
            errorWatch = owner.watchdog.schedule(() -> {
                if (!errorRunning) return;
                StackTraceElement[] stack = caller.getStackTrace();
                if (errorRunning) slowErrorStack = stack;
            }, 30, TimeUnit.MILLISECONDS);
        }
        void endError() {
            errorRunning = false;
            if (errorWatch != null) errorWatch.cancel(false);
        }
        JSONObject json(String phase, String scenario) throws JSONException {
            org.json.JSONArray stack = new org.json.JSONArray();
            if (slowErrorStack != null) for (StackTraceElement frame : slowErrorStack) stack.put(frame.toString());
            return new JSONObject().put("schema_version", 1).put("phase", phase).put("scenario", scenario)
                    .put("sample_index", index).put("producer", producer).put("success", success)
                    .put("synthetic_error", syntheticError).put("sample_start_monotonic_ns", startNs)
                    .put("sample_end_monotonic_ns", endNs).put("sample_duration_ns", endNs-startNs)
                    .put("http_start_monotonic_ns", httpStartNs > 0 ? httpStartNs : JSONObject.NULL)
                    .put("http_end_monotonic_ns", httpEndNs > 0 ? httpEndNs : JSONObject.NULL)
                    .put("http_callback_monotonic_ns", callbackNs > 0 ? callbackNs : JSONObject.NULL)
                    .put("http_body_end_monotonic_ns", bodyEndNs > 0 ? bodyEndNs : JSONObject.NULL)
                    .put("http_duration_ns", httpEndNs > 0 ? httpEndNs-httpStartNs : JSONObject.NULL)
                    .put("http_metrics_duration_ns", httpMetricsNs)
                    .put("sdk_log_duration_ns", logNs).put("sdk_action_duration_ns", actionNs)
                    .put("sdk_error_duration_ns", errorNs).put("slow_sdk_error_stack", stack);
        }
    }

    WorkloadSampleTrace(boolean enabled, String phase, String scenario) {
        this.enabled = enabled; this.phase = phase; this.scenario = scenario;
        watchdog = enabled ? Executors.newSingleThreadScheduledExecutor(task -> {
            Thread thread = new Thread(task, "perf-sample-watchdog"); thread.setDaemon(true); return thread;
        }) : null;
    }
    synchronized Record begin(int index, int producer, long startNs) {
        if (!enabled) return null;
        if (admitted >= LIMIT) { omitted++; return null; }
        admitted++;
        return new Record(this, index, producer, startNs);
    }
    synchronized void finish(Record record, long endNs, boolean success) {
        if (record == null || record.endNs != 0) return;
        record.endNs = endNs; record.success = success; completed.add(record);
    }
    synchronized JSONObject evidence() throws JSONException {
        return new JSONObject().put("version", 2).put("enabled", enabled)
                .put("file", enabled ? "sample-timings.jsonl" : JSONObject.NULL)
                .put("record_count", completed.size()).put("omitted_count", omitted)
                .put("record_limit", LIMIT).put("clock", "System.nanoTime_same_process")
                .put("slow_error_stack_after_ms", 30)
                .put("export_policy", "buffered_in_memory_then_written_after_measured_completion")
                .put("scope", "diagnostic_sample_and_explicit_sdk_fragments; HTTP includes automatic instrumentation; not SDK delivery");
    }
    void write(RunStore store) throws JSONException, IOException {
        if (!enabled) return;
        try {
            for (Record record : completed) store.appendJsonLine("sample-timings.jsonl", record.json(phase, scenario));
        } finally { watchdog.shutdownNow(); }
    }
}
