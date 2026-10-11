# iOS and Cocos Standard Adoption

This is the maintained adoption/acceptance record for
[Performance Project Standard v2](../standards/performance-project-standard.md), using the
[onboarding template](../templates/new-performance-project-template.md). It records an explicit
input/runner migration. It does not certify all existing reports or device performance.

## Identity and evidence status

| Project | platform × framework | Versions | Status |
| --- | --- | --- | --- |
| `ios/` | ios × native; device/simulator | GuanceSDK Agent, Replay and Diagnostics 1.6.8-alpha.9; UIKit; XcodeGen/CocoaPods inputs | Three simulator Light pairs at 3/s completed on 2026-10-08; workload/evidence assessments passed; physical-device acceptance pending |
| `cocos/` | ios × cocos; device/simulator | Creator 3.8.8; both npm packages 0.1.0-alpha.7; native GuanceSDK 1.6.8-alpha.8 with Diagnostics | ARM64 simulator pilot 6/6 and default core campaign 18/18 completed on 2026-09-25; shared HTML/Word model parity verified; device acceptance pending |
| `cocos/` | android × cocos; device/emulator | Same Creator/npm pins; Android native dependency identity retained by host | Shared native collector integration and exploratory transport implemented; device acceptance pending |

Input schema is version 2, native/import profile schema remains version 1,
measurement contract is version 1, and report generators retain their own versions.
Do not equate these versions. Architectures and actual native SDK/build versions
must come from each build/run, never from this table as fabricated evidence.
Build entry points remain in the platform READMEs; no directory relocation is needed.

## Capability declarations

`ios/configs/capabilities.json` and `cocos/configs/capabilities.json` separately
describe SDK support, execution transport/modes and collector sources. The runner
reads the adapter entries before installation or launch.

| Capability | iOS/native | Cocos | Evidence / restriction |
| --- | --- | --- | --- |
| SDK entirely uninitialized | Baseline with native isolation checks | Baseline before first SDK initialization | Raw initialization/isolation evidence required for valid pairing |
| Log / RUM / Trace | Module settings are mapped by SDKAdapter | Complete standalone SDK configuration | Do not infer independently switchable Cocos modules |
| Replay | Explicit module; requires RUM | Explicit recorder switch; requires sampled RUM | On/off controls must match every other recorded condition |
| Threads | 1–8 actual producers; default 2 | Exactly one engine thread | Cocos logical lanes (default 8) and in-flight capacity (256) are namespaced extensions |
| Compare | Fresh-process exploratory pairs on device and simulator, including three-variant Replay comparison; matrix/fresh-install paths retain their documented gates | Shared preserved-process scheduler; light/medium baseline, SDK and Replay controls | A readable settled upload boundary permits the next exploratory process; it does not confirm ingestion |
| Matrix | Five suites, planning and historical checkpoint recovery | Six suites, planning plus manual stage/register | Cocos compare automation does not make every matrix suite automatically executable |
| Fresh install | Baseline-only when no SDK data exists; SDK cache retained | Rejected by the shared/direct runner | Queue emptiness and history backup cannot authorize deleting unconfirmed SDK data |
| Delivery confirmation | Shared native queue probe and bounded drain; whole-round acknowledgement absent | Reuses the corresponding native queue probe/drain plus FTDiagnostics | Native self-monitoring and queue settlement do not establish whole-run server ingestion |
| iOS simulator Cocos transport | Not applicable | Implemented through existing native simulator transport | Existing iPhone 17 ARM64 simulator validated with the default 18-case campaign; 12 SDK cases exported Diagnostics and reached queue empty, six baseline boundaries were not required; local receipt does not confirm backend ingestion |

