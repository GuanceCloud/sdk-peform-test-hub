package com.ft.perftest;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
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
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

public class MainActivity extends Activity {
    private static final int BACKGROUND = 0xFFF4F6FB, INK = 0xFF17243D, MUTED = 0xFF62718A;
    private static final int BLUE = 0xFF2563EB, BORDER = 0xFFE0E6EF, RED = 0xFFB42318;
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
    private boolean selectedMedium, selectedSdk = true, stopRequested, activityLogExpanded;
    private String statusMessage = "Ready", activityLog = "", activeRunId = "";
    private String progressMessage = "Select a workload to begin.";
    private TextView workloadHint, progressCaption, runIdentityView;
    private Button launchButton, stopButton, compatibilityButton, exportButton;
    private ProgressBar progressBar;
    private final List<View> idleControls = new ArrayList<>();
    private final Runnable recoveryPoll = new Runnable() {
        @Override public void run() {
            if (resumed) {
                if (runner != null && !historyCleanupRunning) runner.pollUploadRecovery();
                refreshControls();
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
        selectedSdk = !"baseline".equals(config.scenario);
        selectedMedium = "sdk_medium".equals(config.scenario)
                || !selectedSdk && config.baselineRatePerSecond == config.mediumRatePerSecond;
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
        pageHeader(root, "FT Performance", "Android SDK test workspace");
        boolean active = historyWriterActive();
        if (active) {
            statusCard(root);
            root.addView(primaryButton("View current run", v -> showRunning("Current run")));
        }
        LinearLayout setup = card(root, "Single-run check", "Choose the load and SDK state, then start one run.");
        RadioGroup tiers = new RadioGroup(this);
        tiers.setOrientation(LinearLayout.HORIZONTAL);
        RadioButton light = radio("Light"), medium = radio("Medium");
        tiers.addView(light, new RadioGroup.LayoutParams(0, dp(48), 1));
        tiers.addView(medium, new RadioGroup.LayoutParams(0, dp(48), 1));
        tiers.check(selectedMedium ? medium.getId() : light.getId());
        setup.addView(tiers);
        idleControls.add(light); idleControls.add(medium);
        Switch sdk = new Switch(this);
        sdk.setText(selectedSdk ? "SDK enabled" : "SDK disabled · baseline"); sdk.setTextSize(15); sdk.setTextColor(INK);
        sdk.setMinHeight(dp(48)); sdk.setChecked(selectedSdk);
        setup.addView(sdk, new LinearLayout.LayoutParams(-1, -2));
        idleControls.add(sdk);
        workloadHint = fieldDescription("");
        setup.addView(workloadHint);
        metricRow(setup, "MEASUREMENT", config.durationSeconds + " s", "EVENT STORE",
                config.useFileDataStore ? "FileDataStore" : "SQLite");
        launchButton = primaryButton("Start run", v -> startSingleRun(
                selectedSdk ? selectedMedium ? "sdk_medium" : "sdk_light" : "baseline", selectedMedium));
        setup.addView(launchButton);
        idleControls.add(launchButton);
        tiers.setOnCheckedChangeListener((group, checkedId) -> {
            selectedMedium = checkedId == medium.getId(); updateWorkloadSelection();
        });
        sdk.setOnCheckedChangeListener((view, checked) -> {
            selectedSdk = checked; sdk.setText(checked ? "SDK enabled" : "SDK disabled · baseline");
            updateWorkloadSelection();
        });
        updateWorkloadSelection();
        setup.addView(fieldDescription("For matched baseline comparisons and repeated rounds, use the host compare command."));

        if (!active) statusCard(root);
        LinearLayout tools = card(root, "Workspace", "Configuration, results and functional checks.");
        Button configure = button("Configuration", v -> showConfig());
        idleControls.add(configure);
        Button history = button("History", v -> showHistory());
        idleControls.add(history);
        buttonRow(tools, configure, history);
        compatibilityButton = button("Compatibility", v -> startRun(PerfTestRunner.Mode.COMPATIBILITY));
        exportButton = button("Export latest ZIP", v -> exportLatest());
        buttonRow(tools, compatibilityButton, exportButton);
        if (config.browsing()) tools.addView(fieldDescription("Compatibility checks require the legacy workload."));
        tools.addView(quietButton("Close app", v -> exitApp()));
        LinearLayout deviceCard = card(root, "Device", null);
        try {
            JSONObject device = DeviceSnapshot.collect(this);
            deviceCard.addView(text(device.optString("manufacturer") + " " + device.optString("model")));
            deviceCard.addView(fieldDescription("Android API " + device.optInt("api_level")
                    + " · " + device.optString("abi") + " · " + device.optLong("total_mem_mb") + " MB RAM"));
            deviceCard.addView(fieldDescription("WebView " + device.optString("webview_version", "unknown")));
        } catch (Exception e) {
            deviceCard.addView(fieldDescription("Device information unavailable"));
        }
        refreshControls();
        // The moving native marker remains visible even on idle home for Replay.
        setContent(root, true, null, historyWriterActive());
    }

    private void showRunning(String title) {
        LinearLayout root = baseLayout();
        pageHeader(root, title, "Live status and workload preview");
        statusCard(root);
        LinearLayout activity = card(root, "Run activity", null);
        logView = text(activityLog.isEmpty() ? "Waiting for the first update…" : activityLog);
        logView.setTextSize(12); logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextColor(0xFFDCE6FA); logView.setPadding(dp(12), dp(12), dp(12), dp(12));
        logView.setBackground(roundedBackground(0xFF17243D, 12));
        logView.setVisibility(activityLogExpanded ? View.VISIBLE : View.GONE);
        Button details = button(activityLogExpanded ? "Hide activity log" : "Show activity log", v -> {
            activityLogExpanded = !activityLogExpanded;
            logView.setVisibility(activityLogExpanded ? View.VISIBLE : View.GONE);
            ((Button) v).setText(activityLogExpanded ? "Hide activity log" : "Show activity log");
        });
        activity.addView(details);
        activity.addView(logView);
        stopButton = dangerButton("Stop run", v -> {
            if (runner != null && runner.isRunning()) {
                stopRequested = true; runner.stop(); appendLog("Stop requested"); refreshControls();
            }
        });
        LinearLayout actions = actionBar();
        buttonRow(actions, stopButton, button("Home", v -> showHome()));
        refreshControls();
        setContent(root, true, actions);
    }

    private void showConfig() {
        if (historyWriterActive()) {
            Toast.makeText(this, "Stop the current run before changing configuration", Toast.LENGTH_LONG).show(); return;
        }
        LinearLayout root = baseLayout();
        pageHeader(root, "Configuration", "Connection, workload and collection settings");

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

        LinearLayout connection = card(root, "Connection", "SDK collection and business request endpoints.");
        addInput(connection, "Dataway URL", "SDK intake endpoint. Leave empty when using Datakit.", dataway);
        addInput(connection, "Client Token", "Required with Dataway. Stored locally.", token);
        addInput(connection, "Datakit URL", "Use either Datakit or Dataway.", datakit);
        addInput(connection, "HTTP Request URL", "Business endpoint used by resource scenarios.", httpRequest);
        addInput(connection, "RUM App ID", "Application identifier for generated RUM data.", rum);

        LinearLayout workload = card(root, "Workload", "Light and Medium share the selected business scenario.");
        workload.addView(browsing);
        addInput(workload, "Measurement duration · seconds", "Scripted browsing requires complete 60-second cycles.", duration);
        addInput(workload, "Light rate · samples/s", "Reserved when scripted browsing is selected: 30 business steps/min.", lightRate);
        addInput(workload, "Medium rate · samples/s", "Total mixed samples per second across all producers.", mediumRate);
        addInput(workload, "Producer threads", "Number of workload producers, from 1 to 8.", threads);

        LinearLayout modules = card(root, "SDK collection", "Modules applied to SDK-enabled runs.");
        modules.addView(enableLog); modules.addView(enableRum);
        modules.addView(enableTrace); modules.addView(sessionReplay);
        LinearLayout sampling = card(root, "Sampling", "Percentages from 0 to 100.");
        addInput(sampling, "Log sampling · %", null, logSamplingRate);
        addInput(sampling, "Trace sampling · %", null, traceSamplingRate);
        LinearLayout storage = card(root, "Storage & upload", "Uncheck FileDataStore to use SQLite.");
        storage.addView(fileStore); storage.addView(autoSync); storage.addView(compress);
        addInput(storage, "Upload batch size", "Records per SDK upload batch.", pageSize);
        addInput(storage, "Batch delay · ms", "Pause between SDK upload batches.", sleep);
        LinearLayout advanced = card(root, "Advanced", "Diagnostic and destructive test options.");
        advanced.addView(sdkDebugLog); advanced.addView(destructive);

        Button save = primaryButton("Save changes", v -> {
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
            config.workloadKind = browsing.isChecked() ? "browsing_v5" : "legacy";
            if (config.browsing()) config.warmupSeconds = 60;
            config.normalize();
            config.save(this);
            Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show();
            showHome();
        });
        advanced.addView(dangerButton("Restore defaults", v -> new AlertDialog.Builder(this)
                .setTitle("Restore default settings?")
                .setMessage("Saved connection and workload settings will be replaced. Existing run results and SDK data are kept.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Restore", (dialog, which) -> {
                    config = PerfConfig.defaults(); config.save(this); showConfig();
                }).show()));
        LinearLayout actions = actionBar();
        buttonRow(actions, save, button("Cancel", v -> showHome()));
        setContent(root, false, actions);
    }

    private void showHistory() {
        LinearLayout root = baseLayout();
        pageHeader(root, "Run history", "Local results and exports");
        File[] runs = RunStore.history(this);
        boolean busy = historyCleanupRunning || historyWriterActive();
        List<File> removable = new ArrayList<>();
        root.addView(fieldDescription("Deleting a run removes its results and ZIP export. SDK upload data is kept."));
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
            Button clear = dangerButton("Clear deletable history (" + removable.size() + ")",
                    v -> confirmHistoryDeletion(removable));
            clear.setEnabled(!busy && !removable.isEmpty());
            root.addView(clear);
            for (int index = 0; index < runs.length; index++) {
                File run = runs[index];
                String reason = reasons.get(index);
                LinearLayout entry = card(root, null, null);
                entry.addView(section(android.text.format.DateFormat.format("MMM dd, yyyy · HH:mm", run.lastModified()).toString()));
                TextView id = fieldDescription(run.getName()); id.setTextSize(11); id.setTextIsSelectable(true);
                entry.addView(id);
                if (reason != null) {
                    TextView protectedReason = fieldDescription("Protected · " + reason);
                    protectedReason.setTextColor(0xFF9A6700); entry.addView(protectedReason);
                }
                Button export = button("Export ZIP", v -> { latestRunDir = run; exportLatest(); });
                export.setEnabled(!busy);
                Button delete = dangerButton("Delete", v -> {
                    List<File> selected = new ArrayList<>();
                    selected.add(run);
                    confirmHistoryDeletion(selected);
                });
                delete.setEnabled(!busy && reason == null);
                buttonRow(entry, export, delete);
            }
        }
        LinearLayout actions = actionBar();
        actions.addView(button("Home", v -> showHome()));
        setContent(root, false, actions);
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

    private void startSingleRun(String scenario, boolean medium) {
        config.scenario = scenario;
        if ("baseline".equals(scenario)) config.baselineRatePerSecond = medium
                ? config.mediumRatePerSecond : config.lightRatePerSecond;
        startRun(PerfTestRunner.Mode.SINGLE);
    }

    private void startRun(PerfTestRunner.Mode mode) {
        if (historyCleanupRunning) {
            Toast.makeText(this, "Wait for history cleanup to finish", Toast.LENGTH_SHORT).show();
            return;
        }
        if (historyWriterActive()) {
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
        stopRequested = false; activityLogExpanded = false;
        activeRunId = ""; activityLog = "";
        progressMessage = "Preparing the workload…";
        updateStatus("Preparing");
        showRunning(mode == PerfTestRunner.Mode.SINGLE ? "baseline".equals(config.scenario)
                ? (config.baselineRatePerSecond == config.mediumRatePerSecond ? "Medium baseline" : "Light baseline")
                : "sdk_medium".equals(config.scenario) ? "SDK Medium" : "SDK Light"
                : "Running " + mode.name().toLowerCase(Locale.US));
        runner = new PerfTestRunner(this, config, new PerfTestRunner.Listener() {
            @Override
            public void onRunStarted(String runId, File runDir) {
                mainHandler.post(() -> {
                    latestRunDir = runDir;
                    activeRunId = runId;
                    if (runIdentityView != null) {
                        runIdentityView.setText(runId); runIdentityView.setVisibility(View.VISIBLE);
                    }
                    updateStatus("Running");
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
                        if (!isDestroyed() && !isFinishing() && resumed && browsingScene != null && browsingScene.isShown())
                            success = browsingScene.apply(step, image);
                    } finally { complete.done(success); }
                });
            }

            @Override
            public void onRunFinished(String runId, File runDir, JSONObject summary) {
                mainHandler.post(() -> {
                    latestRunDir = runDir;
                    String delivery = summary.optString("delivery_status", "unknown");
                    progressMessage = "confirmed".equals(delivery) ? "SDK upload confirmed"
                            : "pending".equals(delivery) ? "Waiting for SDK uploads"
                            : "not_required".equals(delivery) ? "SDK disabled · no upload required" : "Upload status unknown";
                    updateStatus("pending".equals(summary.optString("delivery_status"))
                            ? "Workload finished · upload pending" : stopRequested ? "Run stopped" : "Workload finished");
                    if (summary.has("carryover_warning")) appendLog(summary.optString("carryover_warning"));
                    appendLog(summary.toString());
                    mainHandler.postDelayed(() -> refreshControls(), 200);
                });
            }

            @Override
            public void onRunFailed(String message, Throwable throwable) {
                mainHandler.post(() -> {
                    updateStatus("Run failed");
                    appendLog(message);
                    mainHandler.postDelayed(() -> refreshControls(), 200);
                });
            }
        });
        runner.start(mode);
        refreshControls();
    }

    private void exportLatest() {
        if (historyCleanupRunning || historyWriterActive()) {
            Toast.makeText(this, "Wait for the current operation to finish before exporting", Toast.LENGTH_SHORT).show();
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
            updateStatus("ZIP exported");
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
        String next = activityLog + (activityLog.isEmpty() ? "" : "\n") + message;
        if (next.length() > 6000) {
            next = next.substring(next.length() - 6000);
        }
        activityLog = next;
        if (logView != null) logView.setText(next);
        if (!message.startsWith("{")) {
            progressMessage = config.browsing() && "Running stress scenarios".equals(message)
                    ? "Running scripted browsing workload" : message;
            if (progressCaption != null) progressCaption.setText(progressMessage);
        }
    }

    private LinearLayout baseLayout() {
        idleControls.clear();
        launchButton = null; stopButton = null; compatibilityButton = null; exportButton = null;
        workloadHint = null; statusView = null; logView = null; progressCaption = null; progressBar = null; runIdentityView = null;
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int padding = dp(20);
        root.setPadding(padding, padding, padding, padding);
        root.setBackgroundColor(BACKGROUND);
        return root;
    }

    private void pageHeader(LinearLayout root, String heading, String description) {
        TextView label = fieldDescription("ANDROID  /  NATIVE SDK");
        label.setTextColor(BLUE); label.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        label.setLetterSpacing(.08f);
        root.addView(label);
        root.addView(title(heading));
        TextView subtitle = fieldDescription(description);
        subtitle.setPadding(0, 0, 0, dp(20)); root.addView(subtitle);
    }

    private LinearLayout card(LinearLayout parent, String heading, String description) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(16), dp(14), dp(16), dp(16));
        GradientDrawable background = roundedBackground(0xFFFFFFFF, 18);
        background.setStroke(dp(1), BORDER); card.setBackground(background);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.bottomMargin = dp(14); parent.addView(card, params);
        if (heading != null) card.addView(section(heading));
        if (description != null) card.addView(fieldDescription(description));
        return card;
    }

    private void metricRow(LinearLayout parent, String firstLabel, String firstValue, String secondLabel, String secondValue) {
        LinearLayout row = new LinearLayout(this);
        row.setPadding(0, dp(10), 0, dp(8));
        String[] labels = {firstLabel, secondLabel}, values = {firstValue, secondValue};
        for (int i = 0; i < labels.length; i++) {
            LinearLayout column = new LinearLayout(this); column.setOrientation(LinearLayout.VERTICAL);
            TextView label = fieldDescription(labels[i]); label.setTextSize(10);
            TextView value = text(values[i]); value.setTextSize(17); value.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
            column.addView(label); column.addView(value);
            row.addView(column, new LinearLayout.LayoutParams(0, -2, 1));
        }
        parent.addView(row);
    }

    private void buttonRow(LinearLayout parent, Button first, Button second) {
        LinearLayout row = new LinearLayout(this);
        for (int i = 0; i < 2; i++) {
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -2, 1);
            params.topMargin = dp(8);
            if (i == 0) params.rightMargin = dp(5); else params.leftMargin = dp(5);
            row.addView(i == 0 ? first : second, params);
        }
        parent.addView(row, new LinearLayout.LayoutParams(-1, -2));
    }

