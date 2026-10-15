# Cocos SDK Performance Tests

Creator hosts for comparing Guance SDK and Session Replay configurations during
scripted gameplay on Android and iOS. Creator **3.8.8** is the default;
[Creator 2.4.9](creator2/README.md) uses the same workload, native collectors and
report calculations through an engine adapter. In the CLI, `platform` is
`android` or `ios`, and `framework` is `cocos`.

## Quick start — Creator 3.8.8

### 1. Build a native host

Use an existing Creator 3.8.8 installation, Node.js/npm and Python 3. Android
requires a JDK, Android SDK/NDK and `adb`; iOS requires macOS, Xcode, CocoaPods
and a compatible CMake installation. The Android defaults are SDK 35, build tools
35.0.0 and NDK 26.1.10909125; select the JDK with `JAVA_HOME` and SDK with
`ANDROID_HOME`. Reuse one existing device/emulator and check host memory/disk
before building. Commands below run from the repository root.

```sh
npm ci --prefix cocos/creator3
python3 cocos/tools/build.py --creator-version 3.8.8 \
  --platform android --target device --configuration Release --jobs 1
```

The builder exports scripts/assets, installs the official SDK bridge, applies
native dependency pins and shared collectors, then builds the app. It prints the
artifact and `build-manifest.json` paths; logs stay under `perf-results/cocos/`.
Use the completed artifact, not a partial native export.

For iOS, build separately with `--platform ios --target simulator` or `device`;
use `--cmake /path/to/cmake-3.22.1` if needed. Physical iOS builds are unsigned and
require local signing before installation. `--creator`, `--node` and the Android
toolchain flags select existing tools; see `python3 cocos/tools/build.py --help`.

### 2. Run a small comparison

