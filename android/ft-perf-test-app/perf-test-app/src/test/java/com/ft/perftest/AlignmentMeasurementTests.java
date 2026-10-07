package com.ft.perftest;

import org.json.JSONObject;
import org.junit.Test;
import java.io.File;
import java.io.StringReader;
import java.nio.file.Files;
import static org.junit.Assert.*;

public class AlignmentMeasurementTests {
    @Test public void actualEventCacheCountsFileStoreMetadataAndRetainedSQLiteOnly() throws Exception {
        java.nio.file.Path app = Files.createTempDirectory("perf-event-cache");
        try {
            File root = app.resolve("files/ft_data_store").toFile();
            Files.createDirectories(root.getParentFile().toPath());
            assertEquals(0, NativeResourceProbe.fileStoreSizes(root, 20000, 100_000_000L).getLong("total_bytes"));
            assertFalse(root.exists()); // An SDK-off sample must not initialize storage.
            Files.createDirectories(root.toPath().resolve("sync"));
            Files.createDirectories(root.toPath().resolve("rum_view"));
            Files.createDirectories(root.toPath().resolve("historical_exit"));
            Files.write(root.toPath().resolve("sync/log.json"), new byte[11]);
            Files.write(root.toPath().resolve("rum_view/view.json"), new byte[7]);
            Files.write(root.toPath().resolve("historical_exit/exit.json"), new byte[3]);
            Files.write(root.toPath().resolve("store.size"), new byte[5]);
            Files.write(app.resolve("files/replay.bin"), new byte[300]);
            Files.write(app.resolve("files/report.html"), new byte[400]);
            Files.createDirectories(app.resolve("databases"));
            Files.write(app.resolve("databases/fixture.db"), new byte[13]);
            Files.write(app.resolve("databases/fixture.db-wal"), new byte[2]);
            JSONObject files = NativeResourceProbe.fileStoreSizes(root, 20000, 100_000_000L);
            assertEquals(26, files.getLong("total_bytes"));
            assertEquals(4, files.getInt("observed_file_count"));
            JSONObject cache = NativeResourceProbe.eventCacheSizes(
                    NativeResourceProbe.databaseSizes(app.resolve("databases").toFile(), "fixture.db"), files);
            assertEquals(41, cache.getLong("total_bytes"));
            assertEquals(15, cache.getJSONObject("sqlite").getLong("total_bytes"));
            assertTrue(cache.getBoolean("retained_history_included"));
            assertFalse(cache.getBoolean("snapshot_atomic"));
            assertTrue(NativeResourceProbe.fileStoreSizes(root, 2, 100_000_000L).isNull("total_bytes"));
            assertTrue(NativeResourceProbe.fileStoreSizes(root, 20000, 0).isNull("total_bytes"));
            Files.createSymbolicLink(root.toPath().resolve("foreign"), app.resolve("files/replay.bin"));
            assertTrue(NativeResourceProbe.fileStoreSizes(root, 20000, 100_000_000L).isNull("total_bytes"));
            assertTrue(NativeResourceProbe.eventCacheSizes(cache.getJSONObject("sqlite"),
                    NativeResourceProbe.fileStoreSizes(root, 20000, 100_000_000L)).isNull("total_bytes"));
        } finally {
            try (java.util.stream.Stream<java.nio.file.Path> paths = Files.walk(app)) {
                for (java.nio.file.Path path : (Iterable<java.nio.file.Path>) paths.sorted(java.util.Comparator.reverseOrder())::iterator)
                    Files.delete(path);
            }
        }
        assertTrue(NativeResourceProbe.fileStoreSizes(app.resolve("missing").toFile(), 20000, 100_000_000L).isNull("total_bytes"));
    }

    @Test public void displayMaximumDoesNotRelabelTheSelectedRefreshRate() {
        assertEquals(120, FrameSampler.maximumRefreshRate(new float[]{60, 90, 120}), 0.0001);
        assertEquals(0, FrameSampler.maximumRefreshRate(null), 0.0001);
        assertEquals(60, FrameSampler.maximumRefreshRate(new float[]{Float.NaN, Float.POSITIVE_INFINITY, -1, 60}), 0.0001);
    }

    @Test public void concurrentUploadDeletionUsesProvenAbsenceAndKeepsDanglingLinksUnavailable() throws Exception {
        java.nio.file.Path path = Files.createTempDirectory("perf-cache-unlink");
        try {
            Files.write(path.resolve("metadata"), new byte[5]);
            Files.write(path.resolve("uploaded"), new byte[100]);
            File root = new File(path.toString()) {
                @Override public File[] listFiles() {
                    File[] listed = super.listFiles();
                    new File(this, "uploaded").delete();
                    return listed;
                }
            };
            JSONObject snapshot = NativeResourceProbe.fileStoreSizes(root, 20000, 100_000_000L);
            assertEquals(5, snapshot.getLong("total_bytes"));
            assertEquals(1, snapshot.getInt("confirmed_absent_entries"));
            Files.createSymbolicLink(path.resolve("dangling"), path.resolve("missing"));
            assertTrue(NativeResourceProbe.fileStoreSizes(root, 20000, 100_000_000L).isNull("total_bytes"));
        } finally {
            try (java.util.stream.Stream<java.nio.file.Path> paths = Files.walk(path)) {
                for (java.nio.file.Path file : (Iterable<java.nio.file.Path>) paths.sorted(java.util.Comparator.reverseOrder())::iterator)
                    Files.delete(file);
            }
        }
    }

