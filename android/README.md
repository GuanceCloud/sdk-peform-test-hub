# Android Performance Test App

This document focuses on the Android app inside `ft-sdk-perform-test-hub`. The
repository-level entry point is [../README.md](../README.md).

The Android project builds an installable performance test host for the
Guance Android SDK and produces reproducible, exportable, report-ready SDK
performance test artifacts.

The test app package is `com.ft.perftest`, and the installed app name is
`FT Perf Test`. It covers two primary workflows:

- Device compatibility testing: verifies whether SDK capabilities are available
  on the current device, Android version, and dependency environment.
- Low-end device stress testing: observes Log, RUM, Trace, and Session Replay
  resource usage and bottlenecks under high write volume, cache pressure, sync
  scheduling, and network recovery scenarios.

## Repository Layout

```text
.
├── android/ft-perf-test-app/                 # Android Gradle project root
│   ├── build.gradle                          # Root build config, SDK versions, Maven config
│   ├── settings.gradle                       # Includes :perf-test-app
│   ├── gradlew                               # Gradle Wrapper
│   ├── perf-test-app/                        # Android application module
│   │   └── src/main/java/com/ft/perftest/    # App UI, config, runner, sampling, run store
│   └── tools/perf/                           # Pull, metrics, and report scripts
└── docs/en/
    ├── performance-test-app-target.md        # Product and technical target
    └── performance-test-app-operation-guide.md
```

Core entry points:

- `MainActivity.java`: native Android UI, configuration, run history, ZIP export,
  and manual or automatic run controls.
- `PerfConfig.java`: persisted configuration and ADB intent argument parsing.
- `PerfTestRunner.java`: SDK setup, compatibility cases, stress scenarios,
  JSON/JSONL result writing, and summary generation.
- `ResourceSampler.java`: in-app process CPU, memory, disk, network, thread, and
  file descriptor sampling.
- `RunStore.java`: per-run directory layout, structured file writing, and ZIP export.

## Requirements

Prepare the following locally:

- Android SDK
- JDK 8, or another JDK compatible with Android Gradle Plugin 7.4.2
- `adb`
- Python 3
- A physical Android device or emulator
- Network access to Google Maven, Maven Central, and the SDK Maven repository
  configured by the project

The project keeps a compile-time dependency on the TBS WebView JAR from a local
`ft-sdk-android` checkout. Configure the SDK source root with one of these
options:

```properties
# android/ft-perf-test-app/local.properties
sdkSourceRoot=/absolute/path/to/ft-sdk-android
```

```bash
./gradlew -PsdkSourceRoot=/absolute/path/to/ft-sdk-android :perf-test-app:assembleDebug
```

```bash
FT_SDK_ANDROID_ROOT=/absolute/path/to/ft-sdk-android ./gradlew :perf-test-app:assembleDebug
```

If no value is configured, Gradle first tries a sibling checkout named
`ft-sdk-android`, then falls back to `android/ft-perf-test-app/third_party/ft-sdk-android`.

Do not commit `local.properties`, real client tokens, private Dataway/Datakit
addresses, APKs, build directories, or generated test results.

## Quick Start

Enter the Android project directory:

```bash
cd android/ft-perf-test-app
```

Build the debug APK:

```bash
./gradlew :perf-test-app:assembleDebug
```

The debug APK is written to:

```text
.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

Install and launch it:

```bash
adb install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
adb shell am start -n com.ft.perftest/.MainActivity
```

If multiple devices or emulators are connected, choose one from `adb devices`
and add `-s <device_serial>` to the `adb install`, `adb shell`, and pull
commands.

## Recommended End-To-End Flow

Use this sequence when you want to build the app, run a test, pull the result,
and generate reports from a clean terminal session. All commands run from the
Android project directory:

```bash
cd android/ft-perf-test-app
adb devices
DEVICE_SERIAL=<device_serial>
./gradlew :perf-test-app:assembleDebug
```

Install the APK:

```bash
adb -s "${DEVICE_SERIAL}" install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

For a single connected device, `-s "${DEVICE_SERIAL}"` can be omitted, but using
the serial makes the flow work the same way when multiple devices are attached.

