package com.ft.perftest;

import org.junit.Test;
import org.json.JSONObject;
import static org.junit.Assert.*;

public class WorkloadSampleTraceTests {
    @Test public void optInAndBoundedRetentionDoNotInventMissingRecords() throws Exception {
        WorkloadSampleTrace off = new WorkloadSampleTrace(false, "measured", "sdk_light");
        assertNull(off.begin(1, 0, 100));
        assertTrue(off.evidence().isNull("file"));
        WorkloadSampleTrace on = new WorkloadSampleTrace(true, "measured", "sdk_light");
        for (int index=1; index<=10002; index++) {
            WorkloadSampleTrace.Record record = on.begin(index, index%2, 100);
            on.finish(record, 200, true);
        }
        assertEquals(10000, on.evidence().getInt("record_count"));
        assertEquals(2, on.evidence().getInt("omitted_count"));
    }
    @Test public void duplicateCompletionCannotDuplicateCausalEvidence() throws Exception {
        WorkloadSampleTrace trace = new WorkloadSampleTrace(true, "measured", "sdk_light");
        WorkloadSampleTrace.Record record = trace.begin(50, 1, 100);
        record.syntheticError = true; record.errorNs = 80;
        trace.finish(record, 210, true);
        trace.finish(record, 220, false);
        assertEquals(1, trace.evidence().getInt("record_count"));
        JSONObject row = record.json("measured", "sdk_light");
        assertEquals(110, row.getLong("sample_duration_ns"));
        assertTrue(row.getBoolean("success"));
        assertTrue(row.isNull("http_duration_ns"));
        assertTrue(row.getBoolean("synthetic_error"));
    }
}
