# Native iOS Performance Test Host

The UIKit host uses GuanceSDK Agent, Replay and Diagnostics `1.6.8-alpha.9`.
On 2026-10-08, three simulator baseline/SDK-Light pairs at 3 samples/s completed
with workload achievement and report evidence validity both passing in the shared
report. This verifies that recorded simulator workflow; it does not certify every
load, functional probe or target. Physical-device performance acceptance remains
pending. The host deployment target is iOS 15.

Run tests from the repository root through `tools/perf/run.py` with
`--platform ios --framework native`. The shared entry resolves profiles, selects
the device transport, schedules cases, observes upload boundaries, collects exact
run artifacts and generates HTML. Additional HTML/Word views use the same shared
report model and recorded baseline links.

Performance examples below use `runner-default.json`, the legacy mixed-sample
workload. Workload-specific profiles have their own input contracts; the dated
simulator verification applies to the profile and rates recorded above.

See the [shared runner guide](../tools/perf/README.md),
[performance project standard](../docs/standards/performance-project-standard.md)
and [adoption record](../docs/adoption/ios-cocos-standard-adoption.md).
The [Cocos guide](../cocos/README.md) describes the separate framework host.

## Scripted Browsing And Mixed Inputs

Select [native-browsing.json](configs/native-browsing.json) to use the same
`native-browsing-v5` input plan as Android. The default measured duration is 180
seconds, with 60 seconds of separate warmup, two producers, three comparison
repetitions and 15 seconds of cooldown. Counts below are **per measured minute**;
multiply by three for the default measured phase. Warmup is recorded separately.

| Input | Light | Medium |
| --- | ---: | ---: |
| Scheduled samples | 30 business steps | 3,000 mixed samples (50/s total) |
| Prepared Log messages, 256 ASCII bytes each | 23 | 3,000 |
| Action inputs | 13 business actions | 13 business + 2,957 synthetic actions |
| Synthetic Error inputs | 0 | 30 (replace synthetic Actions) |
| Page entries / scrolls | 3 / 8 | 3 / 8 |
| HTTP requests | 30 | 3,000 |
| Ordinary response bodies, 4 KiB each | 28 | 2,998 |
| Real PNG images, 128 × 64 and 16 KiB each | 2 | 2 |
| Total HTTP response body bytes | 144 KiB | 12,024 KiB |

Medium v5 replaces at most one synthetic Action per 100 samples with a safe
manual RUM Error. At 50 samples/s this gives 2,970 Actions + 30 Errors per minute;
Logs, HTTP requests, sample rate, UI cadence and response body bytes do not grow.
Business Actions are protected; custom rates can produce fewer than 1% Errors.
Synthetic Error inputs are recorded separately from execution failures and do not
trigger crashes. Saved v4 profiles keep the historical error-free mix.

Every Light step makes a request; image requests replace ordinary responses.
Medium embeds the same business/UI cadence in the higher-rate mixed stream.
The native moving marker remains visible and active. Log/Action input counts do
not claim server delivery: SDK-off baselines prepare the same inputs, render the
same views and perform the same HTTP requests without initializing the SDK.
The iOS adapter uses its manual Log, RUM Action/View/Resource and Trace APIs;
matching inputs do not imply identical SDK event counts or costs across platforms.

The scheduler preserves planned slots, skips expired slots rather than issuing
catch-up bursts, and records missing work. Reports derive Light's target from
30 steps / 60 seconds; the legacy light value `1` selects the tier only.
`--light-rate` is unsupported. Use complete 60-second measured cycles and warmup
of either 0 or 60 seconds. Medium rate overrides retain total samples/s semantics.
Baseline `--baseline-rate 1` selects Light; `--baseline-rate 50` selects the
default Medium plan, or use the configured Medium rate after overriding it.

For one existing booted simulator, the runner starts and closes the shared v4
loopback fixture automatically. For example, after the build/environment setup
below, run sequentially:

```sh
python3 tools/perf/run.py --platform ios --framework native --target simulator \
  --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --profile ios/configs/native-browsing.json --mode single --scenario sdk_light \
  --output perf-results/ios/browsing-light

python3 tools/perf/run.py --platform ios --framework native --target simulator \
  --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --profile ios/configs/native-browsing.json --mode compare \
  --output perf-results/ios/browsing-comparison
```

The same simulator is reused; neither command boots or creates one. Preserved
comparison pairs share the fixture identity, phase, cycle and page to reproduce
the same input pixels. Each image within a run changes both content and decoded
pixel hashes. The host disables URL caching, decodes and displays every accepted
image, and records those facts in `network-images.jsonl`. The profile enables
Replay image capture for synthetic images. Displayed images do not prove Replay
asset upload or backend ingestion. Missing images reduce workload achievement
even if the total sample count succeeds.

For manual UI runs, use **Settings → Workload → Input plan → Scripted browsing · 1% mixed errors**
and set **Connection → HTTP workload URL** to a reachable v4 fixture. Selecting
the preset applies the same duration/rates and unmasked synthetic-image setting;
saved legacy configurations remain readable. The preview appears above the moving
marker during a browsing run. Configure the existing SDK collection endpoint
separately.

For a physical device or manual UI run, keep one fixture running on the Mac's
actual device-reachable LAN address (replace the example address), then stop it
with Ctrl-C after the run and its exports finish:

```sh
python3 tools/perf/http_fixture.py --kind browsing_v4 --host 192.168.1.10 \
  --port 8767 --output perf-results/ios/manual-browsing/http-workload.jsonl
```

For physical CLI single and compare runs, explicitly export `FT_PERF_HTTP_URL` with that
`/workload` URL and `FT_PERF_HTTP_WORKLOAD_ID=local-browsing-4k-16k-images-v4`.
An uncontrolled public URL cannot satisfy the fixed input contract. Physical
compare uses the same retained-storage scheduler as simulator compare.
If the Mac changes Wi-Fi or its LAN address, restart the fixture and update
`FT_PERF_HTTP_URL` before starting a new comparison. Device/signing preflight does
not check the phone's HTTP reachability. The current browsing fixture closes
connections after each response to release its bounded workers; use a new matched
baseline after a fixture update rather than resuming failed cases.
The prior dated legacy simulator evidence does not validate this new workload.