    private LinearLayout actionBar() {
        LinearLayout bar = new LinearLayout(this); bar.setOrientation(LinearLayout.VERTICAL);
        bar.setPadding(dp(20), dp(4), dp(20), dp(12)); bar.setBackgroundColor(0xFFFFFFFF);
        return bar;
    }

    private RadioButton radio(String label) {
        RadioButton radio = new RadioButton(this); radio.setId(View.generateViewId());
        radio.setText(label); radio.setTextSize(15); radio.setTextColor(INK);
        radio.setButtonTintList(ColorStateList.valueOf(BLUE));
        return radio;
    }

    private void updateWorkloadSelection() {
        String tier = selectedMedium ? "Medium" : "Light";
        if (launchButton != null) launchButton.setText(selectedSdk ? "Start SDK " + tier : "Start " + tier + " baseline");
        if (workloadHint != null) workloadHint.setText(config.browsing()
                ? (selectedMedium ? config.mediumRatePerSecond + " mixed samples/s · " : "")
                    + "30 business steps/min · " + (selectedMedium ? "" : "30 HTTP/min · ")
                    + "4 KiB HTTP · 16 KiB images"
                : (selectedMedium ? config.mediumRatePerSecond : config.lightRatePerSecond)
                    + " samples/s · " + config.threadCount + " producers");
    }

