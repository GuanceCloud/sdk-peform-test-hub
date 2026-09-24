# Android SDK Performance Test App Operation Guide

This guide walks through building, installing, running, exporting, and reporting
results for `ft-perf-test-app`.

This is the detailed Android ADB/artifact workflow. Start with the
[Android guide](../../android/README.md) for current supported entry points and
the [shared runner guide](../../tools/perf/README.md) for the common CLI.
Use the [documentation index](../README.md) to locate cross-platform requirements.

## 1. Prepare The Environment

### 1.1 Required Tools

Make sure the local machine has:

- Android SDK
- JDK 8, or another JDK compatible with Android Gradle Plugin 7.4.2
- `adb`
- Python 3
- A physical Android device or emulator

Check device connectivity:

```bash
adb devices
```

If the device list is empty, confirm that USB debugging is enabled, the cable and
authorization prompt are handled, or the emulator is already running.

### 1.2 Enter The Android Project

The examples use `/path/to/ft-sdk-perform-test-hub` as the repository root.
Replace it with the absolute path to your local checkout, keeping the quotes
in shell commands so paths containing spaces work.

Android Gradle project:

```bash
cd "/path/to/ft-sdk-perform-test-hub/android/ft-perf-test-app"
```

All commands below assume this directory unless stated otherwise.

### 1.3 Dependency Notes

The app consumes Guance SDK artifacts from Maven. The TBS WebView compatibility
JAR is checked into the app module:

```text
perf-test-app/libs/tbs_sdk_thirdapp_v4.3.0.185_44085_sharewithdownloadwithfile_withoutGame_obfs_20210809_201442.jar
```

A local `ft-sdk-android` source checkout is not required for this app.

## 2. Build The APK

### 2.1 Debug APK

```bash
./gradlew :perf-test-app:assembleDebug
```

After a successful build, the APK is located at:

```text
.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

Full path example:

```text
/path/to/ft-sdk-perform-test-hub/android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

### 2.2 Release APK

```bash
./gradlew :perf-test-app:assembleRelease
```

Release minification is currently disabled.

## 3. Install And Launch

Install the debug APK:

```bash
adb install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

Launch the app:

```bash
adb shell am start -n com.ft.perftest/.MainActivity
```

The app name is:

```text
FT Perf Test
```

## 4. Configure Test Parameters

The home screen contains:

- `Run All Tests`
- `Run Compatibility`
- `Run Stress`
- `Configuration`
- `History`
- `Export Latest Zip`

Open `Configuration` to edit:

| Option | Description | Default |
| --- | --- | --- |
| `Dataway URL` | Dataway upload URL | empty |
| `Client Token` | Dataway token | empty |
| `Datakit URL` | Datakit URL | empty |
| `RUM App ID` | RUM app ID | `perf_offline_rum_app` |
| `Duration seconds` | Duration for each stress scenario | `60` |
| `Light rate / sec` | Light stress target rate | `20` |
| `Medium rate / sec` | Medium stress target rate | `80` |
| `Threads` | Producer thread count, normalized to at most 8 | `2` |
| `Page size` | SDK sync page size | `10` |
| `Sync sleep ms` | SDK sync interval | `0` |
| `Log sampling rate` | Log sampling rate, normalized to 0.0-1.0 | `1.0` |
| `Trace sampling rate` | Trace sampling rate, normalized to 0.0-1.0 | `1.0` |
| `Enable Log` | Enable Log | on |
| `Enable RUM` | Enable RUM | on |
| `Enable Trace` | Enable Trace | on |
| `Enable Session Replay init` | Try to initialize Session Replay | on |
| `Use FileDataStore` | Use file-backed storage | on |
| `Auto sync` | Enable automatic sync | on |
| `Compress intake requests` | Compress upload requests | on |
| `Allow destructive Crash/ANR triggers` | Allow destructive Crash/ANR triggers | off |

Tap `Save` after editing.

Never commit real tokens, private Dataway URLs, or private Datakit URLs.

## 5. Run Tests

### 5.1 Full Manual Run

Tap:

```text
Run All Tests
```

The full run executes compatibility cases followed by stress scenarios.

### 5.2 Compatibility Only

Tap:

```text
Run Compatibility
```

The compatibility run covers SDK initialization, Log, RUM View, RUM Action,
RUM Resource, RUM Error, Trace header injection, Session Replay module presence,
system WebView, TBS WebView, DC WebView, device metric snapshots, and the default
Crash/ANR-disabled guard.

### 5.3 Stress Only

Tap:

```text
Run Stress
```

The initial stress run includes:

| Scenario | Description |
| --- | --- |
| `baseline` | Generates baseline host load without calling SDK APIs |
| `sdk_light` | Calls SDK APIs at the light target rate |
| `sdk_medium` | Calls SDK APIs at the medium target rate |

Each scenario records the target rate, actual rate, generated sample count, Log
count, RUM Action count, RUM Resource count, RUM Error count, error count, API
average latency, API P95, and API P99.

## 6. Run Through ADB

Full run:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario all \
  --ei duration_seconds 30 \
  --ei light_rate_per_second 20 \
  --ei medium_rate_per_second 80 \
  --ei thread_count 2
```

