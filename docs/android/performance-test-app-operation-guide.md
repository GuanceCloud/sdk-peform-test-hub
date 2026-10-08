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

Legacy ADB/pull commands below use this directory. Shared runner and repeated-report
commands explicitly start from the repository root.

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

- `Run Baseline`
- `Run SDK Light`
- `Run SDK Medium`
- `Run Compatibility`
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
| `Duration seconds` | Measured duration for one performance case | `60` |
| `Light rate / sec` | Light stress target rate | `20` |
| `Medium rate / sec` | Medium stress target rate | `80` |
| `Threads` | Producer thread count, normalized to at most 8 | `2` |
| `Page size` | SDK sync page size | `10` |
| `Sync sleep ms` | SDK sync interval | `0` |
| `Log sampling percent` | Requested integer percentage, 0–100 | `100` |
| `Trace sampling percent` | Requested integer percentage, 0–100 | `100` |
| `Enable Log` | Enable Log | on |
| `Enable RUM` | Enable RUM | on |
| `Enable Trace` | Enable Trace | on |
| `Enable Session Replay init` | Try to initialize Session Replay | on |
| `Use FileDataStore` | Use file-backed storage | on |
| `Auto sync` | Enable automatic sync | on |
| `Compress intake requests` | Compress upload requests | on |
| `Allow destructive Crash/ANR triggers` | Allow destructive Crash/ANR triggers | off |

Tap `Save` after editing.

Warmup, cooldown and repetitions are explicit shared CLI/profile values, rather
than additional fields on this configuration form. The usage/stress SQLite
profile below overrides the default form's 20/80 rates and FileDataStore choice.

Never commit real tokens, private Dataway URLs, or private Datakit URLs.

## 5. Run Tests

### 5.1 Single Performance Case

Tap `Run Baseline`, `Run SDK Light` or `Run SDK Medium` for one case. Baseline
leaves the SDK uninitialized; SDK cases use the selected complete configuration.
For comparisons, use the computer-side runner in Section 6: each case needs a
fresh process, retained storage and an explicit same-rate baseline link.
The old `all`, `stress` and in-app `compare` sequences are blocked.

### 5.2 Compatibility Only

Tap `Run Compatibility` for functional checks. The compatibility run covers SDK
initialization, Log, RUM View/Action/Resource/Error, Trace header injection,
Session Replay module presence, system/TBS/DC WebView, device snapshots and the
default Crash/ANR-disabled guard. It does not establish performance acceptance.

### 5.3 Workload And Upload Completion

Each sample combines a Log, a RUM Action and workload HTTP; periodic manual RUM
errors and automatic SDK activity are separate. Rates are totals across producer
threads, not uploaded SDK events/s. The measured case records target, attempted,
completed, failed, not-started, capacity-rejected and in-flight counts, issue and
completion rates, and API latency. API latency excludes HTTP waiting.

After production ends, the runner waits for SDK queue settlement before the next
process. Drain uses a 120-second soft window, 30-second progress extensions and a
300-second hard limit. Three readable empty observations without rejected or
discarded data permit continuation. A timeout or invalid boundary retains storage
and stops the sequence. Queue settlement does not confirm backend ingestion.

## 6. Run Through The Shared Runner

From the repository root, source an ignored runtime environment copied from
`.env.example`. Set `DEVICE_SERIAL` to one existing ADB device. The installed APK
must match the intended build; account for previous upload work before updating it.

```bash
cd "/path/to/ft-sdk-perform-test-hub"
set -a
source .env.android.local
set +a
DEVICE_SERIAL='<device-serial>'
RUN_DIR="perf-results/android/usage-stress-sqlite-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target device --device "$DEVICE_SERIAL" --mode compare --tiers light medium \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

The maintained profile selects SQLite, compressed real uploads, all four SDK
modules, 100% Log/Trace sampling, two producers, 60 measured seconds, 10 warmup
seconds, 15 cooldown seconds and three repetitions. Light uses 3 samples/s and
Medium uses 50 samples/s. This is a synthetic active-use reference and sustained
stress preset, not a measured production distribution. Explicit CLI options
have precedence; omit old 20/80 rate overrides when using this preset.

Each repetition runs baseline at 3/s → SDK Light at 3/s → baseline at 50/s → SDK
Medium at 50/s. The 12 cases run sequentially on the same installation and device,
with a fresh process for each case and SDK storage retained. The runner supplies
a controlled HTTP fixture through temporary ADB reverse forwarding and collects
raw cases automatically under `compare/runs/`. It writes `compare/matrix.json`,
`matrix_summary.json` and `matrix_report.html`; manual pulling is unnecessary.
Use `--tiers light` for six Light cases only. A one-repetition smoke check cannot
meet the default three-round report evidence requirement.

For a standalone functional SDK case from the repository root:

```bash
python3 tools/perf/run.py --platform android --framework native \
  --target device --device "$DEVICE_SERIAL" --mode single --scenario sdk_light \
  --profile android/configs/native-usage-stress-sqlite.json \
  --duration-seconds 3 --warmup-seconds 1 \
  --output perf-results/android/single-smoke
