package com.ft.perftest;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.drawable.GradientDrawable;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.Choreographer;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

public class MainActivity extends Activity {
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private PerfConfig config;
    private PerfTestRunner runner;
    private TextView statusView;
    private TextView logView;
    private File latestRunDir;
    private FrameLayout replayScene;
    private View replayMarker;
    private BrowsingSceneView browsingScene;
    private boolean resumed;
    private boolean historyCleanupRunning;
    private final Runnable recoveryPoll = new Runnable() {
        @Override public void run() {
            if (resumed) {
                if (runner != null && !historyCleanupRunning) runner.pollUploadRecovery();
                mainHandler.postDelayed(this, 1000);
            }
        }
    };
    private final Choreographer.FrameCallback replayAnimation = new Choreographer.FrameCallback() {
        @Override
        public void doFrame(long frameTimeNanos) {
            if (!resumed || replayScene == null || replayMarker == null) {
                return;
            }
            int travel = Math.max(0, replayScene.getWidth() - dp(56));
            int left = dp(12) + (int) Math.round(
                    (Math.sin(frameTimeNanos / 1_000_000_000.0 * 2) + 1) * travel / 2);
            // Change real view bounds so Replay can observe the native view's position.
            replayMarker.offsetLeftAndRight(left - replayMarker.getLeft());
            Choreographer.getInstance().postFrameCallback(this);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        try {
            config = PerfConfig.load(this, getIntent());
        } catch (IllegalArgumentException error) {
            config = PerfConfig.defaults();
            latestRunDir = RunStore.latestRunDir(this);
            showHome();
            Toast.makeText(this, "Run not started: " + error.getMessage(), Toast.LENGTH_LONG).show();
            return;
        }
        latestRunDir = RunStore.latestRunDir(this);
        showHome();
        if (getIntent() != null && getIntent().getBooleanExtra("auto_run", false)) {
            runFromIntentScenario();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        FrameSampler.setForeground(true);
        mainHandler.post(recoveryPoll);
        startReplayAnimation();
    }

    @Override
    protected void onPause() {
        resumed = false;
        FrameSampler.setForeground(false);
        mainHandler.removeCallbacks(recoveryPoll);
        Choreographer.getInstance().removeFrameCallback(replayAnimation);
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        Choreographer.getInstance().removeFrameCallback(replayAnimation);
        if (runner != null) {
            runner.shutdown();
        }
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        showHome();
    }

    private void runFromIntentScenario() {
        String scenario = config.scenario == null ? "all" : config.scenario.toLowerCase(Locale.US);
        if ("recovery".equals(config.mode)) {
            startRun(PerfTestRunner.Mode.RECOVERY);
            return;
        }
        if ("compare".equals(config.mode)) {
            startRun(PerfTestRunner.Mode.COMPARE);
            return;
        }
        if ("compatibility".equals(config.mode)) {
            startRun(PerfTestRunner.Mode.COMPATIBILITY);
            return;
        }
        if ("single".equals(config.mode)) {
            if (!"baseline".equals(scenario) && !"sdk_light".equals(scenario) && !"sdk_medium".equals(scenario)) {
                Toast.makeText(this, "Single mode requires baseline, sdk_light or sdk_medium", Toast.LENGTH_LONG).show();
                return;
            }
            startRun(PerfTestRunner.Mode.SINGLE);
            return;
        }
        if (!PerfConfig.isBlank(config.mode)) {
            Toast.makeText(this, "Unsupported mode: " + config.mode, Toast.LENGTH_LONG).show();
            return;
        }
        if ("compatibility".equals(scenario) || "compat".equals(scenario)) {
            startRun(PerfTestRunner.Mode.COMPATIBILITY);
        } else if ("stress".equals(scenario) || "sdk_light".equals(scenario) || "sdk_medium".equals(scenario) || "baseline".equals(scenario)) {
            startRun("stress".equals(scenario) ? PerfTestRunner.Mode.STRESS : PerfTestRunner.Mode.SINGLE);
        } else if ("all".equals(scenario)) {
            startRun(PerfTestRunner.Mode.ALL);
        } else {
            Toast.makeText(this, "Unknown scenario: " + scenario, Toast.LENGTH_LONG).show();
        }
    }

    private void showHome() {
        LinearLayout root = baseLayout();
        root.addView(title("FT SDK Performance Test"));

        try {
            JSONObject device = DeviceSnapshot.collect(this);
            root.addView(section("Device"));
            root.addView(text(device.optString("manufacturer") + " " + device.optString("model")
                    + " / API " + device.optInt("api_level")
                    + " / " + device.optString("abi")
                    + " / RAM " + device.optLong("total_mem_mb") + " MB"));
            root.addView(text("WebView: " + device.optString("webview_version", "unknown")));
        } catch (Exception e) {
            root.addView(text("Device snapshot failed: " + e.getMessage()));
        }

        root.addView(section("Configuration"));
        root.addView(text(config.summaryText()));
        root.addView(text("Monitoring: CPU, memory, disk, UID/device traffic, SDK HTTP body traffic (Log/RUM/Replay/other), threads and FDs."));
        root.addView(button("Run Baseline", v -> startSingleRun("baseline")));
        root.addView(button("Run SDK Light", v -> startSingleRun("sdk_light")));
        root.addView(button("Run SDK Medium", v -> startSingleRun("sdk_medium")));
        root.addView(button("Run Compatibility", v -> startRun(PerfTestRunner.Mode.COMPATIBILITY)));
        root.addView(text("Use the host compare command for paired tests. Each round waits for SDK queues to settle and starts a new process; backend ingestion remains unverified."));
        root.addView(button("Configuration", v -> showConfig()));
        root.addView(button("History", v -> showHistory()));
        root.addView(button("Export Latest Zip", v -> exportLatest()));
        root.addView(button("Exit App", v -> exitApp()));

        statusView = text(runner != null && runner.isRunning() ? "Run active" : "Idle");
        logView = text("");
        root.addView(section("Status"));
        root.addView(statusView);
        if (runner != null && runner.isRunning()) {
            root.addView(button("Stop Current Run", v -> runner.stop()));
        }
        root.addView(logView);
        setContent(root, true);
    }

    private void showRunning(String title) {
        LinearLayout root = baseLayout();
        root.addView(title(title));
        statusView = text("Preparing");
        logView = text("");
        root.addView(statusView);
        root.addView(button("Stop", v -> {
            if (runner != null) {
                runner.stop();
                appendLog("Stop requested");
            }
        }));
        root.addView(button("Home", v -> showHome()));
        root.addView(button("Exit App", v -> exitApp()));
        root.addView(section("Progress"));
        root.addView(logView);
        setContent(root, true);
    }

    private void showConfig() {
        if (runner != null && runner.isRunning()) {
            Toast.makeText(this, "Stop the current run before changing configuration", Toast.LENGTH_LONG).show(); return;
        }
        LinearLayout root = baseLayout();
        root.addView(title("Configuration"));

        EditText dataway = input("Dataway URL", config.datawayUrl, false);
        EditText token = input("Client Token", config.clientToken, true);
        EditText datakit = input("Datakit URL", config.datakitUrl, false);
        EditText httpRequest = input("HTTP Request URL", config.httpRequestUrl, false);
        EditText rum = input("RUM App ID", config.rumAppId, false);
        EditText duration = input("Duration seconds", String.valueOf(config.durationSeconds), false);
        duration.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText lightRate = input("Light rate / sec", String.valueOf(config.lightRatePerSecond), false);
        lightRate.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText mediumRate = input("Medium rate / sec", String.valueOf(config.mediumRatePerSecond), false);
        mediumRate.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText threads = input("Threads", String.valueOf(config.threadCount), false);
        threads.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText pageSize = input("Page size", String.valueOf(config.pageSize), false);
        pageSize.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText sleep = input("Sync sleep ms", String.valueOf(config.syncSleepTimeMs), false);
        sleep.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText logSamplingRate = input("Log sampling percent", String.valueOf(Math.round(config.logSamplingRate * 100)), false);
        logSamplingRate.setInputType(InputType.TYPE_CLASS_NUMBER);
        EditText traceSamplingRate = input("Trace sampling percent", String.valueOf(Math.round(config.traceSamplingRate * 100)), false);
        traceSamplingRate.setInputType(InputType.TYPE_CLASS_NUMBER);

        CheckBox enableLog = checkbox("Enable Log", config.enableLog);
        CheckBox enableRum = checkbox("Enable RUM", config.enableRum);
        CheckBox enableTrace = checkbox("Enable Trace", config.enableTrace);
        CheckBox sessionReplay = checkbox("Enable Session Replay init", config.enableSessionReplay);
        CheckBox fileStore = checkbox("Use FileDataStore", config.useFileDataStore);
        CheckBox autoSync = checkbox("Auto sync", config.autoSync);
        CheckBox sdkDebugLog = checkbox("SDK debug log", config.enableSdkDebugLog);
        CheckBox compress = checkbox("Compress intake requests", config.compress);
        CheckBox destructive = checkbox("Allow destructive Crash/ANR triggers", config.allowDestructive);
        CheckBox browsing = checkbox("Scripted browsing Light / mixed-input Medium", config.browsing());
        lightRate.setEnabled(!config.browsing());
        browsing.setOnCheckedChangeListener((button, checked) -> {
            lightRate.setEnabled(!checked);
            if (checked) {
                duration.setText("180"); lightRate.setText("1"); mediumRate.setText("50"); sdkDebugLog.setChecked(false);
            }
        });

        root.addView(section("Connection"));
        addInput(root, "Dataway URL", "SDK intake endpoint. Leave empty for offline result generation.", dataway);
        addInput(root, "Client Token", "Token used with Dataway URL. Keep private.", token);
        addInput(root, "Datakit URL", "Local Datakit endpoint. Used when Dataway URL is empty.", datakit);
        addInput(root, "HTTP Request URL", "Real GET endpoint used by OkHttp resource scenarios.", httpRequest);
        addInput(root, "RUM App ID", "RUM application identifier written into generated test data.", rum);

        root.addView(section("Stress"));
        root.addView(browsing);
        addInput(root, "Duration seconds", "How long each stress scenario runs.", duration);
        addInput(root, "Light rate / sec", "Legacy input rate. Scripted browsing follows its fixed business schedule.", lightRate);
        addInput(root, "Medium rate / sec", "Total workload samples per second across all producers for sdk_medium.", mediumRate);
        addInput(root, "Threads", "Number of workload producer threads, 1-8.", threads);

        root.addView(section("Sync"));
        addInput(root, "Page size", "SDK sync page size for each upload batch.", pageSize);
        addInput(root, "Sync sleep ms", "Delay between SDK sync batches.", sleep);

        root.addView(section("Sampling"));
        addInput(root, "Log sampling percent", "Requested SDK Log sampling percentage, integer 0-100.", logSamplingRate);
        addInput(root, "Trace sampling percent", "Requested SDK Trace sampling percentage, integer 0-100.", traceSamplingRate);

        root.addView(section("SDK Switches"));
        root.addView(enableLog);
        root.addView(enableRum);
        root.addView(enableTrace);
        root.addView(sessionReplay);
        root.addView(fileStore);
        root.addView(autoSync);
        root.addView(sdkDebugLog);
        root.addView(compress);
        root.addView(destructive);

        root.addView(button("Save", v -> {
            final int parsedDuration, parsedLightRate, parsedMediumRate, parsedThreads;
            final int parsedPageSize, parsedSleep, parsedLogPercent, parsedTracePercent;
            try {
                parsedDuration = parseIntInRange(duration, 1, 1800, "Duration seconds");
                parsedLightRate = parseIntInRange(lightRate, 1, 500, "Light rate");
                parsedMediumRate = parseIntInRange(mediumRate, 1, 500, "Medium rate");
                parsedThreads = parseIntInRange(threads, 1, 8, "Producer threads");
                parsedPageSize = parseIntInRange(pageSize, 5, 10000, "Page size");
                parsedSleep = parseIntInRange(sleep, 0, 5000, "Sync sleep ms");
                parsedLogPercent = parseIntInRange(logSamplingRate, 0, 100, "Log sampling percent");
                parsedTracePercent = parseIntInRange(traceSamplingRate, 0, 100, "Trace sampling percent");
                if (sessionReplay.isChecked() && !enableRum.isChecked()) {
                    throw new IllegalArgumentException("Session Replay requires RUM");
                }
                if (browsing.isChecked() && (parsedDuration % 60 != 0 || parsedLightRate != 1 || parsedMediumRate < 2))
                    throw new IllegalArgumentException("Browsing uses full 60-second cycles; Light rate is fixed, Medium rate must be at least 2");
                String datawayValue = dataway.getText().toString().trim();
                String datakitValue = datakit.getText().toString().trim();
                String tokenValue = token.getText().toString().trim();
                String httpValue = httpRequest.getText().toString().trim();
                if (!datawayValue.isEmpty() && !datakitValue.isEmpty()) {
                    throw new IllegalArgumentException("Choose Datakit or Dataway, not both");
                }
                if (!datawayValue.isEmpty() && tokenValue.isEmpty()) {
                    throw new IllegalArgumentException("Dataway requires a client token");
                }
                if (!isHttpUrl(httpValue)) {
                    httpRequest.setError("HTTP Request URL must use HTTP(S) with a host");
                    throw new IllegalArgumentException("HTTP Request URL must use HTTP(S) with a host");
                }
                if ((!datawayValue.isEmpty() && !isHttpUrl(datawayValue))
                        || (!datakitValue.isEmpty() && !isHttpUrl(datakitValue))) {
                    throw new IllegalArgumentException("Runtime URLs must use HTTP(S) with a host");
                }
                if (enableRum.isChecked() && rum.getText().toString().trim().isEmpty()) {
                    rum.setError("RUM App ID is required");
                    throw new IllegalArgumentException("RUM App ID is required");
                }
            } catch (IllegalArgumentException error) {
                Toast.makeText(this, error.getMessage(), Toast.LENGTH_LONG).show();
                return;
            }
            config.datawayUrl = dataway.getText().toString();
            config.clientToken = token.getText().toString();
            config.datakitUrl = datakit.getText().toString();
            config.httpRequestUrl = httpRequest.getText().toString();
            config.rumAppId = rum.getText().toString();
            config.durationSeconds = parsedDuration;
            config.lightRatePerSecond = parsedLightRate;
            config.mediumRatePerSecond = parsedMediumRate;
            config.threadCount = parsedThreads;
            config.pageSize = parsedPageSize;
            config.syncSleepTimeMs = parsedSleep;
            config.logSamplingRate = parsedLogPercent / 100f;
            config.traceSamplingRate = parsedTracePercent / 100f;
            config.enableLog = enableLog.isChecked();
            config.enableRum = enableRum.isChecked();
            config.enableTrace = enableTrace.isChecked();
            config.enableSessionReplay = sessionReplay.isChecked();
            config.useFileDataStore = fileStore.isChecked();
            config.autoSync = autoSync.isChecked();
            config.enableSdkDebugLog = sdkDebugLog.isChecked();
            config.compress = compress.isChecked();
            config.allowDestructive = destructive.isChecked();
            config.workloadKind = browsing.isChecked() ? "browsing_v2" : "legacy";
            if (config.browsing()) config.warmupSeconds = 60;
            config.normalize();
            config.save(this);
            Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show();
            showHome();
        }));
        root.addView(button("Restore Defaults", v -> {
            config = PerfConfig.defaults();
            config.save(this);
            showConfig();
        }));
        root.addView(button("Cancel", v -> showHome()));
        setContent(root);
    }

    private void showHistory() {
        LinearLayout root = baseLayout();
        root.addView(title("History"));
        File[] runs = RunStore.history(this);
        boolean busy = historyCleanupRunning || historyWriterActive();
        List<File> removable = new ArrayList<>();
        root.addView(text("Delete removes local results and their exported ZIP. SDK upload data is kept."));
        if (busy) root.addView(text(historyCleanupRunning ? "Deleting history…"
                : "History cleanup is unavailable while a test or upload recovery is running."));
        if (runs.length == 0) {
            root.addView(text("No runs yet"));
        } else {
            List<String> reasons = new ArrayList<>();
            for (File run : runs) {
                String reason = RunStore.historyDeletionBlock(this, run);
                reasons.add(reason);
                if (reason == null) removable.add(run);
            }
            root.addView(text(runs.length + " runs · " + removable.size() + " can be deleted · "
                    + (runs.length - removable.size()) + " protected"));
            Button clear = button("Clear deletable history (" + removable.size() + ")",
                    v -> confirmHistoryDeletion(removable));
            clear.setEnabled(!busy && !removable.isEmpty());
            root.addView(clear);
            for (int index = 0; index < runs.length; index++) {
                File run = runs[index];
                String reason = reasons.get(index);
                root.addView(section(run.getName()));
                root.addView(text(android.text.format.DateFormat.format("yyyy-MM-dd HH:mm:ss", run.lastModified())
                        + "\n" + run.getAbsolutePath()));
                if (reason != null) root.addView(text("Protected: " + reason));
                Button delete = button("Delete run", v -> {
                    List<File> selected = new ArrayList<>();
                    selected.add(run);
                    confirmHistoryDeletion(selected);
                });
                delete.setEnabled(!busy && reason == null);
                root.addView(delete);
            }
        }
        root.addView(button("Home", v -> showHome()));
        setContent(root);
    }

    private boolean historyWriterActive() {
        return runner != null && (runner.isRunning() || runner.isRecoveringUploads());
    }

    private void confirmHistoryDeletion(List<File> selected) {
        if (historyCleanupRunning || historyWriterActive()) {
            Toast.makeText(this, "Wait for the current operation to finish", Toast.LENGTH_SHORT).show();
            return;
        }
        List<File> snapshot = new ArrayList<>(selected);
        String subject = snapshot.size() == 1 ? "run " + snapshot.get(0).getName() : snapshot.size() + " runs";
        new AlertDialog.Builder(this)
                .setTitle("Delete history?")
                .setMessage("Permanently delete " + subject + " and the corresponding local ZIP exports?"
                        + "\n\nThis cannot be undone. SDK upload data and protected runs will be kept.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Delete", (dialog, which) -> deleteHistory(snapshot))
                .show();
    }

    private void deleteHistory(List<File> selected) {
        if (historyCleanupRunning || historyWriterActive()) {
            Toast.makeText(this, "Wait for the current operation to finish", Toast.LENGTH_SHORT).show();
            return;
        }
        historyCleanupRunning = true;
        showHistory();
        android.content.Context context = getApplicationContext();
        new Thread(() -> {
            int deleted = 0;
            int failed = 0;
            String firstError = null;
            for (File run : selected) {
                try {
                    // Recheck persisted upload boundaries after confirmation, before each deletion.
                    RunStore.deleteHistory(context, run);
                    deleted++;
                } catch (Exception error) {
                    failed++;
                    if (firstError == null) firstError = error.getMessage();
                }
            }
            final String result = "Deleted " + deleted + " run(s)"
                    + (failed == 0 ? "" : "; " + failed + " not deleted: " + firstError);
            mainHandler.post(() -> {
                historyCleanupRunning = false;
                latestRunDir = RunStore.latestRunDir(context);
                if (isDestroyed() || isFinishing()) return;
                showHistory();
                Toast.makeText(this, result, Toast.LENGTH_LONG).show();
            });
        }, "perf-history-cleanup").start();
    }

    private void startSingleRun(String scenario) {
        config.scenario = scenario;
        if ("baseline".equals(scenario)) config.baselineRatePerSecond = config.lightRatePerSecond;
        startRun(PerfTestRunner.Mode.SINGLE);
    }

    private void startRun(PerfTestRunner.Mode mode) {
        if (historyCleanupRunning) {
            Toast.makeText(this, "Wait for history cleanup to finish", Toast.LENGTH_SHORT).show();
            return;
        }
        if (runner != null && runner.isRunning()) {
            Toast.makeText(this, "A run is already active", Toast.LENGTH_SHORT).show();
            return;
        }
        if (config.browsing()) {
            try { config.validateAutomatedRun(); }
            catch (IllegalArgumentException error) {
                Toast.makeText(this, error.getMessage(), Toast.LENGTH_LONG).show(); return;
            }
            if (mode != PerfTestRunner.Mode.SINGLE) {
                Toast.makeText(this, "Browsing supports single runs and host comparisons", Toast.LENGTH_LONG).show(); return;
            }
        }
        if (mode == PerfTestRunner.Mode.ALL || mode == PerfTestRunner.Mode.STRESS || mode == PerfTestRunner.Mode.COMPARE) {
            Toast.makeText(this, "Use host --mode compare for paired rounds; select one scenario here", Toast.LENGTH_LONG).show();
            return;
        }
        showRunning("Running " + mode.name().toLowerCase(Locale.US));
        runner = new PerfTestRunner(this, config, new PerfTestRunner.Listener() {
            @Override
            public void onRunStarted(String runId, File runDir) {
                mainHandler.post(() -> {
                    latestRunDir = runDir;
                    statusView.setText("Run " + runId + "\n" + runDir.getAbsolutePath());
                    appendLog("Started " + runId);
                });
            }

            @Override
            public void onProgress(String message) {
                mainHandler.post(() -> appendLog(message));
            }

            @Override
            public void onBrowsingStep(BrowsingWorkload.Step step, Bitmap image, LoadScheduler.Completion complete) {
                mainHandler.post(() -> {
                    boolean success = false;
                    try {
                        if (!isDestroyed() && !isFinishing() && resumed && browsingScene != null)
                            success = browsingScene.apply(step, image);
                    } finally { complete.done(success); }
                });
            }

            @Override
            public void onRunFinished(String runId, File runDir, JSONObject summary) {
                mainHandler.post(() -> {
                    latestRunDir = runDir;
                    statusView.setText("pending".equals(summary.optString("delivery_status"))
                            ? "Workload finished; SDK delivery pending " + runId
                            : "Finished " + runId);
                    if (summary.has("carryover_warning")) statusView.append("\n" + summary.optString("carryover_warning"));
                    appendLog(summary.toString());
                });
            }

            @Override
            public void onRunFailed(String message, Throwable throwable) {
                mainHandler.post(() -> {
                    statusView.setText("Failed");
                    appendLog(message);
                });
            }
        });
        runner.start(mode);
    }

    private void exportLatest() {
        if (historyCleanupRunning) {
            Toast.makeText(this, "Wait for history cleanup to finish", Toast.LENGTH_SHORT).show();
            return;
        }
        try {
            File run = latestRunDir != null ? latestRunDir : RunStore.latestRunDir(this);
            if (run == null) {
                Toast.makeText(this, "No run to export", Toast.LENGTH_SHORT).show();
                return;
            }
            File zip = RunStore.zipExistingRun(this, run);
            Toast.makeText(this, "Exported " + zip.getAbsolutePath(), Toast.LENGTH_LONG).show();
            if (statusView != null) {
                statusView.setText("Exported:\n" + zip.getAbsolutePath());
            }
        } catch (Exception e) {
            Toast.makeText(this, "Export failed: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void exitApp() {
        if (runner != null) {
            runner.shutdown();
            runner = null;
        }
        finishAndRemoveTask();
    }

    private void appendLog(String message) {
        if (logView == null) {
            return;
        }
        String current = logView.getText().toString();
        String next = current + (current.isEmpty() ? "" : "\n") + message;
        if (next.length() > 6000) {
            next = next.substring(next.length() - 6000);
        }
        logView.setText(next);
    }

    private LinearLayout baseLayout() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int padding = dp(16);
        root.setPadding(padding, padding, padding, padding);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        return root;
    }

    private TextView title(String value) {
        TextView text = text(value);
        text.setTextSize(22);
        text.setGravity(Gravity.START);
        text.setPadding(0, dp(4), 0, dp(12));
        return text;
    }

    private TextView section(String value) {
        TextView text = text(value);
        text.setTextSize(16);
        text.setPadding(0, dp(18), 0, dp(6));
        return text;
    }

    private TextView text(String value) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(14);
        view.setTextColor(0xFF222222);
        view.setGravity(Gravity.START);
        view.setPadding(0, dp(4), 0, dp(4));
        view.setLayoutParams(new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        return view;
    }

    private Button button(String label, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setOnClickListener(listener);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.setMargins(0, dp(6), 0, 0);
        button.setLayoutParams(params);
        return button;
    }

    private EditText input(String hint, String value, boolean password) {
        EditText editText = new EditText(this);
        editText.setHint(hint);
        editText.setText(value == null ? "" : value);
        editText.setSingleLine(true);
        editText.setInputType(password ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD : InputType.TYPE_CLASS_TEXT);
        editText.setLayoutParams(new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        return editText;
    }

    private void addInput(LinearLayout root, String label, String description, EditText editText) {
        root.addView(fieldLabel(label));
        if (description != null && !description.isEmpty()) {
            root.addView(fieldDescription(description));
        }
        root.addView(editText);
    }

    private TextView fieldLabel(String value) {
        TextView text = text(value);
        text.setTextSize(14);
        text.setTextColor(0xFF111111);
        text.setPadding(0, dp(10), 0, 0);
        return text;
    }

    private TextView fieldDescription(String value) {
        TextView text = text(value);
        text.setTextSize(12);
        text.setTextColor(0xFF666666);
        text.setPadding(0, dp(1), 0, dp(2));
        return text;
    }

    private CheckBox checkbox(String label, boolean checked) {
        CheckBox checkBox = new CheckBox(this);
        checkBox.setText(label);
        checkBox.setChecked(checked);
        checkBox.setOnCheckedChangeListener((CompoundButton buttonView, boolean isChecked) -> {
        });
        return checkBox;
    }

    private void setContent(LinearLayout root) {
        setContent(root, false);
    }

    private void setContent(LinearLayout root, boolean showReplayScene) {
        Choreographer.getInstance().removeFrameCallback(replayAnimation);
        replayScene = null;
        replayMarker = null;
        browsingScene = null;
        ScrollView scrollView = new ScrollView(this);
        scrollView.addView(root);
        if (!showReplayScene) {
            setContentView(scrollView);
            return;
        }
        LinearLayout screen = new LinearLayout(this);
        screen.setOrientation(LinearLayout.VERTICAL);
        screen.addView(scrollView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1));
        if (config.browsing()) {
            browsingScene = new BrowsingSceneView(this);
            screen.addView(browsingScene);
            setContentView(screen);
            return;
        }
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(16), dp(4), dp(16), dp(6));
        TextView caption = text("Same animation for baseline and SDK runs");
        caption.setTextSize(12);
        caption.setPadding(0, 0, 0, dp(2));
        panel.addView(caption);
        replayScene = new FrameLayout(this);
        replayScene.setBackground(roundedBackground(0xFFE5E7EB, 16));
        panel.addView(replayScene, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(40)));
        replayMarker = new View(this);
        replayMarker.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        replayMarker.setBackground(roundedBackground(0xFF0099FF, 9));
        FrameLayout.LayoutParams markerParams = new FrameLayout.LayoutParams(dp(32), dp(32));
        markerParams.leftMargin = dp(12);
        markerParams.gravity = Gravity.CENTER_VERTICAL;
        replayScene.addView(replayMarker, markerParams);
        screen.addView(panel, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        setContentView(screen);
        startReplayAnimation();
    }

    private GradientDrawable roundedBackground(int color, int radiusDp) {
        GradientDrawable background = new GradientDrawable();
        background.setColor(color);
        background.setCornerRadius(dp(radiusDp));
        return background;
    }

    private void startReplayAnimation() {
        Choreographer.getInstance().removeFrameCallback(replayAnimation);
        if (resumed && replayScene != null) {
            Choreographer.getInstance().postFrameCallback(replayAnimation);
        }
    }

    private int parseIntInRange(EditText editText, int low, int high, String label) {
        try {
            int value = Integer.parseInt(editText.getText().toString().trim());
            if (value >= low && value <= high) return value;
        } catch (NumberFormatException ignored) {
            // Show the same actionable range error as an out-of-range integer.
        }
        String message = label + " must be an integer from " + low + " to " + high;
        editText.setError(message);
        throw new IllegalArgumentException(message);
    }

    private boolean isHttpUrl(String value) {
        Uri uri = Uri.parse(value);
        return ("http".equalsIgnoreCase(uri.getScheme()) || "https".equalsIgnoreCase(uri.getScheme()))
                && uri.getHost() != null && !uri.getHost().isEmpty();
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
