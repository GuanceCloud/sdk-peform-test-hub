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
- A JDK compatible with the configured Gradle/Android Gradle Plugin versions
  (the app's Java source/target level is 8)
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

Use the repository-root [shared runner](../tools/perf/README.md) for automated
tests, including quick checks. Prepare the current APK on one explicitly selected
existing device. Run these commands from the repository root, after accounting
for any active test or pending uploads before updating the installation:

```bash
adb devices -l
DEVICE_SERIAL='<device-serial>'
TARGET=device

(cd android/ft-perf-test-app && ./gradlew --no-daemon --max-workers=2 '-Dorg.gradle.jvmargs=-Xmx1024m -XX:MaxMetaspaceSize=384m -Dfile.encoding=UTF-8' :perf-test-app:assembleDebug)
adb -s "$DEVICE_SERIAL" install -r android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

The debug APK is written to
`android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk`.
The examples below use a physical device (`TARGET=device`). For an existing
Android emulator, set `TARGET=simulator` and use its serial throughout the session.

## Quick Workflow Check

Run the smallest matched comparison through the shared runner: one Light baseline
and one SDK Light case on the selected device. After the setup above, run from
the repository root. Create the ignored `.env.android.local` from the root
[.env.example](../.env.example), fill in its runtime values, and export them in
the current shell:

```bash
set -a
source .env.android.local
set +a
RUN_DIR="perf-results/android/${TARGET}-light-no-replay-$(date +%Y%m%d-%H%M%S)"

python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --preflight \
  --profile android/configs/native-usage-stress-sqlite.json

python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light \
  --repetitions 1 --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

Preflight checks installed-host readiness without launching a test. The comparison
runs two sequential cases at 3 samples/s, with 10 seconds warmup and 60 seconds
measured work each. The runner observes upload settlement, collects each exact
run, links the same-load baseline, and generates `$RUN_DIR/compare/matrix_report.html`
with `$RUN_DIR/compare/matrix.json` and raw runs under `$RUN_DIR/compare/runs/<launch_id>/run/`.
One repetition checks the workflow; use the repeated flow below for performance
observations with medians and ranges. For a standalone functional check, use
[`--mode single`](#standalone-functional-checks) through the same entry point.

## Recommended End-To-End Flow

Use the same shared runner for repeated, rate-matched comparisons. Reuse the
selected device and APK from Quick Start. Run from the repository root:

```bash
set -a
source .env.android.local
set +a
RUN_DIR="perf-results/android/${TARGET}-both-no-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light medium \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

The runner collects each case automatically and writes a combined report.
For three configurations at the Light workload, add `--compare-replay`:

```sh
python3 tools/perf/run.py --platform android --framework native \
  --target device --device "$DEVICE_SERIAL" --mode compare --tiers light \
  --compare-replay --repetitions 3 --profile android/configs/native-browsing.json \
  --output "perf-results/android/device-light-replay-$(date +%Y%m%d-%H%M%S)/compare"
```

This executes baseline → Light Replay off → Light Replay on in each round,
for nine sequential cases. RUM, Log, Trace and the workload keep the selected
profile's settings; only Replay changes. Both SDK cases share that round's
baseline, and Replay on links to Replay off as its control. The combined HTML and
Word paths use those links for repeated differences; single-run invocation loops
do not create them automatically. Build/install the current APK to export the new
`replay_control_run_id` metadata. Queue settlement and retained-storage limitations
still apply. Use the same `matrix.json` with the report commands below.
Generate the HTML and Word views from the same manifest, from the repository root:

```bash
python3 tools/perf/generate_matrix_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/report" --lang zh \
  --acceptance-policy default --assessment-scope workload
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/report/android-analysis.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

The generated reports are written to:

```text
<RUN_DIR>/compare/matrix.json
<RUN_DIR>/compare/runs/<launch_id>/launch.json
<RUN_DIR>/compare/runs/<launch_id>/run/
<RUN_DIR>/report/matrix_report.html
<RUN_DIR>/report/matrix_summary.json
<RUN_DIR>/report/android-analysis.docx
<RUN_DIR>/report/android-analysis.analysis.json
```

This profile runs 12 sequential cases at 3/s and 50/s with SQLite. See the profile
details below. The runner owns case execution, baseline links, collection and
the combined report throughout the comparison.

## Host UI During Shared Runs

The host shows the selected case, phases, progress, errors and result identity.
Configure automated runs through CLI arguments, profiles and the selected runtime
environment. Saved UI settings do not affect shared-runner requests. Keep execution
under the host scheduler; use its collected artifacts and manifest for reports.

`History` lists device runs newest first, with single-run deletion and
`Clear deletable history` after confirmation. Cleanup removes only selected run
directories and their matching ZIP exports. Active tests/recovery disable cleanup;
pending uploads and unreadable or unverified run state remain protected with a
visible reason. SDK storage and persistent upload-boundary markers are retained.
Deletion runs off the UI thread and refreshes the history.

Shared-runner launches keep destructive Crash/ANR triggers disabled.

The native home screen groups single-run controls into a Light/Medium selector,
an SDK-enabled switch and one primary start action. Switching SDK off selects
a baseline at the chosen tier's rate. Current status and Workspace tools are
separate cards. Configuration groups connection, workload, modules, sampling,
storage/upload and advanced options, with Save/Cancel fixed at the bottom.
History provides per-run export and protected deletion actions. Workload,
configuration, history navigation and export controls are disabled during active
work or upload recovery; Stop and Home remain on the running screen. Restoring
default configuration requires confirmation and does not delete SDK storage.
Idle home has no empty image panel, while its continuously moving native marker
remains visible. Running/home navigation preserves the active browsing scene and
activity log; the running scene labels network-image loading. The marker is also
shown alongside scripted browsing images, independent of SDK/Replay switches.
These UI changes alter the host's rendered workload: compare only matching host
builds and retain the recorded build identity.

The home and running screens keep a native animated panel fixed below the
scrollable content, including scripted browsing runs. A 32 dp blue marker moves horizontally inside a 40 dp track
with a sinusoidal period of approximately 3.14 seconds, matching the iOS scene.
The scene updates on display frame callbacks while the activity is resumed and
stops in the background or on configuration/history screens. It runs identically
for baseline and SDK cases, including shared-runner launches, regardless of the Replay
switch. This supplies changing native view bounds for Replay capture; display
callbacks do not measure or guarantee recorded Replay frames. Actual recording
depends on SDK configuration and capture policy. Performance comparisons must
use matching host builds with this animation; older static-host runs have a
different UI workload.

## Shared Runner Automation

Run automated Android tests through the [shared entry point](../tools/perf/README.md).
It supports `--platform android --framework native` with the same single workload,
duration, warmup, rates, thread count and sampling percentage arguments as iOS.
Host `--mode compare` runs on one explicitly selected existing device. By default, each
repetition executes baseline at light load, SDK light, baseline at medium load,
and SDK medium, with a new App process for each case and the same installation
and SDK storage. The shared scheduler links each SDK case to its same-load
baseline and writes one `matrix_report.html`. It does not create virtual devices.
The in-app/intent multi-scenario `all`, `stress`, and `compare` paths remain blocked;
the host orchestrates separate `single` launches. Host `matrix` extends this
scheduler to configuration suites; network and fresh-install remain unsupported.
Physical-device repeated comparisons and the workload/evidence
report view were verified on 2026-10-07 with SDK `1.7.6-alpha08`, SQLite and real
compressed uploads, including three matched rounds at 3/s and 50/s. Both workload
achievement and report evidence validity passed. This coverage does not certify
every storage mode, functional suite or strict clean-storage performance acceptance.

Defaults are 60 seconds measured, 10 seconds warmup, 15 seconds cooldown, three
repetitions, 20/80 samples per second and two producer threads. Use
`--repetitions 1` for the first complete workflow check. Compare workload HTTP uses a
fixed localhost response exposed to the selected device through a temporary ADB
reverse mapping. SDK endpoints continue to come from the supplied environment.

### Configuration matrices

Use `--mode matrix --suite <name>` to run multiple SDK configurations on the
same explicitly selected existing device. Each variant and repetition gets a
Light baseline/SDK pair and a Medium baseline/SDK pair. Cases run sequentially
in fresh processes with retained SDK storage, using the existing upload policy
and cooldown. These are exploratory configuration comparisons; no cache deletion
or strict clean-storage acceptance is implied.

| Suite | Android variants | Cases per repetition |
| --- | --- | --- |
| `core` | The resolved profile, unchanged | 4 |
| `modules` | Log only; RUM + Trace; Log + RUM + Trace; all four including Replay | 16 |
| `sampling` | Log and Trace percentages at 0, 10, 50 and 100 | 16 |
| `storage` | Compression off/on; page sizes 5/10/50; sync sleep 0/100/500 ms; SQLite/file datastore | 40 |

Suite variants change only their listed settings; remaining CLI/profile values
are retained. The sampling suite does not vary Android's host-fixed RUM/Replay
sampling and is not equivalent to iOS sampling across all four SDK groups.
Do not combine `--suite sampling` with `--log-sample-rate` or
`--trace-sample-rate`; conflicting overrides fail before device access.
Android privacy, manual-flush and cache-limit suites are not implemented.
Scripted browsing profiles currently support single/compare only and are rejected
in matrix mode. `--tiers`, `--compare-replay` and fresh installation are unavailable
in native matrix mode; use the supported module variants to include Replay.

Generate a sampling plan from the repository root without ADB, an APK, endpoints,
or a running device:

```bash
python3 tools/perf/run.py --platform android --framework native --target device \
  --mode matrix --suite sampling --repetitions 3 --plan-only \
  --output perf-results/android/matrix-sampling-plan
```

This writes `matrix.json`, generated profiles and the parent `resolved-config.json`;
it prints the manifest path and produces no measurements or report. Execute with
an explicitly selected serial and a new output directory:

```bash
python3 tools/perf/run.py --platform android --framework native --target device \
  --device "$ANDROID_SERIAL" --mode matrix --suite sampling --repetitions 3 \
  --output perf-results/android/matrix-sampling-run
```

Source the selected runtime environment first as described by the shared runner.
An installed current test APK is required; optionally supply `--app <test.apk>`.
Use `--target simulator` for an existing Android emulator. Start with `--suite core`
and `--repetitions 1` when checking device readiness; a three-repeat sampling matrix
contains 48 cases. The planner does not launch, create or clone devices.

Plans and executions require separate output directories; an existing
`matrix.json` is never overwritten. Executing/resuming a saved plan is not
implemented. The manifest preserves variant, repetition, profile, case and
baseline identities. Each child launch records its generated resolved configuration
and sources; host-observed configuration must match the planned SDK/module settings.
Unknown SDK readback remains unknown. Failures stop later launches and preserve
raw evidence; a partial report is produced only for usable completed measurements.
Reports use the shared normalization, pairing and HTML/Word calculations, with
`matrix_report.html` and `matrix_summary.json` beside the original manifest.
Runner tests use synthetic artifacts; physical-device matrix acceptance is pending.

### Scripted browsing and mixed-input workloads

Use [native-browsing.json](configs/native-browsing.json) for the versioned
`android-native-browsing-v5` workload. This is a synthetic active-browsing reference,
not a measured production-user distribution. Native Android is implemented;
this profile cannot be applied to native iOS or Cocos.

Both tiers execute the same 60-second list/detail/list UI script, including eight
scroll operations, thirteen business actions, three page entries and reading pauses.
Light has 30 meaningful scheduled steps per cycle, producing 23 business logs
and 30 HTTP requests, one per step. Two of those requests download and display network PNG
images in real ImageViews. Light generates no synthetic errors. Medium defaults
to **50 mixed samples/s total across producers**: each sample prepares a 256-byte
log message, an Action or Error and one HTTP request. Browsing actions/logs/requests occupy
the corresponding mixed samples instead of adding another stream. Business and
synthetic Actions are counted separately; Medium does not increase UI cadence.
SDK module switches do not remove business HTTP or image work from either baseline.
Automatic user-action/view tracking is disabled for this workload because the
script explicitly emits those calls; automatic HTTP resource/Trace collection remains.

Light downloads 28 ordinary responses and two images per minute: 147,456
HTTP response-body bytes (144 KiB), excluding protocol overhead and SDK uploads.
Medium v5 replaces at most one synthetic Action per 100 samples with a manual
RUM Error, preserving business Actions. At 50 samples/s this is 2,970 Actions +
30 Errors/minute (13 business + 2,957 synthetic Actions). Synthetic Errors are
inputs, not failed samples or crashes. Log/HTTP counts and response bytes remain
unchanged. Historical v4 profiles retain their error-free mix.

Medium retains 3,000 total requests/minute, including two images; the browsing
requests are embedded in that total.

Ordinary workload HTTP responses have exactly 4,096 body bytes (4 KiB). The two network
images each have exactly 16,384 body bytes and remain 128x64 PNGs, using an
indexed color palette and a padding chunk; their actual decoded pixels vary by paired
run identity, phase, cycle and page. This prevents identical input images from
silently selecting a deduplication/cache case. It does not disable or certify the
SDK/server's caching implementation. Baseline and linked SDK runs use identical
paired image content; independent rounds and warmup/measured phases use different
content. Responses send `Cache-Control: no-store`; the app uses no HTTP cache.
`network-images.jsonl` records body and decoded ARGB-pixel SHA-256, uniqueness,
decoding and display status without URLs or pixels. A repeated body or pixel hash
within the run (including warmup) fails that image sample/budget instead of silently
accepting a cache-hit workload. Distinct hashes are preserved in fixture evidence. Network image
size is not the size of the SDK's encoded Replay asset. The workload explicitly
selects Replay `ImagePrivacy.MASK_NONE` for synthetic test images, retaining text
and touch privacy defaults; applied configuration records its public readback.
Image display alone does not prove Replay asset recording or upload.

The profile uses 60-second warmup, 180-second measurement, three repetitions,
two producer threads, SQLite storage, compression, all four SDK modules and
100% Log/Trace sampling; SDK debug logging is off. Compare produces 12 sequential
cases with rate-matched SDK-off baselines. Reuse one existing device, run with one
build/test worker, and record thermal conditions. Preserved storage and Debug
results retain their exploratory limitations; use a Release APK on a physical
device for representative observations. Upload settlement/preservation gates
remain in effect; do not delete retained SDK queues.

```sh
set -a
source .env.android.local
set +a
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light medium \
  --profile android/configs/native-browsing.json \
  --output "perf-results/android/${TARGET}-both-no-replay-$(date +%Y%m%d-%H%M%S)/compare"
```

Use a new output directory for each campaign. The Android adapter serves a bounded
loopback fixture (at most 16 connection workers, 5-second idle timeout) over ADB
reverse for single/compare browsing runs; it never
replaces SDK intake endpoints. `--medium-rate` preserves total-rate semantics.
For interactive inspection, a host `--mode single` run accepts `--keep-app-open`:
the completed scene stays visible after export and upload settlement. The temporary
workload fixture still stops when the host command finishes; another run requires
the host runner to provide a fresh fixture endpoint.
`--light-rate` is rejected: this script is not a flat-rate producer. The legacy
profile value `light_rate_per_second=1` selects the script and is not its target
throughput. A single SDK-off baseline selects Light with `--baseline-rate 1`, or
Medium with `--baseline-rate 50` (or the selected Medium rate). Durations must be
complete 60-second cycles; warmup is 0 or 60 seconds.

The scheduler skips expired slots rather than replaying them in a catch-up burst,
with a 250 ms maximum lateness cap and a tighter next-producer-slot deadline.
Exports include scheduling delay, skipped/backpressured work, completed samples
and per-operation planned/completed budgets. Reports use the lowest budget
completion ratio and duration-adjusted step throughput, so successful logs cannot
hide missing HTTP/image/UI work. Displayed-image counts and business/synthetic
Actions are separate from SDK generated/uploaded events. HTML and Word share
the same normalized calculations, budgets, medians, ranges and baseline checks.
Network image hashes remain in raw and companion JSON evidence. Historical
exports (including browsing v1/v2/v3) and the existing 20/80 and 3/50 mixed-input
profiles remain readable. Saved v1/v2/v3 browsing UI selections upgrade to v4; automated
requests for v1/v2/v3 are rejected instead of silently changing their workload. New
run definitions record `android-native-browsing-v5`, the distinct ordinary/image
response budgets and the v4 fixture identity, preventing pairing with earlier input revisions.

Implementation validation is offline build/unit/fixture/report validation;
physical-device execution, Replay asset uploads and thermal stability require
separate device evidence. This declaration is not performance acceptance.

### Usage/stress SQLite workload

Use the maintained [usage/stress SQLite profile](configs/native-usage-stress-sqlite.json)
for a lower-input Light reference and a sustained Medium stress comparison:

| Tier | Target samples/s across both producers | Nominal inputs in 60 measured seconds |
| --- | --- | --- |
| Light: normal-use reference | 3 | 180 Logs, 180 RUM Actions, 180 workload HTTP requests |
| Medium: sustained stress | 50 | 3,000 Logs, 3,000 RUM Actions, 3,000 workload HTTP requests |

These are synthetic active-use reference inputs, not a measured production usage
distribution. Each sample retains the existing mixed workload, including a manual
RUM error when its index is a multiple of 50. HTTP instrumentation can produce
RUM Resources and Trace data; Replay and other automatic SDK activity have their
own cadence. Samples/s therefore does not mean uploaded events/s. Lowering input
does not remove fixed SDK, Replay, animation or measurement costs.

This versioned profile selects SQLite (`enable_file_datastore=false`), compressed
real uploads, all four SDK modules, 100% Log/Trace sampling and SDK debug logging.
It keeps 60 measured seconds, 10 warmup seconds, 15 cooldown seconds and three
repetitions. Compare runs pair each tier with a baseline at that tier's rate;
a standalone baseline defaults to 3 samples/s under this profile. The shared
20/80 defaults and existing profiles remain available for historical reproduction.
Explicit CLI rates override this profile, so omit old `--light-rate 20` arguments.

Use [Recommended End-To-End Flow](#recommended-end-to-end-flow) with this profile,
the selected runtime environment, and one existing device with the current APK.

This executes 12 sequential cases. Report assessment checks target workload
achievement and evidence validity only; CPU, memory and other performance values
are left to user judgment. Debug builds and retained SDK storage keep their
recorded comparison limitations. Saved 20 samples/s results retain their original workload identity.

The pinned SDK queue adapter observes persistent records, Replay files, producer
queues, in-flight uploads and diagnostic loss signals. Three consecutive empty
observations allow the next process. Drain starts with 120 seconds, extends by
30 seconds on observed queue reduction or successful SDK uploads, even when a
producer barrier is temporarily busy, and stops by 300 seconds. A busy barrier
sample records the responsible thread pool but cannot prove an empty queue.
An exhausted deadline, unreadable queue or discarded data retains SDK storage
and prevents a complete-delivery verdict.
The pinned adapter resets the exhausted SDK retry budget at most once every
15 seconds during drain only, preserving failure counters and the configured
deadline. This diagnostic tail policy is recorded separately from measured work.
Queue settlement is not backend ingestion confirmation. Reports label retained
storage comparisons exploratory and keep measured metrics separate from drain.

`--mode recover-uploads --run-id <original-run-id>` reobserves the existing
uploader in the same process, without a measured workload or app replacement.
The host verifies run/build/SDK identity and original module/connection mode,
then appends recovery samples and a separate attempt record. It never clears the
queue or edits historical results. If the original process has exited, cold
recovery is blocked until queue compatibility can be proved. Comparison
checkpoint resume is also not implemented; after verified recovery, start a new
comparison output directory and rerun complete pairs.

From the repository root, with the matching local environment already loaded
and the original uploader still running in the same app process:

```bash
RECOVERY_RUN_ID='<original-run-id-from-launch.json>'
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" \
  --mode recover-uploads --run-id "$RECOVERY_RUN_ID" \
  --output "perf-results/android/recovery-$(date +%Y%m%d-%H%M%S)"
```

After verified recovery, start a new complete comparison through the repeated
workflow above. Use the selected target and serial throughout; comparison
checkpoint resume and cold recovery remain unsupported.

### Standalone functional checks

Run these commands from the repository root with the selected runtime environment
loaded and `TARGET`/`DEVICE_SERIAL` set. They use the shared runner's explicit
configuration, upload observation and automatic collection/report generation.
A single run has no automatically linked baseline. Usage/stress single runs use
`FT_PERF_HTTP_URL` when supplied, otherwise the default `https://example.com/`;
compare supplies the controlled workload fixture automatically.

Run one baseline case:

```bash
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode single --scenario baseline \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "perf-results/android/baseline-$(date +%Y%m%d-%H%M%S)"
```

Run one SDK Light case:

```bash
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode single --scenario sdk_light \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "perf-results/android/sdk-light-$(date +%Y%m%d-%H%M%S)"
```

Run only compatibility cases:

```bash
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compatibility \
  --profile android/configs/native-usage-stress-sqlite.json \
  --output "perf-results/android/compatibility-$(date +%Y%m%d-%H%M%S)"
```

The adapter records the exact collected run and report paths in `launch.json`
and prints them. Single reports are under `<output>/<launch_id>/run/report.html`.
Compatibility is a separate functional run; compare does not execute its cases.

### Upload completion and retained evidence

An SDK run retains SDK storage after workload completion and observes the queue
boundary described above. A settled boundary permits the next exploratory process;
it does not certify clean storage or backend ingestion. If upload remains pending,
the uploader/storage stay available and `summary.json` preserves that status and
partial traffic. The shared CLI collects available evidence, records `upload_pending`
in `launch.json` and exits nonzero for an unsettled single run. Existing boundary
markers must be resolved through supported observation/recovery, never manual
deletion. Unmarked SDK caches are not certified clean by a fresh process.
Shared reports retain explicitly completed workloads with pending delivery as
exploratory observations; incomplete or failed workloads remain excluded.
Delivery status and strict acceptance remain separate from workload completion.

## Run Results

Each run creates a `run_id`. The device-side directory is:

```text
/sdcard/Android/data/com.ft.perftest/files/ft-perf/<run_id>/
```

Typical artifacts:

| File | Description |
| --- | --- |
| `run.json` | Device, environment, SDK version, app version, and test configuration |
| `sdk_applied_config.json` | SDK-on runs only: sanitized public initialization API arguments and module initialization results; no SDK internal readback or delivery confirmation |
| `compatibility.jsonl` | Per-case compatibility results |
| `stress.jsonl` | Stress scenario events and samples |
| `resource_samples.jsonl` | Periodic CPU, memory, disk, network, thread, and FD samples |
| `resource_summary.json` | Resource summary and scenario breakdown; linked baseline differences are validated by host reports |
| `sdk-inner.log` | SDK internal log |
| `sdk_diagnostics.json` | Run identity, diagnostics version, final SDK transport counters, collection/export errors |
| `sdk-diagnostics/summary.json`, `sdk-diagnostics/events.jsonl` | Original stopped diagnostic session and bounded per-attempt evidence |
| `summary.json` | Run summary |
| `report.html` | HTML report generated by the host script |

SDK internal debug logging is enabled in the default and usage/stress SQLite
profiles; the browsing profile explicitly disables it. Before SDK installation,
the host registers
`LogUtils.registerInnerLogCacheToFile(store.innerLogFile())`; the file is saved at
`Android/data/com.ft.perftest/files/ft-perf/<run_id>/sdk-inner.log` and included when
the shared runner collects the run. SDK-off baselines do not initialize the SDK,
so they do not produce SDK upload logs. An explicit profile value of `false`
disables debug logging. Record and match this setting when comparing runs: logging and file I/O
contribute to measured overhead.

The app already applies the pinned `ft-plugin` dependency from the root Gradle
build. Its `FTExt.openAutoTrack` setting is explicitly enabled. Plugin
instrumentation is applied at build time; runtime RUM/Trace collection follows
the selected module settings. New runs record the build-time plugin version from
the same Gradle version map in `run.json` so HTML and Word reports can display it.
Older runs with an empty `plugin_version` retain `N/A` because their build-time
plugin version was not recorded in the run artifact.

## Reports

The shared runner generates single-run HTML and comparison HTML automatically.
Use the repository-root shared generators for additional views of its collected
results. For repeated comparisons, retain the same `matrix.json`, language,
acceptance policy and assessment scope for HTML and Word, as shown in
[Recommended End-To-End Flow](#recommended-end-to-end-flow).

### SDK transport traffic

The host enables `ft-diagnostics` and `ft-diagnostics-api` `0.1.0-alpha01`, with
`ft-sdk` `1.7.6-alpha08` and Replay `0.1.9-alpha06`. `SdkTrafficMonitor` starts on
the runner thread before SDK initialization, remains active for the run, and
stops/exports before run completion. Stop and failure paths also close the
collector. It does not flush, delete, or acknowledge SDK business data. Diagnostic
storage uses the private `ft-diagnostics/perf-main` directory with the collector's
default retention; exported run evidence is outside that retention policy.

`stress.jsonl` completion records include `sdk_traffic_window` snapshots for each
warmup/measured/drain phase. Monotonic snapshot timestamps define each traffic window;
the entire body count is attributed when a transport attempt completes, including
attempts begun earlier. Whole-session totals include setup and finalization and
remain separate from phase windows in companion JSON. The native upload adapter
waits for the versioned queue-settlement boundary; stopping Diagnostics drains
only its own writer queue and is not that boundary.

Shared HTML and Word reports use `tools/perf/sdk_traffic.py`
for the same Log, RUM, Replay and other channel totals, window-average B/s,
completed attempts, valid byte sample counts, and availability reasons. The
shared `report_summary.json` stores this as `sdk_traffic`. A channel with no byte
observation is N/A, not an inferred zero;
explicit observed zero-byte bodies remain zero. If any completed attempt lacks
bytes for a direction, that direction's total/rate is N/A and the model preserves
the partial observed sum. In-flight attempts, omitted detail records and collector
errors remain visible; incomplete windows cannot establish complete traffic.

Current shared reports show one combined traffic chart: total application TX +
RX, its eligible matched baseline difference, and SDK RUM/Log/Replay HTTP body
bytes. SDK channel bars apply only to SDK-enabled cases. The accompanying
bandwidth chart shows observed application mean and sampled peak rates. Primary
traffic/bandwidth spans measured-work start through upload-drain end, excluding
warmup; complete phase boundaries and counter coverage are required. Older
measured-only exports retain their explicit scope. Missing application evidence
cannot be replaced by workload HTTP or device-interface counters.

Application traffic uses recorded Android UID counters. UID traffic and SDK
HTTP body bytes have different scopes and are not an accounting equality.
Repetition bars use medians of per-run duration-weighted means and sampled peaks;
paired differences are calculated before aggregation. Keep repetitions, build
conditions and different baseline rates distinct. Network timelines, phase/direction
and channel tables, workload HTTP details and proxy diagnostics remain in raw
artifacts and companion JSON.

Shared normalization preserves the observed subtotal when bytes are missing,
labels it partial, and leaves the complete total unavailable. Overview values
use a lower-bound marker and scenario labels use an asterisk for partial data.
Missing components are never filled with zeros. An entirely unobserved window
remains N/A; explicit zero-byte observations remain zero. An incomplete lifecycle
counter remains a partial subtotal without a complete total or paired delta. HTML and Word share
these aggregate values and completeness status. No instantaneous bandwidth peaks
or independently isolated overhead are inferred.

These are caller-process SDK HTTP body bytes, separate from workload HTTP,
Android UID traffic and device traffic. OkHttp counts encoded bodies;
HttpURLConnection counts application-visible streams. Inspect each attempt's
`byte_source` and `byte_availability` in the raw export. Headers, TLS/TCP overhead,
radio traffic and unobservable partial writes are excluded. The averages are not
instantaneous bandwidth peaks or proof of server ingestion. Cached data can be
included; comparisons remain exploratory and include diagnostic collector cost.

Coverage: the shared Android runner uses `tools/perf/generate_report.py` for
single-run HTML. `tools/perf/generate_matrix_report.py` and
`tools/perf/generate_word_report.py` consume the shared normalized model for
recorded comparisons and Word views. Diagnostic traffic detail remains in
companion JSON. The host exports raw results and has no Android in-app HTML
renderer. Historical exports remain readable with their recorded measurement
and presentation limitations; they are not current workflow acceptance evidence.

Verification: `python3 -m unittest discover -s tools/perf -p 'test_sdk_traffic.py'`
checks phase subtraction, missing/partial/reset counters, open uploads and
HTML/Word parity in both languages using synthetic data. Device smoke and build
checks establish integration only, not physical-device performance acceptance.

### Single-run Word view

Use the exact raw run path recorded in its `launch.json`, from the repository
root. Keep a new ignored report directory for the generated DOCX and its analysis:

```bash
SINGLE_RUN_DIR='<absolute-collected-run-path-from-launch.json>'
REPORT_DIR="perf-results/android/single-report-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/generate_word_report.py "$SINGLE_RUN_DIR" \
  --output "$REPORT_DIR/android-single.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

Word requires the optional dependencies in `tools/perf/requirements-word.txt`.
The companion `.analysis.json` preserves source identities, missing evidence and
limitations. A standalone run cannot establish paired SDK overhead. Report
commands return nonzero when no completed workload has usable measurements.
The automatically collected `resource_samples.jsonl`, `frame_samples.jsonl`, SDK
diagnostics and phase records supply current observations; their provenance and
coverage are described below.

## Development Notes

- The Android Gradle project root is `android/ft-perf-test-app`, not the
  repository root.
- The app module is `:perf-test-app`; the package name is `com.ft.perftest`.
- SDK versions are centralized in `ext.sdkVersions` inside
  `android/ft-perf-test-app/build.gradle`.
- Keep structured output fields backward-compatible when adding test dimensions.
- Update shared normalization in `tools/perf/` and its HTML/Word consumers when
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

Shared runs use `--warmup-seconds` or `workload.warmup_seconds` (default 10);
saved UI settings do not override the resolved CLI/profile configuration.

Shared requirements: [Result and measurement contract](../docs/standards/performance-project-standard.md#5-result-and-measurement-contract).

### Parallel load scheduling

Shared defaults and the maintained native profiles use two producer threads.
`--threads` overrides `workload.thread_count`; `--light-rate` and `--medium-rate`
set separate total rates across those producers. Equal tier rates define a
fixed-load comparison, not a ramp from light to medium.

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

### Compressed-upload fix and legacy workaround

The previous `ft-sdk 1.7.6-alpha07` diagnostic network interceptor flushes a sink
that the compressed request body has already closed. Live inspection observed
`IllegalStateException` in `okio.RealBufferedSink.flush` and SDK response code
11000 instead of a transport response. Repeated flushes cannot repair that request.

The host now pins `ft-sdk 1.7.6-alpha08`, which includes the sink-lifecycle fix.
Select `--profile android/configs/native-default.json` through the shared runner
when checking the default compressed configuration. A dependency update or successful build does not establish device
upload settlement or backend ingestion; retain the new run's diagnostic evidence.

`android/configs/native-uncompressed.json` remains available for explicit
uncompressed diagnostic comparisons; all other defaults match `native-default.json`.
Reports retain the requested/applied setting and display a visible
uncompressed-configuration limitation. This changes the measurement conditions and
is no longer the default workaround for the pinned SDK.

### Previous-upload launch policy

Host commands accept `--pending-upload-policy wait|fail|force` (default `wait`).
Wait recovers the retained uploader before launching; force requires a completed
workload and closed producers, preserves disk caches, and labels the next run as
possibly affected by carryover. Active measured work cannot be forced. Rebuild the
APK for the native boundary check and new `upload_pending` completion status.
See the [shared policy and limitations](../tools/perf/README.md#starting-after-unfinished-uploads).

### Aligned native observations

`resource_samples.jsonl` adds process RSS (`memory_resident_bytes`) from
`/proc/self/status` VmRSS. This inexpensive kernel counter is approximate and
includes shared resident mappings. Existing PSS, Private Dirty and Java/native
heap metrics remain distinct; the default report checks their evidence rather
than imposing resource-value budgets. RSS read
failures remain null with provenance.

SDK database occupancy (`disk_sdk_database_bytes`) reads logical file sizes for
the pinned SDK's `FTDBConfig.DATABASE_NAME` plus WAL, SHM and journal. It neither
opens the SDK database nor changes its records. Replay files, FileDataStore
payload files, unrelated databases and memory queues are excluded. A readable
parent establishes zero for absent files; inaccessible metadata remains null.
These are non-atomic file observations, not storage I/O or total SDK cache size.

SDK event-cache occupancy (`disk_sdk_event_cache_bytes`) adds logical sizes of the
pinned SDK's `files/ft_data_store` tree and the SQLite component above. The
FileDataStore tree includes upload-ready records, RUM view/action aggregates,
historical state, lock/size/migration metadata and temporary store files. The
read-only `FTFileStorePaths(File).getRootDir()` resolves the SDK-owned root without
initializing a store or creating directories. `disk_sdk_file_datastore_bytes` and
`sdk_event_cache_files` retain the component sizes and storage types. Both storage
locations count retained history even when the configured active backend differs;
this is occupancy, not pending record count, cumulative writes or new allocation.
Replay storage, host run outputs and in-memory queues are excluded. Scans reject
symbolic paths and unreadable entries and stop at 20,000 entries or 100 ms;
incomplete scans produce null with a reason, never a partial total labeled complete.
Files concurrently unlinked by the uploader count as absent only when a fresh,
readable parent listing confirms removal; `confirmed_absent_entries` records this.
Unreadable parents and dangling symbolic links still make the total unavailable.
Measurements are non-atomic and the scan duration is recorded. Historical exports
without cache observations remain N/A rather than copying their SQLite-only value.

`frame_samples.jsonl` records foreground Choreographer callback intervals, display
refresh evidence and a 25 ms slow-interval threshold. FPS uses the summed valid
foreground callback intervals, matching the iOS CADisplayLink definition. Phase
and foreground transitions reset the previous callback. Shared report calculation
supplies FPS, nearest-rank P95/P99 and slow-frame ratio. Choreographer follows
actual display cadence; iOS requests 60 callbacks/s. These are callback
observations, not presented frames or Replay recording FPS.

Workload OkHttp clients attach `WorkloadHTTPMetrics`; independent SDK upload
clients are excluded. Completed exchanges, including redirects, record encoded
request/response body bytes before transparent gzip decoding. Body rates use
`network_workload_{rx,tx}_body_bytes_per_sec` and their combined counterpart.
Header byte counts are unavailable, so header-plus-body fields remain null.
Calls retain their originating scenario/phase. Rates count completed metric
receipts; pending calls are recorded separately and their bytes are excluded.
Missing or failed completion observations invalidate the corresponding interval. True no-body/no-transfer observations
remain zero. These are diagnostic companion-model fields rather than wire bytes
or additional primary network charts.

Application traffic remains UID-scoped, covering same-UID processes. Measured
and measured-plus-drain windows follow the shared report adapter; warmup is
excluded. Counter resets invalidate rates. Device counters remain separate
environment evidence and never substitute for unavailable application traffic.

Compatibility mode adds common public Log, RUM view/action/resource/error, Trace
header and Replay module probes with contract version 1. Disabled APIs skip;
exceptions fail; enabled Trace requires a nonempty header map. The resource API
probe uses synthetic content without a network request; automatic HTTP/resource
and WebView cases remain separate. Module presence and API return do not imply
recording or ingestion. The shared report core records common probe identities,
pass criteria, evidence scope and independent unknown delivery status.

The pinned SDK's resource-listener middleware does not forward `callFailed`.
The host uses a stateless Call-keyed observer and explicit Callback/execute
completion boundaries. This prevents failure observations remaining permanently
in flight and avoids listener aliasing across concurrent calls, without changing
SDK code or counting a completion twice.
