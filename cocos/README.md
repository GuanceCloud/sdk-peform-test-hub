# Cocos performance test host

The [Creator 2.4.9 host](creator2/README.md) adapts this Creator 3.8.8 example using
the same maintained workload, settlement, native collectors and shared reports.
Build it with `tools/build.py --creator-version 2.4.9` and select an explicit
`configs/gameplay-scripted-creator2.json` profile for either operating system.
Creator 2 Android/iOS Release compilation and native export/integration
are verified; the iOS device app also passed local signing checks on 2026-10-11.
An Android 12 ARM64 emulator baseline/Light pilot completed on
2026-10-09: one matched pair, 60 measured seconds, 20 samples/s, Replay off,
1,200 completed samples per case and a drained Light upload boundary. It used
preserved SDK storage and a local synthetic intake; physical acceptance remains
pending. The existing default host and the completed
campaigns described below are Creator 3.8.8.

## Scripted gameplay Light and Medium

The bundled manual UI profile now uses `gameplay_scripted_v1`. Select
[`gameplay-scripted-creator3.json`](configs/gameplay-scripted-creator3.json) or
[`gameplay-scripted-creator2.json`](configs/gameplay-scripted-creator2.json)
explicitly in the shared runner. Creator 3 scripted gameplay is also the shared
runner default. The former uniform-workload default and runner files have been
removed from `configs/`. Historical run profiles and reports retain their original
workload; pass a retained full profile explicitly when reproducing an older run.

Both tiers repeat the same 60-second game: battle for 45 seconds, results for
15 seconds. The business script enters battle, executes six moves and five shots,
and enters results. Enemies, collisions, score, projectile slots and hit-effect
slots use the shared bounded game simulation. Touch input is disabled throughout
an automated run, including warmup. Actual collisions remain separate telemetry
in `gameplay.jsonl`; they do not add unplanned SDK logs or Actions.

| Measured input budget per minute | Light | Medium (default 50/s) |
| --- | ---: | ---: |
| Scheduled steps / HTTP requests | 30 | 3,000 |
| Prepared 256-byte ASCII logs | 23 | 3,000 |
| Prepared RUM Actions | 13 business | 2,970, including 13 business |
| Safe RUM errors | 0 | 30 |
| View entries | 2 | 2 |
| Moves / shots | 6 / 5 | 6 / 5 |
| HTTP response bytes | 122,880 | 12,288,000 |

Medium replaces every 100th synthetic Action with a safe error input and protects
business commands. It preserves the Light UI cadence rather than multiplying
visual movement with the telemetry rate. The fixed Light script uses the shared
integer rate field **1 as a tier selector**, with an actual target of 30/60 =
0.5 steps/s. Explicit `--light-rate` overrides are rejected. Medium remains a total
rate across logical lanes, with a minimum of two samples/s.

Defaults are 180 measured seconds, 60 seconds of warmup, 15 seconds of cooldown,
three independent repetitions, one engine thread, eight logical lanes and a
maximum of 256 in-flight requests. Duration must contain complete 60-second cycles;
warmup is zero or 60 seconds. All SDK sampling defaults are 100%; Replay has
separate off/on cases, default 1 FPS and the existing medium image policy.

Unlike native browsing, this Cocos workload draws procedural game assets and
fetches no network images. Every HTTP step requests and verifies exactly 4,096
ASCII response bytes, including result synchronization. SDK-off baselines prepare
the same inputs, execute the same game and HTTP, and never initialize the SDK.
The Android/iOS Cocos adapters share these semantics; manual Resource and Trace
APIs are used when their configured SDK groups are present. The local fixture is
`local-cocos-state-4k-v1`; an external fixture must implement the same response
contract. Request headers, protocol bytes and SDK uploads are outside the table's
response-body budget.

Each phase restarts the script clock and simulation. Admission stays bounded to
32 inputs per engine turn. Inputs over 250 ms late are skipped and recorded rather
than replayed in a catch-up burst. `stress.jsonl` records planned/completed budgets
for steps, logs, Actions, safe errors, views, HTTP, moves, shots and transitions;
`workload-inputs.jsonl` preserves admitted input identity and phase. Prepared input
counts are separate from SDK API counters and delivery evidence. Shared report
throughput is the minimum of duration-adjusted completed-step throughput and each
operation budget ratio, so a missed business command cannot be hidden by the
Medium synthetic rate. Creator version, workload revision and fixture identity
remain part of baseline matching. SDK upload settlement rules remain unchanged.

The settings screen separates **Test settings** and **Connection** tabs. Engine
and Replay controls occupy three aligned rows above a scaled scene preview.
Private inputs have their own tab and are detached before Replay starts. The
separate Gameplay scene shows a full arena, configuration summary and grouped
Start/Stop/Settings controls. Common settings validate a candidate atomically and
keep the fixed Light selector read-only.

Example (use an existing Release APK and one existing virtual device):

```sh
python3 tools/perf/run.py --platform android --framework cocos --target simulator \
  --device emulator-5554 --app /absolute/path/FTPerfCocos249-release.apk \
  --profile cocos/configs/gameplay-scripted-creator2.json --mode compare \
  --duration-seconds 60 --warmup-seconds 0 --repetitions 1 \
  --output perf-results/cocos/scripted-gameplay-smoke
```

Provide SDK connection values through the ignored root runtime environment file,
as described below. The example is an exploratory functional campaign; physical
performance acceptance still requires the repository's device and repetition gates.
Scripted gameplay supports `single` and `compare`; import an explicitly retained
legacy run profile for static/moving/churn scenes or matrix planning. The planner
requires `--profile` and never supplies a legacy default.

