# Android SDK Performance Test Operation Guide

Use the repository-root `tools/perf/run.py` entry point for Android native tests.
The runner resolves configuration, validates the selected target, schedules cases,
observes upload settlement, collects exact run artifacts and generates reports.
All commands in this guide run from the repository root unless a build command
explicitly enters the Gradle project in a subshell.

Start with the [Android guide](../../android/README.md) for workload details and
current verification status. The [shared runner guide](../../tools/perf/README.md)
defines common arguments and runtime environment variables. The
[performance standard](../standards/performance-project-standard.md) defines
measurement, comparison and report requirements.

## 1. Prepare The Environment

### Tools And One Existing Device

Prepare Android SDK, `adb`, Python 3 and a JDK compatible with this project's
Gradle/Android Gradle Plugin versions. The app's Java source/target level is 8.
SDK artifacts come from Maven; the TBS WebView JAR is checked into
`android/ft-perf-test-app/perf-test-app/libs/`. A local Android SDK source checkout
is not required.

```bash
cd "/path/to/ft-sdk-perform-test-hub"
adb devices -l
DEVICE_SERIAL='<device-serial>'
TARGET=device
```

Replace the repository path and serial. Use `TARGET=simulator` for an existing
Android emulator. Use the same target and device throughout the session, execute
cases sequentially, and reuse the existing installation. Check host CPU load,
available memory and disk before building; use the bounded build below. Do not
start additional emulators or duplicate build/test processes for this workflow.

### Runtime Environment

If `.env.android.local` does not exist, copy the root `.env.example` to that
ignored path. Edit the copy with your runtime values before loading it; preserve
an existing local file. Select Dataway plus client token, or Datakit, and set the
RUM app ID. These values belong in the runtime environment, separate from the
credential-free workload profile.

```bash
set -a
source .env.android.local
set +a
```

No runner discovers environment files automatically. Export assignments in the
same shell used for testing. Do not commit or print private connection values.
Compare provides its controlled workload HTTP fixture automatically. Usage/stress
single runs and compatibility use `FT_PERF_HTTP_URL` when supplied, otherwise
`https://example.com/`; compatibility requires reachable configured endpoints.

## 2. Build, Install And Check Readiness

Build the current debug host with two Gradle workers and bounded JVM memory:

```bash
(cd android/ft-perf-test-app && ./gradlew --no-daemon --max-workers=2 '-Dorg.gradle.jvmargs=-Xmx1024m -XX:MaxMetaspaceSize=384m -Dfile.encoding=UTF-8' :perf-test-app:assembleDebug)
```

The debug APK is
`android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk`.
After accounting for previous active tests and pending uploads, update the idle
installation on the selected device:

```bash
adb -s "$DEVICE_SERIAL" install -r android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --preflight \
  --profile android/configs/native-usage-stress-sqlite.json
```

Preflight checks configuration, ADB connection, target kind, boot completion,
installed `com.ft.perftest` and its launch activity. It does not launch a test,
create results, install an APK, verify upload endpoints or establish that the APK
matches current source. Do not combine `--preflight` with `--app` or recovery.
For a runner-managed update, an executed run may instead accept `--app <built.apk>`;
the adapter checks previous work before installation. Neither path authorizes
uninstalling or clearing retained SDK storage.

For a release build, use the same bounded Gradle command with
`:perf-test-app:assembleRelease`, install the intended release artifact on the
idle device and repeat preflight. Record its build identity. Debug results remain
workflow/exploratory observations with their build limitation.

## 3. Quick Workflow Check

Run the smallest matched comparison on the selected device:

```bash
RUN_DIR="perf-results/android/quick-compare-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light \
  --repetitions 1 --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

This executes baseline at 3 samples/s, then SDK Light at 3 samples/s. Each case
has 10 seconds warmup and 60 seconds measured work; the SDK case uses SQLite,
compression, all four modules and 100% Log/Trace sampling. The runner observes
upload settlement, exports both cases and records their baseline link. Its HTML
is `$RUN_DIR/compare/matrix_report.html`, with `matrix.json` and companion evidence.
A single repetition checks the workflow; it cannot meet the default three-round
report evidence requirement.

## 4. Repeated Performance Comparison

Choose a new result directory for each campaign:

```bash
RUN_DIR="perf-results/android/usage-stress-sqlite-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light medium \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

