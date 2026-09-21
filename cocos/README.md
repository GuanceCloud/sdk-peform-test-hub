# Cocos performance test host

The Creator 3.8.8 project is implemented using **both** official npm packages,
`@cloudcare/cocos-sdk` and `@cloudcare/cocos-session-replay`, pinned to
`0.1.0-alpha.7`. Initial iOS Release and Android Debug native builds passed.
Physical-device measurements have not run: the iOS acceptance gate remains pending.

## Configuration

- [Standalone profile](configs/standalone-default.json)
- [Replay presets](configs/replay-presets.json)
- [iOS acceptance workflow](../ios/README.md#ios-acceptance-gate)
- [Shared configuration and report requirements](../docs/performance-project-standard.md)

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

`static_ui` and `moving_2d` are implemented. Actual particle counts and render
settings are recorded; unsupported 2D shadows/postprocessing are identified.
`battle_3d`, Creator 2.4, Hybrid tuning and automatic Cocos matrix execution remain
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

Defaults target both native platforms, light workload and three repetitions.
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
  -derivedDataPath ../../DeviceData CODE_SIGNING_ALLOWED=NO build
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
drain. Stop cancels the active HTTP request; backgrounding stops the run. The next
launch marks unfinished runs interrupted. History shows the path; Export latest
creates ZIP with an iOS share sheet or Android path for `adb pull`.

Structured output includes run/summary JSON, compatibility/stress JSONL, resource
samples/summary, frame samples and Replay samples. The pinned alpha.7 observer is
diagnostic evidence; missing metrics remain unavailable. Observed saved-frame FPS
is not the exact recording FPS. API-return counts do not prove SDK ingestion.

```sh
python3 tools/perf/generate_report.py <run_dir> --baseline <matching_baseline_dir>
python3 tools/perf/generate_matrix_report.py <run_dir_1> <run_dir_2> --output <report_dir>
```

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