On 2026-10-09, one Creator 2.4.9 Android ARM64 Release APK completed all six
scripted cases (Light/Medium × baseline, Replay off, Replay on) on the existing
Android 12 emulator. Each used one measured 60-second cycle, zero warmup and a
local synthetic SDK intake. All Light cases completed 30/30 inputs; all Medium
cases completed 3,000/3,000. Every operation budget matched, with zero HTTP
failures, expired inputs or pool misses. All cases recorded 60 frame windows,
five actual hits and ten slot acquisitions/releases. Both Replay cases saved
53 images and encoded 21,680 segment bytes; image bodies totaled 1,063,264 bytes
for Light and 1,051,744 bytes for Medium. All four SDK queues settled. These are
functional observations, not physical-device performance acceptance or production
ingestion proof. New scripted iOS runtime and Creator 3 native runtime were not
rerun in this pilot; their shared logic, profile resolution and typechecks pass.

The Creator 3.8.8 project is implemented using **both** official npm packages,
`@cloudcare/cocos-sdk` and `@cloudcare/cocos-session-replay`, pinned to
`0.1.0-alpha.7`. Native dependency versions are independently pinned in
[`native/sdk-versions.json`](native/sdk-versions.json). Android Release and iOS
ARM64 simulator Release builds compile with the shared native collectors.
Physical-device performance acceptance remains pending.

