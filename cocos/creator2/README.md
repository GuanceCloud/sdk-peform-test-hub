# Creator 2.4.9 Performance Host

The Creator 2.4.9 adapter runs the same gameplay workloads, SDK comparisons and
native collectors as the [Cocos host](../README.md). Use this page for the older
engine's setup; use the parent guide for workload definitions and report reading.

## Quick start

### 1. Prepare the project

You need Creator 2.4.9, Node.js/npm, Python 3 and the target OS's native toolchain.
Native export also requires an existing **Python 2.7** installation with a
`python` executable beside the interpreter. All commands below run from the
repository root.

```sh
export COCOS_CREATOR2='/Applications/Cocos/Creator/2.4.9/CocosCreator.app/Contents/MacOS/CocosCreator'
export COCOS_PYTHON2='/path/to/existing/python2.7'
npm ci --prefix cocos/creator2
python3 cocos/tools/prepare_creator2.py --creator "$COCOS_CREATOR2"
npm run sdk:install --prefix cocos/creator2
```

Open `cocos/creator2` in Creator 2.4.9 after preparation. Shared scripts are copied
from Creator 3 source into ignored `assets/scripts/shared/`; edit the maintained
source or engine adapter and prepare again. Do not edit generated copies.

### Native builds

For Android, set the installed SDK/JDK paths and build with one job:

```sh
export ANDROID_HOME='/path/to/existing/android-sdk'
export JAVA_HOME='/path/to/existing/jdk17'
python3 cocos/tools/build.py --creator-version 2.4.9 \
  --platform android --target device --configuration Release --jobs 1
```

Defaults are SDK 35, build tools 35.0.0 and NDK 22.1.7171670. The builder adapts
legacy Gradle/AGP inputs for the pinned SDK plugin and bounds native/Gradle jobs.
On Apple Silicon, select an installed compatible NDK/AAPT2/Gradle combination;
the documented ARM64 emulator build uses:

```sh
python3 cocos/tools/build.py --creator-version 2.4.9 \
  --platform android --target simulator --configuration Release --jobs 1 \
  --android-ndk 26.1.10909125 --android-build-tools 30.0.3 \
  --android-aapt2 "$ANDROID_HOME/build-tools/35.0.0/aapt2" \
  --gradle '/path/to/existing/gradle-7.6/bin/gradle'
```

For iOS, use macOS, Xcode, CocoaPods and a compatible CMake toolchain:

```sh
python3 cocos/tools/build.py --creator-version 2.4.9 \
  --platform ios --target device --configuration Release --jobs 1
```

The iOS device app needs local signing before installation. Legacy engine support
on Apple Silicon iOS simulators remains unverified. The builder owns native
integration, scene-lifecycle adaptation and resource copying; it preserves the
installed editor. Build logs, manifests and artifact paths are retained under
`perf-results/cocos/`. Export-only output is not a runnable app.

The builder checks that the exported main script bundle contains the public
storage-policy and first-run observation fields. Creator 2 can return success
with a cached script bundle while its imported scripts have already changed;
this check rejects that stale export instead of marking the app ready. Refresh
the editor's script imports before rebuilding. This is a storage-metadata
contract check, not a general proof that every compiled script matches its source.

Android integration declares exported assets as Gradle inputs and synchronizes
the Cocos-owned asset paths on changes. The builder also compares APK resources
byte-for-byte with that export, preventing Gradle's legacy asset-copy hook from
silently packaging stale scripts. Native compiler caches remain reusable.

### 2. Run and inspect a comparison

Prepare the [shared environment](../../README.md#shared-runtime-environment), then
select one existing Android device and the completed APK:

```sh
. ./.env.local
adb devices -l
DEVICE_SERIAL='<device-serial>'
COCOS_APP='/absolute/path/to/built-creator2-release.apk'
TARGET=device # Use simulator with the matching emulator build.
RUN_DIR="perf-results/cocos/${TARGET}-light-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework cocos \
  --target "$TARGET" --device "$DEVICE_SERIAL" --app "$COCOS_APP" \
  --profile cocos/configs/gameplay-scripted-creator2.json \
  --mode compare --tiers light --repetitions 1 \
  --duration-seconds 60 --warmup-seconds 0 --output "$RUN_DIR/compare"
```

Open `$RUN_DIR/compare/matrix_report.html`. This runs baseline, Replay off and
Replay on with the same game inputs. Always pass the Creator 2 profile: the shared
runner defaults to Creator 3 and rejects mismatched engine profiles. For repeated
observations, use three repetitions, omit duration/warmup overrides and choose a
new batch directory. For iOS, follow the [Cocos iOS workflow](../README.md#ios-target)
with this same Creator 2 profile and a signed Creator 2 app.
Both native targets write comparisons directly into the explicit `--output`
directory; no additional execution-ID directory is appended. The destination
must be new or empty. Historical bundles retain their existing paths.

## Collection technology and scope

| Layer | Creator 2 implementation |
| --- | --- |
| Host | TypeScript, `Performance.fire` / `Gameplay.fire`, engine-specific UI/FPS adapter |
| SDK | Official `@cloudcare/cocos-sdk` and `@cloudcare/cocos-session-replay` packages through `/creator2` entry points; versions pinned in [package-lock.json](package-lock.json) |
| Native bridge | `jsb.reflection`, Android `Cocos2dxActivity`, iOS Objective-C bridge; shared native dependency pins |
| Measurements | Shared Android/iOS CPU, memory, storage, traffic and upload collectors; engine frame intervals, gameplay counters and Replay observer |
| Reports | Shared JSON/JSONL schema and Python HTML/Word calculation path |

See [collection definitions](../README.md#collection-technology) and the
[scripted gameplay contract](../README.md#scripted-gameplay-light-and-medium).
An SDK-overhead baseline must match the Creator version, build, workload and
device; a 2.4.9 run cannot serve as the baseline for 3.8.8.

Android/iOS Release builds, Android scripted exploratory cases and an iOS legacy
Light pilot have been verified. Scripted iOS performance acceptance and backend
ingestion remain unverified. Keep unfinished uploaders and SDK storage intact;
use the [shared recovery workflow](../../tools/perf/README.md#starting-after-unfinished-uploads).