Start the full automated test:

```bash
adb -s "${DEVICE_SERIAL}" shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario all \
  --ei duration_seconds 30 \
  --ei light_rate_per_second 20 \
  --ei medium_rate_per_second 80 \
  --ei thread_count 2
```

Wait until the app shows that the run has finished. Then pull the latest run and
store its local path in `RUN_DIR`:

```bash
RUN_DIR="$(tools/perf/pull_perf_run.sh -s "${DEVICE_SERIAL}")"
echo "${RUN_DIR}"
```

Confirm that the pulled run completed:

```bash
grep -n '"status"' "${RUN_DIR}/summary.json"
```

Generate the HTML data report and optional Word bottleneck report:

```bash
python3 tools/perf/generate_perf_report.py --lang en "${RUN_DIR}"
python3 tools/perf/generate_perf_word_report.py --lang en "${RUN_DIR}"
```

The generated reports are written to:

```text
<run_dir>/report.html
<run_dir>/performance-bottleneck-report.docx
```

If `summary.json` does not show a completed run, wait for the test to finish on
the device and run `tools/perf/pull_perf_run.sh` again.

## App Usage

The home screen provides these actions:

- `Run All Tests`: runs compatibility and stress tests in sequence.
- `Run Compatibility`: runs only compatibility cases.
- `Run Stress`: runs only stress scenarios.
- `Configuration`: configures upload endpoints, RUM app ID, duration, rates,
  thread count, and SDK module switches.
- `History`: shows run directories stored on the device.
- `Export Latest Zip`: exports the latest run result as a ZIP file.

Destructive Crash/ANR triggers are disabled by default. Enable
`Allow destructive Crash/ANR triggers` only when that behavior is explicitly
required for the test.

## ADB Automation

Run the full test set:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario all \
  --ei duration_seconds 30 \
  --ei light_rate_per_second 20 \
  --ei medium_rate_per_second 80 \
  --ei thread_count 2
```

Run only compatibility cases:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario compatibility
```

Run only stress scenarios:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario stress \
  --ei duration_seconds 60 \
  --ei light_rate_per_second 50 \
  --ei medium_rate_per_second 100 \
  --ei thread_count 4
```

Common intent arguments:

| Argument | Type | Description |
| --- | --- | --- |
| `auto_run` | boolean | Automatically start after launch |
| `scenario` | string | `all`, `compatibility`, `compat`, `stress`, `baseline`, `sdk_light`, or `sdk_medium` |
| `dataway_url` | string | Dataway upload URL |
| `client_token` | string | Dataway client token |
| `datakit_url` | string | Datakit URL |
| `http_request_url` / `http_url` | string | Real GET URL for the OkHttp resource scenario |
| `rum_app_id` | string | RUM app ID, default `perf_offline_rum_app` |
| `duration_seconds` | int | Duration for each stress scenario |
| `light_rate_per_second` | int | Light stress target rate |
| `medium_rate_per_second` | int | Medium stress target rate |
| `rate_per_second` | int | Overrides both light and medium rates |
| `thread_count` | int | Producer thread count, normalized to 1-8 |
| `page_size` | int | SDK sync page size |
| `sync_sleep_time_ms` | int | SDK sync interval, capped at 5000 ms |
| `enable_log` | boolean | Enable Log |
| `enable_rum` | boolean | Enable RUM |
| `enable_trace` | boolean | Enable Trace |
| `enable_session_replay` | boolean | Initialize Session Replay |
| `enable_file_datastore` | boolean | Use FileDataStore |
| `auto_sync` | boolean | Enable automatic sync |
| `compress` | boolean | Compress intake requests |
| `allow_destructive` | boolean | Allow destructive Crash/ANR triggers |

## Run Results

Each run creates a `run_id`. The device-side directory is:

```text
/sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id>/
```

Typical artifacts:

| File | Description |
| --- | --- |
| `run.json` | Device, environment, SDK version, app version, and test configuration |
| `compatibility.jsonl` | Per-case compatibility results |
| `stress.jsonl` | Stress scenario events and samples |
| `resource_samples.jsonl` | Periodic CPU, memory, disk, network, thread, and FD samples |
| `resource_summary.json` | Resource summary, scenario breakdown, and baseline-relative overhead estimate |
| `sdk-inner.log` | SDK internal log |
| `summary.json` | Run summary |
| `report.html` | HTML report generated by the host script |
| `performance-bottleneck-report.docx` | Optional Word bottleneck analysis report |

Pull the latest run:

```bash
tools/perf/pull_perf_run.sh
```

Pull a specific run from a specific device:

```bash
tools/perf/pull_perf_run.sh -s <device_serial> <run_id> ./perf-results
```

## Reports

When `run_dir` is omitted, the report scripts select the latest run under
`./perf-results` or `tools/perf/perf-results`.

Generate the HTML report in English:

```bash
python3 tools/perf/generate_perf_report.py --lang en
```

Generate the HTML report in Chinese:

```bash
python3 tools/perf/generate_perf_report.py --lang zh
```

Generate a report for a specific run directory:

```bash
python3 tools/perf/generate_perf_report.py ./perf-results/<run_id>
```

Generate the Word bottleneck report:

```bash
python3 tools/perf/generate_perf_word_report.py --lang en ./perf-results/<run_id>
python3 tools/perf/generate_perf_word_report.py --lang zh ./perf-results/<run_id>
```

Estimate the real-scene SDK write rate from a business app that only integrates
the SDK:

1. Enable SDK debug output and write the `[FT-SDK]` internal log to a file that
   can be pulled from the device. Prefer the app external files directory for
   manual collection:

```java
import com.ft.sdk.FTSDKConfig;
import com.ft.sdk.FTSdk;
import com.ft.sdk.garble.utils.LogUtils;