Prepare the [shared runtime environment](../README.md#shared-runtime-environment)
with the target OS's SDK connection and RUM app ID. Then select the built APK and
one connected Android device:

```sh
. ./.env.local
adb devices -l
DEVICE_SERIAL='<device-serial>'
COCOS_APP='/absolute/path/to/built-release.apk'
TARGET=device # Use simulator with an existing emulator and matching build.
RUN_DIR="perf-results/cocos/${TARGET}-light-replay-$(date +%Y%m%d-%H%M%S)"

python3 tools/perf/run.py --platform android --framework cocos \
  --target "$TARGET" --device "$DEVICE_SERIAL" --app "$COCOS_APP" \
  --profile cocos/configs/gameplay-scripted-creator3.json \
  --mode compare --tiers light --repetitions 1 \
  --duration-seconds 60 --warmup-seconds 0 --output "$RUN_DIR/compare"
```

This workflow check runs three sequential Light cases: SDK-off baseline, SDK with
Replay off, and SDK with Replay on. Android uses an ADB-reversed HTTP fixture.
The runner installs once, uses a fresh process per case, retains SDK storage,
observes upload settlement and collects each result.

All cases in this preserved-storage comparison use `cache_isolation: preserved`,
including the first baseline. `storage_initialization.first_run_in_host_storage`
records the separate host-history marker; it never proves that SDK storage is clean.
Historical first-baseline `fresh_install` markers are normalized only when an
identity-matched runner sidecar and complete preserved-process boundary verify
the actual policy. Raw files stay unchanged, and strict cache isolation remains
unverified. Equivalent baseline repetitions then form one report group.

With the default `--pending-upload-policy wait`, a pending case gets upload-only
recovery before the next case and final report. Recovery evidence is retained in
the matrix and matching run export, including the last case. A cache discard or
upload rejection remains a report concern after the remaining queue drains.

For repeated observations, choose a new batch directory, use `--repetitions 3`
and omit the duration/warmup overrides to retain the profile's 180 measured seconds
and 60 seconds warmup. Light alone produces nine cases; `--tiers light medium`
produces 18. Cocos compare includes Replay off/on by default.

### 3. Read the result

Open `$RUN_DIR/compare/matrix_report.html`. Keep `matrix.json`, per-case raw
artifacts and configuration records together. Reports show SDK-versus-baseline
and Replay-on-versus-off differences separately; missing measurements remain N/A.
One short run validates the workflow, not physical-device performance acceptance.

For both Android and iOS, `--mode compare --output "$RUN_DIR/compare"` writes
directly into that directory, without another timestamp/platform/random-ID layer.
The destination must be new or empty; an existing result is rejected before
device operations. The shared and direct Cocos runner entry points use the same
explicit-output rule for Creator 3 and Creator 2. Without `--output`, the runner
still creates an automatic execution directory and prints the actual report path.
Single runs and offline matrix plans retain their existing directory layouts.
Historical comparison bundles keep their original paths and remain readable.

For Word, install the optional dependencies in
[requirements-word.txt](../tools/perf/requirements-word.txt) and use the same matrix:

```sh
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/cocos-analysis.docx" --lang en \
  --acceptance-policy default --assessment-scope workload
```

## Run your own test

Copy a profile into ignored `cocos/configs/local/` and pass it explicitly through
`--profile`. Keep the Creator version matched to the build. Change one dimension
at a time and retain the same scene, workload and device for baseline pairing.

| Dimension | Where to configure it |
| --- | --- |
| Duration, warmup, repetitions and Medium rate | Common CLI options / profile `workload` |
| SDK sampling and supported native settings | Profile `sdk_config`; see [capabilities](configs/capabilities.json) and [parameter mappings](configs/parameter-mappings.json) |
| Log cache capacity | Profile `sdk_config.logger.logCacheLimitCount`; 20,000 records in both maintained Creator profiles, shared by Light/Medium and Replay off/on |
| Replay capture FPS and image policy | Profile `sdk_config.replay`; compare off/on under the same game workload |
| Game FPS, quality and scene | Profile `engine`; supported scenes depend on workload/adapter |
| Visible node creation/removal/destruction | Profile `engine.node_lifecycle`: `supply_wave_v1` or `none`; scripted gameplay only |
| Manual exploration | Open the Performance/Gameplay screen, configure Connection and Test settings, select a case and start |

### Scripted gameplay Light and Medium

The maintained [Creator 3](configs/gameplay-scripted-creator3.json) and
[Creator 2](configs/gameplay-scripted-creator2.json) profiles use
`gameplay_scripted_v1`. Each 60-second cycle has 45 seconds of battle and
15 seconds of results, including six moves and five shots.

| Inputs per measured minute | Light | Medium (50/s) |
| --- | ---: | ---: |
| Steps / HTTP requests | 30 | 3,000 |
| Prepared Logs | 23 | 3,000 |
| Actions / safe synthetic Errors | 13 / 0 | 2,970 / 30 |
| View entries | 2 | 2 |

Every request verifies a 4 KiB response. Both tiers keep the same game cadence;
Medium increases telemetry inputs. Baselines execute the same game and HTTP work
without initializing the SDK. Inputs do not equal uploaded SDK events.

Maintained profiles select `scenario_workload.admission_policy: business_reserved_v2`.
Business commands have an independent admission cursor and reserve eight of the
existing 256 in-flight slots; pressure inputs can occupy at most 248 slots.
The total limit and input budgets remain unchanged. Business commands may start
up to 1,000 ms after their planned time, with delays over 250 ms still recorded;
pressure inputs retain the 250 ms expiration rule. This deadline governs admission,
not HTTP completion. Commands beyond the deadline or total capacity remain missing
budget inputs; the scheduler does not retry or manufacture completed operations.
The business cadence is at least two seconds, preventing a backlog of executable
business commands within the one-second deadline.

`business-schedule.jsonl` records each command's planned/observed offsets,
operation, phase and admission/completion/failure outcome. Stress rows distinguish
business and pressure expiration/rejection and retain maximum business admission
delay. A completed business input includes its HTTP completion; operation budgets
record the actual scene operation independently. Reports expose both completed
throughput and individual game budgets, including moves, fires and rounds. The
composite achievement remains their minimum, so 17/18 moves remains 94.44%.

This policy records workload revision `cocos-gameplay-scripted-v2` and scheduler
`cocos_js_reserved_business_admission_v3`. Explicit retained profiles without the
policy keep `shared_v1` and the original revision. New and old revisions must not
share a baseline pair. Both Creators and both operating systems use this scheduler;
new physical-device runs are required to establish its performance acceptance.

Both maintained profiles enable `engine.node_lifecycle: "supply_wave_v1"`.
Each 60-second phase cycle creates four visible moving supply-crate nodes at
10 seconds, then calls `removeFromParent()` and `destroy()` at 20 seconds.
At most four crates are live. Light, Medium, SDK-off baseline, Replay off and
Replay on use the same cadence; the measured 180-second phase plans 12 creations
and 12 removals/destruction calls. This does not add SDK inputs or HTTP requests.
Projectiles and hit effects continue to reuse their preallocated slots.

The lifecycle clock resets separately for warmup and measurement, and is inactive
in preview and upload drain. An engine stall skips expired waves without replaying
a backlog. Existing `created_nodes` and `destroyed_nodes` frame counters record
actual operations; destruction counts are calls after detachment, while Cocos
finishes destruction at frame end. Initialization and reset cleanup remain outside
these measured counters. The applied engine definition records the preset, clock,
late policy and `space-patrol-scripted-lifecycle-v1` scene revision, so this workload
cannot be paired with the older scene as equivalent evidence.

Set `engine.node_lifecycle` to `none` in an explicit profile to omit the crates.
Retained profiles selecting an explicit scene without this field keep `none`;
they do not silently inherit the new workload. Creator 2 uses the same maintained
scene logic through its adapter on Android and iOS.

Use complete 60-second measured cycles, warmup of 0 or 60 seconds and `--threads 1`.
Light's stored rate value `1` selects the fixed script; its actual target is
30 steps/minute and `--light-rate` overrides are rejected. Defaults are three
repetitions, 180 measured seconds, 60 seconds warmup, eight logical producers
and at most 256 in-flight samples. Replay defaults to 1 capture FPS.

Scripted gameplay supports single/compare. Legacy scene/matrix planning needs an
explicit retained legacy profile; it does not reinterpret historical workloads.
`battle_3d`, dynamic resolution, shadows and postprocessing are unsupported.

## iOS target

For Creator 3, use one existing booted simulator and its matching Release `.app`.
Run the same comparison command with `--platform ios --target simulator`, its
explicit UDID and `--app /absolute/path/to/FTPerfCocos-mobile.app`. The runner
supplies the local workload fixture. Creator 2 simulator support has separate
limits in its [build guide](creator2/README.md#native-builds).
Choose a new `RUN_DIR` for each iOS batch and retain
`--output "$RUN_DIR/compare"`; its report is also
`$RUN_DIR/compare/matrix_report.html`.

For a physical iPhone, supply a locally signed `iphoneos` app, an explicit
CoreDevice ID and `--target device`. Keep the phone unlocked and trusted.
Start one fixture on the Mac's reachable LAN address in a second terminal:

```sh
python3 tools/perf/http_fixture.py --kind gameplay_scripted_v1 --host 192.168.1.10 \
  --port 8767 --output "perf-results/cocos/fixture-$(date +%Y%m%d-%H%M%S)/http-workload.jsonl"
```

Replace the example IP in both terminals. In the runner terminal:

```sh
export FT_PERF_HTTP_URL='http://192.168.1.10:8767/workload'
export FT_PERF_HTTP_WORKLOAD_ID='local-cocos-state-4k-v1'
sudo -v
```

This authorizes the default RVI traffic collection. Stop the fixture after
collection. Verified G1 evidence can be supplied with `--ios-gate`; otherwise
runs remain exploratory. See the [iOS acceptance gate](../ios/README.md#ios-acceptance-gate).

## Collection technology

| Layer | Technology and observations |
| --- | --- |
| Game host | TypeScript, Creator 3.8.8 / 2.4.9, official Guance SDK and Replay npm packages, native JSB bridges |
| Native integration | Shared Java/Objective-C collectors; Gradle on Android and CocoaPods/Xcode on iOS; [native SDK pins](native/sdk-versions.json) |
| CPU, memory and storage | Android `NativeResourceProbe` / iOS `PerfSystemMetrics`; CPU, PSS or footprint/RSS, threads, FDs and SDK cache occupancy |
| Game/frame behavior | `Component.update` intervals, scene operations and gameplay counters; callback FPS and frame-interval tails |
| Replay | Capture observer and recorded frame/image/segment evidence; observed saved frames are distinct from exact recording FPS |
| Traffic and uploads | Android UID counters; iOS simulator `nettop` or physical RVI/PKTAP; native SDK Diagnostics and upload-queue probes |
| Orchestration and reports | Shared Python scheduler, ADB / simctl / CoreDevice, JSON/JSONL exports and shared HTML/Word report model |

Memory and traffic sources retain OS-specific meanings. Engine callbacks do not
measure GPU presentation; Cocos XHR does not provide native iOS workload
`NSURLSessionTaskMetrics`. Missing observations are not filled with payload estimates.

## Support and further reading

Native builds and selected exploratory Android/iOS runs have been verified.
Creator 2 Android scripted Light/Medium cases and a legacy iOS Light pilot have
run; formal physical performance acceptance remains pending. SDK API returns,
Replay image observations and empty queues do not prove backend ingestion.

Pending uploads preserve the original process/storage. Follow the
[shared recovery policy](../tools/perf/README.md#starting-after-unfinished-uploads)
before starting another case. Automatic comparison resume, fresh-install automation
and compatibility/network modes are unsupported for this framework.

- [Creator 2.4.9 setup](creator2/README.md)
- [Shared runner and reports](../tools/perf/README.md)
- [Adoption status](../docs/adoption/ios-cocos-standard-adoption.md)
- [Repository overview](../README.md)
