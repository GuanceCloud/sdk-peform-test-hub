# Creator 2.4.9 performance host

This project adapts the Creator 3.8.8 example to Creator 2.4.9 under the shared
[performance standard](../../docs/standards/performance-project-standard.md).
`platform` in the shared CLI remains `android` or `ios`; `framework` is `cocos`.
Legacy device exports retain `platform=cocos` and `native_platform` so existing
normalizers can read them.

The host implements the same Performance and Gameplay screens, SDK-off baseline,
Light/Medium workloads and Replay off/on configurations. Package versions are
`@cloudcare/cocos-sdk` and `@cloudcare/cocos-session-replay` `0.1.0-alpha.7`, using
their `/creator2` entry points. Native SDK pins remain in
[`../native/sdk-versions.json`](../native/sdk-versions.json).

## Implementation and evidence

`../tools/prepare_creator2.py` materializes shared host scripts from
`../creator3/assets/scripts` into ignored `assets/scripts/shared/`. Edit the
maintained source or the explicit engine adapter, then run preparation again.
There is one workload/scheduler/settlement implementation and one shared report
calculation path. Project scenes, engine bindings, SDK lock and build inputs are
maintained source; generated scripts, installed SDK extension, native exports and
build products are ignored output.

| Area | Creator 2 mapping | Evidence |
| --- | --- | --- |
| Scenes | `Performance.fire`, `Gameplay.fire`; shared controller UUID | Scene-reference tests |
| UI geometry | `cc.Node.setContentSize` and `convertToNodeSpaceAR` | Engine declaration typecheck and adapter tests |
| FPS | `cc.game.setFrameRate/getFrameRate` | Adapter tests; measured callbacks retain their actual source |
| Native reflection | `jsb.reflection` to the shared host bridge | Android ARM64 and iOS physical legacy Light runtime pilots |
| Android activity | `Cocos2dxActivity`; existing runner activity alias | Idempotent generated-project integration test |
| iOS project | `proj.ios_mac`; shared Objective-C collectors and CocoaPods pins | Release compilation, local signing and physical legacy Light three-case pilot verified |
| Reports | Existing shared single-run/matrix HTML and Word generators | Synthetic model/section fixtures and exploratory iOS legacy Light report; formal acceptance pending |

Status is **implemented, with Android/iOS Release compilation and native
export/integration verified**.
TypeScript checks and deterministic execution tests do not establish native
runtime correctness or physical-device performance acceptance. Creator 2.4.9
successfully exported both scenes and scripts to web, Android and iOS JSB outputs,
then installed the pinned SDK bridge and shared native collectors. Device runtime
and measurements remain separate checks. Retain build logs under
`perf-results/cocos/`; never use a partially built directory as a runnable app.

The Creator 2 CLI needs `platform=android` or `platform=ios` explicitly alongside
`configPath`. Supplying the platform only inside that JSON leaves the editor's
internal route empty and fails with `exportSimpleProject` unavailable, including
for the official Hello World template. The maintained build entry point sets
both. Its success exit code is 0; Creator 3 retains its separate CLI contract.

## Prepare and open

From this directory:

```sh
npm ci
export COCOS_CREATOR2='/Applications/Cocos/Creator/2.4.9/CocosCreator.app/Contents/MacOS/CocosCreator'
python3 ../tools/prepare_creator2.py --creator "$COCOS_CREATOR2"
npm run sdk:install
npm run typecheck
npm test
```

Open this directory using **Creator 2.4.9** after preparation. The standalone
profile is `../configs/creator2-default.json`; the bundled profile must match it.
Engine declarations are copied from the selected local editor into ignored
`temp/creator.d.ts`. No editor binaries or declaration stubs are checked in.

## Native builds

From the repository root, use the existing build entry point:

