# Cocos performance test host

The Creator 3.8.8 project is implemented using **both** official npm packages,
`@cloudcare/cocos-sdk` and `@cloudcare/cocos-session-replay`, pinned to
`0.1.0-alpha.7`. Initial iOS Release and Android Debug native builds passed.
Physical-device measurements have not run: the iOS acceptance gate remains pending.

## Shared contract adoption

Use the shared runner with `--framework cocos` and an operating-system
`--platform ios|android`. Version 2 examples are
[runner-ios.json](configs/runner-ios.json) and
[runner-android.json](configs/runner-android.json). SDK/engine settings belong
under `extensions.cocos`; common workload and sampling fields stay outside that
namespace. [Capabilities](configs/capabilities.json),
[parameter mappings](configs/parameter-mappings.json), and the
[adoption record](../docs/adoption/ios-cocos-standard-adoption.md) distinguish implemented
interfaces from pending native acceptance.

```sh
# Plan without a device, app or acceptance gate.
python3 tools/perf/run.py --platform android --framework cocos --target device \
  --profile cocos/configs/runner-android.json --mode matrix --suite full \
  --plan-only --repetitions 1 --output perf-results/cocos/full-plan

# Execute only after the iOS gate is verified and runtime variables are supplied.
python3 tools/perf/run.py --platform android --framework cocos --target device \
  --device "$ANDROID_SERIAL" --app /path/to/integrated.apk \
  --ios-gate /path/to/verified-ios-gate.json --mode compare --repetitions 1
```

Single/compare execution supports physical iOS and Android targets, plus Android
emulators with `--target simulator`. iOS simulator transport, compatibility,
network and automatic matrix execution are unavailable and rejected before
device operations. Planning does not bypass the gate for later execution.
The direct `cocos/tools/run.py` shortcut retains its physical-device default and
legacy `--full-comparison` alias; use canonical `--mode compare` in new commands.

CLI > selected profile > shared/project defaults. `--threads` means actual
producer threads and must be **1**. Logical lanes and capacity remain
`extensions.cocos.workload.producer_count` / `max_inflight_samples`; they do not
change that thread count. Common sampling is an integer percentage (0–100),
explicitly converted to Cocos SDK fractions (0–1). Unknown fields, private
connection fields, unsupported scenes and conflicting common options fail before
installation. Partial v2 and legacy standalone v1 profiles are supported; the
native bridge still receives v1. Existing raw `platform: cocos` artifacts are
preserved and are not silently relabeled as OS-native runs.

`resolved-config.json` accompanies each plan or execution, with input sources
and an unknown `applied_config`; requested settings are not verified application.
Shared results default to `perf-results/cocos/<invocation>/`; the direct legacy
shortcut retains `perf-results/cocos-runs/`. Existing result locations
and manual plan/stage/register commands remain readable.

## Configuration