Native iOS operational examples use the repository-root `tools/perf/run.py` entry
with `--platform ios --framework native`. Both targets support compare with
retained storage; physical compare requires an explicit device-reachable controlled
HTTP fixture and a signed Release app. Both targets' matrix execution and
fresh-install comparisons remain blocked by the missing whole-round delivery
barrier. Matrix planning is local. Real-device comparison acceptance remains pending.
Physical `--preflight` checks device/signing only, and `--resume` collects original
single/historical matrix checkpoints without replacement profiles or new cases.
Same-process upload observation uses `--mode recover-uploads` while the original
uploader is alive. See the [current iOS workflows](../../ios/README.md#supported-workflows).

Native iOS compare uses rate-matched baseline/light and baseline/medium cases.
Cocos compare adds Replay-off/on controls at each rate: two rates × three
configurations (SDK-off baseline, SDK with Replay off, SDK with Replay on) ×
repetitions. The default three repetitions produce 18 fresh-process cases. These
are distinct declared case collections, not interchangeable counts or SDK module
decompositions. Keep each rate's baseline and Replay control links explicit.

## Parameter and source mappings

Machine-readable mappings live in each project's `configs/parameter-mappings.json`.
The versioned `tools/perf/parameter_registry.json` owns common defaults and bounds;
`profile_contract.py` resolves and translates them. CLI names/aliases live in
`runner_cli.py`.

| Common field | Host mapping | Defaults / conversion | Unsupported behavior |
| --- | --- | --- | --- |
| platform, framework | Adapter selection | OS and framework remain separate in v2 | Wrong identity rejected; legacy `platform: cocos` remains v1 only |
| target, device, app | Platform transport/build selection | CLI-only; explicit physical identity; unique booted native iOS simulator resolution | Unsupported target or mismatched Android emulator rejected before install |
| mode, suite, scenario | Legacy launch flags or matrix planner | single/sdk_light; suite implies matrix/core | Conflicting flags and unknown suites rejected |
| duration, warmup | workload seconds | 60 / 10; CLI overrides preserve warmup | Bounds rejected; legacy physical iOS matrix requires at least 60 measured seconds |
| cooldown, repetitions | Between-case gap and repeats | 15 seconds / 3; compare/matrix only | Single-mode overrides rejected |
| baseline/light/medium rate | Workload samples per second | 20 / 20 / 80 across all producers | Baseline CLI override only in single baseline mode |
| threads | Actual workload producers | 2 native / explicitly 1 Cocos | No silent conversion to logical tasks |
| Log/Trace sampling | SDK group sampleRate | Integer 0–100; iOS unchanged; Cocos divided by 100 | Fractional common percentages and duplicate extension fields rejected |
| profile | v2 or legacy v1 input | Partial profiles merge known defaults | Unknown fields/types/private connection settings rejected |
| output | Result ownership | Ignored perf-results/ project subdirectory | Generated profiles never become maintained configs |
| plan-only | Matrix planning | No device/gate required to plan | Does not authorize later execution |
| fresh-install | Native upload boundary | iOS per-case; Cocos unsupported | No automatic deletion without storage preservation |

Common precedence is explicit CLI > explicit profile > shared/project defaults.
SDK settings remain under `extensions.ios` or `extensions.cocos`; those namespaces
cannot repeat/override common workload or Log/Trace sampling fields. Cocos engine,
image policy, producer lanes and capacity remain framework-specific. The native
v1 files remain build resources and adapter targets; do not feed v2 directly to
UIKit or the Creator import bridge. Saved UI settings do not participate in CLI
profile resolution. iOS script launches now use only the unified input path; host UI validation
is still separate. Physical preflight and checkpoint recovery are exposed through
the same entry without resolving replacement profiles.

Log selection and Trace sampling have SDK-specific populations/policies. Equal
percentages do not imply equal accepted/uploaded event counts. Runtime endpoints,
client tokens and app IDs remain environment-only and are omitted from resolution
evidence. Local inputs belong under `<project>/configs/local/`.

Each invocation records requested profile/CLI values, resolved configuration and
field sources in `resolved-config.json`. iOS stores it under
`<output>/invocations/<id>/`; Cocos beside `matrix.json` or `execution.json`.
`applied_config` is null with `unknown_until_host_observation`; inspect the raw
host's applied/effective fields independently. A successfully translated input is
not SDK readback. Existing run IDs, resume paths, artifact formats and hashes stay
unchanged. Failed resolution does not produce a device mutation.

## Cases, collection and comparisons

Existing native and Cocos planners own stable matrix case IDs, explicit baseline
links, repetition indices and immutable generated profiles. The iOS native
workload schedules background producers; Cocos uses bounded logical lanes on the
engine thread. Light and medium change the total rate while preserving the selected workload
contents and enabled SDK calls within their matched controls. Inspect the host's measurement contract,
sample counters, payload/fixture identity and SDK configuration before pairing.
The Cocos scene seed and static/moving/churn scene controls are explicit. `battle_3d`
is rejected by the shared resolver until implemented.

Phases remain prepare, warmup, measured, drain and finalize, with cooldown between
cases. Native iOS and Cocos iOS share a 120-second drain with three consecutive
readable empty samples; Cocos Android delegates to the Android native drain.
Discarded/rejected data, unreadable queues and timeouts block the next case while
retaining storage and the uploader. A queue-empty observation supports preserved
storage scheduling, not ingestion or clean-cache claims. Each Cocos compare case
uses a fresh process on the same installation. No destructive Crash/ANR action is
enabled or executed.

Cocos exploratory execution does not require a verified iOS G1 artifact. An
explicit supplied artifact is still validated, and strict acceptance registration
retains its gate. Missing G1 is recorded as pending acceptance; simulator/build
success cannot substitute for that evidence. Historical gate-dependent runs and
same-process reports remain historical, without upgraded claims.

### Shared native monitoring ownership

The operating-system layer owns reusable monitoring; Cocos extends it only for
engine/scene and Replay capture observations. Android native and Cocos hosts use
`NativeResourceProbe`, `NativeSdkMonitor` and `NativeUploadDrain`. iOS native and
Cocos hosts use `PerfSystemMetrics`, `PerfSDKDiagnostics` and
`PerfSDKUploadMonitor`. The Cocos bridge coordinates their lifecycle through
`monitoring_start`, `monitoring_status`, `monitoring_drain` and
`monitoring_finish`; its JavaScript engine thread does not perform iOS collector
start/stop/export or wait synchronously for upload drain.

Both SDK implementations export a versioned `sdk_diagnostics.json` envelope plus
original `sdk-diagnostics/summary.json` and `events.jsonl`. Phase snapshots retain
counter differences for warmup, measured work and drain. Shared report readers
consume their common FTDiagnostics schema with the actual collector identity.
HTTP body bytes exclude workload HTTP, headers and TLS/TCP overhead; completion
attribution and cached/in-flight work are recorded limitations. Diagnostics
backlog counters are last observations and do not replace the native queue probe.

Collector overhead is part of the measured process. Current native Android and
native iOS start diagnostics for SDK-off baselines and SDK-on runs, without
initializing the baseline's business SDK. Fixed collector costs may partly cancel;
activity-dependent costs remain. Historical iOS/Cocos baseline exports marked
`not_required` retain their original activation policy. Read each run's recorded
collector version/activation rather than applying the current native policy to
older or framework evidence. Do not fill unobserved SDK counters with zero or
interpret cross-OS absolute observations as equivalent collector cost.

CPU preserves its active-core denominator; native iOS footprint/RSS and Android
PSS remain distinct. CADisplayLink callbacks and Cocos component-update callbacks are
not presented-display counts. SDK receipt, workload, UID and device network scopes
remain separate. Resource means use valid measured-phase duration, with existing
coverage/peak fields. Missing metrics remain null, and failed runs remain available
outside valid aggregates. SDK/native/build identity, device, workload, scene,
collector and isolation mismatch rules remain in `measurement_contract.py` and
`generate_report.comparison`. No historical file is relabeled as accepted evidence.

## Report inventory and remaining migration

All paths below remain covered by sections 5/6 of the shared standard, including
previews and synthetic fixtures. The input/runner migration does not establish
full P2 report compliance.

| Generation entry point | Coverage | Remaining gaps |
| --- | --- | --- |
| `tools/perf/generate_report.py` | Single iOS/Cocos HTML + numeric JSON; shared calculations/assets, four per-run status dimensions and eight-section order | Full versioned report model and format parity remain pending |
| `tools/perf/generate_matrix_report.py` | Paired/repeated iOS/Cocos HTML + JSON; failed/excluded evidence | Legacy platform identity and report schema remain; target report model migration pending |
| `tools/perf/generate_word_report.py` | Reuses matrix calculations, pairing and missing-value semantics; JSON companion and eight-section order | Parity with all native in-app outputs pending |
| `ios/tools/export_latest.py`, Cocos runner/register tools | Call shared report generators | Preserve reader compatibility; do not invent applied configuration from launcher input |
| Native `PerfReport` / `PerfComparison` and History exports | Offline in-app HTML and old comparison artifacts; active `PerfComparison` and native `PerfReport` preview renderer use the shared eight-section catalog | Resource weighted, merged frame-timing, duration scope and legacy mapping, repeated-run, scalar-pair, per-case and report-level status, contract-level pair, strict status/workload prerequisites, baseline-link/cache-isolation, workload/HTTP-fixture and target/build/environment checks use bundled `report_core.js`; Replay rule has an offline fixture but the active App has no Replay increment pair, and versioned threshold evaluation/full format consistency remain unverified |
| `generate_ios_network_report.py`, native transport/UI/Replay suites | Specialized functional/transport evidence | Specialized layouts/status vocabulary need explicit P2 adapters |

The default matrix HTML/Word view now follows standard v2: workload achievement
and report evidence validity are evaluated independently, while resource values
and eligible paired differences remain descriptive. Workload-only defaults are
version `2.0.0`; throughput requires 95% of target, three independent rounds and
54 seconds covered per round, with required CPU/native-memory coverage and the
declared settlement/pairing evidence. Explicit legacy threshold views remain
available. A valid simulator report is scoped to its recorded environment; it
does not establish physical-device performance acceptance or backend ingestion.
Retained previews belong in `perf-results/<platform-or-framework>/report-preview-<topic>/`.
Future P2 work must preserve raw artifacts and add sanitized valid/failed/unsupported/
missing-metric fixtures before changing report decisions or layout.

## Acceptance checks

Current native iOS runtime coverage: on 2026-10-08, six cases (three Light
baseline/SDK pairs at 3 samples/s) completed on one existing simulator with
GuanceSDK `1.6.8-alpha.9`. The shared report recorded `load_verdict=pass` and
`validity_verdict=pass`. Physical G1, all load levels, full compatibility/network
coverage and parity across every historical renderer remain separate checks.
Retained raw artifacts are local evidence; current launch and regeneration
commands are maintained in the [iOS guide](../../ios/README.md#build-and-run).

Validation on 2026-09-22: the full Python suite ran 234 tests successfully
(231 passed, 3 skipped); the final configuration regression suite passed all
13 tests, including exact legacy fraction-to-percentage conversion. Creator tests
passed all 45 cases. All eight maintained profile examples passed validation.
Native iOS Release simulator and Android Debug builds succeeded. No device was
installed, launched or measured for this migration.

Build commands used from the repository root:

```sh
xcodebuild -workspace ios/FTPerfTestApp/FTPerfTestApp.xcworkspace \
  -scheme FTPerfTestApp -configuration Release -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath /tmp/ft-perf-standard-ios-build CODE_SIGNING_ALLOWED=NO build
(cd android/ft-perf-test-app && ./gradlew :perf-test-app:assembleDebug --offline)
```

| Check | Evidence command / location | Status / limitation |
| --- | --- | --- |
| Common defaults, precedence, sampling and unknown-field rejection | `python3 -m unittest discover -s tools/perf -p 'test_profile_contract.py'` | Host contract regression tests; no device evidence |
| Cocos target/mode rejection before device operations | Same contract tests and `test_cocos_run.py` | Includes offline planning for both native platforms |
| iOS target-equivalent comparison plans and profile forwarding | `test_ios_unified_runner.py`, `test_runner_parity.py`, contract tests | Core plans agree across targets; simulator exploratory execution uses settled process boundaries; stricter paths retain explicit gates |
| Legacy readers, pairing, reports, upload storage | `python3 -m unittest discover -s tools/perf -p 'test_*.py'` | Optional Word dependencies and loopback server permission required for all checks |
| Cocos host scheduling, profile import, export | `cd cocos/creator3 && npm test` | Mock host and bounded real-event-loop tests; not native acceptance |
| Native build/export | Platform README build commands | Build success alone cannot verify device collection/ingestion |
| All report outputs share the complete P2 model/order | Inventory above | Pending; do not claim report-wide compliance |
| Repeated physical-device measurements and iOS G1 | Existing acceptance manifest/gate workflow | Pending; exploratory Cocos execution is separate from strict acceptance registration |

Adoption conclusion: versioned iOS/Cocos input resolution, capability declarations,
documented mappings and shared runner integration are implemented. Routing-in-profile,
full UI validation convergence, the complete shared report model, automatic
execution/recovery for all Cocos matrix suites and physical performance acceptance
remain explicit migration work.

2026-09-24 update: the shared suite passed 258 tests (3 skipped) with loopback
permission; two focused iOS simulator upload-boundary XCTests passed. The pinned
iOS SDK still cannot confirm complete delivery for a sealed round, so these checks
do not lift the execution gate or establish physical-device acceptance.


2026-09-25 monitoring update: native iOS dependencies resolve Agent, FTSessionReplay
and Diagnostics from the public `1.6.8-alpha.8` tag. The native iOS generic simulator
`build-for-testing` target, including the Cocos file bridge, compiles. A Foundation
regression executes the installed SDK's Diagnostics implementation and the shared
host collectors without a simulator; it checks raw export, SDK-off behavior,
failed export preservation, body-byte counters and rejected uploads despite empty
queues. The existing iOS collector tests also pass. These are build and host-side
test results, not new simulator or physical-device measurements. Cocos platform
build results are recorded in its README; no runtime acceptance is inferred.

This update supersedes the earlier blanket requirement for G1 before exploratory
Cocos execution. It leaves G1/physical acceptance pending and does not alter the
meaning or provenance of the dated checks above.

## Creator 2.4.9 adoption (2026-10-09)

`cocos/creator2/` implements the Android × Cocos and iOS × Cocos hosts using the
Creator 3.8.8 workload as the maintained source. The
[Creator 2 guide](../../cocos/creator2/README.md) owns current setup/build commands,
engine mappings and limitations. Both npm packages remain `0.1.0-alpha.7`; native
dependency pins remain in `cocos/native/sdk-versions.json`. Android exports use
ARM64 with AGP 4.2.2. Release compilation was verified using existing Gradle 7.6,
JDK 11, NDK 26.1.10909125, build-tools 30.0.3 and an explicit ARM64 AAPT2 from
build-tools 35. The adapter pins D8/R8 8.3.37 for SDK 35 compatibility. The iOS
adapter retains CocoaPods and deployment target 15.0; legacy simulator architecture
compatibility remains unverified.

Preparation materializes ignored script copies with Creator 2 engine/SDK bindings
and preserved controller UUIDs. Scheduler, fixed-seed gameplay, HTTP work, sample
counts, monotonic upload settlement, recovery and raw exports remain shared source.
SDK-off baseline, complete SDK configuration and Replay off/on controls retain
their declared coupling; no independent module-cost decomposition is added.
The native collector owners and metric scope tables above also apply to Creator 2.

All common parameter mappings and precedence remain unchanged. Engine selection
is `extensions.cocos.creator_version` in v2 profiles and `creator_version` in the
legacy host resource. The maintained Creator 2 profile is now
`cocos/configs/gameplay-scripted-creator2.json` for either operating system;
credentials use the shared environment contract. The earlier default and OS runner
profiles have been retired; historical run bundles retain their complete profiles.
Current scripted defaults use 180 measured seconds, 60 warmup seconds, a fixed
30-input/minute Light script and 50 mixed inputs/s for Medium. CLI overrides, one
actual engine thread, 8 logical lanes, capacity 256, 15 cooldown seconds and three
repetitions retain shared semantics. Saved uniform-workload runs keep their original
60-second measurements, 10-second warmup and 20/80 samples/s rates. Scenario seed
and workload contents
must match controls. Unsupported versions, adaptive resolution and `battle_3d`
are rejected by the shared resolution path. Creator 2 reports unsupported rendering
features with unavailable effective values rather than inventing measurements.

Report schema and calculation versions are unchanged. Single-run HTML, matrix HTML
and Word analysis consume the same normalization, retain the eight standard
sections and preserve failed/pending evidence and missing values. Cross-version
SDK-overhead baselines are ineligible. Version-regression experiments require a
separately declared comparison; these new profiles do not establish one. Existing
renderer gaps listed above remain applicable, including in-app geometry pending
native execution and matrix HTML requiring at least one usable completed run.

| Check | Status | Evidence / limitation |
| --- | --- | --- |
| Common fields, precedence, engine identity and rate-matched matrix | pass | `test_cocos_creator2.py`; synthetic profile fixtures |
| Unsupported threads/engine profiles, baseline/SDK/Replay execution, pending queues, HTTP failures | pass | `npm test --prefix cocos/creator2`; 9 deterministic host tests |
| Real Creator 2 declarations and SDK entry points | pass | `npm run typecheck --prefix cocos/creator2` |
| Web scenes/scripts and Android/iOS JSB export | pass | Creator 2.4.9 CLI export; no device execution |
| Shared Android bridge, dependencies, launch alias and Java 8 collectors | pass | Maintained build entry exported and integrated; idempotence regression |
| iOS project source registration and pins | pass | Maintained build entry exported and integrated; reapplication on a disposable project retained four unique Objective-C source entries; app compilation pending |
| Valid/failed/pending/missing-data report facts and section order | pass | Creator 2 synthetic fixtures in `test_cocos_creator2.py`; single/matrix/Word model parity; no physical evidence |
| Invalid cross-version baseline | pass | Same shared report fixtures; comparison rejected |
| Android app build | pass | ARM64 Release APK; host-compatible installed toolchain described above; NDK 22 remains unusable on this Mac and fails preflight |
| Android baseline/Light runtime pilot | pass | Android 12 ARM64 emulator; one rate-matched pair, 10-second warmup, 60 measured seconds, 20 samples/s, Replay off; 1,200/1,200 samples per case, no HTTP failures, Light SDK queue drained; local synthetic intake and retained storage; shared report remains inconclusive under the default three-repetition policy |
| iOS app build and native runtime/Replay | pending | Build logs remain under ignored `perf-results/cocos/build-*/`; export success is not runtime acceptance |
| Repeated device measurements, delivery, in-app report geometry and acceptance | pending | Requires complete native apps and retained raw evidence |

Creator 2 onboarding is implemented with export/integration and Android
baseline/Light runtime verification. Physical performance thresholds, iOS/Replay
runtime behavior and production backend ingestion are not established by these
checks.