```sh
export ANDROID_HOME='/path/to/existing/android-sdk'
export COCOS_PYTHON2='/path/to/existing/python2.7'
export JAVA_HOME='/path/to/existing/jdk17'
python3 cocos/tools/build.py --creator-version 2.4.9 \
  --platform android --target device --configuration Debug --jobs 1
```

Creator 2 native export requires Python **2.7**, including a `python` executable
beside the selected interpreter. The tool accepts `--python2` or
`COCOS_PYTHON2`, verifies the version, and prepends that interpreter's directory
only for the editor process. See the
[official Python prerequisite](https://docs.cocos.com/creator/2.4/manual/en/publish/short-tutorial-to-install-python.html).
The default installed-tool selections are NDK `22.1.7171670`, Android SDK 35,
build-tools `35.0.0`. Native integration upgrades the generated AGP `4.2.2` /
Gradle `6.7.1` template to AGP `7.4.2` / Gradle `7.6` so the pinned
`ft-plugin` `1.3.9-alpha01` can instrument the app. The plugin is reapplied after
exports; its symbol uploads are disabled and its version is recorded in run
metadata. Use JDK 17 so the bundled AndroidX Lint checks can load. Provide explicit overrides
only for compatible tools already installed on the machine. Native and Gradle
job counts are bounded by `--jobs`; start with 1. The script does not install
SDKs, editors, Python, JDKs or virtual devices.

`--export-only` exports and integrates the shared native collectors without
compiling. `--assets-only` requests native script/scene export without app
compilation; it does not certify a runnable host. A successful export records its
input identity; `--skip-export` refuses stale or differently configured exports.
Build logs and manifests go to ignored `perf-results/cocos/build-*/` directories.

The 2026-10-09 Android 12 ARM64 emulator pilot completed one matched baseline and
Light pair with this Release APK: 10-second warmup, 60-second measurement,
20 samples/s and Replay disabled. Each run completed all 1,200 samples with no
HTTP failures; Light observed a drained SDK upload boundary. Both used the same
`moving_2d` medium-quality scene, seed, workload fixture and preserved SDK storage.
SDK uploads used a host loopback synthetic intake with a test RUM app ID.
The shared matrix report retains raw-backed metrics and marks the result
inconclusive under the default three-repetition policy. This pilot establishes
Android baseline/Light execution and collection, not physical performance
acceptance, iOS runtime or production backend ingestion. Replay runtime now has
separate evidence from the scripted pilot described below.

The 2026-10-09 Android ARM64 Release build passed on Apple Silicon using the
existing NDK `26.1.10909125`, Gradle `7.6`, JDK 11 and Android SDK 35. The adapter
pins D8/R8 `8.3.37` ahead of AGP's embedded D8, following the
[R8 classpath override](https://r8.googlesource.com/r8/+/refs/tags/8.3.30#replacing-r8-in-android-gradle-plugin),
because the embedded version cannot read SDK 35 system classes.
Build-tools `30.0.3` satisfy the legacy AGP DX check; the selected
build-tools 35 AAPT2 executable runs on ARM64. This combination can be selected
without modifying installed editors or SDK tools:

```sh
python3 cocos/tools/build.py --creator-version 2.4.9 \
  --platform android --target simulator --configuration Release --jobs 1 \
  --android-ndk 26.1.10909125 --android-build-tools 30.0.3 \
  --android-aapt2 "$ANDROID_HOME/build-tools/35.0.0/aapt2" \
  --gradle '/path/to/existing/gradle-7.6/bin/gradle'
```

The default NDK 22 host compiler fails with `errno 86` on this Mac; preflight
rejects an unusable compiler before invoking Gradle. Workspace paths containing
spaces use an owned temporary native staging directory with reusable compiler
output. APKs and manifests are retained in the build's result directory.

For iOS, the same adapter exports `build/jsb-link/frameworks/runtime-src/proj.ios_mac`:

```sh
python3 cocos/tools/build.py --creator-version 2.4.9 \
  --platform ios --target device --configuration Release --jobs 1
```

Use an existing CocoaPods installation with its `xcodeproj` Ruby gem, Xcode and
a compatible Creator 2 engine toolchain. Device builds disable signing for the
build smoke check; installation needs local signing. Apple Silicon simulator
compatibility of the legacy engine remains unverified. There is no claim that
the Creator 3 ARM64 simulator build establishes Creator 2 support. Integration
reuses the CocoaPods Ruby interpreter and its gem environment, including the
private runtime in Homebrew's launcher.
Physical-device builds rearchive the installed engine's legacy ARM64 WebP objects
under the build result's `ios-compat/` directory before linking. This preserves all
objects while satisfying modern Xcode archive alignment requirements; the installed
engine remains unchanged. The build manifest records both archive hashes and the
object count. This does not establish simulator compatibility.
Before signing, the build refreshes `main.js`, `project.json`, `src/`, `assets/`
and `jsb-adapter/` from the same Creator export and verifies byte equality. Xcode
incremental resource copies can otherwise leave an old entry script referring to
a removed, content-hashed settings file, producing a black screen. The build
manifest records the copied resource hashes and referenced settings files.

The generated iOS project adopts a single UIKit scene. The adapter moves window
creation and C++ engine startup from `AppController`'s application launch callback
to the scene connection, and reuses the shared scene delegate to forward active
and background transitions. Repeated integration and Creator reexports preserve
this adaptation. This is required for apps built with the iOS 27 SDK: an unadapted
Creator 2 project fails during UIKit startup with
`UIApplicationEvaluateRuntimeIssueForNoSceneLifecycleAdoption`, before any test
export. See [Apple's scene lifecycle migration guide](https://developer.apple.com/documentation/uikit/transitioning-to-the-uikit-scene-based-life-cycle).

On 2026-10-11, the physical-device Release app compiled with Xcode 27.0 after
this archive adaptation. A retained copy passed strict code-signature verification
using an existing development certificate and a wildcard provisioning profile
authorizing the connected iPhone. The unsigned build and signing evidence remain
separate; no iOS workload or performance acceptance was established by that check.
Keep the physical iPhone unlocked and awake for each host-initiated launch. A
CoreDevice `Locked` launch rejection occurs before the case starts; the runner
reports the required unlock action and retains existing app storage.
The shared iOS host disables automatic screen locking when run monitoring starts,
covering warmup, measurement and upload draining. Once monitoring finishes, it
restores the prior idle-timer setting on the main thread. This does not unlock an
already locked device or prevent an explicit manual lock.
Interrupted runs retain an optional `stop_reason` in `summary.json`: `manual`,
`background`, or `scene_destroyed` identifies the controller event that stopped
the workload. Scene transition logs provide native lifecycle context. Completed
cases still end their owned process after export and upload settlement; a desktop
transition during the configured cooldown is expected.

## Shared runner

Use an explicit Creator 2 profile; the existing default continues to select 3.8.8:

```sh
python3 tools/perf/run.py --platform android --framework cocos --target device \
  --profile cocos/configs/creator2-runner-android.json --mode matrix \
  --suite core --tiers light medium --plan-only \
  --output perf-results/cocos/creator2-core-plan

# Once a complete integrated APK has been verified:
. ./.env.local
python3 tools/perf/run.py --platform android --framework cocos --target device \
  --profile cocos/configs/creator2-runner-android.json \
  --device "$ANDROID_SERIAL" --app /path/to/verified.apk --mode compare
```

Use `creator2-runner-ios.json` for iOS. Common CLI values override the explicit
profile, then shared/project defaults. Duration, warmup, cooldown, repetitions,
total samples/second and integer sampling percentages retain the existing
[parameter mappings](../configs/parameter-mappings.json). The engine version is
`extensions.cocos.creator_version` in v2 inputs. The host rejects another engine's
profile; shared validation rejects unregistered versions before device operations.
Threads must be 1. Logical concurrency is `extensions.cocos.workload.producer_count`
and `max_inflight_samples`, with bounded admission and asynchronous HTTP.

Supply Dataway/Datakit, token, RUM app ID and controlled workload URL using the
root `.env.example` contract in an explicitly sourced ignored local copy. They
map to private launch inputs and never to checked-in scene/configuration assets.
UI values remain memory-only; staged CLI cases bypass previous manual settings.

## Workloads, measurement and boundaries

The same fixed-seed static UI, moving 2D, node churn and bounded Gameplay v3
simulation run with and without the SDK. Warmup, measured work, HTTP completion,
upload drain and finalization are separate phases. The default measured duration
is 60 seconds, warmup 10 seconds, cooldown 15 seconds and three repetitions;
Light/Medium remain 20/80 total samples per second. This host does not reinterpret
Android's separate scripted browsing workload as Cocos samples.

Game commands, collisions and round transitions generate real game telemetry.
The baseline executes identical host work and HTTP while leaving the SDK
uninitialized. Replay requires RUM. Complete SDK configurations are compared;
independent module costs are not assumed. Total-overhead pairs require matching
engine version, build, workload, device and collector settings. A 2.4.9 run cannot
serve as the overhead baseline for 3.8.8.

Native collectors retain CPU denominators, Android PSS/iOS footprint, SDK event
cache occupancy and separately scoped traffic. Frame samples are engine
`Component.update` callback estimates, not verified display presentation counts.
Raw artifacts and metadata use the shared host schema. Missing measurements remain
null with a reason. Requested values are not promoted to verified SDK readback.

Upload settlement reuses the shared monotonic soft/step/hard policy, queue probes,
native transport diagnostics and Replay producer closure. A run with unfinished
uploads preserves its process/storage and `upload_pending`; live recovery and
forced carryover use the existing append-only evidence rules. Empty queues do
not prove backend ingestion. Do not reinstall, clear storage or kill a pending
uploader to start another case. One measured case consumes one app process.

`battle_3d`, dynamic resolution, shadows and postprocessing are unsupported by
this 2D adapter. Compatibility/network modes, destructive Crash/ANR triggers,
fresh-install automation and automatic matrix execution remain unsupported.
Formal iOS runtime, Replay capture/transport, physical-device performance and
in-app report geometry checks remain pending; a complete signed app alone does
not establish these checks.
An exploratory 2026-10-11 iPhone 17 Pro / iOS 27.0.1 pilot completed the legacy
Light baseline, Replay-off and Replay-on cases with one repetition, 10-second
warmup and 60-second measurement. Each case generated 1,200 measured samples;
both SDK upload boundaries settled, and Replay-on observed 70 saved images across
the run. The comparison batch is `device-light-replay-20261011-005858`, session
`20261011-005858-ios-ee0d25`. This verifies the corrected startup/resource packaging
and sustained runtime; it does not establish the scripted profile, strict physical
performance acceptance or backend ingestion.
Shared reports keep the eight standard sections, N/A reasons and separate
workload achievement/evidence validity assessments.

The bundled UI now starts with the explicit
[`gameplay-scripted-creator2.json`](../configs/gameplay-scripted-creator2.json)
profile. Its Light business script, Medium mixed inputs and UI layout are shared
with Creator 3.8.8. See the
[scripted gameplay contract](../README.md#scripted-gameplay-light-and-medium).
`creator2-default.json` and existing runner profiles retain legacy behavior.

A subsequent 2026-10-09 Android ARM64 emulator pilot completed the six scripted
Light/Medium baseline/Replay-off/Replay-on cases with one Release APK and one
60-second measured cycle each. All input budgets completed without HTTP failures
or expired inputs. Both Replay cases saved 53 images and all four SDK upload
boundaries settled. Object-pool activity was recorded in every case. This uses
local synthetic intake and retained SDK storage; iOS runtime, physical acceptance
and production ingestion remain unverified. See the shared host README for the
input scope and detailed counts.
