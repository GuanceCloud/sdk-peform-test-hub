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
└── docs/android/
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

The project consumes Guance SDK artifacts from Maven. The TBS WebView
compatibility dependency is checked into the app module under
`android/ft-perf-test-app/perf-test-app/libs/`, so a local `ft-sdk-android`
source checkout is not required for this app.

Do not commit `local.properties`, real client tokens, private Dataway/Datakit
addresses, APKs, build directories, or generated test results.

## Quick Start

Build, install, and open the app UI:

```bash
cd android/ft-perf-test-app
./gradlew :perf-test-app:assembleDebug
adb install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
adb shell am start -n com.ft.perftest/.MainActivity
```

The debug APK is written to
`.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk`.
If multiple devices or emulators are connected, use the serial-aware flow below.

## Fastest Report Path

Use this path for a single connected device when you want the fastest route from
APK install to a generated HTML report.

```bash
cd android/ft-perf-test-app

./gradlew :perf-test-app:assembleDebug
adb install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk

adb shell am start -n com.ft.perftest/.MainActivity \
  --es dataway_url "https://rum-openway-url" \
  --es client_token "xxxx" \
  --es rum_app_id "appid_xxxxx" \
  --es scenario "all" \
  --ez auto_run true

bash tools/perf/pull_perf_run.sh
python3 tools/perf/generate_perf_report.py
```

Wait until the app shows that the run has finished before pulling the result.
The report is generated as `report.html` under the latest local run directory.

## Recommended End-To-End Flow

Use this variant when multiple devices or emulators are connected, or when you
want to pass an explicit run directory into each report command.

```bash
cd android/ft-perf-test-app
adb devices
DEVICE_SERIAL=<device_serial>

./gradlew :perf-test-app:assembleDebug
adb -s "${DEVICE_SERIAL}" install -r .external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk

adb -s "${DEVICE_SERIAL}" shell am start -n com.ft.perftest/.MainActivity \
  --es dataway_url "https://rum-openway-url" \
  --es client_token "xxxx" \
  --es rum_app_id "appid_xxxxx" \
  --ez auto_run true \
  --es scenario all \
  --ei duration_seconds 30 \
  --ei light_rate_per_second 20 \
  --ei medium_rate_per_second 80 \
  --ei thread_count 2
```

After the run finishes, pull the latest run and generate reports:

