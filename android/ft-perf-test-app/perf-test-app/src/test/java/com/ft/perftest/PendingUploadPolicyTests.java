package com.ft.perftest;

import java.io.IOException;
import org.json.JSONObject;
import org.junit.Test;
import static org.junit.Assert.*;

public class PendingUploadPolicyTests {
    private JSONObject pending() throws Exception {
        return new JSONObject().put("run_id", "prior").put("status", "upload_pending")
                .put("workload_status", "completed").put("upload_completion", new JSONObject()
                        .put("run_id", "prior").put("producer_closed", true)
                        .put("queue_snapshot", new JSONObject().put("pending_worker_count", 0)
                                .put("storage_record_count", 7)));
    }

    @Test public void closedWorkCanContinueWithoutPretendingQueuesAreEmpty() throws Exception {
        JSONObject summary = pending();
        String original = summary.toString();
        RunStore.requireClosedCarryover(summary, "prior");
        assertEquals(original, summary.toString());
    }

    @Test public void activeOrUnverifiedWorkNeverAllowsForce() throws Exception {
        for (String field : new String[]{"status", "workload_status", "run_id", "producer_closed", "pending_worker_count"}) {
            JSONObject summary = pending();
            if (field.equals("producer_closed")) summary.getJSONObject("upload_completion").put(field, false);
            else if (field.equals("pending_worker_count")) summary.getJSONObject("upload_completion").getJSONObject("queue_snapshot").put(field, 1);
            else summary.put(field, "running");
            try {
                RunStore.requireClosedCarryover(summary, "prior");
                fail("Force accepted invalid " + field);
            } catch (IOException expected) { }
        }
    }
}
