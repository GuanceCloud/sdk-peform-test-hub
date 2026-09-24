package com.ft.perftest;

import org.json.JSONObject;
import org.junit.Test;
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
}
