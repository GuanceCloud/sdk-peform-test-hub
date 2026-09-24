package com.ft.perftest;

import android.content.Context;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.FileWriter;
import java.io.IOException;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

class RunStore {
    private static final String PENDING_UPLOAD_MARKER = "ft-perf-upload-pending.json";
    private final File rootDir;
    private final File runDir;
    private final String runId;

    RunStore(Context context, String runId) throws IOException {
        File externalRoot = context.getExternalFilesDir(null);
        if (externalRoot == null) {
            externalRoot = context.getFilesDir();
        }
        this.rootDir = new File(externalRoot, "ft-perf");
        this.runId = runId;
        this.runDir = new File(rootDir, runId);
        if (!runDir.exists() && !runDir.mkdirs()) {
            throw new IOException("Cannot create run directory: " + runDir);
        }
    }

    String getRunId() {
        return runId;
    }

    File getRunDir() {
        return runDir;
    }

    File innerLogFile() {
        return new File(runDir, "sdk-inner.log");
    }

    private static final String LAST_ROUND = "ft-perf-last-round.json";

    private static JSONObject readState(File file) throws IOException {
        try (FileInputStream input = new FileInputStream(file)) {
            java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
            byte[] buffer = new byte[4096]; int count;
            while ((count = input.read(buffer)) != -1) bytes.write(buffer, 0, count);
            return new JSONObject(bytes.toString("UTF-8"));
        } catch (JSONException error) { throw new IOException("Unreadable prior round state", error); }
    }