Compatibility only:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario compatibility
```

Stress only:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario stress \
  --ei duration_seconds 60 \
  --ei light_rate_per_second 50 \
  --ei medium_rate_per_second 100 \
  --ei thread_count 4
```

Run with explicit Log and Trace sampling rates. Float extras use `--ef`; values
outside 0.0-1.0 are normalized by the app:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario stress \
  --ef log_sampling_rate 0.5 \
  --ef trace_sampling_rate 0.25
```

Run with a real Dataway endpoint:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario stress \
  --es dataway_url "https://your-dataway.example.com" \
  --es client_token "your-client-token"
```

Run with a Datakit endpoint:

```bash
adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario stress \
  --es datakit_url "http://your-datakit.example.com"
```

## 7. Inspect Device-Side Results

Every run creates a `run_id`, for example:

```text
20260511-153000-abc123
```

Device-side result directory:

```text
/sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id>/
```

The running page shows the current `run_id` and result directory. The home screen
`History` action also lists historical run directories.

Result files include:

| File | Description |
| --- | --- |
| `run.json` | Device, SDK version, environment, and configuration for this run |
| `compatibility.jsonl` | Per-case compatibility results |
| `stress.jsonl` | Stress scenario events and samples |
| `resource_samples.jsonl` | In-app CPU, memory, disk, network, thread, and FD samples |
| `resource_summary.json` | In-app resource summary, scenario breakdown, and baseline-relative overhead estimate |
| `sdk-inner.log` | SDK internal log |
| `summary.json` | Run summary |

## 8. Pull Results To The Computer

Pull the latest run:

```bash
tools/perf/pull_perf_run.sh
```

The default output directory is:

```text
./perf-results/<run_id>/
```

Pull a specific `run_id`:

```bash
tools/perf/pull_perf_run.sh <run_id> ./perf-results
```

Specify a device when multiple devices are connected:

```bash
adb devices
tools/perf/pull_perf_run.sh -s <device_serial> <run_id> ./perf-results
```

If `run_id` is omitted, the script pulls the latest run from that device:

```bash
tools/perf/pull_perf_run.sh -s <device_serial>
```

Manual fallback:

```bash
adb -s <device_serial> pull /sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id> ./perf-results/
```

## 9. Generate Reports

Generate the latest HTML report in English:

```bash
python3 tools/perf/generate_perf_report.py --lang en
```

Generate the latest HTML report in Chinese:

```bash
python3 tools/perf/generate_perf_report.py --lang zh
```

Generate a report for a specific run:

```bash
python3 tools/perf/generate_perf_report.py ./perf-results/<run_id>
```

Generate a report with a custom output path:

```bash
python3 tools/perf/generate_perf_report.py --lang en ./perf-results/<run_id> ./perf-results/<run_id>/report.html
```

Generate the Word bottleneck report:

```bash
python3 tools/perf/generate_perf_word_report.py --lang en ./perf-results/<run_id>
python3 tools/perf/generate_perf_word_report.py --lang zh ./perf-results/<run_id>
```

For runs with an Android platform marker, the direct Word command writes the
shared eight-section document and an adjacent `.analysis.json`. Pending-delivery
runs with an explicitly completed workload contribute exploratory statistics;
their upload status stays pending and their acceptance verdict inconclusive.
The report command exits nonzero if no usable workload group exists.
Pass `--legacy-layout` for the historical fixed-template
report, or use `tools/perf/generate_word_report.py` with multiple raw run
directories and `--output` for repeated comparisons.

## 10. Collect External Metrics

The app writes process-level CPU, memory, disk, network, thread, and FD data.
FPS, logcat, `top`, and `dumpsys meminfo` can still be collected externally:

