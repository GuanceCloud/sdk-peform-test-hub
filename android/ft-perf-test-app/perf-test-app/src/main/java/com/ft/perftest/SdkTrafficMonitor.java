package com.ft.perftest;

import android.content.Context;
import org.json.JSONObject;

/** Worker-thread diagnostics lifecycle. Never flushes or deletes business SDK data. */
final class SdkTrafficMonitor {
    private final NativeSdkMonitor monitor = new NativeSdkMonitor(BuildConfig.DIAGNOSTICS_VERSION);

    void start(Context context) {
        monitor.start(context);
    }

    JSONObject snapshot() throws Exception {
        return monitor.snapshot();
    }

    boolean isActive() {
        return monitor.isActive();
    }

    JSONObject finish(RunStore store) throws Exception {
        return monitor.finish(store.getRunId(), store.getRunDir());
    }
    JSONObject finishTo(String runId, java.io.File directory) throws Exception {
        return monitor.finish(runId, directory);
    }
}