Android native integration also pins and applies `ft-plugin` `1.3.9-alpha01`.
`tools/integrate_native.py` installs its Maven repository and buildscript classpath
in the generated Gradle root, then applies it to the app with automatic tracking
enabled and symbol uploads disabled. Both Creator versions use this integration;
`tools/build.py` reapplies it after native exports. Creator 3's Gradle root is
`build/android/android/proj`, separate from `native/engine/android`.
The Android bridge records the plugin's build-resolved version in
`native_sdk_versions`; historical results without that field remain unchanged.
Creator 2's required AGP/Gradle adjustment is documented in its
[native build guide](creator2/README.md#native-builds).
Both Android ARM64 Release hosts compiled with the plugin on 2026-10-10 using
JDK 17 and one Gradle worker. Creator 3's ASM frame computation reports an
unresolved `org.cocos2dx.okhttp3.Request$Builder`; device runtime behavior of these
instrumented builds has not been verified. Build success does not establish
automatic collection correctness or performance acceptance.

The 2026-09-25 Android ARM64 functional smoke collected light baseline, SDK
without Replay and SDK with Replay. The first two queue boundaries settled; the
Replay queue probe failed, so the remaining three core cases were not started.
Completed workload observations and partial reports are retained.

The 2026-10-08 Android 12 ARM64 emulator Gameplay v3 pilot completed five
configurations: SDK-off baselines at 3/50 samples per second, light Replay off/on,
and medium Replay on. After repairing the host's missing resource-probe context,
all five configurations were rerun with one Release build; each completed its
60-second workload and 60 measured cache-occupancy observations. All three SDK
queue boundaries settled. This one-repetition pilot retains SDK storage and is
exploratory, not physical-device performance acceptance.

The 2026-09-25 iOS ARM64 simulator continuation completed a six-case pilot and
the default core campaign: 18/18 cases, three repetitions with 60-second
measurement, 10-second warmup and 15-second cooldown. All 12 SDK-enabled cases
exported native Diagnostics and reached a readable empty queue; the six SDK-off
boundaries were not required. Shared HTML and Word reports use identical metrics
and status models. This local synthetic-intake campaign is exploratory and does
not establish physical-device performance acceptance or backend ingestion.

The Replay probe has since been corrected for the pinned external `NoOpRecorder`,
while retaining Replay storage and diagnostics checks. Cocos also joins its
image worker before the shared native drain. Native regression tests and a new
Android Release build pass; this build has not replaced the retained uploader,
whose original queue boundary remains unverified.

The iOS integration adapts Creator's generated AppDelegate to a single UIScene
using `native/ios/FTPerfSceneDelegate.mm`. It starts the window and Cocos engine
when the scene connects and forwards lifecycle callbacks to the existing bridge.
The adapter is reproducible and leaves the installed Creator engine unchanged.

## Shared contract adoption

Cocos iOS collector `cocos-native-collectors-v4` records the current Run
directory's regular-file logical bytes and its containing filesystem's free
bytes in each resource sample. The bridge receives the current run ID; it does
not scan other runs or follow symlinks. Metadata enumeration stops at 2,048
entries or a 25 ms elapsed-time check, returning an unavailable observation
with a reason instead of a partial total. `disk_collection` records scope,
limits, scanned entries and duration; snapshots are not atomic. Simulator free
space belongs to the shared host filesystem. Run directory growth describes
test artifacts, not SDK cache size, allocated disk blocks or bytes written.
Historical runs without these fields require new collection.

Use the shared runner with `--framework cocos` and an operating-system
`--platform ios|android`. The maintained profiles are
[Creator 3 scripted gameplay](configs/gameplay-scripted-creator3.json) (default)
and [Creator 2 scripted gameplay](configs/gameplay-scripted-creator2.json). Each
profile supports both operating systems. V2 partial inputs remain supported;
SDK/engine settings belong under `extensions.cocos`, while common workload and
sampling fields stay outside that namespace. [Capabilities](configs/capabilities.json),
[parameter mappings](configs/parameter-mappings.json), and the
[adoption record](../docs/adoption/ios-cocos-standard-adoption.md) distinguish implemented
interfaces from pending native acceptance.

```sh
# Legacy matrix planning requires a retained full profile, without device access.
python3 tools/perf/run.py --platform android --framework cocos --target device \
  --profile /absolute/path/to/retained/profiles/core.json --mode matrix --suite full \
  --plan-only --output perf-results/cocos/android-full-plan

# Execute exploratory cases with runtime SDK connection values supplied.
python3 tools/perf/run.py --platform android --framework cocos --target device \
  --device "$ANDROID_SERIAL" --app /path/to/integrated.apk \
  --mode compare --repetitions 1
```

Single/compare execution supports physical and virtual Android/iOS targets.
The iOS simulator adapter requires an existing booted simulator and a compatible
Creator 3.8.8 ARM64 build on Apple Silicon. The runner does not create or boot
virtual devices and refuses execution if more than one virtual device is active.
Compatibility, network and automatic matrix execution remain unavailable and
are rejected before device operations. `--ios-gate` is optional for exploratory
execution; a supplied gate must be verified. An absent gate never becomes
physical performance acceptance.
The direct `cocos/tools/run.py` shortcut retains its physical-device default and
legacy `--full-comparison` alias; use canonical `--mode compare` in new commands.

For current campaigns, use the scripted profiles above: Light has 30 fixed
inputs/minute, Medium defaults to 50 mixed inputs/s, with 60-second warmup,
180-second measurement, 15-second cooldown and three repetitions. Historical
uniform-workload plans retain the rate and phase settings in their saved profiles.
Cocos requires one actual producer thread; its logical lanes are separate extension
settings. Within each tier and repetition, compare the SDK and Replay configurations
with their matched SDK-off and no-Replay controls. Keep device, build, scene,
workload and collector settings fixed within a pair. The shared HTML and Word
generators present the eight standard report sections and independent execution,
measurement, delivery and verdict statuses. SDK diagnostics use the same native Android/iOS normalization in single HTML,
matrix HTML and Word, including pending delivery and unavailable measurements.
The full matrix is configuration-only and needs manual stage/register steps;
`--mode compare` executes the current profile's core cases through the shared
native scheduler. Physical Release evidence and the applicable acceptance gate
remain required for formal performance conclusions.
For a first-stage comparison with both workload tiers,
use `--mode compare --tiers light medium`; this produces 18 cases per platform
with the default three repetitions. Legacy matrix planning uses `--suite core`
and an explicit retained legacy profile.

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

## Native monitoring reuse

The operating system owns common collection; the framework owns scene execution.
The build integration copies maintained native sources into generated Creator
projects and includes those sources and SDK pins in the build identity.

Cocos Android passes the application context to the shared resource probe for
read-only SQLite and FileDataStore occupancy snapshots. The probe does not
initialize SDK storage; SDK-off baselines may still observe retained historical
cache files. These logical file sizes exclude Replay files and host outputs.

| Responsibility | Android shared owner | iOS shared owner |
| --- | --- | --- |
| Process CPU, memory, threads and file descriptors | `NativeResourceProbe` | `PerfSystemMetrics` |
| SDK body-byte traffic, drops, retries and diagnostics export | `NativeSdkMonitor` | `PerfSDKDiagnostics` |
| Real upload queues and bounded settlement | `NativeUploadDrain` | `PerfSDKUploadMonitor` |
| Device transport / process ownership | Native Android runner | Native simulator / CoreDevice runner |
| Comparison scheduling and continuation validation | `tools/perf/preserved_compare.py` and `upload_settlement.py` | Same |
| Normalization, HTML and Word | `tools/perf` shared report core and SDK traffic adapter | Same |

Cocos adds `Component.update` frame intervals, scene operations and the Replay
capture observer. Frame callbacks are not GPU presentation measurements. Native
memory definitions stay distinct (Android PSS versus iOS footprint). iOS workload
`NSURLSessionTaskMetrics` are not available for Cocos XHR; missing traffic metrics
remain unavailable instead of substituting payload estimates.

Cocos reports use the shared native workload, CPU, memory, disk, traffic and
timeline components. Every light/medium baseline, SDK and Replay configuration
retains its case label. Per-run peaks are aggregated by median, and mean/peak
overhead annotations use the median of valid paired differences. Frame callback
FPS, interval tails, slow-frame ratios and scene operations appear in Specialized
Results. Independent frame runs align to their own first measured sample, keep
their run IDs, and preserve missing observations.

On iOS simulators, the adapter starts the shared PID-scoped process network
observer after launch and exports its raw samples through the collection/drain
boundary. The native bridge records PID and bundle identity for normalization.
These process totals and SDK HTTP body bytes retain distinct scopes. Historical
runs without this identity evidence remain unavailable for process traffic.

Physical iOS runs default to the shared RVI/PKTAP tcpdump collector. Run `sudo -v`
in the same terminal before testing and keep the USB-connected phone unlocked.
Capture starts before launch, filters the built app's executable name (including
Darwin command-name prefixes), binds the launched PID and covers measurement plus
upload drain. The shared runner refreshes cached authorization throughout all
comparison repetitions. Raw packet metadata and coverage evidence are retained in
each run's `rvi-network/`; packet payloads are not saved. Only attributed physical
interface IP bytes contribute to application totals, baseline deltas and bandwidth.
`FT_PERF_IOS_NETWORK_CAPTURE=off` explicitly disables this collection. Historical
runs without captured evidence remain N/A and must be rerun to measure traffic.

Build using the existing Creator installation and one build job:

```sh
python3 cocos/tools/build.py --platform ios --target simulator --jobs 1
```

The build entry point selects the iOS SDK before Creator export, installs Pods
when no lockfile exists, and applies C++17 plus the scoped Enoki compatibility
warning option for the Xcode generator. It preserves the installed engine and
records each build attempt under ignored `perf-results/cocos/` directories.

