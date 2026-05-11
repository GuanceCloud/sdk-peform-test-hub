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

    synchronized void writeJson(String name, JSONObject json) throws IOException {
        File file = new File(runDir, name);
        try (BufferedWriter writer = new BufferedWriter(new FileWriter(file, false))) {
            writer.write(json.toString(2));
            writer.write('\n');
        } catch (JSONException e) {
            throw new IOException("Invalid JSON for " + name, e);
        }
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
