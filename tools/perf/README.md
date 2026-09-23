# Shared performance runner

Run from the repository root:

```sh
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device booted \
  --mode compare --repetitions 1 --duration-seconds 60
```

## Common argument contract

| Argument | Meaning |
| --- | --- |
| `--platform ios\|android` | Operating system, independent of framework |
| `--framework native\|cocos\|unity\|flutter` | SDK integration/host framework; default native |
| `--target device\|simulator` | Physical or virtual device; simulator also means Android emulator |
| `--device` | Platform device identifier |
| `--app` | Built artifact for that platform, framework and target |
| `--mode single\|compare\|matrix\|compatibility\|network` | Test operation |
| `--scenario` | Workload selected in single mode |
| `--suite` | Configuration variants selected in matrix mode, default core |
| `--profile` | Adapter configuration; SDK-specific settings remain here |
| `--duration-seconds` | Measured duration per case, excluding warmup/cooldown |
| `--warmup-seconds` | Warmup per case |
| `--cooldown-seconds` | Gap between compare/matrix cases |
| `--repetitions` | Times each configuration is repeated, not total case count |
| `--light-rate` / `--medium-rate` | Target producer samples per second, summed across threads (1–500) |
| `--threads` | Producer threads (1–8) |
| `--log-sample-rate` / `--trace-sample-rate` | Integer percentage (0–100); Android SDK fractions are converted internally |
| `--fresh-install` | Back up history and reinstall before launch |
| `--plan-only` | Generate a matrix plan without launching a device |
| `--output` | Output location; the adapter prints actual result paths |

`single` executes one workload. `compare` pairs SDK-off/on workloads at light and
medium rates. Native iOS uses four isolated cases per repetition on either target;
native Android uses four cases in one process. Cocos uses six cases in one process
(two baselines and SDK light/medium with Replay off/on), which remains exploratory.
Native iOS `matrix` expands named suites with fresh installations per case;
Cocos currently supports matrix planning only. `compatibility` and `network` select functional checks, requiring the
appropriate profile and runtime endpoints. Neither compare nor core means all
functional checks or all suites.

Target must not change the requested test content. Capability differences must
be validated explicitly, never silently mapped to another mode. Suite catalogs
and profile schemas can differ by framework; the parameter names, units and
meanings must stay the same. Result validity still depends on environment and
measurement quality. Native iOS physical matrices require at least 60 seconds
per measured case; simulator results cannot establish physical performance.

Explicit CLI values override profile values; otherwise profile defaults apply.
`--seconds`/`--cooldown` and the previous iOS mode flags remain legacy aliases.
Use canonical `--mode` and unit-bearing arguments in new documentation/scripts.

## Adapter availability

| Platform/framework | Shared entry point |
| --- | --- |
| iOS/native | Implemented for physical devices and simulators |
| Android/native | Single, compare and compatibility on physical devices and emulators; matrix/network/fresh-install pending |
| iOS/Cocos | Single/compare on physical devices; matrix planning; iOS gate required to execute |
| Android/Cocos | Single/compare on physical devices and emulators; matrix planning; iOS gate required to execute |
| iOS or Android/Unity, Flutter | Reserved framework names; adapters pending |

Unsupported combinations fail before any device operation. Legacy Android
`scenario=all/stress` retain their three-case stress sequence. Explicit Android
`baseline/sdk_light/sdk_medium` now correctly execute only the requested scenario.
New adapters should use
`runner_cli.add_common_arguments` and `normalize`, preserving this contract.
The iOS shortcut `ios/tools/run.py` defaults to `--platform ios --framework native`.
Physical preflight and recovery use the same entry: `--preflight`,
`--resume <launch.json>`, or `--mode matrix --resume <matrix.json>`.
The former standalone iOS launch/matrix scripts have been removed; device
transports are internal modules. See `ios/README.md` for recovery constraints.

## Android/iOS behavior alignment