Run the default 18-case campaign on one existing booted simulator:

```sh
python3 tools/perf/run.py --platform ios --framework cocos --target simulator \
  --device "$IOS_SIMULATOR_UDID" --app /path/to/FTPerfCocos-mobile.app \
  --profile cocos/configs/gameplay-scripted-creator3.json --mode compare \
  --output perf-results/cocos/single-device-verification
python3 tools/perf/generate_word_report.py --matrix /path/to/matrix.json \
  --output /path/to/report.docx --lang zh
```

Supply connection values through an explicitly sourced ignored `.env.*.local`
copy of the root template. Simulator results and local intake receipts remain
exploratory evidence; report status keeps measurement and delivery separate.

The native diagnostics collector starts before SDK initialization. Warmup,
measured and drain windows use native snapshots. After producers, Replay and the
RUM view stop, the native drain uses a 120-second soft window, 30-second progress
extensions and a 300-second hard limit, and requires three
consecutive empty samples without rejection/discard. Pending or unreadable queues
retain completed workload data and block further scheduling. Diagnostics export
does not shut down the business SDK; only the host ends its owned process after
verified settlement. Queue emptiness never proves backend ingestion.

Current finalization closes the diagnostics collector while retaining the SDK
uploader. A same-process `--mode recover-uploads --run-id <original-run-id>`
request reobserves the retained queues and appends a separate attempt record.
If its queue probe fails, preserve the process and storage; subsequent HTTP logs
alone cannot establish settlement. Existing binaries without the recovery action
cannot retroactively certify a pending run.

Both hosts export the same `sdk_diagnostics.json` envelope and raw
`sdk-diagnostics/` directory. HTML and Word consume the same traffic model for
Cocos Android and iOS, including failed/pending cases. Collector instrumentation
differs with the existing native hosts: Android baselines start diagnostics;
iOS baselines do not. Cross-OS absolute costs are not interchangeable.

## Configuration

- [Creator 3 scripted profile](configs/gameplay-scripted-creator3.json)
- [Creator 2 scripted profile](configs/gameplay-scripted-creator2.json)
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
| Common settings | Duration, warmup, cooldown, repetitions, light/medium rates, sampling interval | Shared profile fields and validation; interval is profile/UI-only |
| Log / Trace sampling | Integer 0–100% | Converted once to the SDK's 0–1 fractions |

Image quality switches replace both limits: low = 480px / 20KiB, medium = 720px /
40KiB, high = 960px / 80KiB. These are test presets, not measured recommendations.
Game quality and Replay quality are independent.

Use **Common settings** for workload and sampling controls, or edit a copy of
the scripted profile for your Creator version and import it as `ft-perf/next-case.json`.
Changed UI settings clear the staged matrix identity; unchanged settings retain
it. Repetitions and cooldown are retained in the exported configuration; automatic
scheduling uses the profile passed to the host comparison command. The app
executes one case per process. The bundled default remains in
`creator3/assets/resources/perf-profile.json`; tests detect default profile drift.
Private connection fields are supplied at runtime, excluded from metadata,
and hidden before recorder startup until shutdown. Use synthetic data and a
controlled HTTP fixture with a stable workload identity.

`static_ui`, `moving_2d` and `node_churn` are implemented. Actual particle counts and render
settings are recorded; unsupported 2D shadows/postprocessing are identified.
`battle_3d`, Creator 2.4, Hybrid tuning and automatic fresh-install matrix execution remain
extensions. Native lifecycle, recording and export behavior require device checks.

## Plan and import a matrix

Legacy matrix planning requires an explicit retained full legacy profile. The
current scripted profiles support single/compare and are rejected by the matrix
planner. Historical saved plans remain stageable. The planner can run before G1
because it only writes configurations. Each variant
has three cases per repetition: SDK off, SDK without Replay, SDK with Replay.
SDK cases link to their same-rate SDK-off baseline; Replay cases also identify
their no-Replay control. Nothing launches automatically.

```sh
python3 cocos/tools/plan_matrix.py plan \
  --profile /absolute/path/to/retained/profiles/core.json --suite core \
  --output perf-results/cocos-core-plan
python3 cocos/tools/plan_matrix.py plan \
  --profile /absolute/path/to/retained/profiles/core.json --suite replay \
  --output perf-results/cocos-replay-plan
python3 cocos/tools/plan_matrix.py plan \
  --profile /absolute/path/to/retained/profiles/core.json --suite engine \
  --output perf-results/cocos-engine-plan
```

Use `full` to combine every suite in one plan. Unlike the individual suites,
`full` defaults to both light and medium workload tiers, so Android and iOS each
need only one command:

```sh
python3 cocos/tools/plan_matrix.py plan --profile /absolute/path/to/retained/profiles/core.json --suite full --platforms android \
  --output perf-results/cocos-android-full
python3 cocos/tools/plan_matrix.py plan --profile /absolute/path/to/retained/profiles/core.json --suite full --platforms ios \
  --output perf-results/cocos-ios-full
```

Each single-platform full plan contains 666 pending cases when the retained
profile requests three repetitions. Passing `--tiers light` explicitly narrows a
full plan when a smaller preparation run is needed. These two commands only create immutable plans. The
native commands below run a separate current-profile full comparison; they do
not consume this 666-case plan or provide automatic fresh-install matrix execution.

