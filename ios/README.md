# iOS performance configuration

Status: native UIKit host, in-app metrics, JSON export and host-side HTML/Word reports
implemented. GuanceSDK 1.6.8-alpha.9 + Diagnostics has build, collector-test and
repeated simulator comparison coverage. On 2026-10-08, three baseline/SDK-light
pairs at 3 samples/s completed with workload achievement and report evidence
validity both passing in the shared report. This verifies the recorded simulator
workflow; it does not validate every load or target.
UIKit/WKWebView functional navigation and bridge probes are available separately.
Physical-device acceptance and the full compatibility/network matrix remain
pending. Simulator results do not satisfy the iOS performance gate.

Shared configuration and reporting requirements: [Performance project standard](../docs/standards/performance-project-standard.md).
For the framework host, see the [Cocos guide](../cocos/README.md).

## Shared contract adoption

Use [runner-default.json](configs/runner-default.json) for version 2 shared
inputs. [Capability declarations](configs/capabilities.json) separate SDK,
execution and collector support; [parameter mappings](configs/parameter-mappings.json)
record CLI-to-host conversions. The [adoption record](../docs/adoption/ios-cocos-standard-adoption.md)
documents verification and remaining report/acceptance gaps.

Explicit CLI values override the selected profile, followed by shared/project
defaults. The native default now uses **2 producer threads**, matching the shared
contract and the bundled UI profile. Existing profiles explicitly selecting 8
remain supported. Version 2 uses `platform: ios`, `framework: native`, integer
`sampling.log_percent` / `trace_percent`, and SDK settings under `extensions.ios`.
Version 1 `native-*.json` inputs remain supported through an explicit adapter;
the app still receives that validated format. Do not import v2 directly into the app.

Each shared invocation retains `invocations/<id>/resolved-config.json` beneath
its output root, including requested inputs, resolved values and their sources.
`applied_config` remains null until actual host observation is available; this
file is not proof that an SDK setting took effect. Routing fields (`platform`,
`framework`, `target`, mode and device) remain CLI arguments. Runtime credentials
remain environment-only. Local profile copies belong in `configs/local/`.

## App configuration and run status

The home screen separates run controls from configuration. It shows the selected
SDK-off/light/medium workload, duration/warmup/thread summary and a primary start
button. **Single run** runs the selected scenario; SDK-off has separate light/medium baseline rates. Running cases display
warmup, measured progress and finalization, disable configuration changes and
offer a red stop button. The terminal card reads persisted `summary.json` and
distinguishes completed, stopped and failed results, with start/end times and a
direct result/export action. Completion means the run ended, not that G1 or
backend ingestion passed.

**Performance isolation:** launch performance cases from the computer-side runner.
Each single case starts a fresh process and preserves SDK storage by default.
The launcher checks recorded upload settlement before replacing an existing
process. Native startup rejects reused processes and earlier SDK initialization.
`run.json` records the actual cache policy and pre-initialization database/cache
observations. Preserved-cache runs are exploratory, not clean-install acceptance.
Explicit `--fresh-install` still requires the stronger storage-disposal boundary;
queue settlement alone never authorizes deleting SDK data. Physical comparison and strict
matrix execution remain gated on whole-round delivery confirmation. Simulator
`--mode compare` supports exploratory pairs with verified settled-process boundaries.

**Upload boundary:** stopping the workload does not mean uploading has finished.
The host stops generating work, pauses native Replay capture (keeping upload
alive), closes the RUM view, and then flushes. Drain activity belongs to that
same run and is excluded from measured-phase performance statistics.
`workload_status`, `upload_completion` and `upload_boundary.json` record these
separate boundaries. Unknown pending/acknowledged event counts remain null.

Performance cases observe **queue drain** as partial delivery evidence. After
stopping producers and native Replay recording, the host uses a 120-second soft
window with 30-second progress extensions and a 300-second hard limit
for zero SDK database records, zero nonempty Replay segment/resource upload files,
and zero observed SDK HTTP requests in flight, across three one-second polls.
Empty database files/directories and Replay resource-ID metadata are not pending
uploads. Queue inspection is pinned to SDK 1.6.8-alpha.9 internals and runs during
the drain phase. The host synchronizes the RUM/logger producers and flushes the
in-memory log batch before checking the database. Three readable empty samples
with no discarded/rejected batches end the run as `completed`; the version 4
upload boundary records `queue_empty` and `next_round_blocked=false`.
The blocked flag is exported as a canonical JSON boolean. Shared readers retain
compatibility with earlier native schema-3 exports whose version-4 boundary uses
a numeric-zero encoding, without
changing raw history or relaxing queue/transport checks.
`delivery_status=unknown` in the raw summary is conservative; shared reports
evaluate SDK upload success and complete queue settlement to confirm upload.
Storage is retained and the next exploratory single case may start in a fresh process. Discarded batches or a configured timeout end as `failed`, retain
`workload_status` separately, preserve the uploader/storage and block continuation.
Transient failures remain counted; successful retries may settle once their
retained data drains. The boundary distinguishes `failed`, `timeout`, and
unavailable (`unverified`) evidence. Historical pending records are not silently upgraded; inspect them
separately before continuing on an existing installation.

The host observes the SDK HTTP client for Log/RUM and Replay without changing SDK
source. Optional filter/configuration fetches are excluded from upload counts;
their failures do not indicate rejected workload data. HTTP 400 status, endpoint path, time and response body are recorded in
`sdk-upload-errors.jsonl`, displayed in HTML reports and counted in
`upload_completion.http_400_count`. Configured credentials are redacted, and request
headers, request bodies and URL query strings are not recorded. A 400 is loss
evidence; an empty queue after a discard cannot authorize continuation.
`upload-drain.jsonl` records the queue observations. Old `unverified` results are
not retroactively treated as drained.

`--mode recover-uploads --run-id <original-run-id>` requests another queue
observation from the original running process. It writes append-only recovery
evidence and leaves the original summary intact. A process that has exited is
blocked from cold recovery until retained-queue compatibility is proven.

**Full comparison** is defined as a host matrix because iOS cannot safely undo
SDK hooks or restart its own process. Each repetition pairs baseline 20/s → SDK
light and baseline 80/s → SDK medium; the default plan contains 12 isolated cases.
Simulator `--mode compare` executes these cases without clearing storage, records
fresh-process boundaries, and generates matched exploratory differences. Physical
comparison and fresh-install matrix execution remain gated on complete delivery. Use
`--mode matrix --plan-only` to inspect the strict case plan. The in-app button points to the
host runner; it does not execute the old shared-process sequence.

Previously exported `same_process_preserved` reports remain readable in History;
they are exploratory and are not retroactively converted into isolated results.
Simulator device-interface traffic still includes unrelated host activity; clean
test storage does not make Device Network an SDK-only traffic measurement.
Current reports show combined application traffic (TX + RX), eligible matched
baseline differences and SDK RUM/Log/Replay HTTP body bytes, plus average/peak
observed bandwidth. Device-interface totals, network timelines, workload HTTP
detail and per-phase transport tables remain in raw artifacts and companion JSON.
They are not rendered as additional network charts or substituted for missing
application traffic.

Physical native performance runs now default to RVI + Apple tcpdump (`-k NPDI`)
instead of using proxy HTTP bodies as an application total. Connect the selected
iPhone over USB, unlock/trust it, and run `sudo -v` followed by the normal test
command in the **same terminal**. The runner uses noninteractive sudo only for
tcpdump; do not run the entire test/build as root. No phone HTTP proxy or CA
certificate is required. Disable the previously configured Wi-Fi proxy for a
direct-network comparison; keep the same routing for all paired cases.

Capture starts before launch and stops after native completion/drain. The runner
binds the devicectl launch PID to native run/launch identity and exports
`rvi-network/{metadata.json,packets.jsonl,capture.log}` beside the native evidence.
Only packet sizes/process metadata are retained, without packet payload files.
Totals sum attributed IP packet lengths on `en*`/`pdp_ip*`, including IP/transport/
TLS overhead, ACKs and observed retransmissions; they exclude link/radio overhead,
loopback/VPN duplicate taps and delegated/unattributed packets. They are not
Wi-Fi wire totals. Average bandwidth uses the native observation window; peak
bandwidth uses complete fixed one-second buckets. Missing coverage, parse failures
or kernel drops produce partial/unavailable observations and block traffic deltas.
Simulator nettop remains unchanged and uses a different byte layer. Both use the
same shared report chart area; pairing across collectors is rejected.

`FT_PERF_IOS_NETWORK_CAPTURE=off` explicitly skips physical capture for diagnostics
with unavailable application traffic. Authentication failures stop before app
installation/launch. On interruption, capture evidence is retained and only
runner-created RVI interfaces are removed; `--resume` attaches original evidence
without starting a new retrospective capture. Existing mitmproxy observations
remain SDK HTTP body diagnostics and are not converted to IP packet totals.

