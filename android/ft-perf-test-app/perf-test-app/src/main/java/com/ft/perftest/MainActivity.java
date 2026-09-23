package com.ft.perftest;

import android.app.Activity;
import android.graphics.drawable.GradientDrawable;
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
    private boolean resumed;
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
        config = PerfConfig.load(this, getIntent());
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
        startReplayAnimation();
    }

    @Override
    protected void onPause() {
        resumed = false;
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
        root.addView(button("Run All Tests", v -> startRun(PerfTestRunner.Mode.ALL)));
        root.addView(button("Run Compatibility", v -> startRun(PerfTestRunner.Mode.COMPATIBILITY)));
        root.addView(button("Run Stress", v -> startRun(PerfTestRunner.Mode.STRESS)));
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
        EditText logSamplingRate = input("Log sampling rate", String.valueOf(config.logSamplingRate), false);
        logSamplingRate.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        EditText traceSamplingRate = input("Trace sampling rate", String.valueOf(config.traceSamplingRate), false);
        traceSamplingRate.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);

        CheckBox enableLog = checkbox("Enable Log", config.enableLog);
        CheckBox enableRum = checkbox("Enable RUM", config.enableRum);
        CheckBox enableTrace = checkbox("Enable Trace", config.enableTrace);
        CheckBox sessionReplay = checkbox("Enable Session Replay init", config.enableSessionReplay);
        CheckBox fileStore = checkbox("Use FileDataStore", config.useFileDataStore);
        CheckBox autoSync = checkbox("Auto sync", config.autoSync);
        CheckBox compress = checkbox("Compress intake requests", config.compress);
        CheckBox destructive = checkbox("Allow destructive Crash/ANR triggers", config.allowDestructive);

        root.addView(section("Connection"));
        addInput(root, "Dataway URL", "SDK intake endpoint. Leave empty for offline result generation.", dataway);
        addInput(root, "Client Token", "Token used with Dataway URL. Keep private.", token);
        addInput(root, "Datakit URL", "Local Datakit endpoint. Used when Dataway URL is empty.", datakit);
        addInput(root, "HTTP Request URL", "Real GET endpoint used by OkHttp resource scenarios.", httpRequest);
        addInput(root, "RUM App ID", "RUM application identifier written into generated test data.", rum);

        root.addView(section("Stress"));
        addInput(root, "Duration seconds", "How long each stress scenario runs.", duration);
        addInput(root, "Light rate / sec", "Target event production rate for baseline and sdk_light.", lightRate);
        addInput(root, "Medium rate / sec", "Target event production rate for sdk_medium.", mediumRate);
        addInput(root, "Threads", "Number of producer threads. Values are normalized to 1-8.", threads);

        root.addView(section("Sync"));
        addInput(root, "Page size", "SDK sync page size for each upload batch.", pageSize);
        addInput(root, "Sync sleep ms", "Delay between SDK sync batches.", sleep);

        root.addView(section("Sampling"));
        addInput(root, "Log sampling rate", "SDK Log sampling rate. Values are normalized to 0.0-1.0.", logSamplingRate);
        addInput(root, "Trace sampling rate", "SDK Trace sampling rate. Values are normalized to 0.0-1.0.", traceSamplingRate);

        root.addView(section("SDK Switches"));
        root.addView(enableLog);
        root.addView(enableRum);
        root.addView(enableTrace);
        root.addView(sessionReplay);
        root.addView(fileStore);
        root.addView(autoSync);
        root.addView(compress);
        root.addView(destructive);

        root.addView(button("Save", v -> {
            config.datawayUrl = dataway.getText().toString();
            config.clientToken = token.getText().toString();
            config.datakitUrl = datakit.getText().toString();
            config.httpRequestUrl = httpRequest.getText().toString();
            config.rumAppId = rum.getText().toString();
            config.durationSeconds = parseInt(duration, config.durationSeconds);
            config.lightRatePerSecond = parseInt(lightRate, config.lightRatePerSecond);
            config.mediumRatePerSecond = parseInt(mediumRate, config.mediumRatePerSecond);
            config.threadCount = parseInt(threads, config.threadCount);
            config.pageSize = parseInt(pageSize, config.pageSize);
            config.syncSleepTimeMs = parseInt(sleep, config.syncSleepTimeMs);
            config.logSamplingRate = parseFloat(logSamplingRate, config.logSamplingRate);
            config.traceSamplingRate = parseFloat(traceSamplingRate, config.traceSamplingRate);
            config.enableLog = enableLog.isChecked();
            config.enableRum = enableRum.isChecked();
            config.enableTrace = enableTrace.isChecked();
            config.enableSessionReplay = sessionReplay.isChecked();
            config.useFileDataStore = fileStore.isChecked();
            config.autoSync = autoSync.isChecked();
            config.compress = compress.isChecked();
            config.allowDestructive = destructive.isChecked();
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
        File externalRoot = getExternalFilesDir(null);
        File resultRoot = externalRoot == null ? null : new File(externalRoot, "ft-perf");
        File[] runs = resultRoot == null ? null : resultRoot.listFiles(File::isDirectory);
        if (runs == null || runs.length == 0) {
            root.addView(text("No runs yet"));
        } else {
            for (File run : runs) {
                root.addView(text(run.getName() + "\n" + run.getAbsolutePath()));
            }
        }
        root.addView(button("Home", v -> showHome()));
        setContent(root);
    }

    private void startRun(PerfTestRunner.Mode mode) {
        if (runner != null && runner.isRunning()) {
            Toast.makeText(this, "A run is already active", Toast.LENGTH_SHORT).show();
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
            public void onRunFinished(String runId, File runDir, JSONObject summary) {
                mainHandler.post(() -> {
                    latestRunDir = runDir;
                    statusView.setText("Finished " + runId);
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
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(16), dp(8), dp(16), dp(12));
        TextView caption = text("Same animation for baseline and SDK runs");
        caption.setTextSize(12);
        panel.addView(caption);
        replayScene = new FrameLayout(this);
        replayScene.setBackground(roundedBackground(0xFFE5E7EB, 16));
        panel.addView(replayScene, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(64)));
        replayMarker = new View(this);
        replayMarker.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        replayMarker.setBackground(roundedBackground(0xFF0099FF, 9));
        FrameLayout.LayoutParams markerParams = new FrameLayout.LayoutParams(dp(32), dp(32));
        markerParams.leftMargin = dp(12);
        markerParams.topMargin = dp(16);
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

    private int parseInt(EditText editText, int fallback) {
        try {
            return Integer.parseInt(editText.getText().toString().trim());
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private float parseFloat(EditText editText, float fallback) {
        try {
            return Float.parseFloat(editText.getText().toString().trim());
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