Individual suites default to both native platforms and Light; repetition counts
come from the explicit profile.
Core produces 18 cases. Replay scans 4 capture FPS values × 3 image presets
(216 cases including the SDK-off reference for each variant). Engine scans
30/60 game FPS × 3 game quality presets (108 cases). `extended` explicitly adds
90/120 FPS on static/moving 2D scenes. `--platforms ios` selects one platform;
`--tiers light medium` opts into medium load. Profile workload values and
`--repetitions` determine rate, duration and repetitions; fewer than three repeats
are preparation/functional checks, not accepted performance evidence.

Each command prints a manifest path, case count and estimated serial duration.
The estimate includes warmup, measurement, the maximum 300-second drain and between-case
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

Requires existing Creator 3.8.8, locked npm dependencies, Node.js and platform
build tools. The maintained entry point exports current TypeScript, installs the
official bridge for the selected platform, reapplies native pins/shared collectors,
and performs the native build:

```sh
# Once, install the checked-in npm lock in cocos/creator3.
npm ci --prefix cocos/creator3
python3 cocos/tools/build.py --platform android --target simulator \
  --configuration Release --offline
python3 cocos/tools/build.py --platform ios --target simulator \
  --configuration Release --cmake /path/to/cmake-3.22.1
```

Use `--target device` for a physical target. iOS artifacts are built unsigned;
local signing is required before physical-device installation. Android defaults
are installed API35, build tools 35.0.0 and NDK26.1.10909125. Override these with
`--android-compile-sdk`, `--android-build-tools` and `--android-ndk` when needed.
`--creator`, `--node` and `--cmake` select existing executables; the builder does
not install tools or create/start devices. Configure the Android SDK in Creator
or through `ANDROID_HOME` (with `ANDROID_SDK_ROOT` as a fallback). Creator 3
exports receive that SDK path and its selected `--android-ndk` directory explicitly;
set `JAVA_HOME` to select the existing JDK for export and Gradle.

Physical iOS builds rearchive the bundled ARM64 WebP objects into the build's
`ios-compat/` evidence directory for current Xcode archive alignment requirements.
Both Creator versions use this scoped copy; the installed engine remains unchanged.

For both Creator versions, Android native integration adds `FLAG_KEEP_SCREEN_ON`
to `AppActivity.onCreate()`, matching the native Android test host. The foreground
app stays awake during configuration, warmup, measurement and upload drain without
changing the device's screen timeout or charging settings. Manually locking the
device or moving the app to the background can still interrupt a run.

Every build writes commands, complete logs, export input hash, native pins and
artifact identity to `perf-results/cocos/build-<timestamp>-<platform>-<target>/`.
`--skip-export` is accepted only when a prior export from this entry point matches
the current TypeScript/assets and configuration. Platform builds use a project
lock because Creator shares generated project inputs. The generated official
extension hooks are restored after export; native installation is explicitly
scoped to the selected export root. Previous generated bridge copies are retained
with the build evidence before regeneration.

`integrate_native.py` remains the lower-level integration entry point for an
existing official export. Reapply it after the official native installer, never
before it. The maintained builder owns that sequence and reruns CocoaPods after
CMake regenerates the Xcode project. It also applies iOS 15.0 consistently to the
app and static libraries, and keeps the Creator Enoki diagnostic as a warning on
newer Apple Clang versions.

Use a locally signed Release build for measurements. Creator 3.8.8 and both npm
bridge packages remain fixed. The maintained native integration step reapplies
these dependencies after the official SDK installer generates its bridge copies:

| Native dependency | Pinned version |
| --- | --- |
| iOS GuanceSDK Agent / FTSessionReplay / Diagnostics | `1.6.8-alpha.8` |
| Android ft-sdk | `1.7.6-alpha08` |
| Android ft-session-replay | `0.1.9-alpha06` |
| Android ft-native | `1.1.3-alpha02` |
| Android ft-diagnostics / ft-diagnostics-api | `0.1.0-alpha01` |
| Android ft-plugin (buildscript only) | `1.3.9-alpha01` |

`integrate_native.py` copies the shared collectors, pins generated Gradle and local
Pod/Swift manifests, and records native version/build identity. It leaves installed
npm packages and the shared Creator engine intact. CocoaPods is the supported iOS
host dependency path; matching Swift pins do not establish SPM host support.
This bridge/native combination has compiled on both OS targets. Actual device
measurements and backend ingestion require separate evidence.
Keep native resolution/build logs with accepted runs. Generated projects, SDK
bridge copies, Pods, caches and build products are ignored.

## Gate, run and export

Start reads `ft-perf/ios-gate.json` from Documents (iOS) or external files
(Android). A verified gate records its evidence digest. Missing or pending gates
record `acceptance_gate: pending` and
`execution_policy: exploratory_preserved_storage_v1`; they permit exploratory
execution while leaving physical acceptance unverified. SDK connection fields
and workload identity must still be valid before SDK initialization.

The shared runner executes one case per owned process. Each case separates
warmup, measured workload, producer shutdown and the native SDK queue-settlement
phase. Settlement uses the same native observations and configured bound as the
Android/iOS hosts. Missing counters, drops, rejected uploads and timeout stop
continuation while preserving storage and raw evidence. A terminal partial or
failed run is pulled and reported before the workflow stops. Completed workloads
with pending delivery remain exploratory observations; neither queue emptiness
nor a successful HTTP response proves backend ingestion.

### Run a core comparison through the shared scheduler

`--mode compare` uses `tools/perf/preserved_compare.py`, the same scheduler as the
native hosts. One repetition contains six cases: for each light/medium rate,
SDK-off, SDK without Replay, and SDK with Replay. The normal three repetitions
contain 18 cases. SDK and Replay comparisons retain explicit same-rate baseline
and no-Replay control links. The old `--full-comparison` CLI spelling remains an
alias for this host scheduler. The app UI runs individual cases; it does not
initialize the SDK then reuse the process for another SDK-off baseline.

