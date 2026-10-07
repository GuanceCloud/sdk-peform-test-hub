package com.ft.perftest;

import okhttp3.OkHttpClient;
import okhttp3.Call;
import okhttp3.EventListener;
import okhttp3.Request;
import okhttp3.Response;
import org.json.JSONObject;
import org.junit.Test;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.ServerSocket;
import java.net.Socket;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.zip.GZIPOutputStream;
import static org.junit.Assert.*;

public class WorkloadHTTPMetricsTests {
    @Test public void sharedSdkListenerKeepsCallIdentityAndHostClosesDroppedFailures() throws Exception {
        WorkloadHTTPMetrics metrics = new WorkloadHTTPMetrics();
        OkHttpClient client = new OkHttpClient();
        Call measured = client.newCall(new Request.Builder().url("https://fixture.invalid/a").build());
        Call drain = client.newCall(new Request.Builder().url("https://fixture.invalid/b").build());
        metrics.setPhase("measured"); EventListener first = metrics.create(measured);
        metrics.setPhase("drain"); EventListener second = metrics.create(drain);
        assertSame(first, second);
        second.callStart(measured); first.callStart(drain);
        second.requestHeadersEnd(measured, measured.request()); second.responseBodyEnd(measured, 42);
        // Simulate SDK middleware omitting the failure event, then the actual
        // host completion callback. Completing twice must not double count.
        metrics.finishCall(drain, true); metrics.finishCall(drain, true);
        first.callEnd(measured); metrics.finishCall(measured, false);
        JSONObject failed = metrics.snapshot();
        assertEquals(1, failed.getLong("tasks")); assertEquals(1, failed.getLong("completed_tasks"));
        assertEquals(1, failed.getLong("missing_tasks")); assertEquals(0, failed.getLong("rx_body_bytes"));
        metrics.setPhase("measured"); JSONObject completed = metrics.snapshot();
        assertEquals(42, completed.getLong("rx_body_bytes"));
        assertEquals(1, completed.getLong("completed_tasks")); assertEquals(0, completed.getLong("missing_tasks"));
    }

    @Test public void realRedirectAndGzipCountEncodedBodyWithoutClaimingHeaders() throws Exception {
        byte[] plain = new byte[4096];
        ByteArrayOutputStream compressed = new ByteArrayOutputStream();
        try (GZIPOutputStream gzip = new GZIPOutputStream(compressed)) { gzip.write(plain); }
        byte[] encoded = compressed.toByteArray();
        ExecutorService worker = Executors.newSingleThreadExecutor();
        ServerSocket server = new ServerSocket(0, 4, java.net.InetAddress.getByName("127.0.0.1"));
        AtomicReference<Throwable> serverError = new AtomicReference<>();
        worker.submit(() -> {
            try {
                for (int i = 0; i < 3; i++) try (Socket socket = server.accept()) {
                    socket.setSoTimeout(5000);
                    BufferedReader reader = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.US_ASCII));
                    String request = reader.readLine(), header;
                    while ((header = reader.readLine()) != null && !header.isEmpty()) { }
                    String response;
                    byte[] body;
                    if (request.contains("/redirect")) {
                        response = "HTTP/1.1 302 Found\r\nLocation: /gzip\r\nContent-Length: 0\r\n";
                        body = new byte[0];
                    } else if (request.contains("/gzip")) {
                        response = "HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: " + encoded.length + "\r\n";
                        body = encoded;
                    } else {
                        response = "HTTP/1.1 200 OK\r\nContent-Length: 100\r\n";
                        body = new byte[3];
                    }
                    socket.getOutputStream().write((response + "Connection: close\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
                    socket.getOutputStream().write(body); socket.getOutputStream().flush();
                }
            } catch (Throwable error) { if (!server.isClosed()) serverError.set(error); }
        });
        WorkloadHTTPMetrics metrics = new WorkloadHTTPMetrics();
        metrics.setPhase("measured");
        OkHttpClient client = new OkHttpClient.Builder().eventListenerFactory(metrics).build();
        try {
            String base = "http://127.0.0.1:" + server.getLocalPort();
            JSONObject before = metrics.snapshot();
            try (Response response = client.newCall(new Request.Builder().url(base + "/redirect").build()).execute()) {
                assertEquals(4096, response.body().bytes().length);
            }
            JSONObject after = metrics.snapshot();
            assertEquals(encoded.length, after.getLong("rx_body_bytes"));
            assertEquals(0, after.getLong("tx_body_bytes"));
            assertEquals(1, after.getLong("completed_tasks"));
            assertEquals(0, after.getLong("missing_tasks"));
            JSONObject row = WorkloadHTTPMetrics.observations(after, before, 1000);
            assertEquals(encoded.length, row.getDouble("network_workload_rx_body_bytes_per_sec"), 0.0001);
            assertTrue(row.isNull("network_workload_bytes_per_sec"));
            try (Response response = client.newCall(new Request.Builder().url(base + "/truncated").build()).execute()) {
                response.body().bytes(); fail("Truncated body must fail");
            } catch (IOException expected) { }
            assertNull(serverError.get());
            assertEquals(1, metrics.snapshot().getLong("missing_tasks"));
            assertTrue(WorkloadHTTPMetrics.observations(metrics.snapshot(), after, 1000).isNull("network_workload_body_bytes_per_sec"));
        } finally {
            server.close(); worker.shutdownNow();
            client.dispatcher().executorService().shutdownNow(); client.connectionPool().evictAll();
        }
    }
}
