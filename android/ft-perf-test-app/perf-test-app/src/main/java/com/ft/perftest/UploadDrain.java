package com.ft.perftest;

import org.json.JSONObject;

/** Native host adapter for the shared, version-pinned Android drain observer. */
final class UploadDrain {
    static final int TIMEOUT_SECONDS = NativeUploadDrain.TIMEOUT_SECONDS;
    static final String[] EMPTY_KEYS = NativeUploadDrain.EMPTY_KEYS;

    static boolean empty(JSONObject snapshot) {
        return NativeUploadDrain.empty(snapshot);
    }

    static JSONObject drain(PerfConfig config, SdkTrafficMonitor traffic, RunStore store) throws Exception {
        return NativeUploadDrain.drain(config.enableSessionReplay, config.enableRum, traffic::snapshot,
                store.getRunId(), sample -> store.appendJsonLine("upload-drain.jsonl", sample),
                NativeUploadDrain.policy(config.uploadSoftSeconds, config.uploadStepSeconds,
                        config.uploadHardSeconds, config.uploadSampleSeconds, config.uploadEmptySamples));
    }
}