    private static void writeState(File file, JSONObject state) throws IOException {
        File temporary = new File(file.getPath() + ".tmp");
        try (FileOutputStream output = new FileOutputStream(temporary)) {
            output.write(state.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
            output.getFD().sync();
        }
        if (!temporary.renameTo(file)) throw new IOException("Could not persist round boundary");
    }

    static void requireNoPendingSdkDelivery(Context context) throws IOException {
        for (String name : new String[]{PENDING_UPLOAD_MARKER, LAST_ROUND}) {
            File file = new File(context.getFilesDir(), name);
            if (file.exists()) {
                JSONObject state = readState(file);
                if (state.optInt("schema_version") != 2 || !state.optBoolean("settled", false)) {
                    throw new IOException("Previous round has not settled; retain its uploader and SDK storage");
                }
            }
        }
    }

    JSONObject beginRound(Context context, String launchId) throws Exception {
        requireNoPendingSdkDelivery(context);
        File last = new File(context.getFilesDir(), LAST_ROUND);
        Object previous = last.exists() ? readState(last).getString("run_id") : JSONObject.NULL;
        // Older result directories cannot authorize process changes without queue evidence.
        if (!last.exists()) {
            File[] history = rootDir.listFiles(File::isDirectory);
            if (history != null) for (File directory : history) {
                if (directory.equals(runDir)) continue;
                File metadata = new File(directory, "run.json");
                if (!metadata.exists()) continue;
                JSONObject oldRun = readState(metadata);
                JSONObject oldConfig = oldRun.optJSONObject("config");
                if (oldConfig == null || !"baseline".equals(oldConfig.optString("scenario"))) {
                    throw new IOException("Legacy SDK history lacks a settled boundary; use --recover-uploads on this same device");
                }
            }
        }
        writeState(last, new JSONObject().put("schema_version", 2).put("run_id", runId).put("settled", false));
        return new JSONObject().put("version", 1).put("policy", "settled_preserved_process_v1")
                .put("launch_id", launchId).put("previous_run_id", previous)
                .put("history_settled", true).put("sdk_storage_retained", true);
    }

    JSONObject beginRecovery(Context context, PerfConfig config) throws Exception {
        if (!config.enableLog || !config.enableRum || !config.enableSessionReplay) {
            throw new IOException("Storage recovery requires all storage-producing SDK features enabled");
        }
        org.json.JSONArray sources = new org.json.JSONArray();
        for (String name : new String[]{PENDING_UPLOAD_MARKER, LAST_ROUND}) {
            File file = new File(context.getFilesDir(), name);
            if (file.exists()) sources.put(new JSONObject().put("file", name).put("state", readState(file)));
        }
        File[] history = rootDir.listFiles(File::isDirectory);
        if (history != null) for (File directory : history) {
            File metadata = new File(directory, "run.json");
            if (directory.equals(runDir) || !metadata.exists()) continue;
            JSONObject old = readState(metadata);
            if (!com.ft.sdk.FTSdk.AGENT_VERSION.equals(old.optString("sdk_version"))) {
                throw new IOException("Retained SDK history has an incompatible version; recovery requires a compatible build");
            }
        }
        JSONObject evidence = new JSONObject().put("version", 1).put("policy", "same_installation_storage_recovery_v1")
                .put("sources", sources).put("sdk_storage_retained", true)
                .put("delivery_status", "unknown");
        writeJson("recovery_sources.json", evidence);
        // Keep a durable unresolved boundary even if recovery is interrupted.
        writeState(new File(context.getFilesDir(), LAST_ROUND), new JSONObject()
                .put("schema_version", 2).put("run_id", runId).put("settled", false).put("recovery_sources", sources));
        return evidence;
    }

    static void markSdkDeliveryPending(Context context, String runId) throws IOException {
        File marker = new File(context.getFilesDir(), PENDING_UPLOAD_MARKER);
        if (marker.exists() && !readState(marker).optBoolean("settled", false)) {
            throw new IOException("Previous SDK uploads have not settled");
        }
        try {
            writeState(marker, new JSONObject().put("schema_version", 2).put("run_id", runId).put("settled", false));
        } catch (JSONException error) { throw new IOException("Could not record SDK boundary", error); }
    }

    void finishRound(Context context, boolean sdkInitialized, JSONObject boundary) throws Exception {
        boolean settled = sdkInitialized ? "queue_empty".equals(boundary.optString("status"))
                && boundary.optInt("consecutive_empty_samples") >= 3
                && UploadDrain.empty(boundary.getJSONObject("queue_snapshot"))
                : "not_required".equals(boundary.optString("status"));
        JSONObject state = new JSONObject().put("schema_version", 2).put("run_id", runId)
                .put("settled", settled).put("upload_completion", boundary);
        if (sdkInitialized) writeState(new File(context.getFilesDir(), PENDING_UPLOAD_MARKER), state);
        writeState(new File(context.getFilesDir(), LAST_ROUND), state);
    }

    synchronized void writeJson(String name, JSONObject json) throws IOException {
        // Host collection must never see a partially written completion record.
        writeState(new File(runDir, name), json);
    }

    synchronized void appendJsonLine(String name, JSONObject json) throws IOException {
        File file = new File(runDir, name);
        try (BufferedWriter writer = new BufferedWriter(new FileWriter(file, true))) {
            writer.write(json.toString());
            writer.write('\n');
        }
    }

    synchronized File zipRun() throws IOException {
        File zip = new File(rootDir, runId + ".zip");
        try (ZipOutputStream zos = new ZipOutputStream(new FileOutputStream(zip))) {
            zipDir(runDir, runDir, zos);
        }
        return zip;
    }

    static File zipExistingRun(Context context, File runDir) throws IOException {
        File externalRoot = context.getExternalFilesDir(null);
        if (externalRoot == null) {
            externalRoot = context.getFilesDir();
        }
        File root = new File(externalRoot, "ft-perf");
        if (!root.exists() && !root.mkdirs()) {
            throw new IOException("Cannot create result root: " + root);
        }
        File zip = new File(root, runDir.getName() + ".zip");
        try (ZipOutputStream zos = new ZipOutputStream(new FileOutputStream(zip))) {
            zipDir(runDir, runDir, zos);
        }
        return zip;
    }

    JSONObject fileList() throws JSONException {
        JSONObject files = new JSONObject();
        File[] children = runDir.listFiles();
        if (children == null) {
            return files;
        }
        for (File child : children) {
            files.put(child.getName(), child.length());
        }
        return files;
    }

    static File latestRunDir(Context context) {
        File externalRoot = context.getExternalFilesDir(null);
        if (externalRoot == null) {
            externalRoot = context.getFilesDir();
        }
        File root = new File(externalRoot, "ft-perf");
        File[] runs = root.listFiles(File::isDirectory);
        if (runs == null || runs.length == 0) {
            return null;
        }
        File latest = runs[0];
        for (File run : runs) {
            if (run.lastModified() > latest.lastModified()) {
                latest = run;
            }
        }
        return latest;
    }

    private static void zipDir(File baseDir, File file, ZipOutputStream zos) throws IOException {
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children == null) {
                return;
            }
            for (File child : children) {
                zipDir(baseDir, child, zos);
            }
            return;
        }
        String relative = baseDir.toURI().relativize(file.toURI()).getPath();
        zos.putNextEntry(new ZipEntry(relative));
        try (FileInputStream input = new FileInputStream(file)) {
            byte[] buffer = new byte[8192];
            int read;
            while ((read = input.read(buffer)) != -1) {
                zos.write(buffer, 0, read);
            }
        }
        zos.closeEntry();
    }
}