**View results** opens the comparison report (CPU, footprint, callback FPS,
throughput and matched baseline deltas). Completed repeats use medians; failed
and incomplete cases remain visible but are excluded from aggregate values.
**Export** includes `report.html`, `comparison_summary.json`, `comparison.json`
and all raw per-case data under `runs/` in one ZIP.

**History** lists every saved result and its disk size. Select an item for
**View report**, **Export** or **Delete result**. **Clear all** deletes saved test
records, nested comparison cases/reports and temporary ZIP copies after a
confirmation. **Clear export cache** removes only temporary ZIPs. Both preserve
test settings and the SDK upload database; copies exported outside the app and
Mac `perf-results/` directories are independent. Cleanup is unavailable during a
run, and storage APIs reject active records and paths outside the history root.

**Test settings** opens native grouped forms: connection, workload, SDK modules,
sync/upload, sampling percentages and Replay privacy. Like the Android host,
common values can be changed without editing JSON. Saving validates the same
`PerfConfig` contract used by automation. Replay/RUM switches maintain their
dependency. Non-connection profile fields persist locally; private connection
values remain in memory and the home screen does not display them.

All app UI labels, states and actions use English. Typography uses a 24 pt status
heading, 17 pt body/actions, 15 pt field labels and 14 pt helper text at the
default text size, with Dynamic Type support. Compact workload choices scale
up to 18 pt; long privacy values appear below their labels. Section descriptions
size to their content, including when the system text size increases.

Advanced settings retain JSON file import and full JSON editing. Import replaces
the profile and refreshes the form while preserving private fields. Unexposed
supported options survive normal form edits. Invalid values are rejected without
silently restoring defaults; cancel discards the draft. Imports are limited to
64 KiB. Common whole-number fields require JSON integers, so `25.0` is rejected
even when it has no fractional part. The JSON editor does not contain runtime
credentials.

**UI and network checks** selects UIKit/WKWebView, Log transport or RUM/Trace
transport and applies its bundled compatible profile while retaining connection
values. A separate Start click begins the selected test. Return to performance
testing through the same menu or by changing the workload selection. CLI
`--config`, `--config-document`, `--scenario`, `--baseline-rate`, `--compatibility`,
`--network-probe` and `--autostart` remain supported; CLI profiles take priority
over the saved UI profile. Direct `--baseline-rate` launches require a complete
integer in 1–500; trailing characters are rejected before autostart.

- [Native iOS configuration](configs/native-default.json): shared Android workload
  parameters plus explicit iOS SDK configuration.
- Validate from the repository root:

```sh
python3 tools/perf/validate_configs.py
```

`workload` and `measurement` belong to the test host. `sdk_config` is applied through
explicit Objective-C property mappings, not an SDK JSON import API. Runtime parsing
rejects unsupported fields and invalid units. Credentials and upload endpoints are
supplied in memory through the UI or `FT_PERF_*` environment variables.

Native cache settings are configurable with explicit units and SDK limits:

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
and all three image privacy levels from the public iOS SDK. Connection input
fields are hidden for every running scenario, including baseline, and restored
after shutdown. Looser privacy settings are intended for synthetic fixture content;
successful configuration mapping does not prove the recorded privacy outcome.

`effective_config` reads public configuration properties before initialization and
records which modules were enabled. Disabled module groups are omitted rather than
presented as applied. These values do not claim to be an SDK server acknowledgement
or a live query of every internal recorder setting.

## SDK self-monitoring and shared framework collectors

Native simulator runs launched by `ios/tools/run.py` also start one host-side
`nettop` observer for the launched PID, covering TCP/UDP including loopback.
`process-network/` in each exported run preserves CSV, timestamped cumulative
counters and identity metadata. It measures application traffic independently of
SDK diagnostics, including workload requests and HTTP headers. Closed connection
counts are retained by the continuous subscription. The runner stops only its
observer on failure; pending SDK uploads retain their application process.
For settled runs, it waits for a counter at or after `drain_complete` before
stopping the observer and terminating the application.

The shared HTML/Word traffic chart uses these process counters for totals and
matched baseline differences. Sampling is 1 Hz: both phase boundaries use the
next sample, with a maximum 1.5-second offset. Reports show actual observation
durations and offsets; bytes are not interpolated or reconstructed from SDK
bodies. OS counter update latency and sampled boundaries limit precision, and
these are not link-layer wire-byte measurements. If macOS denies network-statistic
access, the collector error is retained and process traffic is unavailable.
Physical-device and historical exports keep their existing measurement scope.

Shared host reports also project validated PID samples into process RX/TX
timelines. They retain original counter timestamps and measured-window boundary
offsets; app resource samples are not rewritten or filled by interpolation.
The companion JSON separates warmup, measured work, upload drain and
the whole diagnostic session. If Log/RUM uploads complete only during drain,
measured body bytes remain unavailable with that reason, while the drain and
whole-session observations remain available in the evidence. SDK-off baseline channels are not
applicable. Primary traffic totals now span measured-work start through upload
drain end, excluding warmup; they use one cumulative counter difference. The
original measured-only model remains available alongside
`lifecycle_scenario_totals` and `lifecycle_windows`. Old PID captures that stop
before drain end retain a partial observed subtotal, not a complete total or
paired delta. Do not substitute upload-tail bytes for measured-phase traffic.

Simulator comparison reports default to workload achievement and report evidence
validity. The shared workload-only defaults require three independent analytical
baseline/SDK pairs, sufficient core metric coverage and the declared upload
policy. Resource values and baseline differences are left to user judgment.
Reproduce a report through
`tools/perf/generate_matrix_report.py --matrix <matrix.json> --output <directory>
--lang zh --acceptance-policy default --assessment-scope workload`.
Explicit `engineering`/`acceptance` scopes preserve historical custom-policy views.

`GuanceSDK/Diagnostics` in version `1.6.8-alpha.9` supplies the public
`FTDiagnostics` lifecycle and local export API. `PerfSDKDiagnostics` starts it on
a worker before SDK initialization, records snapshots, then stops and exports it
on a worker before the run summary is finalized. Management never blocks the UI
on file export or upload drain. The collector is optional to the SDK but included
in this test build; it has its own bounded private storage separate from both the
SDK business database and retained run exports.

Each SDK-on run writes the following evidence:

| Artifact | Meaning |
| --- | --- |
| `sdk_diagnostics.json` | Versioned host envelope: run identity, compiled SDK/collector version, source, elapsed duration, original final summary and collector error |
| `sdk-diagnostics/summary.json` | Original SDK counters, session state, omitted/pending record counts and incomplete-session evidence |
| `sdk-diagnostics/events.jsonl` | Original SDK event details and per-attempt byte source/availability; retained without inventing missing events |
| `stress.jsonl` `sdk_traffic_window` | Start/end diagnostic snapshots for warmup, measured work and drain; shared reports take the corresponding counter differences |

These SDK counters measure caller-process observed HTTP bodies by channel. They
exclude workload HTTP, request/response headers, TLS and TCP overhead. Bytes are
charged at completion, so a phase can include earlier in-flight requests or
retained cached work. A window rate is an average over the window. Missing bytes
remain unavailable; no counter, stop return or exported summary proves backend
ingestion. Last-observed diagnostic backlog cannot replace a current queue probe.

The diagnostics collector runs in both SDK-off baseline and SDK-on cases, matching
Android's activation policy. Baseline still does not initialize the business SDK
or start its upload observer. Fixed collector costs may partly cancel in pairs;
activity-dependent diagnostics costs remain. Historical `status=not_required`
envelopes stay readable and are not interpreted as zero traffic.

Cocos iOS reuses these same maintained Objective-C implementations:

- `PerfSystemMetrics` supplies process CPU counters, footprint/RSS, thread/FD
  counts and logical SDK database size. The native host's existing interval and
  workload-network collectors retain their specific meanings.
- `PerfSDKDiagnostics` owns the same public self-monitoring lifecycle and export
  schema for native UIKit and Cocos.
- `PerfSDKUploadMonitor` owns the pinned SDK upload observer, queue probe and
  bounded drain. `SDKAdapter` delegates to it; Cocos invokes it through its native
  bridge. A rejected/discarded request still blocks continuation after an empty
  queue, and probe exceptions become unavailable evidence.

Cocos adds only framework observations such as scene updates, engine frame
callbacks and Replay capture/encoding statistics. Shared host-side report readers
consume native diagnostics directly. The uploader and SDK storage remain alive
when diagnostics stops; diagnostics completion does not authorize SDK shutdown or
storage deletion.

The alpha.8 external Replay APIs are exposed through the public
`FTSessionReplayConfig+ExternalRecorder.h` and
`FTRumSessionReplay+ExternalRecorder.h` categories. Consumers must import those
headers explicitly; the test host does not modify the SDK's implementation.

## Xcode project generation