    @Test public void uidResetIsUnavailableAndNoTransferIsZero() {
        assertEquals(-1, ResourceSampler.deltaBytes(100, 20));
        assertEquals(-1, ResourceSampler.deltaBytes(-1, 20));
        assertEquals(0, ResourceSampler.deltaBytes(100, 100));
        assertEquals(20, ResourceSampler.deltaBytes(100, 120));
    }

    @Test public void residentCounterPreservesMissingMalformedAndOverflow() throws Exception {
        assertEquals(Long.valueOf(42 * 1024), NativeResourceProbe.residentBytes(new StringReader("Name: test\nVmRSS:\t42 kB\n")));
        for (String input : new String[]{"VmSize: 42 kB", "VmRSS: -1 kB", "VmRSS: 99 MB", "VmRSS: 9223372036854775807 kB", "VmRSS: nope kB"})
            assertNull(NativeResourceProbe.residentBytes(new StringReader(input)));
        assertEquals(Long.valueOf(0), NativeResourceProbe.residentBytes(new StringReader("VmRSS: 0 kB")));
    }

    @Test public void databaseScopeIncludesSidecarsAndExcludesReplay() throws Exception {
        File root = Files.createTempDirectory("perf-db-scope").toFile();
        File db = new File(root, "databases");
        assertEquals(0, NativeResourceProbe.databaseSizes(db, "fixture.db").getLong("total_bytes"));
        assertFalse(db.exists());
        assertTrue(db.mkdir());
        try {
            Files.write(new File(db, "fixture.db").toPath(), new byte[7]);
            Files.write(new File(db, "fixture.db-wal").toPath(), new byte[3]);
            Files.write(new File(db, "fixture.db-shm").toPath(), new byte[5]);
            Files.write(new File(db, "fixture.db-journal").toPath(), new byte[2]);
            Files.write(new File(db, "replay.bin").toPath(), new byte[100]);
            JSONObject value = NativeResourceProbe.databaseSizes(db, "fixture.db");
            assertEquals(17, value.getLong("total_bytes"));
            assertEquals(3, value.getLong("wal_bytes"));
        } finally {
            for (File file : db.listFiles()) assertTrue(file.delete());
            assertTrue(db.delete()); assertTrue(root.delete());
        }
        assertTrue(NativeResourceProbe.databaseSizes(new File(root, "databases"), "fixture.db").isNull("total_bytes"));
    }

    @Test public void frameWindowsNeverBridgeForegroundOrPhaseGaps() throws Exception {
        FrameSampler.Window window = new FrameSampler.Window();
        window.foreground(true, 1_000_000_000L);
        window.frame(1_000_000_000L); window.frame(1_016_000_000L); window.frame(1_046_000_000L);
        JSONObject first = window.snapshot(1_050_000_000L);
        assertEquals(2, first.getLong("frame_count"));
        assertEquals(46, first.getDouble("foreground_duration_ms"), 0.0001);
        assertEquals(1, first.getLong("slow_frame_count"));
        window.foreground(false, 1_060_000_000L); window.frame(2_000_000_000L);
        window.foreground(true, 3_000_000_000L); window.frame(3_000_000_000L); window.frame(3_010_000_000L);
        assertEquals(10, window.snapshot(3_020_000_000L).getDouble("foreground_duration_ms"), 0.0001);
        window.reset(3_030_000_000L); window.frame(3_050_000_000L);
        assertEquals(0, window.snapshot(3_060_000_000L).getLong("frame_count"));
    }

    @Test public void newStatisticsWeightOnlyAvailableMeasuredObservations() throws Exception {
        ResourceSampler.ResourceStats stats = new ResourceSampler.ResourceStats();
        stats.addObserved(new JSONObject().put("memory_resident_bytes", 100).put("disk_sdk_database_bytes", 0), 1000);
        stats.addObserved(new JSONObject().put("memory_resident_bytes", 300).put("disk_sdk_database_bytes", JSONObject.NULL), 3000);
        JSONObject result = stats.toJson(4);
        assertEquals(250, result.getDouble("memory_resident_bytes_avg"), 0.0001);
        assertEquals(300, result.getDouble("memory_resident_bytes_max"), 0.0001);
        assertEquals(1000, result.getLong("disk_sdk_database_bytes_coverage_ms"));
        assertTrue(result.isNull("network_workload_body_bytes_per_sec_avg"));
    }

    @Test public void workloadRatesKeepUnknownHeadersAndIncompleteTasksUnavailable() throws Exception {
        WorkloadHTTPMetrics.Counters counters = new WorkloadHTTPMetrics.Counters();
        JSONObject before = counters.json();
        counters.tasks++; counters.complete(100, 0, false);
        JSONObject row = WorkloadHTTPMetrics.observations(counters.json(), before, 1000);
        assertEquals(100, row.getDouble("network_workload_rx_body_bytes_per_sec"), 0.0001);
        assertEquals(0, row.getDouble("network_workload_tx_body_bytes_per_sec"), 0.0001);
        assertTrue(row.isNull("network_workload_rx_header_bytes"));
        assertTrue(row.isNull("network_workload_bytes_per_sec"));
        before = counters.json(); counters.tasks++;
        JSONObject pending = WorkloadHTTPMetrics.observations(counters.json(), before, 1000);
        assertEquals(0, pending.getDouble("network_workload_body_bytes_per_sec"), 0.0001);
        assertEquals(1, pending.getLong("network_workload_inflight_task_count"));
        counters.complete(0, 0, true);
        assertTrue(WorkloadHTTPMetrics.observations(counters.json(), before, 1000).isNull("network_workload_body_bytes_per_sec"));
    }
}
