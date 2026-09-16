package com.ft.perftest;

import org.json.JSONException;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Durations are invocation observations, including failed invocations. */
class DurationStats {
    private final List<Long> values = new ArrayList<>();

    synchronized void add(long ns) { values.add(Math.max(0, ns)); }

    void record(Runnable call) {
        long start = System.nanoTime();
        try { call.run(); } finally { add(System.nanoTime() - start); }
    }

    synchronized void write(JSONObject row, String prefix, String scope) throws JSONException {
        List<Long> sorted = new ArrayList<>(values);
        Collections.sort(sorted);
        double sum = 0;
        for (long value : sorted) sum += value;
        row.put(prefix + "_count", sorted.size());
        row.put(prefix + "_avg_ns", sorted.isEmpty() ? JSONObject.NULL : sum / sorted.size());
        for (int p : new int[]{95, 99}) {
            row.put(prefix + "_p" + p + "_ns", sorted.isEmpty() ? JSONObject.NULL
                    : sorted.get((int) Math.ceil(p / 100.0 * sorted.size()) - 1));
        }
        row.put(prefix + "_scope", scope);
        row.put(prefix + "_quantile_method", "nearest_rank");
        row.put(prefix + "_relative_error_bound", 0);
    }
}