```bash
RUN_DIR="$(bash tools/perf/pull_perf_run.sh -s "${DEVICE_SERIAL}")"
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
- `Configuration`: configures upload endpoints, RUM app ID, duration, workload
  rates, Log/Trace sampling rates, thread count, and SDK module switches.
- `History`: shows run directories stored on the device.
- `Export Latest Zip`: exports the latest run result as a ZIP file.

Destructive Crash/ANR triggers are disabled by default. Enable
`Allow destructive Crash/ANR triggers` only when that behavior is explicitly
required for the test.

The home and running screens keep a native animated panel fixed below the
scrollable content. A 32 dp blue marker moves horizontally inside a 64 dp track
with a sinusoidal period of approximately 3.14 seconds, matching the iOS scene.
The scene updates on display frame callbacks while the activity is resumed and
stops in the background or on configuration/history screens. It runs identically
for baseline and SDK cases, including ADB-launched runs, regardless of the Replay
switch. This supplies changing native view bounds for Replay capture; display
callbacks do not measure or guarantee recorded Replay frames. Actual recording
depends on SDK configuration and capture policy. Performance comparisons must
use matching host builds with this animation; older static-host runs have a
different UI workload.

## ADB Automation

For reproducible cross-platform runs, prefer the [shared entry point](../tools/perf/README.md).
It supports `--platform android --framework native` with the same single/compare
workloads, duration, warmup, rates, thread count and sampling percentage arguments
as iOS. Matrix/network modes and history-backed fresh-install are not yet supported
by the Android adapter and fail explicitly before device access.

Rebuild/install the current APK before using `mode=compare` or host launch IDs.
`mode=compare` executes four cases per repetition: light and medium SDK-off
baselines first, followed by matching SDK-on loads. With multiple repetitions,
all baselines finish before SDK initialization. Defaults match iOS: 60-second
measurements, 10-second warmup, 15-second cooldown, three repetitions, 20/80 samples
per second and two producer threads. Existing saved Android UI settings are retained;
the shared launcher explicitly supplies profile settings to avoid inheriting them.
Comparison events include `case_id`, `repetition` and `baseline_case_id`; the report
keeps different baseline loads and repetitions separate. These same-process results
remain exploratory, and their SDK overhead is not marked as isolated evidence.

Legacy `scenario=all` still means compatibility plus the original three stress
scenarios, and `scenario=stress` still means those three scenarios. Explicit
`scenario=baseline`, `sdk_light` or `sdk_medium` now runs **only** that scenario
(previously the runner incorrectly executed all three). Unknown scenario/mode
values are rejected rather than expanded to all tests.

Additional native intent extras are `mode=single|compare|compatibility`,
`repetitions`, `cooldown_seconds`, `warmup_seconds`, and `baseline_rate_per_second`.
Repetitions and cooldown apply to compare mode. `baseline_rate_per_second` applies
to a single baseline; paired comparisons use their light/medium rates instead.
The legacy Android intent sampling fields remain fractions (0–1); shared CLI
`--log-sample-rate` and `--trace-sample-rate` use percentages (0–100).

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
| `log_sampling_rate` | float | Log sampling rate, normalized to 0.0-1.0; pass with `--ef` |
| `trace_sampling_rate` | float | Trace sampling rate, normalized to 0.0-1.0; pass with `--ef` |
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
| `sdk_diagnostics.json` | Run identity, diagnostics version, final SDK transport counters, collection/export errors |
| `sdk-diagnostics/summary.json`, `sdk-diagnostics/events.jsonl` | Original stopped diagnostic session and bounded per-attempt evidence |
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

### SDK transport traffic

The host enables `ft-diagnostics` and `ft-diagnostics-api` `0.1.0-alpha01`, with
`ft-sdk` `1.7.6-alpha07` and Replay `0.1.9-alpha06`. `SdkTrafficMonitor` starts on
the runner thread before SDK initialization, remains active for the run, and
stops/exports before run completion. Stop and failure paths also close the
collector. It does not flush, delete, or acknowledge SDK business data. Diagnostic
storage uses the private `ft-diagnostics/perf-main` directory with the collector's
default retention; exported run evidence is outside that retention policy.

`stress.jsonl` completion records include `sdk_traffic_window` snapshots for each
warmup/measured phase. Monotonic snapshot timestamps define each traffic window;
the entire body count is attributed when a transport attempt completes, including
attempts begun earlier. Whole-session totals include setup and finalization and
are displayed separately from phase windows. Android still has no explicit SDK
upload drain wait: stopping diagnostics only drains its own writer queue.

HTML and legacy Word reports use `tools/perf/sdk_traffic.py` for the same Log,
RUM, Replay and other channel totals, window-average B/s, completed attempts,
valid byte sample counts, and availability reasons. `report_measurement.json`
and `performance-bottleneck-report.sdk-traffic.json` retain the same normalized
traffic model. A channel with no byte observation is N/A, not an inferred zero;
explicit observed zero-byte bodies remain zero. If any completed attempt lacks
bytes for a direction, that direction's total/rate is N/A and the model preserves
the partial observed sum. In-flight attempts, omitted detail records and collector
errors remain visible; incomplete windows cannot establish complete traffic.

HTML resource evidence leads with full-test SDK traffic total, average rate and
observation duration. Total combines observed TX and RX across all SDK channels;
average rate divides that total by the same window duration. The total-traffic
chart groups baseline, light and medium cases, with four adjacent bars in fixed
order: UID, RUM, Log, Replay. Each bar combines TX and RX. UID uses measured raw
byte deltas, with a phase/coverage-verified summary fallback for older exports;
SDK channels reuse the normalized diagnostic windows. Join by exact case identity,
preserve repetitions and differently loaded baselines, and mark absent scenarios
N/A. The existing scenario UID average/peak network chart remains available.
UID includes application-wide traffic, while SDK channels count HTTP bodies;
they do not form an accounting equality. A matching comparison table is included
in Word, using the same normalized data. The SDK average-rate chart continues to
show one combined value per case. Warmup is included
in the full-test overview but excluded from scenario charts; overlapping windows
are never added together. Direction/channel tables are collapsed details.

Shared normalization preserves the observed subtotal when bytes are missing,
labels it partial, and leaves the complete total unavailable. Overview values
use a lower-bound marker and scenario labels use an asterisk for partial data.
Missing components are never filled with zeros. An entirely unobserved window
remains N/A; explicit zero-byte observations remain zero. HTML and Word share
these aggregate values and completeness status. No instantaneous bandwidth peaks
or independently isolated overhead are inferred.

These are caller-process SDK HTTP body bytes, separate from workload HTTP,
Android UID traffic and device traffic. OkHttp counts encoded bodies;
HttpURLConnection counts application-visible streams. Inspect each attempt's
`byte_source` and `byte_availability` in the raw export. Headers, TLS/TCP overhead,
radio traffic and unobservable partial writes are excluded. The averages are not
instantaneous bandwidth peaks or proof of server ingestion. Cached data can be
included; comparisons remain exploratory and include diagnostic collector cost.

Coverage: the Android HTML entry point (including shared HTML dispatch) and the
legacy single-run Word entry point display this model in resource evidence.
The app exposes the monitoring item and exports raw results; it has no Android
in-app HTML renderer. Android Word compare/matrix reporting remains unsupported.
Other hosts do not collect this Android-specific API. Existing report layouts
retain their documented legacy limitations; this addition does not certify full
Section 6 migration. Historical runs remain readable and show SDK traffic as N/A.

Verification: `python3 -m unittest discover -s tools/perf -p 'test_sdk_traffic.py'`
checks phase subtraction, missing/partial/reset counters, open uploads and
HTML/Word parity in both languages using synthetic data. Device smoke and build
checks establish integration only, not physical-device performance acceptance.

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

- [Android SDK Performance Test App Target](../docs/android/performance-test-app-target.md)
- [Android SDK Performance Test App Operation Guide](../docs/android/performance-test-app-operation-guide.md)

## Measurement contract v1

Native runs now record a measurement contract and build identity. Resource means
use measured-phase duration weights; headline CPU uses all recorded cores. Stress
output separates sample, SDK call-fragment and HTTP durations, with scope, count and
quantile method. Legacy api_call fields retain their platform-specific meaning.
Legacy or mismatched runs remain readable but cannot establish isolated SDK overhead.

Android accepts the persisted intent extra warmup_seconds (default 0).

Shared requirements: [Result and measurement contract](../docs/standards/performance-project-standard.md#5-result-and-measurement-contract).

### Parallel load scheduling

New configurations default to eight producer threads; saved configurations keep
an explicitly stored thread count. `light_rate_per_second` and
`medium_rate_per_second` remain separate. `rate_per_second` overrides both, so a
25/25 run is a fixed-load comparison, not a ramp from light to medium.

Android and iOS use `parallel_async_bounded_no_extra_wait_v1`: parallel producers
issue HTTP asynchronously and continue producing Log/Action calls without waiting
for responses. A slow producer call resumes immediately without an extra interval.
At most 256 samples may be in flight, including queued HTTP work. Capacity
rejections are recorded; there is no unbounded backlog. Stop cancels workload
requests and phase transitions wait for completions before SDK shutdown/reset.

The HTML report distinguishes issued rate (production window) from completed rate
(window including in-flight completion). New records include planned, attempted,
completed, failed, not-started, capacity-rejected and in-flight counts, peak
concurrency and its limit. `sample_not_started_count` includes capacity rejection,
scheduler/producer delay and early stop; it is not an upload-loss count.
Completed + failed + in-flight = attempted. HTTP errors and SDK exceptions count
as failed samples; HTTP success does not establish SDK ingestion. Older reports
without completion counts retain their historical attempt-rate fallback.

Use a fixed-response HTTP fixture and inspect `issued_rate_per_second`,
`sample_not_started_count` and `sample_backpressure_count` before attributing
resource behavior to a requested load. This revision changes scheduling and
workload semantics and must not be formally paired with historical synchronous
runs. Production counts remain bounded when a device or endpoint cannot sustain
the requested load; a configured target alone does not establish delivered load.