    private void statusCard(LinearLayout root) {
        LinearLayout status = card(root, "Status", null);
        statusView = text(statusMessage); statusView.setTextSize(17);
        statusView.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        statusView.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        status.addView(statusView);
        progressCaption = fieldDescription(progressMessage); status.addView(progressCaption);
        runIdentityView = fieldDescription(activeRunId); runIdentityView.setTextSize(11); runIdentityView.setTextIsSelectable(true);
        runIdentityView.setVisibility(activeRunId.isEmpty() ? View.GONE : View.VISIBLE);
        status.addView(runIdentityView);
        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setIndeterminate(true); progressBar.setIndeterminateTintList(ColorStateList.valueOf(BLUE));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, dp(4));
        params.topMargin = dp(10); status.addView(progressBar, params);
        updateStatus(statusMessage);
    }

    private void updateStatus(String message) {
        statusMessage = message;
        if (statusView != null) {
            statusView.setText(message);
            statusView.setTextColor(message.contains("failed") ? RED : message.contains("pending") ? 0xFF9A6700 : BLUE);
        }
        if (progressCaption != null) progressCaption.setText(progressMessage);
        refreshControls();
    }

    private void refreshControls() {
        boolean busy = historyCleanupRunning || historyWriterActive();
        for (View view : idleControls) view.setEnabled(!busy);
        if (compatibilityButton != null) compatibilityButton.setEnabled(!busy && !config.browsing());
        if (exportButton != null) exportButton.setEnabled(!busy && latestRunDir != null);
        if (stopButton != null) {
            stopButton.setEnabled(runner != null && runner.isRunning() && !stopRequested);
            stopButton.setText(stopRequested ? "Stopping…" : "Stop run");
        }
        if (progressBar != null) progressBar.setVisibility(busy ? View.VISIBLE : View.GONE);
    }

    private TextView title(String value) {
        TextView text = text(value);
        text.setTextSize(28);
        text.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text.setGravity(Gravity.START);
        text.setPadding(0, dp(4), 0, dp(6));
        return text;
    }

    private TextView section(String value) {
        TextView text = text(value);
        text.setTextSize(17);
        text.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text.setPadding(0, 0, 0, dp(6));
        return text;
    }

    private TextView text(String value) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(14);
        view.setTextColor(INK);
        view.setLineSpacing(dp(2), 1);
        view.setGravity(Gravity.START);
        view.setPadding(0, dp(4), 0, dp(4));
        view.setLayoutParams(new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        return view;
    }

    private Button button(String label, View.OnClickListener listener) {
        return styledButton(label, listener, 0xFFFFFFFF, BLUE, BORDER);
    }

    private Button primaryButton(String label, View.OnClickListener listener) {
        return styledButton(label, listener, BLUE, 0xFFFFFFFF, BLUE);
    }

    private Button dangerButton(String label, View.OnClickListener listener) {
        return styledButton(label, listener, 0xFFFFF5F3, RED, 0xFFF3D2CB);
    }

    private Button quietButton(String label, View.OnClickListener listener) {
        return styledButton(label, listener, 0x00000000, MUTED, 0x00000000);
    }

    private Button styledButton(String label, View.OnClickListener listener, int fill, int ink, int stroke) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextSize(14); button.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        button.setMinHeight(dp(48)); button.setMinimumHeight(dp(48));
        button.setPadding(dp(12), dp(10), dp(12), dp(10));
        button.setStateListAnimator(null);
        button.setTextColor(new ColorStateList(new int[][]{{-android.R.attr.state_enabled}, {}},
                new int[]{0xFF78869A, ink}));
        GradientDrawable enabled = roundedBackground(fill, 12); enabled.setStroke(dp(1), stroke);
        GradientDrawable disabled = roundedBackground(0xFFEAF0F6, 12);
        StateListDrawable states = new StateListDrawable();
        states.addState(new int[]{-android.R.attr.state_enabled}, disabled);
        states.addState(new int[]{}, enabled);
        button.setBackground(new RippleDrawable(ColorStateList.valueOf(0x222563EB), states,
                roundedBackground(0xFFFFFFFF, 12)));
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
        editText.setId(View.generateViewId());
        editText.setTextSize(15); editText.setTextColor(INK); editText.setHintTextColor(MUTED);
        editText.setMinHeight(dp(48)); editText.setPadding(dp(12), dp(10), dp(12), dp(10));
        StateListDrawable borders = new StateListDrawable();
        GradientDrawable focused = roundedBackground(0xFFFFFFFF, 10); focused.setStroke(dp(2), BLUE);
        GradientDrawable normal = roundedBackground(0xFFF8FAFD, 10); normal.setStroke(dp(1), BORDER);
        borders.addState(new int[]{android.R.attr.state_focused}, focused);
        borders.addState(new int[]{}, normal); editText.setBackground(borders);
        editText.setInputType(password ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD : InputType.TYPE_CLASS_TEXT);
        editText.setLayoutParams(new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        return editText;
    }

    private void addInput(LinearLayout root, String label, String description, EditText editText) {
        TextView field = fieldLabel(label); field.setLabelFor(editText.getId()); root.addView(field);
        if (description != null && !description.isEmpty()) {
            root.addView(fieldDescription(description));
        }
        root.addView(editText);
    }

    private TextView fieldLabel(String value) {
        TextView text = text(value);
        text.setTextSize(14);
        text.setTextColor(INK);
        text.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text.setPadding(0, dp(14), 0, dp(6));
        return text;
    }

    private TextView fieldDescription(String value) {
        TextView text = text(value);
        text.setTextSize(12);
        text.setTextColor(MUTED);
        text.setPadding(0, dp(1), 0, dp(6));
        return text;
    }

    private CheckBox checkbox(String label, boolean checked) {
        CheckBox checkBox = new CheckBox(this);
        checkBox.setText(label);
        checkBox.setChecked(checked);
        checkBox.setTextColor(INK); checkBox.setTextSize(14); checkBox.setMinHeight(dp(48));
        checkBox.setButtonTintList(ColorStateList.valueOf(BLUE));
        checkBox.setLayoutParams(new LinearLayout.LayoutParams(-1, -2));
        return checkBox;
    }

    private void setContent(LinearLayout root) {
        setContent(root, false);
    }

    private void setContent(LinearLayout root, boolean showReplayScene) {
        setContent(root, showReplayScene, null);
    }

    private void setContent(LinearLayout root, boolean showReplayScene, LinearLayout actions) {
        setContent(root, showReplayScene, actions, true);
    }

    private void setContent(LinearLayout root, boolean showReplayScene, LinearLayout actions, boolean showBrowsingPreview) {
        Choreographer.getInstance().removeFrameCallback(replayAnimation);
        replayScene = null;
        replayMarker = null;
        if (browsingScene != null && browsingScene.getParent() instanceof android.view.ViewGroup) {
            ((android.view.ViewGroup) browsingScene.getParent()).removeView(browsingScene);
        }
        if (!config.browsing()) browsingScene = null;
        ScrollView scrollView = new ScrollView(this);
        scrollView.setFillViewport(true); scrollView.setBackgroundColor(BACKGROUND);
        scrollView.setClipToPadding(false);
        scrollView.addView(root);
        LinearLayout screen = new LinearLayout(this);
        screen.setOrientation(LinearLayout.VERTICAL);
        screen.setBackgroundColor(BACKGROUND);
        screen.addView(scrollView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1));
        if (!showReplayScene) {
            if (actions != null) screen.addView(actions);
            setContentView(screen); return;
        }
        if (config.browsing() && showBrowsingPreview) {
            if (browsingScene == null) browsingScene = new BrowsingSceneView(this);
            screen.addView(browsingScene);
        }
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(20), dp(4), dp(20), dp(10));
        TextView caption = text("Replay motion · continuous native animation");
        caption.setTextSize(12);
        caption.setPadding(0, 0, 0, dp(2));
        panel.addView(caption);
        replayScene = new FrameLayout(this);
        replayScene.setBackground(roundedBackground(0xFFE5E7EB, 16));
        panel.addView(replayScene, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(40)));
        replayMarker = new View(this);
        replayMarker.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        replayMarker.setBackground(roundedBackground(BLUE, 9));
        FrameLayout.LayoutParams markerParams = new FrameLayout.LayoutParams(dp(32), dp(32));
        markerParams.leftMargin = dp(12);
        markerParams.gravity = Gravity.CENTER_VERTICAL;
        replayScene.addView(replayMarker, markerParams);
        screen.addView(panel, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        if (actions != null) screen.addView(actions);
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