- [Standalone profile](configs/standalone-default.json)
- [Replay presets](configs/replay-presets.json)
- [iOS acceptance workflow](../ios/README.md#ios-acceptance-gate)
- [Shared configuration and report requirements](../docs/standards/performance-project-standard.md)

| Control | Values | Applied to |
| --- | --- | --- |
| Game FPS | 30 / 60 / 90 / 120 | `game.frameRate`; actual FPS measured separately |
| Game quality | low / medium / high | Scene particles and available render scale |
| Replay FPS | 1 / 2 / 3 / 5 | SDK `captureFps` |
| Image quality | low / medium / high | SDK V2 image policy and explicit limits |
| Scenario | baseline / sdk_light / sdk_medium | SDK-off / light / medium workload |
| Replay | on / off | Whether the recorder is initialized |

Image quality switches replace both limits: low = 480px / 20KiB, medium = 720px /
40KiB, high = 960px / 80KiB. These are test presets, not measured recommendations.
Game quality and Replay quality are independent.

Edit workload/module settings in a copy of `configs/standalone-default.json` and
import it as `ft-perf/next-case.json`. The bundled default remains in
`creator3/assets/resources/perf-profile.json`; tests detect default profile drift.
Private connection fields are supplied at runtime, excluded from metadata,
and hidden before recorder startup until shutdown. Use synthetic data and a
controlled HTTP fixture with a stable workload identity.

`static_ui`, `moving_2d` and `node_churn` are implemented. Actual particle counts and render
settings are recorded; unsupported 2D shadows/postprocessing are identified.
`battle_3d`, Creator 2.4, Hybrid tuning and automatic fresh-install matrix execution remain
extensions. Native lifecycle, recording and export behavior require device checks.

## Plan and import a matrix

The planner can run before G1 because it only writes configurations. Each variant
has three cases per repetition: SDK off, SDK without Replay, SDK with Replay.
SDK cases link to their same-rate SDK-off baseline; Replay cases also identify
their no-Replay control. Nothing launches automatically.

```sh
python3 cocos/tools/plan_matrix.py plan --suite core --output perf-results/cocos-core-plan
python3 cocos/tools/plan_matrix.py plan --suite replay --output perf-results/cocos-replay-plan
python3 cocos/tools/plan_matrix.py plan --suite engine --output perf-results/cocos-engine-plan
```

Use `full` to combine every suite in one plan. Unlike the individual suites,
`full` defaults to both light and medium workload tiers, so Android and iOS each
need only one command:

```sh
python3 cocos/tools/plan_matrix.py plan --suite full --platforms android \
  --output perf-results/cocos-android-full
python3 cocos/tools/plan_matrix.py plan --suite full --platforms ios \
  --output perf-results/cocos-ios-full
```

Each single-platform full plan contains 666 pending cases with the default three
repetitions. Passing `--tiers light` explicitly narrows a full plan when a smaller
preparation run is needed. These two commands only create immutable plans. The
native commands below run a separate current-profile full comparison; they do
not consume this 666-case plan or provide automatic fresh-install matrix execution.

Individual suites default to both native platforms, light workload and three repetitions.
Core produces 18 cases. Replay scans 4 capture FPS values × 3 image presets
(216 cases including the SDK-off reference for each variant). Engine scans
30/60 game FPS × 3 game quality presets (108 cases). `extended` explicitly adds
90/120 FPS on static/moving 2D scenes. `--platforms ios` selects one platform;
`--tiers light medium` opts into medium load. Profile workload values and
`--repetitions` determine rate, duration and repetitions; fewer than three repeats
are preparation/functional checks, not accepted performance evidence.

Each command prints a manifest path, case count and estimated serial duration.
The estimate includes warmup, measurement, three-second drain and between-case
cooldown; it excludes installation/export, manual interaction and thermal recovery.
Plans remain `configuration_only`, with all cases pending. Large suites should
only be executed after the core results are reviewed. Unsupported `battle_3d`
profiles are rejected rather than silently replaced by 2D.

Select a case from the generated `matrix.json` and stage its immutable profile:

```sh
python3 cocos/tools/plan_matrix.py stage \
  --matrix perf-results/cocos-engine-plan/matrix.json \
  --case ios-engine-game-30-low-light-r1-baseline \
  --destination perf-results/next-case.json
```

`stage` checks the profile hash and execution identity. Copy `next-case.json`
into the native `ft-perf` directory through iOS Files/Finder or Android `adb push`.
The app loads it on launch, or with **Import next case** while idle. Missing files
at startup use the bundled default; an explicitly requested missing/invalid import
clears the previous runnable selection. Files over 64 KiB and non-object JSON
are rejected. Wrong-platform cases fail before running. Import does not install
a gate, initialize the SDK, or start a measurement.

Plans store `baseline_case_id` and `replay_control_case_id` separately. Register
completed physical runs as described below. Automated device execution remains
pending; case IDs alone do not prove a measured comparison.

## Register results and compare both controls

After G1 and each physical Release run, use Python 3.11 or newer to register its
raw output. Within each variant/repetition, register SDK-off first, SDK without
Replay second, and SDK with Replay third:

```sh
python3 cocos/tools/register_result.py \
  --matrix perf-results/cocos-core-plan/matrix.json \
  --case ios-core-core-light-r1-baseline \
  --run <exported_run_directory> \
  --ios-acceptance <original_ios_acceptance_manifest.json>
```

The command re-audits the original iOS evidence instead of trusting a copied
status file. It requires matching profile bytes, case/platform identity, native
Release metadata, fresh-install cache state, applied SDK/engine configuration,
at least 60 measured seconds and 90% CPU/frame coverage. References must already
be registered and must retain their original raw-file hashes. The manifest is
locked and atomically updated; repeated registration of the same unchanged run
is idempotent, while replacing a completed case or reusing a run ID is rejected.
Raw run files are never rewritten.

The manifest stores both `baseline_run_id` and `replay_control_run_id`. HTML and
Word recalculate SDK total deltas against SDK-off, and Replay incremental deltas
against the same SDK configuration without Replay. The two tables show separate
pair/repetition counts. A Replay control must match the workload, requested and
applied SDK settings, scene, package versions and iOS evidence digest, with
explicit Replay on/off evidence. Modified registered raw files are excluded.

```sh
python3 tools/perf/generate_matrix_report.py \
  --matrix perf-results/cocos-core-plan/matrix.json --output perf-results/cocos-core-report
python3 tools/perf/generate_word_report.py \
  --matrix perf-results/cocos-core-plan/matrix.json \
  --output perf-results/cocos-core-report/analysis.docx --lang zh
```

Registration is an artifact consistency check, not hardware attestation or
overall acceptance. Missing recorder metrics remain N/A; absent physical-device
metadata cannot be promoted from simulator/debug evidence. Synthetic report
fixtures are labeled separately and rejected by registration. No actual Cocos
performance results have been registered while G1 remains pending.

## Build

Requires Creator 3.8.8, Node.js, Xcode/CocoaPods for iOS, or Java 17 plus Android
SDK/NDK/CMake for Android. Configure native build tools in Creator first.

```sh
cd cocos/creator3
npm ci
npm run sdk:install
/Applications/Cocos/Creator/3.8.8/CocosCreator.app/Contents/MacOS/CocosCreator \
  --project "$PWD" --build "configPath=$PWD/build-ios.json"
```

After each generation, integrate the test-only metrics/file bridge from the
repository root. It does not replace the SDK's official native bridges.

```sh
python3 cocos/tools/integrate_native.py ios cocos/creator3/native/engine/ios
# Use CMake 3.22.1 from your native build tool installation:
cmake -S cocos/creator3/native/engine/ios -B cocos/creator3/build/ios/ios/proj
cd cocos/creator3/build/ios/ios/proj
pod install
xcodebuild -workspace FTPerfCocos.xcworkspace -scheme FTPerfCocos-mobile \
  -configuration Release -sdk iphoneos -destination 'generic/platform=iOS' \
  -derivedDataPath ../../DeviceData CODE_SIGNING_ALLOWED=NO IPHONEOS_DEPLOYMENT_TARGET=15.0 build
```

Run Pods after CMake, which rewrites the Xcode project. Select your signing team
in Xcode for a physical device. The integration helper enables Documents sharing
and preserves, but downgrades from error, the Enoki specialization diagnostic in
Xcode 26.6. It does not edit the shared Creator engine or SDK packages.
It also sets the CMake deployment target from `build-ios.json` (iOS 15.0), before
project initialization, so engine/static libraries use the same minimum as the app.

For Android, generate with `build-android.json`, then from the repository root:

```sh
python3 cocos/tools/integrate_native.py android cocos/creator3/native/engine/android
cd cocos/creator3/build/android/android/proj
./gradlew :FTPerfCocos:assembleDebug
```

Use a locally signed Release build for measurements. SDK-native dependencies from
the pinned packages include iOS GuanceSDK `1.6.8-alpha.5`, Android
`ft-sdk:1.7.6-alpha03`, `ft-native:1.1.3`, `ft-session-replay:0.1.9-alpha03`.
Keep native resolution/build logs with accepted runs. Generated projects, SDK
bridge copies, Pods, caches and build products are ignored.

## Gate, run and export

Start checks `ft-perf/ios-gate.json` in Documents (iOS) or external files (Android).
An absent/pending gate blocks SDK initialization and run creation. Generate the
file with the iOS evidence audit after physical-device acceptance; it combines
artifact checks with documented human review, not device attestation.

After G1 passes, copy the verified file through iOS Files/Finder, or `adb push` to
`Android/data/com.ft.perftest.cocos/files/ft-perf/ios-gate.json`. No bypass button
is provided. For paired runs, export old results and reinstall before each case,
then copy the gate again. The first run marks the installation used; subsequent
runs report preserved caches. Relaunching does not clear SDK caches.

Start executes one workload, separating warmup, measurement and a three-second
drain. Stop cancels all in-flight HTTP requests and waits for one-shot completion callbacks; backgrounding stops the run. The next
launch marks unfinished runs interrupted. History shows the path; Export latest
creates ZIP with an iOS share sheet or Android path for `adb pull`.

### Run a full comparison in one launch

Select **Mode: full** before Start to run every scenario for the currently loaded
engine and Replay configuration. With Replay configured, each repetition runs
six cases: SDK-off light, SDK-off medium, SDK light without/with Replay, and SDK
medium without/with Replay. A valid Replay-less profile runs the four SDK-off and
SDK-on cases instead. All SDK-off cases run before SDK initialization. The
configured repetition count and cooldown are honored; Stop or backgrounding
cancels the remaining queue.

Restart the process before full mode if a prior SDK-enabled case ran. This flow
preserves SDK caches in one installation, so it is exploratory same-process
evidence and does not replace the fresh-install physical acceptance matrix.
The verified iOS gate and private runtime connection values are still required.

Use the same runner for a single scenario or a full comparison. Full comparison
is a mode flag, not a separate script. The runner validates and installs the
app, stages the profile and gate, launches it, waits for every case, pulls only
the new run directories, and generates the report.

Export the private runtime values once:

```sh
export FT_PERF_DATAKIT_URL='https://<test-datakit>'
export FT_PERF_RUM_APP_ID='<platform-rum-app-id>'
export FT_PERF_HTTP_URL='https://<controlled-workload-fixture>'
export FT_PERF_HTTP_WORKLOAD_ID='<stable-fixture-id>'
```

Run all current-profile comparison cases on Android:

```sh
python3 tools/perf/run.py \
  --platform android --framework cocos --target device \
  --device "$ANDROID_SERIAL" \
  --app <path-to-integrated.apk> \
  --ios-gate <path-to-verified-ios-gate.json> \
  --mode compare
```

Run the same full comparison on a signed physical-device iOS build:

```sh
python3 tools/perf/run.py \
  --platform ios --framework cocos --target device \
  --device "$IOS_DEVICE_ID" \
  --app <path-to-signed-iphoneos.app> \
  --ios-gate <path-to-verified-ios-gate.json> \
  --mode compare
```

Use `--mode single` to run one case through this same entry point; choose it
with `--scenario baseline|sdk_light|sdk_medium`, `--replay on|off`, and optional
`--baseline-rate` for a baseline. Compare cases retain same-process caches and
remain exploratory. `--fresh-install` is rejected: a verified history backup
does not preserve pending SDK uploads, and the Cocos adapter does not yet have
the native iOS host's queue-drain evidence. Preserve the installation and its
upload storage until an explicit delivery-preserving isolation workflow exists.

The controller reads runtime values into in-memory private fields. On Android,
the runner transfers them through a one-use file that the native bridge deletes
as it reads; they are not exposed as `adb` command arguments. They are not
written into the profile or structured result metadata. The host runner writes
its own `execution.json` beside the pulled runs and aggregate report.

Structured output includes run/summary JSON, compatibility/stress JSONL, resource
samples/summary, frame samples and Replay samples. The pinned alpha.7 observer is
diagnostic evidence; missing metrics remain unavailable. Observed saved-frame FPS
is not the exact recording FPS. API-return counts do not prove SDK ingestion.

```sh
python3 tools/perf/generate_report.py <run_dir> --baseline <matching_baseline_dir>
python3 tools/perf/generate_matrix_report.py <run_dir_1> <run_dir_2> --output <report_dir>
```

Report generation is an ordinary local script pipeline; no AI agent, model API,
API key or network access is required. HTML/JSON use Python's standard library
(Python 3.11+ is required for registered-matrix SHA-256 verification). Provide
raw run directories or `--matrix <matrix.json>`; the script computes statistics,
groups baseline/light/medium, renders charts and writes self-contained HTML.
It does not launch a device test or turn synthetic fixtures into device data.
Avoid passing `*/` if it also contains report output directories; use a matrix
manifest or explicit raw run directories instead.

```sh
python3 tools/perf/generate_matrix_report.py \
  --matrix <matrix.json> --output <report_dir> --lang zh
```

Word export is also local and scripted. Install its host-only dependencies once
with `python3 -m pip install -r tools/perf/requirements-word.txt`; subsequent
generation does not require network access. Word uses python-docx and Pillow.

HTML and platform-aware Word reports are implemented. Recommendations based on
actual device measurements remain pending.
Repeated-run reports keep game FPS/quality and Replay capture/image settings as
separate grouping dimensions, show per-run medians/ranges and matched baseline
deltas, and require a known matching sampling interval. Observed saved-frame FPS
is displayed separately from exact recording FPS; missing recording duration is
never inferred from the measurement window or image byte cap.

Word output uses the same raw calculations, adds a requested/applied game and
Replay settings table, and preserves full configuration and source hashes in an
adjacent `.analysis.json`. See the [Word runtime requirements](../ios/README.md#export-and-reports).

```sh
python3 tools/perf/generate_word_report.py <baseline_run_dir> <sdk_run_dir> \
  --output <report_dir>/cocos-analysis.docx --lang zh
```

Baseline inputs must have a matching recorded link; unsupported settings and
missing recording metrics remain N/A. Cocos Word layout has been checked with
synthetic fixtures only; this does not constitute a Cocos performance test.

## Verification

```sh
cd cocos/creator3
npm run typecheck
npm test
```

Node runner tests use in-memory fakes and do not execute Cocos performance tests.
Controller tests also use fake scene/native adapters. iOS file-import XCTest
cases run the production Cocos bridge inside the UIKit test target, overriding
only its filesystem root to an isolated temporary directory:

```sh
cd ios/FTPerfTestApp
xcodegen generate
pod install
xcodebuild -workspace FTPerfTestApp.xcworkspace -scheme FTPerfTestApp \
  -destination 'platform=iOS Simulator,id=<simulator-udid>' \
  -parallel-testing-enabled NO CODE_SIGNING_ALLOWED=NO test
```

The standard Creator 3.8.8 project selects x86_64 simulator libraries and excludes
arm64. That simulator build compiles but does not install on the current Apple
Silicon iOS simulator. Full Cocos import UI verification therefore remains pending;
the standalone parser tests do not replace it. Shared Creator engine files have
not been modified to switch simulator architectures.

The scenario control cycles through light baseline, SDK light, medium baseline,
and SDK medium, showing the configured events/second. Restart the process before
running any baseline after an SDK-enabled case. Baselines never initialize the
SDK or Replay. Game FPS/quality and Replay capture FPS/image quality remain
independent controls.

Profiles may include `execution` with `scenario`, `replay_enabled`,
`baseline_rate_per_second`, and optional `matrix_case_id`/`baseline_case_id`.
The baseline rate defaults to the profile's light rate for older callers.
Planned execution must match the runner controls; manual configuration changes
clear the planned identity. Run metadata records case identities and the imported
iOS gate evidence digest. Case identifiers alone do not establish a verified
baseline relationship in reports; register actual results before matrix reporting.


## Concurrent load and Cocos scene tests

The host uses one engine thread and a globally paced asynchronous scheduler.
`thread_count` remains **1**; `producer_count` defaults to **8 logical lanes**
and `max_inflight_samples` defaults to **256**. Lanes label round-robin admissions;
they are not OS threads and do not multiply the configured total sample rate.
Older profiles missing either field use these defaults without rewriting their
requested profile identity. Profile bounds are 1–32 lanes and 1–4096 in-flight
samples. No additional SDK/native runtime dependency is introduced.

An HTTP wait does not block admission of the next sample. Each event-loop turn
admits at most one sample; slow synchronous work resumes without an extra idle
period and without replaying an unlimited backlog. Capacity rejection creates no
queued sample. Each XHR owns a one-shot completion and is removed on load, error,
timeout, abort or synchronous failure. Warmup stops admissions and drains all
warmup requests before resetting measured counters. Measured admissions, in-flight
tail completion and the three-second SDK drain are separate windows. Run-generation
and scheduler identities reject stale callbacks. Stopping closes admissions,
aborts the entire request set, waits for convergence, then shuts down the SDK.

`stress.jsonl` and `summary.json.stress` retain planned, attempted, completed,
failed, not-started, capacity-rejected and in-flight counts. At convergence:

- `target = attempted + not_started`
- `attempted = completed + failed`, with `inflight = 0`
- Capacity rejection is a subset of not-started samples, not an extra total.

Issued rate divides attempts by the actual production window. Completed rate
uses successful samples divided by measurement plus in-flight tail. Legacy
`actual_rate_per_second` remains attempts divided by that latter window.
HTML/Word charts use successful completion when available, and explicitly label
the legacy attempted fallback. Failed runs retain load evidence even when excluded
from paired performance comparisons. SDK acceptance/upload fields remain null
without independent transport or server evidence.

Separate nanosecond histograms describe the whole sample (including HTTP), SDK
call groups (logger/RUM/trace calls, excluding HTTP wait), and XHR send-to-terminal
callback duration. Quantiles use logarithmic upper edges with at most 5% relative
bin width and a 1 ns floor; reports display milliseconds. SDK-off timing is N/A.
The measurement contract records the JS scheduler identity, collector/workload
revision, execution model, lane/capacity settings and HTTP fixture identity.
Native integration stamps a source hash covering host scripts, bridge sources,
build settings and dependency lock. This is comparison identity, not attestation.
New profile registration rejects legacy scheduler evidence and nonconserving counts.

The Cocos HTML matrix report follows the Android/iOS three-scenario layout:
each primary chart shows `baseline → sdk_light → sdk_medium` in one panel.
Device/build, engine scene/quality/FPS and recorded workload settings remain
separate; Replay-on and Replay-off have separate panels that share an eligible
SDK-off display baseline. Main charts select the light-load baseline; the
medium-load baseline remains in detailed evidence and same-load paired deltas.
Missing or ambiguous slots remain N/A. Measured timelines follow the same order
and break at run boundaries; concatenated time is not wall-clock time.

CPU, native memory and network charts show run means and measured peaks.
Android Cocos UID network rates are derived from adjacent raw counter samples
with matching intervals; counter resets, missing samples and gaps remain N/A.
This is total application UID traffic, including workload and SDK traffic, not
SDK-only traffic. iOS Cocos has no workload byte collector yet, so its network
chart retains three explicit N/A slots. Raw run files are never rewritten.
The native reference reports are unchanged by Cocos comparison grouping.

Cocos-specific coverage adds `node_churn`: every second, replace 10% of the
quality preset's active nodes, with actual destroy/create operations. A delayed
frame performs at most one bounded churn batch. Scene operation counts, active
node peak, mean scene-update duration and maximum per-window P99 are recorded in
measured frame rows and shown in HTML, Word and matrix summaries. The window P99
maximum is explicitly not a pooled run P99. Render FPS/slow frames and Replay
capture/image evidence stay independent from sample load tiers. Missing Replay
recording duration or unsupported render settings remain N/A/unsupported.

Prepare the Cocos-specific suite (static UI, moving 2D and node churn at 30/60 FPS):

```sh
python3 cocos/tools/plan_matrix.py plan --suite cocos --tiers light medium \
  --output perf-results/cocos-scene-plan
```

This produces 216 pending cases with default two platforms and three repetitions,
including SDK-off, SDK without Replay and SDK with Replay for each condition.
It does not launch devices or change the G1 gate. Existing Replay FPS/image-quality
and engine quality suites remain available.

For reproducible offline report plumbing verification, run from the repository root:

```sh
npm --prefix cocos/creator3 test
node cocos/creator3/export-validation.cjs perf-results/cocos-validation-new
python3 tools/perf/generate_matrix_report.py perf-results/cocos-validation-new/* \
  --output perf-results/cocos-validation-new/report
```

The exporter executes production runner code against a deterministic fake engine,
fake SDK and 200 ms XHR fixture; every output is marked `synthetic_report_fixture`.
It includes complete light/medium baselines, SDK and Replay controls for both
moving 2D and node churn, plus a fully failed HTTP run (13 outputs total).
The fake clock does not model synchronous SDK or scene-update cost: those
timings are explicitly unavailable with provenance in the raw fixture, rather
than reported as measured zero. Every chart identifies its scene; incomplete
inputs retain missing slots with an explanation. Its numbers validate
scheduler/report semantics only.
It never writes a native acceptance gate. Word rendering now also requires Pillow
for the six vertical chart families, whose series are shared with HTML.

### Validation on 2026-09-18

TypeScript checks and 44 Node tests passed, including real Node event-loop
20/80 sample/s checks, bounded capacity, failures, cancellation, duplicate/stale
callbacks, phase isolation, scene churn and Replay observation isolation. The
179-test Python suite passed with three optional dependency skips; the optional
Word and Cocos registration tests also passed in the document runtime.

Creator 3.8.8 generated both native projects. Android `:FTPerfCocos:assembleDebug`
passed. iOS Release reached linking after overriding all deployment targets to
15.0. Xcode 27 ignores Creator's `-ld_classic` and rejects members in the bundled
`external/ios/libs/libwebp.a` as not 8-byte aligned; the Release link remains
blocked by that prebuilt engine dependency. The shared Creator installation and
SDK packages were not modified. Use a compatible Creator/Xcode toolchain before
iOS native acceptance. No physical-device measurements or G1 acceptance were run.

### Frame quality and scene evidence

Cocos reports follow the iOS baseline → SDK light → SDK medium comparison layout,
with separate native platform, engine settings and Replay conditions. They also
show frame interval P95/P99, slow-frame ratio, scene update cost and actual node
activity. Comparison percentiles are medians of per-run percentiles, not pooled
frame percentiles. Scene update cost excludes rendering and SDK calls; the
maximum window P99 is not a pooled run P99.

Frame and scene timelines use their own recorded sample windows and break at run
boundaries. New runs record `sample_interval_ms` and `slow_frame_threshold_ms` in
`frame_samples.jsonl`; the slow threshold is 1.5 times the effective target frame
interval. Historical runs remain readable, with unavailable counters shown as
N/A. Frame intervals describe `Component.update`, not GPU presentation timing.
Android single-run reports use PSS and app UID traffic; iOS uses footprint and
available workload HTTP counters. These scopes must not be compared as identical
measurements. Simulator and synthetic reports remain functional evidence only.

### Replay payload versus network traffic

Single-run HTML/JSON and matrix HTML/JSON/Word reports separately expose saved
image bytes, encoded segment bytes, and payload generation rate over the measured
observation window (`replay_generated_observed_mib_per_min`). The rate is
`(image bytes + segment bytes) / observation milliseconds * 60000 / 1048576`.
It is not upload bandwidth or a rate per actual recording minute. The historical
`replay_image_mib_per_min` retains its recording-duration denominator and remains
N/A without an actual recording duration.

The runner records explicit zero counters after observing the Replay diagnostics
channel. Before any observation, data remains unavailable. A missing/invalid byte
size invalidates that metric in its window, and aggregate totals/rates remain N/A
if any measured window is incomplete. Subsequent windows can recover. Segment
bytes are UTF-8 encoded Replay records; image bytes describe saved native images.
Neither proves upload completion, compression ratio, retries or ingestion.

A final `drain` sample records callbacks through the bounded shutdown wait.
Drain image/segment totals are displayed separately and never folded into measured
rates. This is a bounded observation, not proof that all uploads finished.
`replay_upload_bytes` stays N/A until an actual transport collector is available.
Android UID traffic includes the entire application's network activity; Cocos iOS
has no corresponding process/Replay network-byte collector yet.