The runner installs the selected build once, keeps one device and installation,
and starts a fresh owned process for each case. It reuses native device locks,
Android ADB/reverse-HTTP fixture support, iOS simulator transport and the shared
settlement validator. It refuses to replace an active unowned app process and
terminates an owned process only after recorded settlement. The native SDK cache
is retained throughout the campaign. No uninstall, clone, erase or device switch
is used to obtain an empty queue.

Export one private SDK connection mode and the platform RUM app ID before
launching. Datakit mode uses `FT_PERF_DATAKIT_URL`; Dataway mode uses both
`FT_PERF_DATAWAY_URL` and `FT_PERF_CLIENT_TOKEN`. The runner rejects mixed or
incomplete modes before device operations. For example, Datakit mode is:

```sh
export FT_PERF_DATAKIT_URL='https://<test-datakit>'
export FT_PERF_RUM_APP_ID='<platform-rum-app-id>'
```

The Dataway host path is build-validated; end-to-end runtime and backend
delivery validation remain pending.

For Dataway mode, leave `FT_PERF_DATAKIT_URL` unset and supply:

```sh
export FT_PERF_DATAWAY_URL='https://<test-dataway>'
export FT_PERF_CLIENT_TOKEN='<private-client-token>'
export FT_PERF_RUM_APP_ID='<platform-rum-app-id>'
```

For local SDK transport checks, use a protocol-compatible intake. The generic
workload HTTP fixture's `{"code":200}` response does not implement Replay asset
checks. The existing `tools/perf/transport_collector.py` supports that protocol
when Replay is enabled, subject to the pinned platform payload format. Local
receipts remain separate from backend ingestion and workload HTTP measurements.

Android comparisons use the existing native ADB-reversed HTTP workload fixture;
iOS simulator comparisons use the same local HTTP fixture. Physical iOS requires
an explicitly reachable controlled workload endpoint:

```sh
export FT_PERF_HTTP_URL='https://<controlled-workload-fixture>'
export FT_PERF_HTTP_WORKLOAD_ID='<stable-fixture-id>'
```

Run Android on the selected existing device or emulator:

```sh
python3 tools/perf/run.py \
  --platform android --framework cocos --target simulator \
  --device "$ANDROID_SERIAL" --app <path-to-integrated.apk> \
  --profile cocos/configs/gameplay-scripted-creator3.json --mode compare --tiers light --repetitions 1
```

Run iOS after the other virtual device has stopped, on one existing booted
simulator with a matching ARM64 build:

```sh
python3 tools/perf/run.py \
  --platform ios --framework cocos --target simulator \
  --device "$IOS_SIMULATOR_UDID" --app <path-to-iphonesimulator.app> \
  --profile cocos/configs/gameplay-scripted-creator3.json --mode compare --tiers light --repetitions 1
```

`--tiers light` selects the baseline, SDK Replay-off control, and SDK Replay-on
cases at light load. Omit it to run both light and medium tiers.
Add `--compare-replay` to explicitly select this existing Cocos schedule. The flag
is accepted only in compare mode with preserved storage; it does not change the
schedule when omitted or introduce native module profiles.

Use `--target device` and a signed `iphoneos` app for physical iOS. Add
`--ios-gate <verified-ios-gate.json>` when verified acceptance evidence is
available; exploratory runs remain ineligible for formal acceptance.
When passing an app path through a shell variable, set it to the absolute path of
the signed Cocos `.app` bundle and check it before launch, for example
`test -f "$COCOS_IOS_APP/Info.plist"`. An unset variable is not an app path;
the repository directory and the native iOS host cannot substitute for a Cocos app.
Use `--mode single` for one case, selected by
`--scenario baseline|sdk_light|sdk_medium`, `--replay on|off`, and an optional
`--baseline-rate` for a baseline. Single Android/iOS simulator cases reuse the
local workload fixture when an external workload endpoint is not supplied.
`--fresh-install` remains rejected because retention is required even when
queues settle.

On Android, private runtime values travel through a one-use file that the native
bridge deletes after reading. iOS uses the native launch environment helpers.
Private values are excluded from staged profiles and structured result metadata.
Run metadata records only the nonsecret SDK connection mode.
Each case writes `launch.json`, `execution.json`, `resolved-config.json`, pulled
raw artifacts and a single report. Compare additionally writes the shared atomic
`matrix.json` checkpoint and grouped report, including collected partial evidence.
A timeout leaves the process and storage intact for inspection; automatic resume
is not yet implemented. The runner stops on its first error and does not retry
unchanged failures, keeping below the five-consecutive-identical-error limit.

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