```

This single run is not a paired comparison. Compatibility remains available from
the app or a direct ADB launch using `--es scenario compatibility`. Direct ADB
single launches may use `baseline`, `sdk_light` or `sdk_medium`; do not launch
successive performance cases manually to bypass the shared settlement checks.
Runtime credentials for shared runs come from the selected environment, not CLI
arguments. Raw profiles and private environment files must remain separate.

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
| `resource_summary.json` | In-app resource summary and scenario breakdown; host reports validate linked baselines separately |
| `upload_boundary.json`, `upload-drain.jsonl` | Versioned continuation boundary and queue observations |
| `sdk_diagnostics.json`, `sdk-diagnostics/` | SDK self-monitoring envelope and original collector exports |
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

For a comparison, use the same recorded matrix for both formats. Run these
commands from the repository root, keeping `RUN_DIR` from Section 6:

```bash
python3 tools/perf/generate_matrix_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/report" --lang zh \
  --acceptance-policy default --assessment-scope workload
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/report/android-analysis.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

HTML writes `matrix_report.html`, `matrix_summary.json` and
`resolved_acceptance_profile.json`. Word writes `android-analysis.docx`,
`android-analysis.analysis.json` and `android-analysis.acceptance-profile.json`.
Use `--lang en` for English. Word requires the optional dependencies in
`tools/perf/requirements-word.txt`; both formats use the same shared calculations.
Do not merge directories and expect automatic baseline association: retain the
matrix and recorded baseline links.

For a manually pulled single run, the existing Android wrappers remain available
from `android/ft-perf-test-app`:

```bash
python3 tools/perf/generate_perf_report.py --lang en ./perf-results/<run_id>
python3 tools/perf/generate_perf_word_report.py --lang en ./perf-results/<run_id>
```

Versioned runs use the shared eight-section presentation. `--legacy-layout`
selects the historical layout; unversioned exports retain legacy reader support.
Standalone observations without linked baselines cannot establish paired SDK
costs. Completed workloads with pending uploads may remain exploratory evidence;
the missing settlement prevents a valid-data result. Report commands exit nonzero
when no completed workload has usable measurements.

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

1. Build and install on the selected existing device using Sections 2–3, after
   accounting for previous active work. Debug results retain their build limitation.
2. Run the shared serial comparison in Section 6 from the repository root.
3. Generate HTML and Word from the same matrix using Section 9.
4. Review the two assessment results, metric ranges, matched baseline differences
   and limitations. Keep the matrix, raw cases and report companions together.

Physical Android comparisons were verified on 2026-10-07 with SDK
`1.7.6-alpha08`, SQLite and compressed real uploads, including three matched
rounds at 3/s and 50/s. The workload/evidence assessments passed for the verified
runs. That coverage does not certify every profile, suite or strict cache isolation.

## 13. Reading The Report

Current reports retain the shared eight-section order:

1. Summary
2. Environment and versions
3. Cases and configuration
4. Core performance
5. Comparisons
6. Specialized results
7. Correctness and stability
8. Evidence and reproduction

The default `workload` view evaluates two independent questions:

- **Workload achievement:** completed throughput must reach at least 95% of its
  configured target. Issued samples and successful workload HTTP alone do not
  establish this result or SDK upload.
- **Report evidence validity:** completed usable workloads, recorded execution,
  matching targets, upload settlement, independent analytical baseline pairs and
  sufficient metric coverage. Default policies require three distinct rounds and
  at least 54 seconds per round for throughput, CPU and native PSS evidence.

A below-target workload can still have valid measurements. Missing required
observations remain inconclusive; optional unavailable metrics remain N/A. CPU,
memory, FPS, latency, disk, network and baseline deltas are descriptive values
for user judgment, without default automatic performance budgets. The legacy
`report_status.verdict` is separate from the workload view's conclusion. Explicit
`engineering`/`acceptance` scopes retain historical custom-policy views.

Read medians, min–max and valid counts for each recorded condition. Deltas are
computed within eligible baseline/SDK pairs before repeat aggregation; peak deltas
use each run's sampled peak. Android PSS and iOS footprint retain different
measurement definitions. Debug and preserved-storage results retain their
limitations even when report evidence is valid.

Network charts show application TX + RX and its matched difference, SDK
RUM/Log/Replay HTTP body bytes, and average/peak observed bandwidth. Primary
traffic covers measured-work start through upload-drain end, excluding warmup.
Body bytes exclude headers and TLS/TCP; application totals include other app
traffic. They are not an accounting equality or proof of backend ingestion.
Device-wide traffic, workload HTTP details and transport timelines remain in raw
artifacts/companion JSON. Partial counters are not filled with zero or promoted
to complete totals. Workload, upload and diagnostic errors remain separately
visible with their evidence sources.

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

If the directory is empty, no run artifacts are available at that path. A retained
directory may describe an incomplete or failed run; inspect its summary and boundary.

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