| Behavior | Shared entry point contract | Native/platform distinction |
| --- | --- | --- |
| No mode provided | `single`, `sdk_light` | Legacy Android ADB default remains `all` |
| Compare | Rate-matched 20/s and 80/s baselines; 4 native cases per repeat | iOS uses a fresh installation per case; Android runs baselines before SDK initialization in one process |
| Default duration | 60 seconds per case | Excludes warmup, cooldown and finalization |
| Warmup | 10 seconds per case; range 0–60 | Existing Android UI preferences remain in effect only for UI/legacy ADB |
| Repetitions / cooldown | 3 / 15 seconds | Only accepted in compare/matrix modes |
| Light / medium / threads | 20/s / 80/s / 2 | Rate is total per producer workload, not per thread or individual SDK event |
| Duration/rate bounds | 1–1800 seconds / 1–500 samples per second | Physical iOS matrices retain a minimum 60-second measurement |
| Baseline override | `--baseline-rate` only for single baseline | Compare uses rate-matched light/medium baselines |
| Sampling | CLI percentages 0–100 | Android intent/SDK fractions 0–1; iOS SDK integers 0–100 |
| Settings precedence | Explicit CLI > selected profile > bundled defaults | Android bridge sends all supported settings so saved UI state cannot leak into CLI runs |
| Connection | Same `FT_PERF_DATAKIT_URL`, `FT_PERF_DATAWAY_URL`, `FT_PERF_CLIENT_TOKEN`, `FT_PERF_RUM_APP_ID`, `FT_PERF_HTTP_URL` environment variables | No private credentials in profiles or launcher logs |
| Invalid input | Reject before device operations | Legacy Android ADB still normalizes numeric inputs; unified commands are strict |
| Compatibility | Run platform-specific functional checks | Android dependency/API probes differ from iOS UIKit/WKWebView navigation |
| Memory / network | Preserve source and units | Android PSS/UID traffic are not iOS footprint/device or workload traffic |
| Report | Preserve every case ID and repetition, never merge light/medium baselines | Android emits one flat run; iOS emits a parent comparison with nested runs |
| Finalization | Not counted as measured duration | iOS observes queue drain for up to 120 seconds; Android currently has no equivalent drain |

SDK switch details remain in platform profiles: FileDataStore is Android-specific;
Replay privacy and iOS cache controls must not be silently reinterpreted on Android.
The CLI's same sampling percentage does not imply the same SDK sampling unit or
identical event counts. Android/Cocos `compare` remains exploratory because it
reuses the process. iOS isolation alone is not device acceptance or proof of
server ingestion.

## Versioned iOS/Cocos profiles

`profile_contract.py` owns the common workload defaults/ranges, v2 configuration
resolution and v1 host adapters. Canonical examples live under `ios/configs/` and
`cocos/configs/`; project `capabilities.json` files are read before device access.
Their `parameter-mappings.json` files are maintained mappings checked against the
resolver. Native Android retains its existing profile schema in this migration.

V2 separates `platform` (OS) and `framework`; SDK settings live under
`extensions.ios` or `extensions.cocos`. Log/Trace sampling is 0–100 and Cocos
receives a fraction after explicit conversion. Cocos must select one producer
thread; eight logical lanes do not mean eight threads. Unknown or unsupported
settings fail before installation. Partial profiles inherit validated project
defaults; explicit CLI values take precedence. Routing stays in CLI arguments.

Each invocation writes `resolved-config.json` with requested/resolved inputs,
sources and unknown applied values. iOS places it in `invocations/<id>/` beneath
the output root; Cocos places it beside the plan/execution. Runtime credentials
are never accepted by these schemas. Raw host formats and historical outputs are
preserved. See the [adoption record](../../docs/adoption/ios-cocos-standard-adoption.md)
for report-format migration gaps and acceptance checks.

Android example (rebuild the APK after the runner changes):

```sh
python3 tools/perf/run.py --platform android --framework native \
  --target simulator --device emulator-5554 \
  --app android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk \
  --mode compare --repetitions 1 --duration-seconds 60 \
  --warmup-seconds 10 --cooldown-seconds 15 --light-rate 20 --medium-rate 80 --threads 2
```

For a physical Android device, change target to `device` and use its ADB serial.
Android requires an explicit serial and an app process that is not already running;
finish any active test and close the process first. Omit `--app` to use an already
installed, updated host. Results are pulled by an exact generated launch ID to
`perf-results/android/<launch-id>/run`, with `launch.json` beside it. A timeout leaves
the app running and prints the exact remote directory for later collection.
Fresh-install and automatic resume are not yet implemented for this adapter.

The Android legacy Word template assumes three scenarios and rejects new compare
runs rather than collapsing different baselines/repetitions. Use the generated
HTML report for compare mode; legacy three-scenario Word reports remain supported.

Android SDK transport traffic is normalized by `sdk_traffic.py` from
`sdk_diagnostics.json` and phase snapshots in `stress.jsonl`. Both Android HTML
and legacy Word use its values, scope notes and availability rules. This counts
completed SDK HTTP body observations, separately from UID/device/workload bytes;
window averages are not bandwidth peaks. See [Android traffic coverage](../../android/README.md#sdk-transport-traffic)
for versions, raw exports and current report limitations.