This iOS host uses [XcodeGen](https://github.com/yonaskolb/XcodeGen), a
third-party, MIT-licensed tool, to generate a standard Xcode project from
[`FTPerfTestApp/project.yml`](FTPerfTestApp/project.yml). XcodeGen is not an
Apple product. Xcode still compiles, signs and runs the generated project;
XcodeGen adds no runtime dependency to the app.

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

Install XcodeGen if it is not already available:

```sh
brew install xcodegen
```

From the repository root, generate the local project and workspace:

```sh
cd ios/FTPerfTestApp
xcodegen generate
pod install
```

These generated files are intentionally absent from a fresh checkout. The
build command in [Build and run](#build-and-run) includes the same preparation
steps.

### Toolchain compatibility

Application targets, unit-test targets, Objective-C/Swift sources, resources and
build settings are standard XcodeGen features used by this host. Device OS
compatibility is determined by the deployment target, SDK dependencies and app
code, rather than by whether the project was generated.

New Xcode project features can require a newer XcodeGen release. Generator
upgrades can also change generated settings or dependency embedding behavior;
check the [release notes](https://github.com/yonaskolb/XcodeGen/releases) before
upgrading. A successful generation alone does not establish build or test
compatibility.

Xcode and XcodeGen versions are not currently pinned in `project.yml`. Record
the versions used for a validated build and use the same XcodeGen version on
developer machines and CI:

```sh
xcodebuild -version
xcodegen --version
pod --version
```

When upgrading the toolchain, regenerate the project, run `pod install`, review
any configuration or lockfile changes, and build and test the host before
adopting that combination. The presence of the tools on a machine does not
constitute a verified compatibility matrix. Simulator checks also do not
replace the physical-device acceptance requirements documented below.

## Build and run

Requires Xcode, XcodeGen and CocoaPods. SDK dependencies are pinned to the public
GuanceSDK `1.6.8-alpha.9` Git tag and recorded in `Podfile.lock`. The Podfile
selects `Agent`, `FTSessionReplay` and the optional `Diagnostics` subspec.

```sh
cd ios/FTPerfTestApp
xcodegen generate
pod install
xcodebuild -workspace FTPerfTestApp.xcworkspace -scheme FTPerfTestApp \
  -configuration Release -sdk iphonesimulator \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  -derivedDataPath build/DerivedData CODE_SIGNING_ALLOWED=NO build
```

For a device, open the workspace, select your signing team and iPhone, and run the
Release configuration. The host deployment target is iOS 15; testing SDK support
on iOS 12–14 requires a future host compatibility adjustment.
The Podfile also raises dependency deployment targets below iOS 15 to the host
minimum, avoiding unsupported iOS 12 simulator targets in newer Xcode versions.
Run `pod install` after changing the Podfile to regenerate these build settings.

Select `baseline`, `sdk_light`, or `sdk_medium` through the host runner and supply
the JSON profile. The scene animation and HTTP workload run in all three cases.
The animation stays in a fixed panel above the bottom safe area while setup and
results scroll independently, keeping the animated view visible for Replay
capture throughout a run on the test screen. Its size and motion are the same
with the SDK enabled or disabled.
Stop waits for producers and records the workload as stopped; backgrounding also
stops production. Successful queue drain ends upload waiting; the next single
case uses a fresh process and retains the same SDK storage. Failed or timed-out
uploads remain visible and block continuation.
No crash/ANR trigger exists.

Use a controlled HTTP fixture server for measurements. The default example.com
request is suitable for a functional check only and includes external network wait.
The overall rate is shared among two producer threads by default. HTTP runs
asynchronously, so a slow response does not block the producer's next Log/Action.
Slow producer calls resume immediately, without an extra pacing interval or a
catch-up burst. Admission is bounded to 256 in-flight samples on both platforms;
capacity rejection is recorded rather than silently queued. HTTP limits are
configured consistently with admission. Warmup and measured phases wait for all
in-flight samples before resetting counters or shutting down the SDK.

`stress.jsonl` records `sample_target_count`, `sample_attempted_count`,
`sample_completed_count`, `sample_failed_count`, `sample_not_started_count`,
`sample_backpressure_count`, `sample_inflight_count`, `sample_inflight_peak`,
`max_inflight_samples`, `production_duration_ms` and `issued_rate_per_second`.
The target count describes the full planned window. Not-started samples include
capacity rejection, producer/scheduler delay and early stop; capacity rejection
is a subset, not an additional loss. Completed + failed + in-flight = attempted.
Issued rate uses the production window; completed rate includes the final HTTP
tail. A run can meet its issue target while having a lower completed rate due to
failures or the tail. Neither rate proves SDK upload or backend ingestion.
The scheduler identity and workload revision differ from older runs, preventing
formal pairing with the old synchronous workload. Existing saved profiles retain
their explicit thread count; choose the same count when comparing platforms.
API latency excludes HTTP waiting and uses a bounded logarithmic histogram whose
quantile upper-edge bin error is at most 5%.

```sh
# From repository root, with a booted simulator (functional smoke only):
python3 ios/tools/run.py --target simulator --scenario baseline --duration-seconds 3 --warmup-seconds 1
python3 ios/tools/run.py --target simulator --scenario sdk_light --duration-seconds 3 --warmup-seconds 1
# Separate medium baseline, using the same profile and controlled HTTP fixture:
python3 ios/tools/run.py --target simulator --scenario baseline --baseline-rate 80
# Process interruption/recovery check:
python3 ios/tools/run.py --target simulator --scenario sdk_light --duration-seconds 20 --warmup-seconds 1 --stop-after 4
```

To run a paired comparison from the repository root, export the runtime SDK
`FT_PERF_*` variables (or source a local env file with `set -a`) first:

```sh
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device '<simulator-UDID>' \
  --mode compare --repetitions 1 \
  --tiers light \
  --duration-seconds 60 --warmup-seconds 10 --cooldown-seconds 15
```

Rebuild the Release host first. This light-only example runs baseline at 20/s and
SDK light at 20/s. Omit `--tiers light` to run baseline at 20/s, SDK light at
20/s, baseline at 80/s, and SDK medium at 80/s (or the supplied rates).
For the verified lower-input simulator workflow, use the following command instead.
It retains the maintained iOS profile's SDK configuration and changes the Light
input rate explicitly; the Android SQLite preset is not an iOS profile.

```sh
set -a
source .env.ios.local
set +a
RUN_DIR="perf-results/ios/compare-light-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device '<simulator-UDID>' \
  --mode compare --tiers light --repetitions 3 \
  --profile ios/configs/runner-default.json --light-rate 3 \
  --duration-seconds 60 --warmup-seconds 10 --cooldown-seconds 15 \
  --output "$RUN_DIR"
python3 tools/perf/generate_matrix_report.py --matrix "$RUN_DIR/matrix.json" \
  --output "$RUN_DIR/report" --lang zh \
  --acceptance-policy default --assessment-scope workload
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/matrix.json" \
  --output "$RUN_DIR/report/ios-analysis.docx" --lang zh \
  --acceptance-policy default --assessment-scope workload
```

Create the ignored `.env.ios.local` from `.env.example` and fill its runtime values
before sourcing it. This runs six sequential cases on the selected existing
simulator. Each SDK case is linked to its 3/s baseline. Samples/s describes host
inputs, not uploaded SDK events/s or a measured production usage distribution.

The scheduler records explicit links to each adjacent
same-load baseline, holds the device lock throughout the comparison, and starts
a fresh app process for each case. It preserves SDK storage and requires the
previous history to have settled. Do not add `--fresh-install`.

Simulator comparison owns a temporary loopback HTTP fixture with a fixed 512-byte
response. It replaces `FT_PERF_HTTP_URL` and `FT_PERF_HTTP_WORKLOAD_ID` only for
these cases; the SDK Dataway/Datakit credentials and endpoint remain unchanged.
`http-workload.jsonl` records fixture observations. The fixture stops when the
comparison exits. For an external/custom HTTP workload, use single runs; those
are not automatically associated merely by merging their directories.

The output directory contains `matrix.json`, raw `runs/`, `matrix_summary.json`,
and the combined Chinese `matrix_report.html`. CPU, memory and handle charts show
light/medium differences against their own baselines. Historical runs without
recorded process-boundary evidence remain ineligible; they are not relabeled.
These preserved-storage differences are exploratory and never establish strict
cache isolation, whole-round backend ingestion or physical-device acceptance.

A failed case, drain timeout, rejected upload batch or invalid pairing stops the
sequence and generates a partial report when evidence is available. Original
storage and unfinished uploaders are retained. Inspect the manifest and drain
artifacts before another attempt; there is no simulator comparison auto-resume.

### Unified simulator and physical-device entry point

Use `tools/perf/run.py --platform ios --framework native` from the repository
root (or the compatible shortcut `ios/tools/run.py`). `--target` chooses the device
transport; both targets support the same scenarios, full comparison, five matrix
suites, UI compatibility and network probes. Existing scripts remain compatible.
A built Release app is required; physical apps must be signed. Rebuild the app
after this update so physical full comparisons publish their launch status.

```sh
# Plan an isolated comparison: four cases, four fresh processes, one repetition.
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device booted --mode matrix --suite core --plan-only --repetitions 1

# The same matrix can be planned for a physical target without device access.
python3 ios/tools/run.py --target device --mode matrix --suite core --plan-only --repetitions 1

# Plan any suite without accessing a device.
python3 ios/tools/run.py --target device --suite storage --repetitions 1 --plan-only
```

Choose `--mode single|compare|matrix|compatibility|network`.
Single mode accepts `--scenario baseline|sdk_light|sdk_medium`; matrix mode accepts
`--suite core|modules|sampling|storage|privacy` (default: core).
With no mode, the default is a single `sdk_light` run; legacy `--suite` alone
selects matrix mode. `--full-comparison`, `--compatibility` and `--network-probe`
remain compatibility aliases for the corresponding modes.
The former standalone device/simulator launch and matrix scripts have been removed.
`device_runner.py`, `simulator_runner.py`, `device_matrix.py` and
`simulator_matrix.py` are internal modules without command-line parsers. Use
`ios/tools/run.py`, or `tools/perf/run.py --platform ios`, for all host launches.
Transport verification suites call this same entry; their assertions remain
specific to Log, RUM, UI or Replay. Export/report tools remain separate utilities.

Physical `--preflight` performs read-only device/signing checks. Use
`--target device --resume <launch.json>` to collect an existing single launch, or
`--target device --mode matrix --resume <matrix.json>` to recover a matrix.
Recovery rejects workload/profile/output overrides and keeps original case identities.
`--wait-seconds` changes only the physical collection deadline. Simulator single, compatibility
and network runs support `--stop-after` for interruption-recovery checks.

Both targets accept `--profile`, `--duration-seconds`, `--warmup-seconds`, `--app`, `--output`,
`--baseline-rate` and `--fresh-install`. Comparison and suite modes also accept
`--repetitions` and `--cooldown-seconds`. Overrides have the same meaning on both targets;
`--duration-seconds` changes measurement duration and preserves profile warmup.
`--seconds` and `--cooldown` remain legacy aliases. Short smoke checks that need
a one-second warmup must explicitly pass `--warmup-seconds 1`. Physical
matrices retain their minimum 60-second measurement requirement. Functional modes
still require their matching profiles and runtime collector configuration.

Simulator `compare` uses the preserved-storage exploratory workflow above.
Physical `compare` and fresh-install `matrix` execution remain blocked until the
SDK supplies a confirmed whole-round delivery barrier. `--mode matrix --plan-only`
remains available on both targets. Old same-process comparison artifacts remain
readable and are not upgraded to the new boundary policy.
For physical recovery use `run.py --target device --resume <launch.json>` or
`run.py --target device --mode matrix --resume <matrix.json>` workflow below. These operations read the original checkpoints;
they do not resolve a new profile or relaunch an attempted case.

The shared CLI vocabulary and adapter support table are documented in
[`tools/perf/README.md`](../tools/perf/README.md). Selecting a reserved framework
name does not enable an adapter that has not yet been implemented.

### Physical-device launch and recovery

`run.py --target device` selects the internal device adapter using Xcode's `devicectl` JSON interface.
The native configuration/status protocol has simulator integration coverage;
physical install, copy and launch remain pending a connected, trusted iPhone and
a correctly signed Release app. Read-only preflight currently rejects the local
unavailable device. The unsigned build output is not installable.

```sh
# From repository root; obtain the identifier from xcrun devicectl list devices.
python3 ios/tools/run.py --target device --device '<coredevice-id>' --preflight
python3 ios/tools/run.py --target device --device '<coredevice-id>' \
  --app '/path/to/signed/FTPerfTestApp.app' --preflight
python3 ios/tools/run.py --target device --device '<coredevice-id>' \
  --app '/path/to/signed/FTPerfTestApp.app' \
  --profile ios/configs/native-default.json --scenario baseline --baseline-rate 20
```

The tool verifies the expected bundle, iphoneos platform, embedded provisioning
profile and code signature before installing. Actual device compatibility and
provisioning are also enforced by iOS during installation. Build configuration is
checked against the returned native `run.json`; only physical Release artifacts
complete this workflow. A collected run still requires the independent G1 audit.
Use a controlled workload reachable from the iPhone and provide the same runtime
`FT_PERF_*` variables described below; a Mac loopback URL does not address the Mac
from a physical iPhone.

`--fresh-install` first checks delivery boundaries and backs up this test app's
run history, then reinstalls only when storage can be discarded. A failed backup,
active/incomplete run or unverified SDK delivery prevents uninstall.
If the app is installed but its history directory is not yet readable, launch it
normally first. Single performance runs and functional probes preserve caches
unless `--fresh-install` is supplied. Existing performance history must have a
settled upload boundary before the runner replaces its process. Every launch starts a new process,
so a baseline does not inherit installed SDK hooks from the preceding process.
The device runner creates local directory destinations before copying history
or run exports, including empty first-install history. A failed device copy still
blocks continuation; an empty local directory alone is not settlement evidence.
`--compatibility` and `--network-probe` select the existing functional probes.

Each attempt writes `perf-results/ios-device/<launch_id>/launch.json` before
launching. A UUID identifies exactly one native run. The profile is copied to
Documents and opened via `--config-document`; app-container absolute paths are
not assumed. Native status is published atomically to a small Documents file,
and the run keeps its launch mapping for interrupted recovery. Later manual runs
in the same process cannot overwrite the initial launch's status.

Runtime connection values travel in `DEVICECTL_CHILD_FT_PERF_*` process environment
variables, not command arguments. Raw devicectl JSON can include environment data,
so it is consumed from an owner-only temporary directory and removed; stdout and
stderr are discarded. Persistent launch manifests contain no runtime values.

```sh
# After a timeout/disconnection, collect the SAME launch without reinstalling,
# changing configuration, terminating the app, or starting a second run:
python3 ios/tools/run.py --target device --resume '<attempt-dir>/launch.json' --wait-seconds 180
```

A timeout leaves the app alone and records `awaiting_resume`. Resume only polls
and copies results. If the process died before finalizing, reopen the host normally
to recover its interrupted status, then resume collection. Identity mismatches and
conflicting local artifacts fail instead of selecting or overwriting another run.
Downloaded JSON/JSONL and HTML reports remain beside the launch manifest. Repeated
collection compares native files, excluding only the two root-level generated
reports. Changed native files or symbolic links are rejected.

### Physical-device matrix scheduler

`run.py --target device --mode matrix --plan-only` prepares the same
core/modules/sampling/storage/privacy variants as the simulator scheduler. The
default core plan has 12 launches:
three repetitions of baseline 20/s → SDK light 20/s and baseline 80/s → SDK
medium 80/s. Each case gets its own fresh installation, with the existing history
backup and active-run checks. Measurement duration must be at least 60 seconds.
Repetitions, warmup and cooldown come from the input profile.

```sh
# Planning is local and does not access a device or initialize an SDK.
python3 ios/tools/run.py --target device --mode matrix --plan-only
python3 ios/tools/run.py --target device --mode matrix --suite sampling --plan-only

# Recover evidence for an already attempted historical matrix without replacing
# its case identity or clearing unconfirmed SDK storage.
python3 ios/tools/run.py --target device --mode matrix --resume '<matrix-dir>/matrix.json' \
  --device '<coredevice-id>' --app '/path/to/signed/FTPerfTestApp.app'

# With no --app, collect an already attempted launch, then stop before pending cases.
python3 ios/tools/run.py --target device --mode matrix --resume '<matrix-dir>/matrix.json' \
  --wait-seconds 180
```

The plan pins configuration hashes, case IDs, baseline case IDs and launch UUIDs.
Historical execution binds the device and signed app content. Resume verifies
collected raw hashes and native scenario/configuration/rate/baseline identity;
it blocks advancement when whole-round delivery is unconfirmed.
Each SDK case records the actual preceding baseline run ID. Case checkpoints live
at `attempts/<launch_id>/launch.json`; runtime credentials are never saved in the
matrix or passed through command arguments. Keep the same controlled HTTP workload
and runtime connection configuration throughout a matrix.

An uncertain launch response is collected under its original UUID. A finished
case is verified locally and is not reinstalled or relaunched. A stopped, failed
or interrupted native run stops the matrix. An uncertain **prelaunch** operation
also stops: an `installed` or `prepared` checkpoint never authorizes automatic
reinstallation. Inspect retained history and device state before starting a new
matrix; do not delete checkpoints to force a retry. A failed read-only preflight
before any checkpoint can be retried. Matrix and device locks prevent concurrent
invocations of this scheduler; use only one controller for a physical device.

Per-run HTML reports include matching baselines; the completed matrix writes
`aggregate/matrix_report.html` and `matrix_summary.json`. Reports can be rebuilt
after failure without repeating collected cases. Collection does not establish
measurement quality: `acceptance_status` stays `pending` and
matrix `performance_eligible` stays false until the separate G1 evidence review.
Scheduler recovery is covered by isolated fake-device tests; physical execution
remains unverified while the iPhone is unavailable and the local app is unsigned.

### UIKit / WKWebView compatibility

Import [native-compatibility.json](configs/native-compatibility.json) and tap
**UIKit / WKWebView compatibility**. This profile enables automatic UIKit view/action
tracking. The entry uses the current profile unchanged; a profile with automatic
view tracking disabled starts one explicit manual RUM view for the whole sequence.

```sh
python3 ios/tools/run.py --target simulator --compatibility \
  --profile ios/configs/native-compatibility.json --fresh-install
# Verify process interruption recovery during the sequence:
python3 ios/tools/run.py --target simulator --compatibility \
  --profile ios/configs/native-compatibility.json --stop-after 2
```

The deterministic sequence presents synthetic UIKit input/image fixtures, pushes
and pops a second controller, switches tabs, then loads two local HTML documents.
It enables the public `FTWKWebViewHandler` before the first load and checks the
injected bridge and `sendEvent` invocation on both documents. The event format
follows the pinned SDK's `sample.html`; this is a bridge fixture, not integration
of a complete browser RUM SDK. `sendEvent` provides no native acknowledgement.

Runs use `scenario=compatibility_ui`, `run_kind=compatibility` and
`performance_eligible=false`, with timestamped `compatibility.jsonl`, requested/
effective configuration, `summary.json`, and a compatibility-only HTML report.
`completed` means the callback sequence finished; RUM association, recorded Replay
privacy remain pending independent review. Backend ingestion is outside test scope.
A public Replay context presence observation is not proof of recording. When Replay is disabled,
context and privacy checks are skipped. No resource-performance samples are produced.

Stop or backgrounding finalizes `stopped`; unexpected process termination is
recovered as `interrupted` on relaunch. Missing navigation callbacks fail after
45 seconds, including the transport observation window. Connection fields stay hidden during the run. Relaunch before a clean
baseline even if SDK initialization happened through this compatibility entry.
This flow does not trigger crashes/ANRs or satisfy the physical-device gate.

To reconcile the SDK's actual uploaded views independently of UI callbacks:

```sh
python3 ios/tools/run_ui_transport_suite.py
```

This suite uses two fresh installations with RUM enabled, Replay disabled and
`autoSync=false`: automatic UIKit view tracking on, then off with one manual view.
The scene is dismissed while tracking remains active; the host flushes after
0.5 seconds and observes transport for 20 seconds in both controls. Public run-scoped context
identifies native events, and the two web fixtures carry explicit run/view IDs.
Connection fields remain hidden until shutdown completes.

The loopback collector checks the automatic Home → Detail → Home → Web sequence
as four distinct view IDs, aligns start times with lifecycle callbacks, and requires
inactive final views. The manual control must contain one native view. Both cases
require two distinct web IDs matching the injected fixture, a shared native/web
session, the expected native page referrer, and the bridge's web/inactive flags.
Repeated native view updates are retained; duplicate web fixture events fail.
Only synthetic page names and bounded identifiers are persisted.

Outputs are `ui-transport-summary.json`, `receipts.jsonl`, native lifecycle reports
and a combined `report.html`. Raw app association checks remain pending until
independent reconciliation; the suite records its own result without rewriting
native evidence. Replay container IDs, recorded privacy, full browser SDK behavior,
backend ingestion and physical-device G1 are outside this suite's scope.

### Native Replay privacy and transport

```sh
python3 ios/tools/run_replay_transport_suite.py
```

Four fresh-install controls use the same UIKit navigation and 20-second transport
observation: Replay off, MaskAll text/images, MaskAllInputs with non-bundled images
masked, and MaskSensitiveInputs with images allowed. The host records window-point
geometry for a synthetic static label, plain input, secure input and generated
non-bundled image on root/push/pop appearances.

The collector decodes bounded multipart/zlib segments, checks their metadata,
reconstructs native full/incremental wireframes, and matches each fixture by
geometry and time to its RUM view/session. Missing controls never count as masked.
Expected text classifications and image placeholders must be observed; forbidden
synthetic plaintext anywhere in a segment fails. Allowed images must have matching
resource-check and nonempty asset-upload receipts. Both Web RUM fixture IDs must
also reference the actual native Replay container view ID.

Replay resources use their own scheduler. In the pinned SDK, their default minimum
file age is 10.5 seconds and initial upload delay is seven seconds, whereas Replay
segments have shorter overrides. A five-second observation missed the image upload;
the final controls all observe 20 seconds after RUM flush. `flushSyncData` and
`autoSync=false` are not treated as proof of synchronous Replay flushing or of
Replay following the RUM/Log upload switch. SDK source is unchanged.

Outputs include `replay-transport-summary.json`, `receipts.jsonl`, native runs and
`report.html`. Receipts retain only synthetic text classifications, bounded IDs,
geometry, counts and hashes; raw text, recordings, image bytes, headers and private
connection data are discarded. These checks cover synthetic native fixtures, not
full playback, touch privacy, bundled-image distinction, complete browser Replay
or physical-device G1. Those remain separate acceptance items. Backend ingestion
is outside test scope.

### Log transport probes

Use [native-network.json](configs/native-network.json), provide a test collector
address, and tap **Network probe (Log / RUM+Trace)**. For the Log profile, only
custom Log at 100% sampling is allowed; RUM/Trace/Replay must be disabled.
The app emits 12 synthetic `(run_id, probe_index)`
markers and observes either 20 seconds of automatic sync or 3 seconds without
auto sync followed by an explicit flush and 5 seconds of observation. It does not
flush again at shutdown. App completion alone remains pending collector review.

The complete local simulator workflow starts and stops its own loopback collector:

```sh
python3 ios/tools/run_transport_suite.py
# Or run a probe against your explicitly configured test collector:
python3 ios/tools/run.py --target simulator --network-probe \
  --profile ios/configs/native-network.json
```

The suite overrides inherited `FT_PERF_*` connection variables with its local
collector and runs five cases: manual identity encoding, manual deflate with a
smaller page size, automatic sync, connection reset, and recovery after relaunch.
The first four use fresh installations; recovery preserves the prior SDK storage.
It reconciles all 12 marker IDs, missing/duplicate success receipts, flush timing,
marker batch counts and compression. Recovery separately checks all 12 markers
from the failed run without emitting those IDs again. Prior run history is backed
up before each reinstall by the simulator launcher.

`receipts.jsonl` stores only synthetic IDs, indices, byte counts, encoding and local
response outcomes. It never persists bodies, credentials, headers or request URLs.
Deflate decoding is bounded. `transport-summary.json` and `report.html` retain
native report links, receipt timing and configuration differences.

A local 200 response is not Guance ingestion confirmation. The reset case closes
the collector connection without sending an HTTP response; it does not toggle the
device radio or prove airplane-mode behavior. Recovery covers normal SDK shutdown
and process replacement, not crash persistence. RUM and Replay transport and
physical-device acceptance remain separate.

Observed request spacing is recorded independently from the `syncSleepTime`
getter. In the earlier `1.6.8-alpha.5` Log uploader observation, each pass handled
one batch and returned before the per-pass sleep branch. That validated 200 ms
configuration produced gaps of only a few milliseconds. This remains historical
evidence and has not been repeated on alpha.8. Reports flag observed pacing for
review rather than inferring it from the configured interval. SDK source is unchanged.

### RUM / Trace association probes

Use [native-rum-network.json](configs/native-rum-network.json) with the same
**Network probe (Log / RUM+Trace)** entry. This profile enables only RUM and Trace,
at 100% sampling, with manual views/actions/resources, manual trace headers and
`autoSync=false`. Supply a workload base URL without credentials, query or fragment;
the fixture route is `/rum-probe/<run_id>/<1..3>` and must return 512 bytes with HTTP 200.

```sh
python3 ios/tools/run_rum_transport_suite.py
```

The suite starts a loopback collector and runs fresh-install cases with
`FTTraceConfig.enableLinkRumData` enabled and disabled. Each case generates three
manual views, three actions/resources and one synthetic nonfatal error in the
third view. No crash or ANR is triggered. After views close, the app explicitly
flushes and observes uploads for five seconds; a 30-second overall timeout fails
stalled requests. Stop cancels the HTTP session and closes the current view.

The collector compares the actual HTTP Trace/Span headers with both native probe
records and uploaded RUM Resource fields. Headers must exist in both control cases;
Resource Trace/Span fields must match only when linking is enabled and be absent
when it is disabled. It also reconciles Resource IDs, 200/512-byte responses,
three distinct view IDs in one session, and the View/Action/Resource/Error linkage
and final view counters. Multiple updates of one View are retained as updates.

Only events in the generated `FTPerfNetwork_<run_id>_<index>` namespace and bounded
association identifiers/counters are retained. Other fields, bodies, user data,
request URLs and complete header dictionaries are discarded. Parsing handles the
pinned SDK's quoted multiline string fields; malformed/ambiguous payloads fail
instead of being treated as successful uploads.

Outputs include `receipts.jsonl`, `rum-transport-summary.json`, native run reports
and a combined `report.html`. Local receipt/association does not prove platform
ingestion, automatic instrumentation, Replay correctness or physical-device G1.

Optional runtime environment variables: `FT_PERF_DATAKIT_URL`,
`FT_PERF_DATAWAY_URL`, `FT_PERF_CLIENT_TOKEN`, `FT_PERF_RUM_APP_ID`,
`FT_PERF_HTTP_URL`, `FT_PERF_HTTP_WORKLOAD_ID`. The simulator launcher forwards them
without printing values. Use an explicit workload ID identifying the fixture's
response size and behavior for paired comparisons; endpoint presence alone cannot
establish equivalence. Do not put private values in shell history or checked-in JSON.

The default CLI invocation runs **one** scenario. `--full-comparison` is the
legacy alias for `--mode compare`, including the simulator preserved-storage workflow.
Plan a matrix without device operations:

```sh
python3 ios/tools/run.py --target simulator --mode matrix --suite core --plan-only
```

Plans apply `repetitions` and `cooldown_seconds` and pair each SDK case with a
baseline at the same rate. Historical completed matrices retain their aggregate
reports; new execution waits for a confirmed upload barrier.
Physical-device scheduling uses `run.py --target device --mode matrix`; cooldown alone does not
prove thermal recovery.

```sh
python3 ios/tools/run.py --target simulator --mode matrix --plan-only
python3 ios/tools/run.py --target simulator --mode matrix --plan-only --duration-seconds 3 --warmup-seconds 1 --repetitions 1 --cooldown 0
python3 ios/tools/run.py --target simulator --mode matrix --suite modules --plan-only
python3 ios/tools/run.py --target simulator --mode matrix --suite sampling --plan-only
python3 ios/tools/run.py --target simulator --mode matrix --suite storage --plan-only
python3 ios/tools/run.py --target simulator --mode matrix --suite privacy --plan-only
```

Generated plans include individual JSON profiles that can also be imported into
the physical-device host. Suites cover Log only / RUM+Trace / Log+RUM+Trace / full
SDK, 0/10/50/100% sampling with error upsampling disabled, manual flush, compression,
page/sleep settings, cache limits/discard policies, and three Replay privacy
presets. Each variant is independently paired at light and medium rates. Sampling
runs use independent installations/sessions; a few sessions cannot establish a
population sampling rate. Storage setting application is distinct from proving
cache exhaustion, loss policy, offline recovery or backend ingestion.

## Export and reports

### Export the latest existing test automatically

From the repository root, run:

```sh
python3 ios/tools/export_latest.py
```

The default reads the latest top-level result in the sole booted simulator's
performance app, exports an immutable copy and generates a report. It does not
install, launch, stop or rerun the app. A Full comparison produces a matrix
report from all nested cases and their recorded baseline links; a single run
produces a standalone report. A standalone SDK run without a supplied baseline
has no paired delta. The command prints the result status and absolute report
path. No runtime connection credentials are needed for this read-only export.

The generated HTML follows the shared eight-section layout: summary, environment
and versions, cases and configuration, core performance, comparisons, specialized
results, correctness and stability, and evidence/reproduction. Workload evidence
includes target/completed throughput, sample counts and API latency; resource
evidence includes configuration comparisons, eligible baseline differences and
measured trends. Matrix chart IDs map to the configuration overview; medians and
ranges retain their per-run statistical scope. Timelines show only measured
samples and never join separate runs. Unavailable or ineligible overhead remains
N/A with reasons. iOS footprint/RSS, Android PSS and CPU denominators are labeled
separately; missing native SDK log counters are not substituted with Android data.
All chart assets are embedded for offline use. App, single-run and matrix HTML
share `tools/perf/report_assets/` and support an English/Chinese switch. Desktop
generators accept `--lang en|zh`; the App starts in the system language.
Memory table cells and overview values retain the original byte
amount and append a binary-unit reading, for example `1,048,576 bytes (1 MiB)`.
The same binary formatting applies to memory deltas and Replay byte limits.
Traffic uses decimal B/KB/MB/GB/TB; percentages and sample counts retain their
own units. Raw JSON remains numeric.
The Android and host-side iOS/Cocos HTML renderers, iOS in-app comparison HTML,
and Android/iOS/Cocos Word report use the eight-section order in
`tools/perf/report_assets/sections.json`. The App comparison report includes
recorded environment and case fields, with N/A for missing older data. Its
per-case execution, measurement, delivery and verdict fields use the same
conservative `report_core.js` normalization as host reports. It remains
exploratory and full cross-format parity is not yet established. Measured resource averages, peaks,
sample counts and coverage, repeated-run medians and ranges, and eligible
scalar-pair differences now come from the same `tools/perf/report_core.js`
source that host reports execute through Node. The App bundles it and evaluates
it offline with JavaScriptCore; a missing core marks those summary values
unavailable. Its frame table now uses the same measured-window FPS, slow-frame
ratio and merged nearest-rank P95/P99 frame intervals as host reports, with
coverage, valid interval count and missing-data reason. Shared contract checks now list measurement, build, environment
and workload mismatches for each linked App pair. Shared strict-pair checks also
list incomplete execution, invalid or unverified measurement, unverified
delivery and missing or different versioned workload definitions. Shared
identity checks also expose a wrong baseline link, non-baseline reference or
unverified fresh-install cache isolation. Shared workload checks expose
parameter or sampling-interval mismatches, missing or uncontrolled HTTP fixture
identity and incomplete runs. Shared context checks list a different OS, device,
engine/build, HTTP workload or initial thermal/power state. Its same-process deltas remain
exploratory; strict acceptance still requires independent isolation and verified
delivery. The bundled Replay control rule is exercised by an offline fixture;
the current App Full comparison does not create Replay increment pairs. The Android and host-side
iOS/Cocos renderers read
`tools/perf/report_assets/report.css`, which is also bundled into the iOS app.
Their SVG chart and metric-card primitives live beside that asset. App Full
comparison reports use the shared offline language controls,
overview cards and chart styling. They include throughput,
completion ratio, API latency, resource comparisons and measured trends.
The comparison charts share `tools/perf/ios_report_charts.json`, including
series, colors, units and explanatory notes. Current presentation follows the
shared standard; historical chart definitions do not require rendering every
diagnostic series. The report shows these metric families:

- Stress: target/actual throughput, completion ratio, API P95/P99 and SDK event
  volume (Log, RUM action, resource and error counts).
- Scenario resources: CPU mean/peak, footprint mean/peak and thread/FD peaks.
- Comparisons: eligible CPU/footprint mean and peak differences and thread/FD
  peak differences against each case's linked baseline.
- Network: combined application traffic and SDK HTTP body bytes, plus observed
  average/peak bandwidth. Transport detail stays in companion JSON/raw artifacts.
- Timelines: measured CPU, memory, storage and thread/FD observations, with run
  boundaries and missing intervals preserved.

Stress and resource charts show only recorded scenarios, ordered `baseline`,
`sdk_light`, then `sdk_medium`; overhead charts show recorded SDK scenarios.
Missing metrics retain explicit N/A explanations. HTTP workload bytes and
device-interface totals never stand in for application traffic. Generated SDK
call counts and evidence-backed uploaded event counts are separate; neither
establishes backend ingestion.
The Scenario Comparison section places the recorded scenarios side by side in
the same CPU and memory charts, with mean and peak bars for each scenario. A
light-only comparison omits `sdk_medium`. CPU uses the all-active-cores
denominator; memory uses iOS physical footprint, not Android PSS. Mean bars are medians of per-run duration-weighted
means; peak bars are medians of per-run sampled peaks, with CPU peaks normalized
to complete windows at the recorded cadence. Warmup
and incomplete runs do not contribute. Missing metrics for recorded stages stay N/A.

Full comparison collects two SDK-off loads. Keep each baseline configuration
visible and distinct, with each SDK case linked to its own same-load baseline.
The two baselines are never pooled. Paired mean and peak deltas are calculated
per baseline/SDK pair before taking repetition medians and ranges; subtracting
group medians does not produce that statistic.
Host matrix charts keep distinct devices, builds and recorded settings in
separate panels and retain all configurations in the detailed tables.
The scenario comparison shows total app usage at each load, not isolated SDK
overhead. CPU deltas use the all-active-cores denominator; CPU timelines show
both all-core and one-core values. FPS values in the summary describe
CADisplayLink callbacks. Fresh-process retained-storage pairs remain exploratory.
Historical saved same-process comparisons retain their original isolation scope;
neither establishes fresh-install acceptance.

Timelines align the measured phases of the recorded scenarios into one plot per
repetition, with colored scenario bands and source run IDs. This axis omits
warmup, cooldown and gaps; it is not wall-clock time. Every run boundary breaks
the curve, and samples are never averaged or interpolated across runs. Host
runs without an unambiguous recorded repetition stay in separate panels.

Opening or exporting a saved comparison in the updated app rebuilds its HTML
from saved data without rerunning the test. Regenerate the Xcode project after
updating so the stylesheet and chart definitions are included in app resources. The host
export keeps `raw/report.html` unchanged as part of the immutable snapshot; old
snapshots can therefore still contain the earlier lightweight report. Newly
generated host reports live under `reports/`.

The scenario table labels mean/peak CPU, memory and threads independently.
Repeated runs show median, min–max and valid counts; different baseline rates stay
separate. Disk tables show first/last measured observations, growth and minimum
free space. Directory growth is not SDK cache size or total writes. Process
traffic, test HTTP body bytes and SDK uploaded event counts remain distinct;
unavailable observations are N/A. The default matrix/Word view separately shows
workload achievement and report evidence validity; CPU, memory, frames, latency,
disk, network and deltas remain descriptive without automatic resource budgets.
SDK upload request counts cannot substitute for
uploaded event counts. Server-received event counts are outside test scope.
Wide tables scroll inside their containers.
`raw/report.html` remains the original App output; new App builds use shared
assets, while the native report structure remains a migration gap. Raw JSON is
never translated.

Default output:

```text
perf-results/ios-latest/<device-id>/<run-id>/
  raw/                    # unchanged exported files
  reports/                # generated HTML/JSON (and single-run working copy)
  export.json             # source identity, report path and SHA256 fingerprints
```

```sh
# Choose a simulator if more than one is booted.
python3 ios/tools/export_latest.py --device '<simulator-UDID>'
# Choose a previous run or a different output directory.
python3 ios/tools/export_latest.py --run-id '<run-id>' --output '/path/to/results'
# Read history from an already installed app on a connected, trusted iPhone.
python3 ios/tools/export_latest.py --source device --device '<CoreDevice-ID>'
```

Latest is determined by the run ID's start timestamp, including comparison
records. If the latest record is active, corrupt or unrecovered, export stops
with a message instead of substituting an older completed record. Reopen the app
to recover a killed test, then rerun the export. Stopped/failed/interrupted data
can be exported; report aggregates exclude invalid cases and may be empty.

Repeating the command reuses identical raw files. Changed source data or local
raw files are not overwritten; use another output directory to preserve both
versions. Symlinks, escaping comparison paths and identity mismatches are rejected.
The physical-device path copies only this app's performance history through the
existing devicectl interface; it does not require a new signed build. Simulator
export has real integration coverage; physical-device transfer remains pending
an available trusted iPhone.


Runs live in `Library/Application Support/ft-perf/<run_id>/`. History / Export
coordinates a ZIP export through the iOS share sheet. The simulator launcher copies
only the selected run to ignored `perf-results/ios-simulator/` and generates HTML.
Private runtime fields are excluded from run JSON; SDK inner logs are explicitly
unavailable because no public log callback has been integrated.

```sh
python3 tools/perf/generate_report.py <run_dir> --lang zh
python3 tools/perf/generate_report.py <sdk_run_dir> --baseline <matching_baseline_run_dir>
python3 tools/perf/generate_matrix_report.py --matrix <matrix.json> --output <report_dir> --lang zh
```

The shared entry point routes old Android runs to the original Android renderer.
iOS uses footprint/RSS rather than PSS, weighted CPU/resource means, merged frame
percentiles, unavailable metric labels, and strict paired-workload checks. A paired
simulator comparison is still only functional evidence. SDK uploaded event counts
remain unavailable without SDK-side event evidence. Server-received counts are
not collected or included in reports.

### Native collection coverage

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

The three-scenario network chart now explicitly shows **Workload HTTP Network**.
`network_process_rx_bytes`/`network_process_tx_bytes` remain unavailable: neither
workload HTTP bytes nor device-wide traffic is a process/Android UID byte count.
Historical runs retain missing values. Both report paths require at least 90%
measured coverage for native comparison statistics; failed/error/short runs do
not contribute native comparison aggregates. Same-process deltas remain
exploratory and retain `performance_eligible=false`.

`stress.jsonl` additionally separates `sample_attempted_count`,
`sample_completed_count`, `sample_failed_count`, and `completed_rate_per_second`.
Completed means the workload calls returned and any workload HTTP request had a
successful status. It does not establish SDK upload completion. Comparison
throughput prefers completed counts; older runs fall back to generated attempts.

Resource sampling still uses the main run loop; a stall can delay observations.
CPU peaks are interval averages, memory/FD/thread peaks are sampled observations,
and callback FPS is not GPU presentation timing.

### Optional performance upload receipts

The local receiver can collect tagged **Log / Action / Error** events from normal
performance runs. It records only run/phase/producer/index identities and response
classification, without payload text, credentials or request headers. Measured
events are isolated from warmup, deduplicated and separated from failed responses.
Resource, Replay and untagged automatic events are outside this receiver's count.

```sh
python3 tools/perf/ios_perf_transport.py --output /tmp/ios-perf-receipts.jsonl --port 9529
```

For a simulator test, explicitly configure the test app's Datakit URL to the
printed loopback URL before starting the run. This receiver is a standalone test
intake, not a forwarding proxy, and does not change existing connection settings.
Physical devices require an independently configured route to the loopback
receiver. Stop the receiver with Ctrl-C after the desired observation period.
After exporting a matching run:

```sh
python3 tools/perf/ios_perf_transport.py --import-receipts /tmp/ios-perf-receipts.jsonl --run-dir <run_dir>
```

The importer writes `sdk_transport_receipts.jsonl` only for the matching run's
measured events. This optional raw evidence is kept for focused transport
investigations; performance reports do not count or display receiver receipts.
A local HTTP 200 sent by the receiver does not establish SDK acknowledgement or
production backend ingestion. The app itself cannot observe this external
receiver and does not use its records to confirm upload.

### External mitmproxy traffic observation for real uploads

`ios/tools/mitmproxy_capture.py` is a maintained mitmdump addon that forwards
traffic to Guance Dataway while writing sanitized SDK HTTP observations. It
records endpoint class, validated run ID, HTTP body byte counts, timestamps and
response codes. Bodies, headers, full URLs and tokens are never saved. Use a new
ignored output path under `perf-results/ios/` for each capture:

```sh
FT_PERF_MITM_HOST="<Dataway hostname>" \
FT_PERF_MITM_OUTPUT="$PWD/perf-results/ios/<capture-id>/sdk-flows.jsonl" \
  mitmdump --quiet --set "confdir=$PWD/.tmp/android-ios-unification/mitmproxy" \
    --mode regular --listen-host 127.0.0.1 --listen-port 8080 \
    -s ios/tools/mitmproxy_capture.py
```

Set the dedicated simulator's HTTP/HTTPS proxy to this listener. For a physical
device, bind mitmdump to the test host's reachable interface and set that
device's Wi-Fi proxy to the host. Verify the client actually routes one tagged
SDK request through the proxy before interpreting an empty capture. Local
capture mode may be used only after a routing check; it did not capture traffic
in the local CLI smoke checks. HTTPS inspection needs the mitmproxy CA trusted
on a dedicated test device or simulator; remove that test-only trust after
validation. The ignored `confdir` holds the test CA private key; do not copy it
into reports. Do not disable SDK certificate validation or save an unredacted
flow dump. See mitmproxy's official [proxy modes](https://docs.mitmproxy.org/stable/concepts/modes/)
and [certificate guidance](https://docs.mitmproxy.org/stable/concepts/certificates/).

If developer-app verification works only with the phone's proxy disabled, keep
Apple's verification TLS connection intact with
`--ignore-hosts '^ppq\.apple\.com:443$'` (or the same `ignore_hosts` value in
mitmweb Options). This forwards that verification host without TLS inspection;
the SDK intake host remains captured. Restore the phone's proxy before both
baseline and SDK measurements so workload routing matches.

Set `FT_PERF_DATAWAY_URL`, `FT_PERF_CLIENT_TOKEN` and `FT_PERF_RUM_APP_ID` in
the launch environment using the **iOS Sample** application's settings. Keep
them out of profiles, command logs, run artifacts and Git. Launch one SDK
scenario with `ios/tools/run.py`, keep the proxy capture active through the
upload tail, then import its sanitized observations into the exported run:

```sh
python3 tools/perf/ios_mitmproxy_evidence.py \
  --capture perf-results/ios/<capture-id>/sdk-flows.jsonl \
  --run-dir perf-results/ios/<output>/<run-id>
python3 tools/perf/generate_report.py perf-results/ios/<output>/<run-id>
```

The HTML report shows tagged HTTP body traffic separately from the local
receiver's receipts. Untagged Replay and automatic records, mixed-run flows,
and bypassed traffic remain unattributed. HTTP 2xx is a proxy-observed response,
not whole-round upload completion. Evaluate matching SDK upload success and a
complete queue boundary to confirm upload. Keep SDK storage and the next-round
gate while the required upload boundary remains unsettled. Simulator results
establish upload routing, not physical-device performance acceptance.

Implementation references: [Apple getifaddrs](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/getifaddrs.3.html),
[Apple transaction byte counts](https://developer.apple.com/documentation/foundation/urlsessiontasktransactionmetrics/countofresponsebodybytesreceived),
and [pinned SDK database layout](https://github.com/GuanceCloud/datakit-ios/blob/1.6.8-alpha.9/Sources/Core/DataManager/Storage/FTTrackerEventDBTool.m).

Repeated-run reports group identical device, build, sampling interval and workload
conditions, compute metrics per run, then show their median and range. They count
independent matched baselines and exclude failed or duplicate runs. The default
assessment checks workload achievement and report evidence validity. Configurable
resource review lines apply only to explicitly selected legacy threshold views.
Simulator results retain their recorded target limitations.
Known legacy `simulator` and `performance_eligible` fields encoded as integer
0/1 are read compatibly; new native outputs use JSON booleans.

Word analysis uses the same raw-data calculations and supports English (default)
or Chinese. Use a Python runtime with the optional host dependency in
`tools/perf/requirements-word.txt` (python-docx 1.2.0); HTML/JSON commands do not
require it. In Codex desktop, use the bundled workspace Python runtime. The Chinese
style uses Arial Unicode MS where available; document renderers need a CJK-capable
font. The six workload chart titles and notes use the shared translation catalog.

```sh
python3 tools/perf/generate_word_report.py --matrix <matrix.json> \
  --output <report_dir>/ios-analysis.docx --lang zh
python3 tools/perf/generate_word_report.py <baseline_run_dir> <sdk_run_dir> \
  --output <report_dir>/ios-analysis.docx
```

The exporter writes a companion `.analysis.json` containing full requested and
effective configuration, per-run metrics, baseline links and source SHA256 hashes.
Keep it with the DOCX for reproducibility. Individual inputs need an existing
`baseline_run_id` link (or a previous paired report link); the exporter does not
guess pairs. Invalid input reasons remain in the companion JSON; the DOCX shows
only completed workloads with usable measurements and is not produced if none
qualify. The command returns a nonzero exit code in that case. The document does
not issue G1 acceptance or infer optimal settings.
Explicitly completed workloads can contribute exploratory statistics even while
delivery is pending. Workload completion does not confirm upload; interrupted
work and failed exports remain excluded. Android's direct Word command now uses
the shared model for versioned runs and retains its historical templates through
`--legacy-layout`.

## Verification

CPU peak reports use complete windows at the recorded sampling interval
(`measurement.sample_interval_ms`, normally 1000 ms). The shared report core
integrates interval-average CPU counters into these windows before taking each
run's maximum and the median across runs. Phase transitions can produce very
short extra samples; their duration contributes to the windows and to the CPU
mean, but their raw interval maximum is not a comparable one-second peak.
Report evidence retains raw maxima, window size, count, coverage and incomplete
duration. Historical runs with recorded cadence and elapsed times are normalized
in memory; their original exports remain unchanged. Untimed legacy peaks retain
the original interval scope. This affects reported CPU peaks, not CPU mean
acceptance thresholds or the measured/drain phase boundary.

To regenerate a saved matrix with this interpretation:

```sh
python3 tools/perf/generate_matrix_report.py --matrix <matrix.json> \
  --output perf-results/ios/<report-run>/report --lang zh
```

```sh
cd ios/FTPerfTestApp
xcodebuild -workspace FTPerfTestApp.xcworkspace -scheme FTPerfTestApp \
  -configuration Debug -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  -derivedDataPath build/DerivedData CODE_SIGNING_ALLOWED=NO test
```

From the repository root:

```sh
python3 -m unittest discover -s tools/perf -p 'test_*.py'
```

Cocos exploratory execution uses the same preserved-storage settlement workflow
without requiring a verified G1 artifact first. Record measured observations and
pending acceptance separately. The physical-device G1 checklist is still required
for its strict acceptance claim/registration; build success, simulator execution
and a diagnostic export do not satisfy that audit. See the
[single-device workflow](../docs/standards/single-device-test-workflow.md).

The current alpha.9 collector integration can be checked without starting a simulator:

```sh
# Repository root; requires installed iOS Pods and Darwin Foundation.
python3 -m unittest discover -s tools/perf -p 'test_ios_diagnostics.py'
python3 -m unittest discover -s tools/perf -p 'test_ios_metrics.py'

# After project generation and pod install; compiles tests without running them.
xcodebuild -workspace ios/FTPerfTestApp/FTPerfTestApp.xcworkspace \
  -scheme FTPerfTestApp -configuration Debug -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath ios/FTPerfTestApp/build/diagnostics \
  CODE_SIGNING_ALLOWED=NO build-for-testing
```

Historical alpha.8 validation on 2026-09-25 passed these collector tests and the
generic application/test build. Current alpha.9 simulator comparison coverage is
recorded at the start of this guide.
The Diagnostics test executes the installed SDK collector with local transport/
queue test doubles; it validates exports, byte counters, baseline handling,
failed export preservation and rejected-upload settlement. It does not send a
real SDK workload or establish device collection/ingestion. Those collector-only
checks do not substitute for the subsequent simulator comparison or a physical run.

## iOS acceptance gate

Copy `configs/acceptance-manifest.example.json` into an exported evidence package.
List relative run directories, and fill named review checks only after inspecting
their referenced build, compatibility, transport and lifecycle evidence. Paths
must remain inside the evidence package.

```sh
python3 tools/perf/verify_ios_gate.py <evidence-package>/manifest.json \
  --output <evidence-package>/ios-gate.json
```

The audit requires three physical-device Release runs per core case: baseline
20/s, baseline 80/s, full SDK light 20/s, and full SDK medium 80/s. Core runs must
measure >=60 seconds, have sufficient CPU/footprint coverage, record fresh
installations and effective configuration, have no failed compatibility/HTTP
cases, and match a baseline. It recalculates report statistics and rejects
duplicate runs or simulator results.

Module/sampling, UIKit/WKWebView, Replay privacy, network and lifecycle checks
require review notes and nonempty referenced evidence. Hashes identify the reviewed
files; the tool cannot certify what an artifact proves without human review.
Server-received counts and backend ingestion are outside test scope and are not
required by this gate. SDK upload, offline buffering and recovery remain in scope.

Only a satisfied audit writes `verified`. Incomplete packages write `pending`,
list missing checks and exit nonzero. Current simulator results do not pass;
no verified gate has been installed in Cocos.

## Measurement contract v1

Native runs now record a measurement contract and build identity. Resource means
use measured-phase duration weights; headline CPU uses all recorded cores. Stress
output separates sample, SDK call-fragment and HTTP durations, with scope, count and
quantile method. Legacy api_call fields retain their platform-specific meaning.
The host reports and offline App now interpret those recorded duration fields
through the same `report_core.js` source. A legacy value is mapped only when its
source fields exist; explicit scoped fields are retained. Collector quantile
algorithms remain recorded evidence rather than recomputed from summary values.
The same shared core aggregates report-level execution, measurement, delivery
and verdict from normalized cases. A stored `pass` or `fail` claim, or a threshold
version alone, remains inconclusive until versioned threshold evaluation is implemented.
Legacy or mismatched runs remain readable but cannot establish isolated SDK overhead.

App comparison CPU uses active-core normalization; displayed timings use ms.

Shared requirements: [Result and measurement contract](../docs/standards/performance-project-standard.md#5-result-and-measurement-contract).

### Previous-upload launch policy

Host commands accept `--pending-upload-policy wait|fail|force` (default `wait`) on
both targets. Wait reuses the original uploader and then continues the requested
launch. Force requires completed measured work and closed producers, retains SDK
storage and records carryover in the process boundary. Rebuild the app to consume
this launch evidence. Completed workloads with unfinished delivery export
`upload_pending`; write or workload failures remain failures.
See the [shared policy and limitations](../tools/perf/README.md#starting-after-unfinished-uploads).

### Common native observation alignment

Workload transaction metrics retain header and encoded-body components separately.
The common `network_workload_{rx,tx}_body_bytes_per_sec` fields compare the
observable body scope with Android; header-plus-body observations remain separate.
Receipt/completion gaps and missing transaction observations stay unavailable;
byte counters cover completed metric receipts and exclude pending request bytes. Physical-device
process traffic remains unavailable when no process observer exists; device-wide
traffic is separate environment evidence, not application traffic.

CADisplayLink callback FPS uses the sum of valid foreground callback intervals,
with preferred 60 callbacks/s and a 25 ms slow-interval threshold. Foreground
transitions and phases reset the previous callback. This observation does not
establish presented frames or Replay recording FPS.

UIKit compatibility runs include the same version-1 public Log, RUM
view/action/resource/error, Trace header and Replay module probe identities as
Android. Disabled APIs skip, exceptions fail, and enabled Trace requires at least
one returned header. The RUM resource API probe submits synthetic content without
issuing a network request. UIKit, WKWebView, recording-context, association and
privacy cases retain their own evidence levels. Shared host/native reporting
preserves observed and pending statuses and separates API return/module presence
from independently unverified delivery.