The profile selects three repetitions, two producer threads, 10 seconds warmup,
60 measured seconds and 15 seconds cooldown. Each repetition runs:

| Order | Case | Total samples/s | Baseline |
| --- | --- | --- | --- |
| 1 | SDK-off baseline, Light load | 3 | Reference for case 2 |
| 2 | SDK Light | 3 | Case 1 |
| 3 | SDK-off baseline, Medium load | 50 | Reference for case 4 |
| 4 | SDK Medium | 50 | Case 3 |

All 12 cases run sequentially on one installation and device, with a fresh process
for each case and SDK storage retained. Light and Medium are synthetic workload
levels, not a measured production-user distribution or independent SDK modules.
Use `--tiers light` for six cases across three repetitions. Use the versioned
[browsing profile](../../android/README.md#scripted-browsing-and-mixed-input-workloads)
through the same entry point when evaluating scripted browsing; its Light rate
and cycle constraints differ from this mixed-input profile.

The runner supplies a fixed HTTP fixture through temporary ADB reverse forwarding,
cleans up that fixture after the command, and collects raw cases automatically.
It preserves failed attempts in the manifest. CLI overrides take precedence over
profile values; omit historical 20/80 overrides when selecting the 3/50 preset.
Saved app UI configuration does not affect shared-runner requests.

## 5. Standalone And Compatibility Checks

### One Performance Case

For a standalone functional SDK Light check:

```bash
SINGLE_DIR="perf-results/android/single-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode single --scenario sdk_light \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "$SINGLE_DIR"
```

Use `--scenario baseline` or `--scenario sdk_medium` for one of those workloads.
Single mode collects and generates HTML automatically; it has no automatically
linked baseline. It cannot replace a matched comparison campaign.

### Compatibility Only

```bash
COMPAT_DIR="perf-results/android/compatibility-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compatibility \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "$COMPAT_DIR"
```

Compatibility covers SDK initialization, Log, RUM View/Action/Resource/Error,
Trace header injection, Replay module presence, system/TBS/DC WebView and device
snapshots. Destructive Crash/ANR triggers remain disabled. The mode does not
establish performance acceptance and is not included automatically in compare.

## 6. Workload Completion And Pending Uploads

Mixed-input samples combine a Log, a RUM Action and workload HTTP; periodic RUM
errors and automatic SDK activity are separate. Rates are totals across producers,
not uploaded events/s. Sample, SDK call-fragment and HTTP timings have different
scopes. Keep target, attempted, completed, failed, not-started, capacity-rejected
and in-flight counts distinct.

After producers close, drain starts with a 120-second soft window, extends by
30 seconds on observed progress, and stops by 300 seconds. Three readable empty
observations without rejected/discarded data permit the next process. A timeout
or unverified boundary preserves SDK storage and blocks normal continuation.
Queue settlement does not establish backend ingestion or clean disk caches.

The default previous-upload policy is `wait`; the runner attempts supported
observation before a new workload. An unsettled single run retains its collected
evidence, records `upload_pending` in `launch.json` and exits nonzero. Inspect the
recorded reason rather than starting another test or deleting queues/markers.

When the original uploader remains alive, use the same target, device and matching
runtime environment to observe it without a measured workload:

```bash
RECOVERY_RUN_ID='<original-run-id-from-launch.json>'
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" \
  --mode recover-uploads --run-id "$RECOVERY_RUN_ID" \
  --output "perf-results/android/recovery-$(date +%Y%m%d-%H%M%S)"
```

Recovery appends a separate attempt without rewriting historical raw results.
If the original process has exited, cold recovery is unsupported. Comparison
checkpoint resume is also unsupported. After verified recovery, start a new
complete comparison in a new output directory. See the
[previous-upload policy](../../tools/perf/README.md#starting-after-unfinished-uploads)
for explicit `fail`/`force` semantics and retained carryover limitations.

## 7. Collected Results

For a comparison campaign, the runner writes:

```text
<RUN_DIR>/compare/matrix.json
<RUN_DIR>/compare/matrix_report.html
<RUN_DIR>/compare/matrix_summary.json
<RUN_DIR>/compare/resolved_acceptance_profile.json
<RUN_DIR>/compare/runs/<launch_id>/launch.json
<RUN_DIR>/compare/runs/<launch_id>/resolved-config.json
<RUN_DIR>/compare/runs/<launch_id>/run/
```

For single/compatibility, `launch.json`, `resolved-config.json` and `run/` are under
`<output>/<launch_id>/`. Use the exact `run_dir` and `report` paths recorded and
printed by the adapter. Device raw results remain at
`/sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id>/`.

| Raw file | Evidence |
| --- | --- |
| `run.json` | Device, build, SDK, scenario and applied workload identity |
| `sdk_applied_config.json` | Sanitized SDK-on initialization API arguments and results |
| `stress.jsonl`, `compatibility.jsonl` | Scenario/phase events or per-case functional results |
| `resource_samples.jsonl`, `resource_summary.json` | Process resource observations and their summaries |
| `frame_samples.jsonl` | Foreground frame-callback intervals |
| `upload_boundary.json`, `upload-drain.jsonl` | Continuation boundary and queue observations |
| `sdk_diagnostics.json`, `sdk-diagnostics/` | SDK monitoring envelope and original collector exports |
| `sdk-inner.log` | SDK internal log when enabled by the profile |
| `summary.json` | Workload, delivery and completion evidence |
| `report.html`, `report_summary.json` | Shared single-run HTML and normalized report data |

Run output belongs in ignored `perf-results/`. Preserve raw data and recorded case
links. A current report is generated only when usable completed workload evidence
exists; a blocked-before-launch directory may contain only its request manifest.

## 8. Generate Shared Report Views

Compare already generates HTML. Generate additional HTML/Word views from the same
recorded manifest, keeping `RUN_DIR` from the chosen comparison:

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
`tools/perf/requirements-word.txt`. Use the same language, acceptance policy and
assessment scope across formats; both consume the same shared calculations.
To attach separately collected compatibility evidence, supply its exact raw
`run_dir` with `--compatibility-run` to both generators. Compatibility evidence
does not enter performance repetitions or baseline deltas.

For a single-run Word view, use its exact raw path from `launch.json`:

```bash
SINGLE_RUN_DIR='<absolute-collected-run-path-from-launch.json>'
REPORT_DIR="perf-results/android/single-report-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/generate_word_report.py "$SINGLE_RUN_DIR" \
  --output "$REPORT_DIR/android-single.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

Missing or partial observations stay explicit. Completed workloads with pending
delivery may contribute exploratory observations; strict acceptance remains
separate. Standalone runs without linked baselines cannot establish paired SDK
costs. Report commands return nonzero when no completed workload has usable data.

## 9. Reading The Report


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

## 10. Troubleshooting And Supported Scope

| Condition | Action through the current workflow |
| --- | --- |
| Device unavailable, unauthorized or offline | Resolve connectivity for the selected serial, then rerun the same shared preflight. |
| Test APK missing or outdated | Build current source, update the idle selected installation, then rerun preflight. |
| Gradle/dependency download failure | Check access to configured repositories and local proxy settings before retrying the bounded build. |
| Profile or argument rejected | Correct the CLI/profile; shared validation rejects unsupported requests before device operations. |
| Upload pending or boundary unreadable | Retain evidence and storage; use supported same-process recovery when available. |
| Report missing | Read `launch.json` and `matrix.json` for blocked, incomplete, failed-export or report-generation status; use exact recorded paths. |
| Metric unavailable | Inspect its recorded collector source, coverage and reason; do not substitute device-wide observations or zeros. |
| Compatibility `unsupported` or `skipped` | Review the per-case reason; missing dependencies and disabled destructive probes are not equivalent to a failed supported capability. |

Current Android native operations are single, compare, compatibility, read-only
preflight and same-process upload recovery through `tools/perf/run.py`. Matrix
execution, network mode, fresh-install, cold recovery and comparison checkpoint
resume are unsupported. In-app multi-scenario execution is blocked. The shared
runner remains the test entry point for all workflows described here.

Physical Android comparisons were verified on 2026-10-07 with SDK
`1.7.6-alpha08`, SQLite and compressed real uploads, including three matched
rounds at 3/s and 50/s. Workload/evidence assessments passed for those runs.
That coverage does not certify every profile, functional suite, release build or
strict cache isolation. Debug and preserved-storage measurements retain their
recorded limitations.