```bash
DURATION_SECONDS=120 tools/perf/collect_android_metrics.sh <run_id>
```

Default output:

```text
./perf-metrics/<run_id>/
```

Output files include:

| File | Description |
| --- | --- |
| `logcat.txt` | Logcat captured during the test |
| `top.txt` | External process CPU samples |
| `meminfo-*.txt` | Periodic memory snapshots |
| `gfxinfo-*.txt` | Periodic frame-rendering snapshots |

If the app-generated `run_id` is not known yet, use a temporary name:

```bash
DURATION_SECONDS=120 tools/perf/collect_android_metrics.sh manual-stress-001
```

## 11. Export ZIP

Tap `Export Latest Zip` on the home screen. The app creates:

```text
/sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id>.zip
```

Pull it with:

```bash
adb pull /sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id>.zip ./perf-results/
```

## 12. Recommended Full Flow

```bash
cd "/path/to/ft-sdk-perform-test-hub/android/ft-perf-test-app"

./gradlew :perf-test-app:assembleDebug

adb install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk

adb shell am start -n com.ft.perftest/.MainActivity \
  --ez auto_run true \
  --es scenario all \
  --ei duration_seconds 30 \
  --ei light_rate_per_second 20 \
  --ei medium_rate_per_second 80 \
  --ei thread_count 2

tools/perf/pull_perf_run.sh

python3 tools/perf/generate_perf_report.py --lang en
```

During the run, external metrics can be collected from another terminal:

```bash
cd "/path/to/ft-sdk-perform-test-hub/android/ft-perf-test-app"
DURATION_SECONDS=120 tools/perf/collect_android_metrics.sh <run_id>
```

## 13. Reading The Report

`report.html` contains:

1. Data overview
2. Stress evidence
3. Resource evidence
4. Compatibility results
5. Raw tables and raw JSON

Focus on:

- Whether `summary.status` is `completed`
- `resource_summary.cpu_process_pct_total_max`
- `resource_summary.memory_pss_kb_max`
- `resource_summary.disk_run_dir_bytes_end`
- `resource_summary.disk_usable_bytes_min`
- `resource_summary.network_uid_total_bytes_delta_sum`
- `resource_summary.network_total_bytes_delta_sum`
- `resource_summary.fd_count_max` and `thread_count_max`
- Scenario breakdown for `baseline`, `sdk_light`, and `sdk_medium`
- Estimated SDK monitoring overhead versus baseline
- Time-series charts at the top of the resource section
- `compatibility_failed` and `compatibility_unsupported`
- `stress_generated_count`
- `stress.jsonl` `error_count`
- `rum_action_count` and `rum_resource_count`
- `actual_rate_per_second`
- `api_call_p95_ns` and `api_call_p99_ns`

Notes:

- `UID traffic` is scoped to the test app UID and is the better signal for SDK
  upload-path cost.
- `Device traffic` is device-wide and may include system services or other apps.
- `Estimated SDK Monitoring Overhead vs Baseline` is a scenario comparison, not
  isolated SDK internal profiling.

## 14. Troubleshooting

### 14.1 Gradle Download Failure

The machine may not be able to reach Gradle, Google Maven, Maven Central, or a
private Maven repository. Confirm network and proxy settings, then retry:

```bash
./gradlew :perf-test-app:assembleDebug
```

### 14.2 TBS JAR Not Found

Confirm that the checked-in TBS JAR exists under `perf-test-app/libs/`. If it is
missing, restore it from version control before building.

### 14.3 `adb pull` Returns No Results

Check whether run results exist on the device:

```bash
adb shell ls -1 /sdcard/Android/data/com.ft.perftest/files/ft-perf
```

If the directory is empty, no test run has completed successfully yet.

### 14.4 No Real Upload Data

The default configuration can generate offline structured test results. To verify
the upload path, configure either:

- Dataway URL plus client token
- Datakit URL

### 14.5 Compatibility Case Is `unsupported`

`unsupported` is not always a failure. Common causes include a missing system
WebView, missing TBS WebView dependency, missing DC WebView dependency, or a
Session Replay module that is not on the runtime classpath.

### 14.6 Crash/ANR Cases Are `skipped`

Destructive Crash/ANR triggers are disabled by default to avoid killing the app
or destabilizing the device during normal tests. Enable
`Allow destructive Crash/ANR triggers` only when the test can tolerate app crash
or ANR behavior.