Creator 3.8.8 supports Apple Silicon iOS simulators through its bundled
`native/external/ios-m1-simulator` libraries, as described in the
[Creator preview documentation](https://docs.cocos.com/creator/3.8/manual/en/editor/preview/).
The host integration applies `native/ios/simulator-arm64.cmake` when CMake uses
`-DCMAKE_OSX_SYSROOT=iphonesimulator -DCMAKE_OSX_ARCHITECTURES=arm64`. It selects the
matching simulator libraries and removes Creator's Intel-only simulator settings.
The resulting Release executable has been verified as Mach-O arm64. Historical
Intel simulator outputs remain unchanged in their existing output directory.
Full Cocos import UI verification remains pending, and standalone parser tests do
not replace it. Shared Creator engine files have not been modified.

The scenario control cycles through light baseline, SDK light, medium baseline,
and SDK medium, showing the configured samples/second. Every case owns one process.
Use the host comparison runner to verify settlement and start the next process.
Baselines never initialize the business SDK or Replay. Game FPS/quality and Replay
capture FPS/image quality remain independent controls.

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
admits currently due samples, capped at 32 admissions, because native Creator
timers are dispatched on frame ticks. This permits rates above the render FPS
without an unbounded catch-up burst after a stall. The scheduler identity is
`cocos_js_logical_lanes_bounded_frame_admission_v2` and the workload revision is
`cocos-async-scenes-v3`; comparisons must not mix this revision with older pacing. Capacity rejection creates no
queued sample. Each XHR owns a one-shot completion and is removed on load, error,
timeout, abort or synchronous failure. Warmup stops admissions and drains all
warmup requests before resetting measured counters. Measured admissions, in-flight
tail completion and the bounded native SDK drain are separate windows. Run-generation
and scheduler identities reject stale callbacks. Stopping closes admissions,
aborts the entire request set and waits for convergence. The business SDK remains
alive until the host can safely terminate its owned process after queue settlement.

`stress.jsonl` and `summary.json.stress` retain planned, attempted, completed,
failed, not-started, capacity-rejected and in-flight counts. At convergence:

- `target = attempted + not_started`
- `attempted = completed + failed`, with `inflight = 0`
- Capacity rejection is a subset of not-started samples, not an extra total.

Issued rate divides attempts by the actual production window. Completed rate
uses successful samples divided by measurement plus in-flight tail. Legacy
`actual_rate_per_second` remains attempts divided by that latter window.
HTML/Word charts use successful completion when available; the per-run count
source identifies legacy attempted-count fallback. Failed runs retain load evidence even when excluded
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
Android Cocos UID network totals and rates use the same shared normalization of
adjacent raw counter samples with matching intervals; counter resets, missing
samples and gaps remain N/A.
This is total application UID traffic, including workload and SDK traffic, not
SDK-only traffic. Physical iOS Cocos uses PID-attributed RVI IP packet totals;
the simulator uses PID-scoped nettop. Missing capture evidence remains N/A.
Raw run files are never rewritten.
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
python3 cocos/tools/plan_matrix.py plan --profile /absolute/path/to/retained/profiles/core.json --suite cocos --tiers light medium \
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
The Cocos capture metric `replay_upload_bytes` stays N/A; on supported Android
runs, the separate SDK transport diagnostic reports observed Replay HTTP body
bytes. These transport bytes exclude headers and TLS/TCP overhead and do not
prove backend ingestion.
Android UID traffic includes the entire application's network activity; Cocos iOS
simulator traffic uses the shared PID-scoped observer, including loopback, with
verified run and launch identity. Physical Cocos iOS uses the shared RVI/PKTAP
collector and its IP-packet byte scope. Replay HTTP body bytes remain separate
native SDK diagnostics.


## Report diagnostics and phase coverage

Shared HTML and Word report measured CPU/memory separately from warmup and drain,
using the existing duration-weighted resource calculation and each metric's own
coverage. Cocos iOS CPU peaks and timelines use complete fixed-duration windows
at the recorded sampling cadence, including short boundary intervals by duration.
Raw interval maxima remain available in evidence; incomplete windows do not
supply peaks. Drain observations describe upload-tail cost, not server ingestion.
Replay capture attempts, saved images, skip counts and phase outcome balance are
shown alongside payload observations. Near-static suppression is not a performance
drop; asynchronous completions may cross phase boundaries. Actual recording
duration and process/workload network bytes remain unavailable where no collector
exists. No missing bytes are replaced with zero.

New Cocos runs export `workload_definition.schema_version=1`, sanitized resolved
settings and `applied_config` at the public initialization boundary. A returned
initialization call does not verify SDK internal state or backend acceptance.
Historical exports retain their original metadata limitations.

SDK uploaded event counts use the independently recorded native SDK identity and
the shared serial Log/RUM batch calculation. Complete, matching diagnostic streams
from supported native versions can supply whole-session record counts, including
warmup and drain. Replay files, generated calls and unknown or ambiguous native
batches are excluded; missing native identity remains unavailable.

The maintained iOS builder accepts `--jobs 1` through `--jobs 4`, defaulting to 2.
Reuse the existing simulator and run device scenarios sequentially.


## Replay game scene

`creator3/assets/Gameplay.scene` is an independently loadable game scene. Both
native build configurations include it alongside the `Performance` startup
scene. Select **Open game** from the performance controls to preview it, or
open `Gameplay.scene` directly in Creator. A staged `gameplay_2d` case loads
`Gameplay` before starting its warmup, SDK or measurement. Other workloads keep
the existing `Performance` scene. Configuration and private connection inputs
cross the scene boundary in memory; they are not serialized into scene assets.
The game view shows the arena, score, touch controls and compact Start/Stop
controls. Return to settings is available before running; after a run, restart
the process to preserve the existing one-case and SDK isolation policy.

Gameplay revision `space-patrol-gameplay-v3` increases variable objects by 25%
over the selected quality preset. Medium quality has 100 variable objects
(25 enemies), eight preallocated projectile slots and twelve short-lived hit
effect slots. The simulation retains deterministic automatic/touch commands,
fixed 60 Hz steps and the 12-second battle / 3-second results cycle. It is a
bounded procedural game, not full engine physics or a production-game trace.
The other scene workloads and their quality presets remain unchanged.

`initialized_nodes` records direct scene children created during `apply`, before
the run. Gameplay `active_nodes` excludes inactive direct children and resource
windows retain its observed peak; `scene_child_nodes` retains the allocated
direct-child count. Historical exports and other scenes count direct children
under their recorded scope. These are host-scene observations, not SDK-internal
or entire-engine node counts. `created_nodes` / `destroyed_nodes` count actual
update-time churn and may remain zero in pooled gameplay. Independent
`pool_acquire_count`, `pool_release_count` and `pool_miss_count` describe
projectile/effect fixed-slot reuse. A miss skips the operation without allocating
extra nodes. Shared HTML and Word normalize measured reuse counts separately
from node lifecycle counts; historical missing counters remain N/A. Do not pool
revision v3 measurements with v2 or moving-scene runs.

The v3 scene has an iOS ARM64 simulator Release build and a 20-second SDK-off
functional smoke at 3 state-sync requests/s: 60/60 completed requests, 59 hits,
one completed battle, 123 initialized nodes, 125 slot acquisitions, 122 returns
and zero pool misses. HTML and Word analysis models agree on the new counters.
The old-child detach before destruction prevents same-frame scene reapplication
from doubling initialization metadata. A subsequent five-case simulator rerun
used 10-second warmup and 60-second measured intervals: baselines at 3 and 50
samples/s, light Replay on/off at 3 samples/s, and medium Replay on at 50
samples/s. All 6,540 samples completed. The Replay-on cases recorded 60 capture
attempts each and saved 52 light / 51 medium images; all three SDK queues drained
after successful observed HTTP uploads. This is one exploratory repetition per
case, not a backend ingestion receipt or performance acceptance. Android runtime
and physical-device performance remain unverified.

The procedural `space-patrol-2d-v2` scene contains a dark starfield arena, a
player ship, enemy drones and six projectiles, all on the same UI layer as the
camera supplied to Replay. Moving scenes use deterministic seeded motion;
`static_ui` freezes that motion. Quality still selects the existing variable
object count, with eight additional fixed drawable nodes. Node churn replaces
only the bounded subset of variable objects. Exports record the scene revision,
visual content, arena size and actual drawable-node count.

The changed scene is a new workload revision: do not pool its performance with
`procedural-2d-churn-v1`. Host tests and an iOS simulator Release build verify the
implementation. The `gameplay_2d` variant has also been checked by inspecting
native SDK encoded Replay images from a local-collector simulator run: ship,
enemies, starfield and score are visible and successive frames change. This
does not establish physical-device performance or backend playback acceptance.
A successful build or capture counter alone does not verify image content.


## Game operation workload

The former `runner-ios-gameplay.json` configuration is retired. Its retained
profiles and observations describe the earlier `gameplay_2d` workload. This is a
scripted playable test scene, not recorded production-player behavior. Automatic
and touch input share movement and firing commands; bounded projectile/enemy
pools perform collision detection, update the score and alternate 12-second
battles with 3-second results screens. Drag within the arena to move and release
to fire; touch input pauses automatic commands for two seconds. Each measurement
phase restarts the game model for matched baseline/SDK/Replay comparisons.
Physics advances in bounded 1/60-second steps. SDK event dispatch occurs after
the scene-update timing window, so synchronous SDK calls and event artifact
writes are not included in `scene_update_ms`; frame timing still captures their
effect on the running application.

The scene emits actions from actual commands and collision/round outcomes.
Hit and round outcomes emit logs; round transitions change RUM views. Synthetic
stress actions, per-sample logs and artificial errors are disabled for this scene.
The SDK-off baseline executes the same game and HTTP workload without SDK calls.
Game operations are saved with their phase in `gameplay.jsonl`; per-phase counts
also enter the shared stress/report model. Missing historical counts remain N/A.

The configured 20/s and 80/s tiers drive HTTP state-sync workload requests carrying
sequence numbers, the actual round, score, player position and battle/results state. The controlled fixture returns fixed 512-byte responses;
this is a disclosed HTTP network-load approximation, not a production game
server, authoritative server simulation, or measured production packet mix.
SDK endpoints continue to come from the explicitly sourced private environment.
SDK body-byte observations, generated Replay image bytes and workload traffic
retain separate measurement scopes.

```sh
source .env.ios.local
python3 tools/perf/run.py --platform ios --framework cocos --target simulator \
  --device "$IOS_SIMULATOR_UDID" --app "$COCOS_IOS_APP" \
  --profile /absolute/path/to/retained/gameplay-profile.json --mode compare \
  --repetitions 1 --output perf-results/cocos/gameplay
```

A retained legacy gameplay profile keeps the six baseline/SDK/Replay cases at two
load tiers. Game operations use scene revision `space-patrol-gameplay-v2`, separate from the
passive animation scene. Report the achieved gameplay counters and Replay
observations instead of inferring recording success from the requested FPS.


During recording the host detaches private connection EditBoxes and the hidden
common-settings panel from the scene tree, then restores them after recorder
shutdown or failed startup. In the pinned Replay adapter, inactive EditBoxes are
still included in privacy-region discovery; merely setting `active=false` can
mask unrelated game content. Detachment protects private values without disabling
SDK privacy masking. Automated players call the same game commands as touch
input but do not fabricate OS touch events or claim Replay pointer gestures.

### Previous-upload launch policy

Cocos host commands accept `--pending-upload-policy wait|fail|force` (default
`wait`) on Android and both iOS targets. Supported comparison cases use the same
pre-launch gate. Force requires completed work and closed producers; storage stays
in place and the staged profile records affected prior run IDs. Rebuild the Creator
host for the updated process-boundary validator. Missing or active workload
history still blocks a launch.
See the [shared policy and limitations](../tools/perf/README.md#starting-after-unfinished-uploads).