The browsing fixture defaults to 16 connection workers; `--workers 256` can be
used for a bounded server-capacity comparison (supported range: 1-256). Workers
are created on demand rather than preallocated at the limit. This is
independent of the app's producer thread count. Use the same fixture setting for
all cases of a new comparison, and retain each fixture log separately.
The fixture explicitly requests a
256-connection listen backlog. `server_listen_backlog` is the requested setting;
the operating system can cap it below that value through `kern.ipc.somaxconn`.
The backlog buffers transient connection bursts;
it does not raise processing concurrency or guarantee the client's five-second
deadline. Workload records include active/peak workers and admission wait time.
`fixture_capacity` events identify exhausted worker slots and subsequent admission;
`fixture_response_failure` events identify disconnected or timed-out response
writes. These are host transport diagnostics, not SDK delivery receipts. Restart
an already-running fixture to load changes, and keep its old output as evidence.
An independent monitor also records capacity every second while the HTTP accept
loop is blocked. `server_accept_waiting_for_worker=true` means it is waiting for
a worker slot; the listen queue's actual occupancy is not measured. Peaks in each
record cover the fixture lifetime, so align live samples/events with run times.
Follow the existing log from another terminal without opening a second server:

```sh
python3 tools/perf/http_fixture.py --monitor --monitor-seconds 300 \
  --output perf-results/ios/<fixture-directory>/http-workload.jsonl
```

The final summary covers newly observed one-second samples. A short saturation
can fall between samples; use `worker_limit_reached` events as well. The displayed
last recorded sample is historical and does not count as a live observation.
Receipts and response-write outcomes also record validated synthetic request IDs
already sent by the native host, without saving arbitrary header values or URLs.
Match `measured-<index>` to `workload-failures.jsonl` within the case timestamps.
`fixture_response_complete` includes the write duration, but confirms only the
server socket write; it does not confirm client body receipt. IDs repeat in later
cases, so they must not be joined across the entire fixture log without run bounds.

Browsing runs with workload failures export `workload-failures.jsonl` beside
`stress.jsonl`. Each v1 record identifies the run, phase, sample index and failure
kind. HTTP failures include the system error domain/code, HTTP status, actual and
expected body sizes, and monotonic request duration. UI or image-processing failures
retain their own kinds. No request URLs, headers, payloads or error descriptions
are saved. The file is created only on failure; historical builds have no such
details. A comparison stops on an invalid measured case and prints its measured
failure counts and the details path when available. Rebuild the selected app to
enable these diagnostics; they do not change the workload or validity gate.

## Supported Workflows

| Operation | Simulator | Physical device |
| --- | --- | --- |
| `--mode single` | One baseline, SDK Light or SDK Medium case | Implemented; explicit device and signed Release app required; physical validation pending |
| `--mode compare` | Fresh-process matched cases with retained storage | Same shared schedule, including `--compare-replay`; explicit controlled HTTP fixture and signed Release app required; physical validation pending |
| `--mode compatibility` | UIKit/WKWebView and public API probes with the matching profile | Implemented transport; physical validation pending |
| `--mode network` | Log or RUM/Trace probes with their matching profile and controlled endpoints | Implemented transport; physical validation pending |
| `--mode matrix --plan-only` | Five suite plans without device operations | Same planning support |
| Matrix execution | Blocked by the delivery barrier | Blocked by the delivery barrier |
| `--preflight` | Unavailable; select one existing booted simulator | Read-only device check and optional signed-app validation |
| `--mode recover-uploads` | Observe the original running uploader | Same-process observation through the device adapter; physical validation pending |
| `--resume` | No automatic comparison/checkpoint resume | Collect the original single launch or attempted historical matrix checkpoints |

Planning support is distinct from execution support. The default mode is single
SDK Light. Supported single scenarios are `baseline`, `sdk_light` and `sdk_medium`.
No destructive Crash/ANR trigger is implemented. Preserved-storage workflows below
retain the same SDK data and do not use fresh installation as a workaround.
Queue emptiness, copied artifacts and successful builds do not authorize deleting
unconfirmed SDK data or establish strict performance acceptance.

## Prepare The Environment

Use macOS with Xcode, Python 3, XcodeGen and CocoaPods. Reuse one existing booted
simulator for the simulator session, or one connected, unlocked and trusted iPhone
for physical work. Do not create, clone or switch devices to get past a failure.
Before building, check host load, available memory and disk. Use one build job,
run cases sequentially, and stop temporary resources owned by the runner when its
command finishes.

From the repository root, identify the existing simulator and set its exact UDID:

```sh
cd "/path/to/ft-sdk-perform-test-hub"
xcrun simctl list devices booted
SIMULATOR_UDID='<existing-booted-simulator-UDID>'
SIMULATOR_APP="$PWD/ios/FTPerfTestApp/build/DerivedData/Build/Products/Release-iphonesimulator/FTPerfTestApp.app"
```

The runner requires the selected simulator to be booted and resolves it once for
a comparison. An ambiguous `booted` alias fails; examples use the explicit UDID.
This workflow does not boot a simulator or launch another instance.

### Runtime Environment

If `.env.ios.local` does not exist, copy the root [.env.example](../.env.example)
to that ignored path. Fill in real runtime connection values before loading it;
preserve an existing local file. Select Dataway plus client token, or Datakit,
and set the RUM app ID for the tested SDK/application.

```sh
set -a
source .env.ios.local
set +a
```

Export values in the same shell as the shared runner. No runner automatically
loads environment files. Runtime connection values use common `FT_PERF_*` names
and remain separate from credential-free profiles and generated configuration
records. Do not print them or put them in command arguments, reports or Git.
Simulator compare supplies its controlled workload HTTP fixture; physical compare
requires an explicit device-reachable controlled fixture. Usage/stress single runs
use `FT_PERF_HTTP_URL` when supplied, otherwise `https://example.com/`; the default
external request is a functional input, not a controlled performance fixture.
Network probes need the controlled endpoint contract described below.

## Xcode project generation