import java.io.File;

File innerLogFile = new File(getExternalFilesDir(null), "ft-sdk-inner.log");
LogUtils.registerInnerLogCacheToFile(innerLogFile);

FTSDKConfig config = FTSDKConfig.builder("https://your-dataway.example.com", "your-client-token")
        .setDebug(true);
FTSdk.install(config);
```

`LogUtils.registerInnerLogCacheToFile()` without a file argument writes to the
app internal files directory by default, which is usually harder to pull from a
non-debuggable app. Keeping the file under `getExternalFilesDir(null)` lets you
collect it with `adb`:

```bash
adb pull /sdcard/Android/data/<your.package.name>/files/ft-sdk-inner.log ./ft-sdk-inner.log
```

2. Pass that log file directly to the host script:

```bash
python3 tools/perf/calculate_real_scene_rate.py ./ft-sdk-inner.log
```

If the file is named `sdk-inner.log` and stored inside a run-like directory, the
directory can also be passed:

```bash
python3 tools/perf/calculate_real_scene_rate.py ./perf-results/<run_id>
```

The estimate is based on SDK internal log signals such as log batch sizes and
RUM `syncDataBackground` writes. Use it as a rough real-scene record-rate
estimate, not as byte-level disk write volume.

Collect external Android metrics while the test is running:

```bash
DURATION_SECONDS=120 tools/perf/collect_android_metrics.sh <run_id>
```

## Development Notes

- The Android Gradle project root is `android/ft-perf-test-app`, not the
  repository root.
- The app module is `:perf-test-app`; the package name is `com.ft.perftest`.
- SDK versions are centralized in `ext.sdkVersions` inside
  `android/ft-perf-test-app/build.gradle`.
- Keep structured output fields backward-compatible when adding test dimensions.
- Update `tools/perf/generate_perf_report.py` and the Word report generator when
  new result fields need to appear in reports.
- Do not write real tokens, private upload addresses, user data, or local secrets
  into the repository.
- Generated `.external-build/`, `.gradle/`, `perf-results/`, APK, ZIP, and
  `local.properties` files should not be committed.

## Reference Docs

- [Android SDK Performance Test App Target](../docs/en/performance-test-app-target.md)
- [Android SDK Performance Test App Operation Guide](../docs/en/performance-test-app-operation-guide.md)
