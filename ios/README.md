# iOS SDK Performance Tests

A UIKit host for comparing Guance iOS SDK configurations, with CPU, memory,
frame, storage and traffic observations plus UIKit/WKWebView functional probes.
The host requires iOS 15 or later. SDK versions are pinned in
[Podfile.lock](FTPerfTestApp/Podfile.lock).

## Quick start

### 1. Prepare the environment

Use macOS with Xcode, XcodeGen, CocoaPods and Python 3. Select one existing booted
simulator; the runner does not create or boot one. Check host memory/disk before
building, use one build job and run cases sequentially. All commands below run
from the repository root.

```sh
xcrun simctl list devices booted
SIMULATOR_UDID='<existing-booted-simulator-UDID>'
SIMULATOR_APP="$PWD/ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app"
```

Prepare and load the [shared runtime environment](../README.md#shared-runtime-environment)
with your test connection and native iOS RUM app ID.

### Xcode project generation

```sh
(cd ios/FTPerfTestApp && xcodegen generate && pod install)
```

[project.yml](FTPerfTestApp/project.yml), `Podfile` and `Podfile.lock` are the
maintained build inputs. Regenerate after changing project settings or source-file
references; reuse the workspace for ordinary source edits. Open the generated
`FTPerfTestApp.xcworkspace` in Xcode. Generated projects, Pods and build outputs
are ignored; changes made only in Xcode project settings can be overwritten.

### Build and run

Build a Release simulator app without starting another simulator:

```sh
(cd ios/FTPerfTestApp && xcodebuild -workspace FTPerfTestApp.xcworkspace \
  -scheme FTPerfTestApp -configuration Release -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' -jobs 1 \
  -derivedDataPath build/DerivedData CODE_SIGNING_ALLOWED=NO build)
```

Run one matched Light pair:

```sh
. ./.env.local
RUN_DIR="perf-results/ios/simulator-light-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode compare --tiers light --repetitions 1 \
  --profile ios/configs/runner-default.json --light-rate 3 \
  --duration-seconds 60 --warmup-seconds 10 --cooldown-seconds 15 \
  --output "$RUN_DIR/compare"
```

The runner installs/launches the app, supplies a controlled 512-byte HTTP fixture,
runs an SDK-off baseline and the selected SDK configuration at 3 samples/s,
observes upload settlement and collects results. The default SDK configuration
includes Replay. One repetition checks the workflow; change `--repetitions` to
`3` and choose a new batch directory for repeated observations.

### Export and reports

Open `$RUN_DIR/compare/matrix_report.html`. Keep `matrix.json`, raw runs under
`runs/<run_id>/` and companion JSON files together. The report distinguishes
workload achievement, evidence validity and delivery status. Simulator results
remain exploratory.

For Word, install the optional dependencies in
[requirements-word.txt](../tools/perf/requirements-word.txt), then use the same matrix:

```sh
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/ios-analysis.docx" --lang en \
  --acceptance-policy default --assessment-scope workload
```

Use `--lang zh` for Chinese; keep language, assessment scope and acceptance policy
consistent when generating both formats. See the
[report reference](../tools/perf/README.md#selecting-the-report-entry-point).

## Run your own test

Copy a profile into ignored `ios/configs/local/`, edit it and supply `--profile`
explicitly. CLI options override profiles; saved app settings do not override
shared-runner requests. Keep workload, host build and device fixed when comparing
SDK settings, and write each comparison to a new batch directory.

| Goal | Configuration |
| --- | --- |
| Repeated Light/Medium load comparison | `runner-default.json`; Light/Medium default to 20/80 samples/s, while the quick start explicitly selects Light 3/s |
| Browsing with page changes and network images | [native-browsing.json](configs/native-browsing.json) |
| Replay's incremental cost | Add `--compare-replay` to compare baseline → Replay off → Replay on per tier/repetition; RUM must be enabled |
| One functional/performance observation | `--mode single --scenario baseline`, `sdk_light` or `sdk_medium`; a standalone run has no automatic baseline link |
| Manual exploration | Configure connection/workload in Settings, then start a case and export from the app |

For the quick-start profile, both tiers with three repetitions produce 12 cases;
adding `--compare-replay` produces 18. Cases use fresh processes with retained
SDK storage. New processes do not establish clean-cache isolation.

### Scripted browsing and mixed inputs

The browsing profile uses the same `native-browsing-v5` input plan as
[Android](../android/README.md#scripted-browsing-and-mixed-input-workloads):
180 measured seconds, 60 seconds warmup, three repetitions, 30 Light steps/minute
or 50 Medium samples/s. It preserves page/scroll/image cadence while Medium adds
synthetic telemetry, including 1% safe Error inputs at the default rate.

Default performance profiles set `FTLoggerConfig.logCacheLimitCount` to 20,000
records for Light/Medium and Replay-off/on cases. Override
`extensions.ios.sdk_config.FTLoggerConfig.logCacheLimitCount` explicitly when
testing another capacity. Dedicated cache-policy matrix cases retain their
explicit small-capacity overrides.

Use complete 60-second measured cycles and warmup of 0 or 60 seconds;
`--light-rate` is unsupported. Simulator single/compare supplies the browsing
fixture automatically. Manual and physical runs need a reachable fixture as
shown below. SDK API calls and displayed images do not prove backend ingestion.

## Physical-device testing

Use one connected, unlocked and trusted iPhone with a signed Release `iphoneos`
app. Build from the generated workspace using your configured signing team:

```sh
TEAM_ID='<configured-signing-team-id>'
(cd ios/FTPerfTestApp && xcodebuild -workspace FTPerfTestApp.xcworkspace \
  -scheme FTPerfTestApp -configuration Release -sdk iphoneos \
  -destination 'generic/platform=iOS' -jobs 1 \
  -derivedDataPath build/DeviceDerivedData \
  DEVELOPMENT_TEAM="$TEAM_ID" CODE_SIGN_STYLE=Automatic build)
DEVICE_APP="$PWD/ios/FTPerfTestApp/build/DeviceDerivedData/Build/Products/Release-iphoneos/FTPerfTestApp.app"
xcrun devicectl list devices
DEVICE_ID='<CoreDevice-ID>'
python3 tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --app "$DEVICE_APP" --preflight
```

Preflight checks device/signing readiness, not network reachability. For a
browsing comparison, start one fixture in a second terminal from the repository
root, replacing the example IP with the Mac's device-reachable LAN address:

```sh
python3 tools/perf/http_fixture.py --kind browsing_v4 --host 192.168.1.10 \
  --port 8767 --output "perf-results/ios/fixture-$(date +%Y%m%d-%H%M%S)/http-workload.jsonl"
```

In the runner terminal, load the connection settings and use that same address:

```sh
. ./.env.local
export FT_PERF_HTTP_URL='http://192.168.1.10:8767/workload'
export FT_PERF_HTTP_WORKLOAD_ID='local-browsing-4k-16k-images-v4'
sudo -v
RUN_DIR="perf-results/ios/device-light-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --app "$DEVICE_APP" \
  --profile ios/configs/native-browsing.json --mode compare --tiers light \
  --compare-replay --repetitions 3 --output "$RUN_DIR/compare"
```

This schedules nine cases. `sudo -v` authorizes the default USB RVI/PKTAP traffic
collector; the runner maintains cached authorization during the campaign. Stop
the fixture with Ctrl-C after collection. Physical performance acceptance remains
pending; a signed build or successful export does not establish acceptance.

## Collection technology

| Layer | Technology and observations |
| --- | --- |
| Host and build | Objective-C, UIKit/WKWebView, XcodeGen, CocoaPods; Guance Agent, Replay and Diagnostics |
| CPU and memory | `getrusage`, Mach `task_info`/`task_threads`; process CPU, physical footprint, RSS and thread count |
| Frame timing | `CADisplayLink` intervals; callback FPS, P95/P99 and slow-interval ratio |
| Storage and process state | Read-only SDK SQLite/WAL/SHM/journal sizes, run-directory sizes and FD enumeration |
| App traffic | PID-scoped `nettop` on simulator; attributed IP packet sizes from USB RVI/PKTAP + `tcpdump` on physical devices |
| Workload and delivery | `NSURLSessionTaskMetrics`, SDK Diagnostics and queue probes; separate HTTP, SDK-body and settlement evidence |
| Orchestration and reports | Python + `simctl`/CoreDevice `devicectl`; JSON/JSONL exports and shared HTML/Word calculations |

Frame callbacks are not GPU presentation timing. App traffic, workload bytes and
SDK upload bodies have distinct scopes. Missing metrics stay unavailable;
resource sampling can be delayed by a main-run-loop stall. Raw files retain
measurement source and coverage for interpretation.

## Supported workflows

`single`, `compare`, UIKit/WKWebView compatibility and controlled network probes
are implemented. Matrix planning is available; matrix execution and fresh-install
comparisons remain blocked by the SDK delivery barrier. Three simulator Light
pairs at 3/s were verified on 2026-10-08 with SDK `1.6.8-alpha.9`; that evidence
does not certify other loads or physical devices.

Unsettled uploads retain the process and storage. Follow the
[recovery policy](../tools/perf/README.md#starting-after-unfinished-uploads);
automatic comparison resume is unavailable. Physical launch checkpoints can be
recollected without starting another case. Empty queues do not prove ingestion.

### iOS acceptance gate

Formal G1 acceptance is separate from exploratory testing. Populate a retained
physical-evidence package using
[acceptance-manifest.example.json](configs/acceptance-manifest.example.json), then
run `python3 tools/perf/verify_ios_gate.py <package>/manifest.json --output <package>/ios-gate.json`.
The audit requires repeated physical Release evidence, matched baselines,
configuration/coverage and reviewed functional checks. See the
[adoption record](../docs/adoption/ios-cocos-standard-adoption.md) for remaining gaps.

- [Shared runner, profiles and reports](../tools/perf/README.md)
- [Measurement standard](../docs/standards/performance-project-standard.md)
- [Repository overview](../README.md)
