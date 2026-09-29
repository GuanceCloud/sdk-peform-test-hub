package com.ft.perftest;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

import static org.junit.Assert.*;

public class RunHistoryTests {
    @Rule public TemporaryFolder temporary = new TemporaryFolder();
    private File root;
    private File state;

    @Before public void prepare() throws Exception {
        root = temporary.newFolder("ft-perf").getCanonicalFile();
        state = temporary.newFolder("private").getCanonicalFile();
    }

    private void write(File file, JSONObject value) throws Exception {
        Files.write(file.toPath(), value.toString().getBytes(StandardCharsets.UTF_8));
    }

    private File settledRun(String id) throws Exception {
        File run = new File(root, id);
        assertTrue(run.mkdir());
        JSONObject queue = new JSONObject().put("readable", true);
        for (String key : UploadDrain.EMPTY_KEYS) queue.put(key, 0);
        write(new File(run, "summary.json"), new JSONObject().put("run_id", id)
                .put("status", "completed").put("upload_completion", new JSONObject()
                        .put("status", "queue_empty").put("consecutive_empty_samples", 3)
                        .put("queue_snapshot", queue)));
        return run;
    }

    private void marker(String name, String id, boolean settled) throws Exception {
        write(new File(state, name), new JSONObject().put("schema_version", 2)
                .put("run_id", id).put("settled", settled));
    }

    private void assertBlocked(File run) throws Exception {
        assertNotNull(RunStore.historyDeletionBlock(root, state, run));
        try {
            RunStore.deleteHistory(root, state, run);
            fail("Protected history must remain on disk");
        } catch (IOException expected) {
            assertTrue(run.exists());
        }
    }

    @Test public void deletesOnlySelectedResultsAndMatchingZip() throws Exception {
        File run = settledRun("done");
        File other = settledRun("other");
        File nested = new File(run, "sdk-diagnostics");
        assertTrue(nested.mkdir());
        Files.write(new File(nested, "events.jsonl").toPath(), new byte[]{1});
        File zip = new File(root, "done.zip");
        Files.write(zip.toPath(), new byte[]{2});
        File sdkData = new File(state, "sdk-data");
        Files.write(sdkData.toPath(), new byte[]{3});
        marker("ft-perf-last-round.json", "done", true);
        byte[] boundary = Files.readAllBytes(new File(state, "ft-perf-last-round.json").toPath());

        RunStore.deleteHistory(root, state, run);

        assertFalse(run.exists());
        assertFalse(zip.exists());
        assertTrue(other.isDirectory());
        assertArrayEquals(new byte[]{3}, Files.readAllBytes(sdkData.toPath()));
        assertArrayEquals(boundary, Files.readAllBytes(new File(state, "ft-perf-last-round.json").toPath()));
    }

    @Test public void pendingMarkersOverrideAnOldSettledSummary() throws Exception {
        File run = settledRun("pending");
        marker("ft-perf-last-round.json", "pending", true);
        marker("ft-perf-upload-pending.json", "pending", false);
        assertBlocked(run);
    }

    @Test public void incompleteAndLegacyUnverifiedRunsStayProtected() throws Exception {
        File run = new File(root, "unfinished");
        assertTrue(run.mkdir());
        assertBlocked(run);
        write(new File(run, "summary.json"), new JSONObject().put("run_id", "unfinished")
                .put("status", "completed"));
        assertBlocked(run);
    }

    @Test public void recoveryBoundaryCanReleaseAnOriginalPendingSummary() throws Exception {
        File run = settledRun("recovered");
        write(new File(run, "summary.json"), new JSONObject().put("run_id", "recovered")
                .put("status", "upload_pending"));
        assertBlocked(run);
        marker("ft-perf-last-round.json", "recovered", true);
        marker("ft-perf-upload-pending.json", "recovered", true);
        RunStore.deleteHistory(root, state, run);
        assertFalse(run.exists());
    }

    @Test public void baselineNeedsMatchingIdentityAndNoPendingBoundary() throws Exception {
        File run = settledRun("baseline");
        write(new File(run, "summary.json"), new JSONObject().put("run_id", "baseline")
                .put("upload_completion", new JSONObject().put("status", "not_required")));
        write(new File(run, "run.json"), new JSONObject().put("run_id", "baseline")
                .put("config", new JSONObject().put("scenario", "baseline")));
        assertNull(RunStore.historyDeletionBlock(root, state, run));
        marker("ft-perf-last-round.json", "baseline", false);
        assertBlocked(run);
    }

    @Test public void unreadableGlobalStateDoesNotAuthorizeCleanup() throws Exception {
        File run = settledRun("done");
        Files.write(new File(state, "ft-perf-last-round.json").toPath(), "broken".getBytes(StandardCharsets.UTF_8));
        assertBlocked(run);
    }

    @Test public void refusesExternalPathsAndSymlinksBeforeDeletingFiles() throws Exception {
        File outside = temporary.newFolder("outside");
        File preserved = new File(outside, "keep.txt");
        Files.write(preserved.toPath(), new byte[]{4});
        assertBlocked(outside);
        File linked = new File(root, "linked");
        Files.createSymbolicLink(linked.toPath(), outside.toPath());
        assertBlocked(linked);
        File run = settledRun("done");
        Files.createSymbolicLink(new File(run, "outside").toPath(), outside.toPath());
        try {
            RunStore.deleteHistory(root, state, run);
            fail("Nested symlinks must not be followed");
        } catch (IOException expected) {
            assertTrue(new File(run, "summary.json").exists());
            assertArrayEquals(new byte[]{4}, Files.readAllBytes(preserved.toPath()));
        }
    }

    @Test public void rechecksBoundaryAtDeletionTime() throws Exception {
        File run = settledRun("done");
        assertNull(RunStore.historyDeletionBlock(root, state, run));
        marker("ft-perf-last-round.json", "done", false);
        assertBlocked(run);
    }
}
