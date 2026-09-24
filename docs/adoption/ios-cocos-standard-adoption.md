# iOS and Cocos Standard Adoption

This is the maintained adoption/acceptance record for
[Performance Project Standard v1](../standards/performance-project-standard.md), using the
[onboarding template](../templates/new-performance-project-template.md). It records an explicit
input/runner migration. It does not certify all existing reports or device performance.

## Identity and evidence status

| Project | platform × framework | Versions | Status |
| --- | --- | --- | --- |
| `ios/` | ios × native; device/simulator | GuanceSDK and Replay 1.6.8-alpha.5; UIKit; XcodeGen/CocoaPods inputs | Host and shared adapter implemented; earlier simulator smoke documented; device acceptance pending |
| `cocos/` | ios × cocos; physical devices | Creator 3.8.8; both npm packages 0.1.0-alpha.7; native pins in package/build inputs | Initial native build documented; execution requires verified G1 |
| `cocos/` | android × cocos; device/emulator | Same Creator/npm pins; Android native dependency identity retained by host | Initial native build documented; execution requires verified G1 |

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
| Compare | Isolated core matrix plans on both targets; new execution gated | Current-profile same-process comparison | iOS cannot advance a SDK round without whole-round delivery evidence; Cocos remains exploratory |
| Matrix | Five suites, planning and historical checkpoint recovery | Six suites, planning plus manual stage/register | New native iOS execution is gated; no automatic Cocos matrix execution claim |
| Fresh install | Baseline-only when no SDK data exists; SDK cache retained | Rejected by the shared/direct runner | Queue emptiness and history backup cannot authorize deleting unconfirmed SDK data |
| Delivery confirmation | Queue drain observable; whole-round acknowledgement absent | Flush/recording observations only | Neither adapter establishes whole-run server ingestion |
| iOS simulator Cocos transport | Not applicable | Unimplemented | Missing adapter is not a missing SDK capability |

Native iOS compare uses rate-matched baseline/light and baseline/medium cases.
Cocos compare adds Replay-off/on controls at each rate. These are distinct declared
case collections, not interchangeable counts or SDK module decompositions.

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
| duration, warmup | workload seconds | 60 / 10; CLI overrides preserve warmup | Bounds rejected; physical iOS compare/matrix requires at least 60 measured seconds |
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
engine thread. Light samples issue Log/RUM action calls; medium samples include
the controlled HTTP/resource workload. Inspect the host's measurement contract,
sample counters, payload/fixture identity and SDK configuration before pairing.
The Cocos scene seed and static/moving/churn scene controls are explicit. `battle_3d`
is rejected by the shared resolver until implemented.

Phases remain prepare, warmup, measured, drain and finalize, with cooldown between
cases. iOS has a 120-second queue-observation limit plus collection slack. A queue
empty observation is partial evidence; SDK runs retain storage and new compare/matrix
execution rejects before device access until a whole-round completion mechanism
exists. Cocos retains its existing drain and
same-process behavior; do not treat it as equivalent isolation. No new destructive
Crash/ANR action is enabled or executed.

CPU preserves its active-core denominator; native iOS footprint/RSS and Android
PSS remain distinct. CADisplayLink callbacks and Cocos after-draw callbacks are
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

Threshold review lines remain heuristic review flags, not versioned performance
acceptance. No missing threshold, successful execution, queue-empty observation,
synthetic fixture, simulator run or report preview yields a performance pass.
Retained previews belong in `perf-results/<platform-or-framework>/report-preview-<topic>/`.
Future P2 work must preserve raw artifacts and add sanitized valid/failed/unsupported/
missing-metric fixtures before changing report decisions or layout.

## Acceptance checks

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
| iOS target-equivalent comparison plans and profile forwarding | `test_ios_unified_runner.py`, `test_runner_parity.py`, contract tests | Core plans agree across targets; new repeated execution rejects before device operations |
| Legacy readers, pairing, reports, upload storage | `python3 -m unittest discover -s tools/perf -p 'test_*.py'` | Optional Word dependencies and loopback server permission required for all checks |
| Cocos host scheduling, profile import, export | `cd cocos/creator3 && npm test` | Mock host and bounded real-event-loop tests; not native acceptance |
| Native build/export | Platform README build commands | Build success alone cannot verify device collection/ingestion |
| All report outputs share the complete P2 model/order | Inventory above | Pending; do not claim report-wide compliance |
| Repeated physical-device measurements and iOS G1 | Existing acceptance manifest/gate workflow | Pending; Cocos execution gate remains enforced |

Adoption conclusion: versioned iOS/Cocos input resolution, capability declarations,
documented mappings and shared runner integration are implemented. Routing-in-profile,
full UI validation convergence, the complete shared report model, Cocos automated
matrix isolation and physical performance acceptance remain explicit migration work.

2026-09-24 update: the shared suite passed 258 tests (3 skipped) with loopback
permission; two focused iOS simulator upload-boundary XCTests passed. The pinned
iOS SDK still cannot confirm complete delivery for a sealed round, so these checks
do not lift the execution gate or establish physical-device acceptance.