[XcodeGen](https://github.com/yonaskolb/XcodeGen) generates the Xcode project from
[FTPerfTestApp/project.yml](FTPerfTestApp/project.yml). CocoaPods dependencies are
pinned by `Podfile`/`Podfile.lock`; the current host includes Agent, FTSessionReplay
and Diagnostics from GuanceSDK `1.6.8-alpha.9`.

### Source of truth and version control

| File or directory | Purpose | Version control |
| --- | --- | --- |
| `FTPerfTestApp/project.yml` | Targets, source/resource references, build settings, generated Info.plist properties and schemes | Tracked; edit this file for project configuration changes |
| `FTPerfTestApp/Podfile` and `Podfile.lock` | CocoaPods dependency declarations and resolved versions | Tracked |
| `FTPerfTestApp/Sources/` and `Tests/` | Application and test source code | Tracked |
| `FTPerfTestApp/FTPerfTestApp.xcodeproj/` | Generated by `xcodegen generate` | Ignored |
| `FTPerfTestApp/FTPerfTestApp.xcworkspace/` and `Pods/` | Generated by `pod install` | Ignored |

Keeping the project specification instead of the generated project reduces
`.pbxproj` merge conflicts and makes configuration changes easier to review.
The configured source directories are scanned during generation, so new source
files can be included without manually adding Xcode file references.

For developers and coding agents:

- Change `project.yml` when adding targets, changing build settings or schemes,
  or updating source/resource references. Changes made only in Xcode's project
  settings may be overwritten on the next generation; copy intended changes
  back into the specification.
- After changing the specification or adding, removing or moving source files,
  regenerate the project and then run `pod install` to restore CocoaPods
  integration. Ordinary edits to existing source files do not require regeneration.
- Do not edit or commit the generated `.xcodeproj` or `.xcworkspace` directories.
- Open `FTPerfTestApp.xcworkspace` for development and builds after installing
  dependencies.

Generate the local project/workspace from the repository root when preparing a
fresh checkout or changing project references:

```sh
(cd ios/FTPerfTestApp && xcodegen generate && pod install)
```

Reuse installed dependencies and the existing generated workspace for ordinary
source edits. Record `xcodebuild -version`, `xcodegen --version` and `pod --version`
with build evidence. Xcode/XcodeGen versions are not pinned in `project.yml`;
a successful generation alone does not establish toolchain or device acceptance.

## Build and run

After project/workspace preparation, build the Release simulator app with one job:

```sh
(cd ios/FTPerfTestApp && xcodebuild -workspace FTPerfTestApp.xcworkspace -scheme FTPerfTestApp \
  -configuration Release -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' -jobs 1 \
  -derivedDataPath build/DerivedData CODE_SIGNING_ALLOWED=NO build)
```

The generic destination builds without starting another simulator. Keep build
outputs under the existing ignored `ios/FTPerfTestApp/build/` directory. Supply the
resulting `$SIMULATOR_APP` to the runner; it checks the app's bundle/platform and
owns installation/launch for the selected device. Rebuild when the host source or
bundled report/configuration assets change. Simulator Release observations remain
exploratory and do not replace physical-device evidence.

A physical run requires a correctly signed Release `FTPerfTestApp.app` built for
iphoneos. Configure the signing team in the maintained project settings and build
with the workspace for a physical target using one job. An unsigned simulator app
is not a physical artifact. The physical preflight below checks the supplied app;
it does not create signing credentials or establish device acceptance.

### Quick Simulator Workflow Check

Run one matched Light pair through the shared entry:

```sh
RUN_DIR="perf-results/ios/simulator-light-no-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode compare --tiers light --repetitions 1 \
  --profile ios/configs/runner-default.json --light-rate 3 \
  --duration-seconds 60 --warmup-seconds 10 --cooldown-seconds 15 \
  --output "$RUN_DIR/compare"
```

The runner executes SDK-off baseline at 3/s, then SDK Light at 3/s. Each case has
10 seconds warmup and 60 measured seconds with two producers. It collects both
runs, records their baseline link and writes
`$RUN_DIR/compare/matrix_report.html` and `matrix.json`. One repetition checks the
workflow; it cannot meet the default three-round report evidence requirement.

### Repeated Simulator Comparison

Use the same native iOS profile and a new output directory for the verified
lower-input Light workflow:

```sh
RUN_DIR="perf-results/ios/simulator-light-no-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode compare --tiers light --repetitions 3 \
  --profile ios/configs/runner-default.json --light-rate 3 \
  --duration-seconds 60 --warmup-seconds 10 --cooldown-seconds 15 \
  --output "$RUN_DIR/compare"
```

This schedules six sequential cases: three independent baseline/SDK-Light pairs
at 3 samples/s. Inputs are synthetic host workloads, not uploaded SDK events/s or
a measured production-user distribution. The Android SQLite preset is not an iOS
profile. Use `--tiers light medium` for both tiers: each repetition then has
baseline/SDK-Light plus baseline/SDK-Medium, giving 12 cases over three repetitions.
The selected iOS profile defaults Medium to 80/s; explicit rates override it.
The recorded 2026-10-08 verification covers the Light-only 3/s workflow.

Add `--compare-replay` for three configurations per selected tier: SDK-off baseline,
SDK Replay off, then SDK Replay on. With `--tiers light --repetitions 3`, this is
nine sequential cases; both tiers produce eighteen. RUM must remain enabled.
The current native app exports each Replay-on control link, and shared reports
retain the per-round baseline and Replay-off associations. Rebuild the selected
app before using this option. Other SDK settings and workload inputs remain the
selected profile's values. The original pair schedule remains the default.
The same option is implemented for physical compare, using the device transport
and an explicitly supplied reachable HTTP fixture. Native matrix execution and
fresh-install comparisons retain the SDK whole-round delivery gate.

The scheduler holds one device lock, starts a fresh process for each case, records
same-rate baseline links and retains SDK storage. It requires the previous history
to settle before normal continuation. A new process does not prove clean disk
caches. A failed case, drain timeout, discarded upload or invalid pairing stops the
sequence; partial reports are written when usable workload evidence exists.
Unfinished uploaders and their storage remain available. Preserved comparison
has no automatic checkpoint resume; inspect the evidence, use supported upload
recovery if available, then start new complete pairs in a new output directory.

For `runner-default.json`, compare owns a temporary loopback HTTP fixture with a
fixed 512-byte response.
It overrides `FT_PERF_HTTP_URL` and `FT_PERF_HTTP_WORKLOAD_ID` only for its cases;
SDK upload endpoints and credentials retain the supplied environment values.
`http-workload.jsonl` records fixture observations. The fixture stops when the
command exits. Standalone directories are not paired merely by placing them
beside each other.

### Standalone Performance Check

```sh
SINGLE_DIR="perf-results/ios/single-light-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode single --scenario sdk_light \
  --profile ios/configs/runner-default.json --light-rate 3 \
  --output "$SINGLE_DIR"
```

Single mode runs one selected workload and automatically collects it and generates
HTML. Use `--scenario baseline` with `--baseline-rate 3` for a standalone 3/s SDK-off
case, or `--scenario sdk_medium` with its intended Medium rate. A standalone case
has no automatically linked baseline and cannot replace a matched campaign.
Performance cases launch in fresh processes with retained storage. Saved UI
settings do not change their resolved configuration.

## Functional Checks Through The Shared Runner

Compatibility and network are separate modes with their matching profiles;
compare does not run these probes automatically. Use the same selected device,
build and explicitly loaded environment. Keep earlier active work and retained
uploads accounted for before any subsequent launch.

### UIKit / WKWebView Compatibility

```sh
FUNCTIONAL_DIR="perf-results/ios/functional-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode compatibility --profile ios/configs/native-compatibility.json \
  --output "$FUNCTIONAL_DIR/compatibility"
```

The deterministic sequence presents synthetic UIKit input/image fixtures, pushes
and pops a second controller, switches tabs and loads two local HTML documents.
It enables `FTWKWebViewHandler` before the first load and observes bridge injection
and `sendEvent` on both documents. This is a bridge fixture, not a complete browser
RUM SDK integration. Public Log/RUM/Trace/Replay probes retain API-return and
module-presence evidence separately from recording, upload and association.

Runs record `scenario=compatibility_ui`, `run_kind=compatibility`,
`compatibility.jsonl`, configuration and `summary.json`. Completion means the
callback sequence finished; it does not prove recorded Replay privacy or backend
ingestion. Disabled Replay checks are skipped. Missing callbacks fail after the
bounded observation window; stop/backgrounding retains stopped work. These probes
produce functional evidence rather than performance repetitions and do not
trigger crashes/ANRs or satisfy the physical gate.

### Log Transport Probe

Use a controlled test intake supplied by the runtime environment:

```sh
NETWORK_DIR="perf-results/ios/network-log-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode network --profile ios/configs/native-network.json \
  --output "$NETWORK_DIR"
```

The Log profile enables only custom Log with 100% sampling. It emits 12 synthetic
run/probe markers and observes automatic sync, or a bounded manual-flush window,
according to the profile. Native completion is distinct from independently
checking receiver observations. This command uses the supplied intake; it does
not start an alternate receiver or replace your configured SDK endpoint.

### RUM / Trace Association Probe

```sh
RUM_NETWORK_DIR="perf-results/ios/network-rum-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" --app "$SIMULATOR_APP" \
  --mode network --profile ios/configs/native-rum-network.json \
  --output "$RUM_NETWORK_DIR"
```

Supply `FT_PERF_HTTP_URL` as a controlled workload base URL without credentials,
query or fragment. Its `/rum-probe/<run_id>/<1..3>` routes must return exactly
512 bytes with HTTP 200. The profile enables only RUM and Trace at 100% sampling,
manual views/actions/resources and manual Trace headers with `autoSync=false`.
Three views/resources/actions and one synthetic nonfatal error are generated.
Native probe records, Trace/Span headers and uploaded SDK fields require their
own evidence; HTTP success alone does not establish association or ingestion.
Functional profiles do not accept common performance rate/duration overrides.

## Physical-device launch and recovery

Physical single and functional transports are implemented, but connected-device
execution/signing acceptance remains pending. They require an explicit CoreDevice
identifier and a signed Release app. Physical compare reuses the shared preserved
scheduler; new matrix execution and fresh-install comparisons remain blocked by
the pinned SDK's missing confirmed whole-round delivery barrier.

Identify the connected, unlocked/trusted iPhone and check its signed app:

```sh
xcrun devicectl list devices
DEVICE_ID='<CoreDevice-ID>'
DEVICE_APP='<absolute-path-to-signed-Release-FTPerfTestApp.app>'
python3 tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --app "$DEVICE_APP" --preflight
```

Preflight verifies the selected device and, when supplied, app bundle/platform,
embedded provisioning profile and code signature. If an already-paired iPhone has
no active CoreDevice connection in the inventory, the runner makes one bounded,
read-only `devicectl device info details` request before checking readiness again.
Both current and deprecated devicectl property fields are supported; pairing alone
does not establish readiness. Preflight does not install or launch,
check workload/upload reachability or establish that physical measurements pass
acceptance. It accepts no profile, workload/output overrides or test mode.

A single physical SDK-Light observation uses the same shared entry:

```sh
sudo -v
DEVICE_RUN_DIR="perf-results/ios/device-single-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --app "$DEVICE_APP" \
  --mode single --scenario sdk_light \
  --profile ios/configs/runner-default.json --light-rate 3 \
  --output "$DEVICE_RUN_DIR"
```

Use a controlled workload endpoint reachable from the iPhone when measuring;
a Mac loopback address does not identify the host from a physical device.
Physical compatibility/network probes use the same target/device/app arguments
with their matching mode/profile. A copied result remains pending physical
acceptance. The host deployment minimum is iOS 15; iOS 12–14 need a host change.

### Repeated Physical Replay Comparison

Build a signed Release app from the current sources with one job, using your
configured signing team and the existing workspace. For example:

```sh
TEAM_ID='<configured-signing-team-id>'
(cd ios/FTPerfTestApp && xcodebuild -workspace FTPerfTestApp.xcworkspace \
  -scheme FTPerfTestApp -configuration Release -sdk iphoneos \
  -destination 'generic/platform=iOS' -jobs 1 \
  -derivedDataPath build/DeviceDerivedData \
  DEVELOPMENT_TEAM="$TEAM_ID" CODE_SIGN_STYLE=Automatic build </dev/null)
DEVICE_APP="$PWD/ios/FTPerfTestApp/build/DeviceDerivedData/Build/Products/Release-iphoneos/FTPerfTestApp.app"
```

Reuse one connected, unlocked/trusted iPhone. Keep one browsing fixture running
in another terminal on the Mac's LAN address reachable from that iPhone, as shown
in the browsing setup above. Then, from the repository root:

```sh
set -a
source .env.ios.local
set +a
DEVICE_ID='<CoreDevice-ID>'
export FT_PERF_HTTP_URL='http://192.168.1.10:8767/workload'
export FT_PERF_HTTP_WORKLOAD_ID='local-browsing-4k-16k-images-v4'
sudo -v
RUN_DIR="perf-results/ios/device-light-replay-$(date +%Y%m%d-%H%M%S)"
python3 -u tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --app "$DEVICE_APP" \
  --mode compare --tiers light --compare-replay --repetitions 3 \
  --profile ios/configs/native-browsing.json \
  --pending-upload-policy wait --output "$RUN_DIR/compare" </dev/null
```

Replace the example LAN address with the reachable Mac address. The runner rejects
missing fixture identity and Mac loopback URLs before device operations. Legacy
`runner-default.json` comparisons instead require a 512-byte fixture and
`FT_PERF_HTTP_WORKLOAD_ID=local-fixed-512-v1`. Physical compare does not create a
loopback server automatically. `--wait-seconds`, when supplied, is the collection
budget for each case, not the entire comparison.

Each RVI case checks cached authorization with `sudo -n true` before attaching
the capture interface. Authenticate once with `sudo -v` in the caller's terminal.
The physical runner validates that cached authorization and refreshes it with
`sudo -n -v` every 60 seconds throughout the workflow, including upload drain,
report collection and comparison cooldown. It stops and joins the refresh helper
on completion, failure or interruption. The helper never prompts for passwords,
stores credentials or changes sudo policy. Missing initial authorization blocks
the workflow; refresh failure is reported and blocks the next comparison case.
Plans, preflight, recollection and runs with capture disabled start no helper.
An authorization check failure occurs
before capture/device launch and does not establish a BPF device-access failure.
Preserved comparisons have no checkpoint continuation: retain the failed batch
and choose a new output directory for a complete comparison.

Three Light repetitions schedule nine sequential cases: baseline, Replay off,
Replay on in each round. Omitting `--compare-replay` retains the two-case schedule;
selecting both tiers schedules eighteen cases with Replay comparison enabled.
The campaign holds the same device lock as single runs and historical matrices,
pins the signed app bytes, starts a new process per case and never uninstalls the
app or clears SDK storage. Upload policies and pairing checks use the same shared
code as simulator compare. A failed transfer, invalid pairing, active workload or
failed upload recovery stops the sequence and retains all existing evidence.

Outputs include `matrix.json`, `matrix_summary.json`, `matrix_report.html`,
native exports in `runs/<run_id>/`, and per-launch checkpoints in
`launches/<launch_id>/launch.json`. A collection timeout retains its checkpoint
and uploader. Collect that original launch with `--mode single --resume
<checkpoint>`; this operation does not launch another case or automatically
continue the comparison. Use a new output directory for a new campaign.
Preserved SDK storage keeps strict isolation and formal acceptance inconclusive.
Synthetic transport/report tests cover this workflow; completed real-device
campaign evidence is still pending.

Physical performance collection defaults to USB RVI plus Apple PKTAP/tcpdump.
Authenticate with `sudo -v` in the caller's terminal before testing; only the
collector uses noninteractive sudo. The runner binds capture to launch/run/PID
identity and exports sizes/process metadata without packet payloads. Totals sum
attributed physical-interface IP packet lengths, including transport/TLS/ACK and
observed retransmission overhead; they exclude link/radio, delegated/unattributed
traffic and duplicate interface taps. Peaks use complete one-second windows.
Missing coverage, drops or parse errors remain partial/unavailable. Explicit
`FT_PERF_IOS_NETWORK_CAPTURE=off` skips capture for diagnostics and leaves
application traffic unavailable. Authentication errors stop before installation.
These packet observations have a different byte layer from simulator nettop;
pairing across collectors is rejected. Keep network routing consistent within
any declared comparison.

### Resume Collection Of An Existing Physical Launch

After a timeout or disconnect, collect the original checkpoint through the same
entry, using its exact saved path and original device:

```sh
LAUNCH_MANIFEST='<absolute-path-to-original-launch.json>'
python3 tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --resume "$LAUNCH_MANIFEST" \
  --wait-seconds 180
```

Resume polls status and copies the original run without reinstalling, changing
its profile or starting another workload. It rejects app/profile/output/workload
replacements. Identity mismatches, changed raw artifacts and symbolic paths fail.
An exited uploader cannot be restarted through this collection operation. Existing
RVI evidence stays bound to the launch; resume does not start retrospective capture.
`--wait-seconds` changes this collection deadline, not measured duration or drain.

For an attempted historical physical matrix, collection-only recovery is available:

```sh
MATRIX_MANIFEST='<absolute-path-to-original-matrix.json>'
python3 tools/perf/run.py --platform ios --framework native \
  --target device --device "$DEVICE_ID" --mode matrix --resume "$MATRIX_MANIFEST" \
  --wait-seconds 180
```

The original case IDs, configuration hashes and launch checkpoints are retained.
This operation does not enable new physical matrix cases or prove delivery. Keep
its original evidence package and inspect unattempted cases as unexecuted.

## Upload Settlement And Same-process Recovery

After measured producers finish, the host joins requests, pauses Replay capture
while keeping its uploader alive, closes the RUM view and flushes before drain.
Measured CPU/memory and upload-tail observations remain separate. The pinned
native queue probe observes database records, nonempty Replay upload files and
SDK requests in flight. A 120-second soft window extends by 30 seconds on progress
up to 300 seconds; three readable empty one-second observations without rejection
or discard permit normal preserved-storage continuation.

The versioned boundary records workload completion, queue state and continuation
independently. Empty database files and Replay resource-ID metadata are not pending
uploads. Unknown event counts remain null. Queue settlement and transport success
do not establish backend ingestion or clean-cache isolation. Unreadable queues,
discarded batches and deadlines preserve the uploader/storage and block normal
continuation. Historical numeric-zero boundary encodings remain readable without
rewriting raw artifacts or relaxing the checks.

Observe an original completed workload's still-running uploader with the matching
runtime environment and original run ID:

```sh
RECOVERY_RUN_ID='<original-run-id>'
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device "$SIMULATOR_UDID" \
  --mode recover-uploads --run-id "$RECOVERY_RUN_ID" \
  --output "perf-results/ios/upload-recovery-$(date +%Y%m%d-%H%M%S)"
```

For physical recovery, use `--target device --device "$DEVICE_ID"`. Recovery
accepts no app, profile, fresh-install, preflight or resume replacement. It writes
append-only attempts and copies recovery evidence, leaving the original summary
intact. It terminates only the verified original process after settlement. If
that process exited, cold recovery is unsupported. After verified recovery,
start a new complete comparison in a new directory; simulator compare has no
checkpoint auto-resume.

The default previous-upload policy is `wait`. Explicit `fail` blocks immediately;
`force` requires a completed workload and closed producers, retains storage and
records carryover. It cannot override active work or authorize deletion. Carryover
keeps isolated overhead/acceptance inconclusive. See the
[shared policy](../tools/perf/README.md#starting-after-unfinished-uploads).

## Matrix Planning

Plan strict suites without device operations:

```sh
PLAN_DIR="perf-results/ios/matrix-plan-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --mode matrix --suite core --plan-only --repetitions 1 \
  --profile ios/configs/runner-default.json --output "$PLAN_DIR"
```

Use `--target device` for a physical plan. Suites are core, modules, sampling,
storage and privacy. The planner prints the actual manifest path beneath the
output root, with immutable generated profiles, case IDs, rates and baseline links.
A core plan has four cases per repetition at the selected Light/Medium rates.
Its proposed fresh-install isolation does not authorize execution or storage
cleanup. Both targets' new matrix execution remains gated; use compare on the
selected target for the implemented retained-storage campaign.

## Shared Configuration

Use [runner-default.json](configs/runner-default.json) for version 2 native iOS
inputs. [Capabilities](configs/capabilities.json) distinguish SDK, execution and
collector support; [parameter mappings](configs/parameter-mappings.json) document
host conversions. Explicit CLI values override explicit profile values, followed
by shared/project defaults. Routing fields remain CLI arguments. Saved UI settings
apply only to UI runs and do not affect shared-runner requests.

| Common option | Profile field | Shared default |
| --- | --- | --- |
| `--duration-seconds` | `workload.duration_seconds` | 60 measured seconds |
| `--warmup-seconds` | `workload.warmup_seconds` | 10 seconds |
| `--cooldown-seconds` | `workload.cooldown_seconds` | 15 seconds between compare/matrix cases |
| `--repetitions` | `workload.repetitions` | 3 in compare/matrix |
| `--baseline-rate` | `workload.baseline_rate_per_second` | 20 samples/s for a single baseline |
| `--light-rate` / `--medium-rate` | `workload.light_rate_per_second` / `medium_rate_per_second` | 20 / 80 total samples/s |
| `--threads` | `workload.thread_count` | 2 actual producers |
| `--log-sample-rate` / `--trace-sample-rate` | `sampling.log_percent` / `trace_percent` | Integer 100% |

Single baseline rate overrides apply only to `--mode single --scenario baseline`;
compare supplies each baseline's tier rate. Repetitions/cooldown apply only to
compare/matrix. SDK configuration belongs under `extensions.ios`, without
redefining common fields. Legacy version-1 native profiles remain accepted through
the adapter; the bridge receives its validated native format. Unknown fields,
conflicts and unsupported operations fail before device operations.

Each normal execution/plan invocation writes
`<output>/invocations/<id>/resolved-config.json`, with requested/resolved inputs
and field sources. `applied_config` remains unknown until host evidence is read.
The raw host's `effective_config` records public configuration getter values before
initialization and enabled modules. This is not live internal SDK readback or
server acknowledgement. Machine-specific/experimental profiles belong in ignored
`ios/configs/local/` and must be passed explicitly.

### Native SDK Cache And Privacy Settings

| SDK field | Default | Host validation |
| --- | --- | --- |
| `enableLimitWithDbSize` | false | Boolean; byte cap applies only when enabled |
| `dbCacheLimit` | 100 MiB | 30 MiB–1 GiB, in bytes |
| `logCacheLimitCount` | 5,000 | 1,000–2,147,483,647 records |
| `rumCacheLimitCount` | 100,000 | 10,000–2,147,483,647 records |
| DB / Log / RUM discard policy | discard new | Each module's native discard-new / discard-oldest enum |

Older v1 profiles missing these newly introduced cache fields receive the pinned
SDK defaults; unknown fields and missing original required fields remain errors.
Replay accepts both touch visibility levels, all three text/input privacy levels,
and all three image privacy levels from the public iOS SDK. Looser privacy settings
are intended for synthetic fixture content;
successful configuration mapping does not prove the recorded privacy outcome.

`effective_config` reads public configuration properties before initialization and
records which modules were enabled. Disabled module groups are omitted rather than
presented as applied. These values do not claim to be an SDK server acknowledgement
or a live query of every internal recorder setting.

## Host Status And Workload Semantics

During shared runs, the native host displays warmup, measured progress, drain,
errors and the selected run identity. Configuration is locked while running.
Stopping/backgrounding stops workload production and preserves its status;
workload completion is distinct from upload settlement. Read the collected
summary and manifest before scheduling further work. The same native animated
panel runs for baseline and SDK cases, providing changing view geometry; callbacks
do not guarantee recorded Replay frames. Match the host build and animation
workload when comparing observations.

The `runner-default.json` workload issues mixed Log/Action samples and asynchronous
HTTP across the configured
producer threads. Slow producer calls resume without an extra pacing interval
or a catch-up burst. Admission is bounded to 256 in-flight samples; rejections
are recorded. Warmup/measured boundaries wait for in-flight work before resetting
counters. Attempted, completed, failed, not-started, capacity-rejected and in-flight
counts remain distinct; completed + failed + in-flight equals attempted.
Issued rate uses the production window, while completed rate includes its HTTP
tail. Neither is an SDK upload or backend count. Sample, SDK call-fragment and HTTP
timings have separate scopes; SDK-fragment timing excludes HTTP waiting. Histogram
quantiles record their method and bounded bin error. Historical synchronous runs
retain their workload identity and are not silently paired with this scheduler.

## Collected Results

For a simulator comparison:

```text
<RUN_DIR>/compare/invocations/<id>/resolved-config.json
<RUN_DIR>/compare/matrix.json
<RUN_DIR>/compare/matrix_report.html
<RUN_DIR>/compare/matrix_summary.json
<RUN_DIR>/compare/resolved_acceptance_profile.json
<RUN_DIR>/compare/http-workload.jsonl
<RUN_DIR>/compare/runs/<run_id>/
```

Simulator single/functional runs copy their exact raw directory to
`<output>/<run_id>/` and print `run_dir`, status and report information. Physical
single/functional runs retain `<output>/<launch_id>/launch.json` and collect raw
runs under `<output>/<launch_id>/runs/<run_id>/`; the manifest records the exact
`run_dir` and `report` paths. Native raw results stay in
`Library/Application Support/ft-perf/<run_id>/` inside the test app container.
Use recorded identities, not a latest-result guess, for reporting.

| Artifact | Evidence |
| --- | --- |
| `run.json` | Build/SDK/device, workload, effective configuration and isolation identity |
| `summary.json` | Execution, workload completion, delivery and boundary status |
| `stress.jsonl`, `compatibility.jsonl` | Phase events, counts/timings or functional cases |
| `resource_samples.jsonl`, `resource_summary.json` | Resource observations and their coverage |
| `upload_boundary.json`, `upload-drain.jsonl` | Queue settlement and continuation evidence |
| `sdk_diagnostics.json`, `sdk-diagnostics/` | Original versioned Diagnostics exports |
| `sdk-upload-errors.jsonl` | Sanitized upload-error observations |
| `process-network/` | Simulator PID network counters and identity metadata |
| `rvi-network/` | Available physical capture metadata and attributed packet-size evidence |
| `report.html`, `report_summary.json` | Generated shared single-run view and normalized model |

SDK inner logs remain unavailable because no public callback is integrated.
No copied result implies delivery or performance acceptance. Preserve raw data,
failed attempts, manifests and companion files under ignored `perf-results/`.

## Export and reports

The runner collects its own exact runs and generates HTML automatically. Generate
additional comparison views from the same recorded matrix, from the repository
root with `RUN_DIR` from the selected campaign:

```sh
python3 tools/perf/generate_matrix_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/report" --lang zh \
  --acceptance-policy default --assessment-scope workload
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/report/ios-analysis.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

Use `--lang en` for English. Keep language, acceptance policy, assessment scope and
source matrix identical across formats. HTML writes `matrix_report.html`,
`matrix_summary.json` and `resolved_acceptance_profile.json`. Word writes the DOCX,
`.analysis.json` and `.acceptance-profile.json`; keep them together for reproduction.
To attach separately collected compatibility evidence, pass its exact raw directory
with `--compatibility-run` to both generators. Functional probes never enter
performance repetitions or baseline deltas.

For a single-run Word view, use the exact collected `run_dir`:

```sh
SINGLE_RUN_DIR='<absolute-collected-run-directory>'
REPORT_DIR="perf-results/ios/single-report-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/generate_word_report.py "$SINGLE_RUN_DIR" \
  --output "$REPORT_DIR/ios-single.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

Word requires the optional host dependencies in `tools/perf/requirements-word.txt`.
In Codex desktop, the bundled workspace Python runtime can provide them. Chinese
rendering requires an available CJK-capable font. HTML/JSON tooling has no Word
runtime dependency. A standalone run has no inferred pair. Report commands retain
invalid-input reasons and return nonzero when no completed workload has usable
measurements. Explicitly completed workloads with pending delivery can remain
exploratory observations; interrupted work and failed exports remain excluded.

### Reading The Shared Report

Reports follow the standard eight sections: Summary; Environment and versions;
Cases and configuration; Core performance; Comparisons; Specialized results;
Correctness and stability; Evidence and reproduction. Missing sections/metrics
retain an explicit reason. Execution, measurement, delivery and verdict are
separate dimensions; a saved success claim is not independent acceptance evidence.

The default workload scope evaluates two independent questions: target workload
achievement and report evidence validity. Throughput must reach at least 95% of
its target; sufficient core metric coverage and three independent analytical pairs
are required by the default repeated-evidence rules. Reaching the rate does not
make missing evidence valid. CPU, memory, frames, latency, disk, traffic and paired
differences remain descriptive values for user judgment, without default resource
budgets. Explicit engineering/acceptance scopes retain their separate policy views.

Keep both baseline loads distinct when both tiers are present. Group values are
medians of per-run duration-weighted means and per-run sampled peaks, with ranges
and valid counts. Calculate each eligible baseline/SDK difference before taking
its repetition median; subtracting displayed group medians is not that statistic.
Light-only campaigns have no Medium panel. CPU denominators remain labeled, and
iOS footprint/RSS is distinct from Android PSS. CADisplayLink FPS describes callbacks,
not presented or Replay-recorded frames. Historical same-process comparisons retain
their original isolation and cannot become strict overhead evidence.

Headline CPU peaks integrate interval-average counters into complete windows at
`measurement.sample_interval_ms`, normally 1000 ms. Short phase-boundary samples
contribute by duration; incomplete/uncovered windows do not become peaks. Preserve
raw maxima, window size/count and coverage in companion evidence. Memory/handle
peaks remain sampled observations. Missing values are not zero.

Network charts show application TX + RX, its eligible paired difference and SDK
RUM/Log/Replay HTTP body bytes, plus observed mean/peak bandwidth. Primary traffic
spans measured-work start through drain end, excluding warmup. HTTP body bytes
exclude headers/TLS/transport overhead and have a different scope from nettop or
RVI application totals; they are not an accounting equality. Workload HTTP,
device-interface counters, direction/phase detail and transport timelines remain
in raw/companion evidence and do not substitute for missing process observations.
Traffic/capacity uses decimal B/KB/MB/GB; memory uses binary KiB/MiB/GiB. Uploaded
SDK event counts require SDK-side evidence and remain distinct from generated API
calls and completed requests. Backend-received counts are outside test scope.

## SDK self-monitoring and shared framework collectors

Native simulator runs through the shared runner start one host `nettop` observer
for the launched PID, covering TCP/UDP including loopback. CSV, timestamped cumulative
counters and identity metadata are exported under `process-network/`. The collector
stops on failure while retaining an unsettled uploader. Settled runs collect through
`drain_complete` before terminating the owned app process.

Sampling is 1 Hz. Boundaries use the next sample with a maximum 1.5-second offset;
report evidence preserves actual durations/offsets. OS update latency limits
precision. Bytes are not reconstructed from SDK bodies. Missing access, closed or
partial capture windows retain unavailable/partial reasons and cannot supply paired
deltas. Physical capture uses the RVI policy described above.

Diagnostics starts before business SDK initialization and runs in both current
native SDK-off and SDK-on cases. Baseline leaves the business SDK uninitialized.
Its private diagnostic storage is separate from SDK queues and run exports. The
collector serializes SDK start/stop/export off the main thread, retains phase
snapshots and original exports, and never deletes, flushes or acknowledges business
SDK data. Diagnostic backlog counters are observations, not a current queue-empty
decision. Historical `not_required` baseline envelopes stay readable and do not
become zero-byte measurements. Include actual collector activation and costs when
interpreting paired differences.

`PerfSystemMetrics`, `PerfSDKDiagnostics` and `PerfSDKUploadMonitor` also provide
maintained native collection to the Cocos iOS bridge. Framework engine/scene and
Replay-capture observations retain their own provenance and run identity. Read
actual native SDK and collector versions from each run; the separate Cocos host's
pins and recorded acceptance status are documented in its own guide.

### Native Collection Coverage

New runs record the following additive fields in `resource_samples.jsonl` and
duration-weighted means, sampled peaks and coverage in `resource_summary.json`:

| Fields | Source and scope |
| --- | --- |
| `fd_count` | `/dev/fd` enumeration excluding the enumerator's own descriptor, with bounded `fcntl(F_GETFD)` fallback. Non-atomic process snapshot. |
| `network_total_rx_bytes_per_sec`, `network_total_tx_bytes_per_sec` | `getifaddrs(AF_LINK)` deltas over `en*`/`pdp_ip*` physical interfaces. Includes other apps; excludes VPN, loopback and peer-to-peer interfaces to avoid duplicate accounting. |
| `network_workload_rx_bytes_per_sec`, `network_workload_tx_bytes_per_sec`, `network_workload_bytes_per_sec` | Workload `NSURLSessionTaskMetrics`, headers plus encoded body across transactions/redirects. Charged on task completion; excludes SDK uploads, socket/TLS overhead and in-flight traffic. |
| `disk_sdk_database_bytes` | Logical size of `Documents/ZYFMDB.sqlite` plus `-wal`, `-shm`, `-journal`, source layout checked against GuanceSDK **1.6.8-alpha.9**. Excludes Replay storage and in-memory queues. No database records are read. |
| `disk_sdk_event_cache_bytes` | SDK event-cache logical occupancy. This SDK uses the same SQLite + WAL/SHM/journal files as the database component. Records `sdk_event_cache_files` with storage type `sqlite`, including retained history; excludes Replay, host outputs and memory queues. No fallback is applied to historical exports without the new field. |
| `collector_duration_ms` | Time spent gathering each resource sample; useful for observing measurement overhead. |

Raw resource rows retain interface counters, workload byte counters, transaction
metric task/missing counts, and `metric_availability` source/scope descriptions.
Interface-set changes, counter rollback/wrap and missing HTTP transaction metrics
create unavailable intervals instead of spikes or zero-filled observations.
Workload counters are separated by warmup/measured phase. Missing SDK database
files contribute zero size; unreadable or nonregular files produce unavailable.
Revalidate the database path when upgrading the pinned SDK.

Native device-interface and workload HTTP counters remain diagnostic evidence.
Shared reports obtain application totals from host PID-scoped nettop or physical
RVI/PKTAP evidence when available; native interface counters do not replace them.
Historical runs without matching host observations retain missing application
traffic. Incomplete measurements retain their coverage and ineligibility reasons.

`stress.jsonl` additionally separates `sample_attempted_count`,
`sample_completed_count`, `sample_failed_count`, and `completed_rate_per_second`.
Completed means the workload calls returned and any workload HTTP request had a
successful status. It does not establish SDK upload completion. Comparison
throughput prefers completed counts; older runs fall back to generated attempts.

Resource sampling still uses the main run loop; a stall can delay observations.
Raw CPU samples are interval averages. Shared headline CPU peaks use complete
windows at the recorded cadence; memory/FD/thread peaks are sampled observations,
and callback FPS is not GPU presentation timing.

## Verification

This documentation's runtime examples use the shared entry point. Offline profile,
adapter and collector regression checks are maintained beside the tools; they do
not start another test campaign or establish physical-device acceptance. For
maintainers, validate profiles from the repository root:

```sh
python3 tools/perf/validate_configs.py
```

Collector tests cover exports, byte counters, baseline handling, failed-export
preservation and rejected-upload settlement with local doubles. A build or offline
check does not establish real SDK delivery, Replay playback or a physical run.
Use retained run/build evidence when reviewing an actual campaign.

## iOS acceptance gate

The strict physical G1 audit is separate from the implemented exploratory simulator
workflow. Current native matrix/fresh-install restrictions are not lifted by generating
a plan or an HTML/Word report. Copy
[acceptance-manifest.example.json](configs/acceptance-manifest.example.json) into a
preserved ignored physical-evidence package and fill review checks only after
inspecting referenced build, compatibility, transport and lifecycle evidence.
Relative paths must stay inside that package.

```sh
EVIDENCE_PACKAGE='perf-results/ios/<physical-evidence-package>'
python3 tools/perf/verify_ios_gate.py "$EVIDENCE_PACKAGE/manifest.json" \
  --output "$EVIDENCE_PACKAGE/ios-gate.json"
```

The audit requires three physical Release runs per core case: baseline 20/s,
baseline 80/s, full SDK Light 20/s and full SDK Medium 80/s, each with at least
60 measured seconds, sufficient CPU/footprint coverage, required fresh-install
isolation and effective configuration, no failed required functional/HTTP cases,
and validated same-load baseline links. It rejects duplicate or simulator evidence.
This describes audit inputs, not permission or an implemented method for deleting
SDK storage to create them. Current simulator Light 3/s evidence does not pass G1.

Module/sampling, UIKit/WKWebView, Replay privacy, network and lifecycle checks need
review notes and nonempty referenced evidence. Hashes identify reviewed files;
the audit cannot replace review of what an artifact proves. Backend ingestion and
server-received counts are outside its scope. Only a satisfied audit writes
`verified`; incomplete packages remain `pending` and return nonzero. Physical
performance acceptance is still pending.

## Troubleshooting

| Condition | Current workflow |
| --- | --- |
| Simulator missing or ambiguous | Select the exact existing booted UDID; do not create or switch devices to bypass a failure. |
| App artifact rejected | Rebuild the matching Release platform artifact; physical work requires signing, simulator work uses the simulator bundle. |
| Profile/option rejected | Correct the common CLI/profile; physical preflight/resume accept no replacement workload/output. |
| Physical compare rejected | Check the signed Release app, explicit connected device, reachable controlled fixture and pending-upload evidence. Fresh-install compare remains gated. |
| Native matrix rejected | Use retained-storage compare or matrix planning; the pinned SDK has no confirmed whole-round delivery barrier for cache deletion. |
| Upload pending/unreadable | Preserve storage and process; use supported same-process recovery if the original uploader still exists. |
| Physical collection timeout/disconnect | Resume the saved launch checkpoint without changing identity or starting another workload. |
| Report missing or partial | Read the exact native summary and launch/matrix status; completed usable measurements are required for a report. |
| Application traffic missing | Inspect nettop/RVI collector identity, access and coverage; do not substitute workload or device-wide bytes. |

## Measurement contract v1

Native runs record build identity, workload definition, phase boundaries and a
versioned measurement contract. Resource means use measured duration weights;
headline CPU preserves its active-core denominator. Sample, SDK call-fragment and
HTTP timings retain scope/count/quantile method. Legacy fields are mapped only
when their source evidence exists; mismatched runs remain readable with their
ineligibility reasons. Shared HTML/Word uses the same report core. Old App exports
retain their recorded formats and isolation; they are not the test entry point or
current acceptance evidence.

Shared requirements: [Result and measurement contract](../docs/standards/performance-project-standard.md#5-result-and-measurement-contract).
