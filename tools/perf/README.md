# Shared performance runner

## Publishing reports to the OSS viewing site

Use the maintained publisher for a generated, self-contained `matrix_report.html`
or `report.html`. It reads the recorded SDK/platform version, refuses mixed-version
matrices and obvious embedded credentials, and prints the exact object and URL
before any write. Set `FT_PERF_REPORT_OSS_BUCKET`, `FT_PERF_REPORT_OSS_PREFIX`,
and `FT_PERF_REPORT_BASE_URL` in an ignored `.env.local` copy of the root
[environment template](../../.env.example), then source that file explicitly.
The HTTPS base URL must end in the same path as the OSS prefix. The publisher
requires a locally configured `ossutil` identity with `ListObjects` and
`PutObject` access. Credentials are not stored in this repository.

```sh
python3 tools/perf/publish_report_oss.py perf-results/android/<run>/matrix_report.html
python3 tools/perf/publish_report_oss.py perf-results/android/<run>/matrix_report.html --publish
```

Reports are retained at `<sdk>/<version>/<platform>/<run>/<content-sha>/report.html`
(or `matrix_report.html`). The publisher rebuilds `index.html` and the exact
trailing-slash object for the configured mobile viewing homepage.
It verifies the versioned page and homepage over HTTPS. Repeating an unchanged
publication skips the immutable report object; an improved report receives a new
content revision. Inspect the HTML before publishing because report evidence is
publicly reachable through this domain. Detailed run records and the first
publication are kept in the local-only `docs/local/report-oss-publishing/` notes.

Run from the repository root:

```sh
python3 tools/perf/run.py --platform ios --framework native \
  --target simulator --device booted \
  --mode matrix --suite core --plan-only --repetitions 1 --duration-seconds 60
```

## Runtime environment

Use the repository-root [.env.example](../../.env.example) and
[setup instructions](../../README.md#shared-runtime-environment) for every platform
and framework. Source an ignored local copy in the same shell before invoking
the shared runner or a platform shortcut; no runner automatically discovers env
files. Environment files contain connection settings, while maintained project
`configs/` profiles contain workload and SDK behavior settings.

If `.env.local` does not exist, copy `.env.example` to `.env.local`, fill in the
connection values and retain their `export` declarations before sourcing it.
Do not overwrite an existing local environment file or publish its contents.

For Android, check local readiness before a longer run:

```sh
source .env.local
python3 tools/perf/run.py --platform android --target simulator --device emulator-5554 --preflight
```

`--preflight` validates configuration, ADB connection, target kind, boot completion,
installed `com.ft.perftest` and its launch activity. It creates no run artifacts,
does not launch or stop the app, and does not install an APK. Do not combine it
with `--app` or upload recovery. A `ready` result does not check SDK endpoint
reachability, establish that the APK matches current source, or replace a
functional/performance run. Use the actual serial from
`adb devices -l`. Android ADB failures now identify the operation and recognized
connection/authorization/permission errors while withholding raw output that may
contain launch credentials.

If the test APK is missing or predates the current host/runner, build and install
the current source before preflight. The project uses `.external-build`, not the
standard module `build/outputs` location. Run from the repository root:

```sh
(cd android/ft-perf-test-app && ./gradlew --no-daemon --max-workers=2 '-Dorg.gradle.jvmargs=-Xmx1024m -XX:MaxMetaspaceSize=384m -Dfile.encoding=UTF-8' :perf-test-app:assembleDebug)
adb -s emulator-5554 install -r android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

Install only when that device has no active test. Installation preserves app data;
do not uninstall or clear data to repair a missing/outdated host. A package-manager
exit code of 1 with empty stdout/stderr is reported as a missing test APK, while
transport or service errors retain their separate diagnostics.

| Variable | Meaning |
| --- | --- |
| `FT_PERF_DATAWAY_URL` | SDK Dataway upload endpoint; requires client token |
| `FT_PERF_CLIENT_TOKEN` | Client token for the selected Dataway endpoint |
| `FT_PERF_DATAKIT_URL` | Alternative SDK Datakit endpoint; do not combine with Dataway or client token |
| `FT_PERF_RUM_APP_ID` | RUM application ID for the SDK/application being tested |
| `FT_PERF_HTTP_URL` | Workload HTTP fixture endpoint, separate from SDK upload |
| `FT_PERF_HTTP_WORKLOAD_ID` | Controlled workload fixture identity; supplying it does not verify the fixture |
| `FT_PERF_REPORT_OSS_BUCKET` | OSS bucket used only by the report publisher |
| `FT_PERF_REPORT_OSS_PREFIX` | Relative OSS object prefix ending in `/` |
| `FT_PERF_REPORT_BASE_URL` | HTTPS viewing URL with the same path as the OSS prefix |

Cocos SDK-enabled execution requires a complete connection and RUM app ID.
Commands requiring an external workload fixture also require both HTTP variables;
supported runners may provide a built-in fixture. Native offline defaults and
existing adapter validation remain unchanged. Loading the template alone does not
establish runnable credentials or device acceptance.

New adapters must consume these same names, document their SDK mappings and
unsupported settings, and keep private values out of shareable profiles and
diagnostic output. Extend the shared template for new common connection settings;
do not create a separate platform-specific environment vocabulary.

## Common argument contract

For an explicitly local SDK transport diagnostic, run
`python3 tools/perf/http_fixture.py --port 18767 --output <ignored-result-directory>/receipts.jsonl`
and supply `FT_PERF_DATAKIT_URL=http://127.0.0.1:18767` with a test RUM app ID;
unset Dataway URL and token variables in that process. This opt-in collector
does not replace the configured real endpoint in normal runs. Replay resource
checks return `content` mappings with every requested image marked absent, so
the SDK sends the image bodies before retiring its batches. Receipts retain
operation/count/byte metadata only, not images or resource identifiers. HTTP
receipt and queue drainage establish local transport behavior, not backend
ingestion or playable server-side Replay. Stop the collector after the uploader
settles. Validate its protocol with
`python3 -m unittest discover -s tools/perf -p test_http_fixture.py`.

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
| `--tiers light` / `--tiers medium` | Restrict compare to selected workload tiers; also supported by Cocos matrix |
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

`single` executes one workload. By default, `compare` describes SDK-off/on workloads at light and
medium rates. Native iOS uses four cases per repetition, with a separate baseline at each rate;
native Android uses the same one-device, four-process scheduler (runtime
validation pending). Historical Android comparisons used one process. Cocos uses
the same scheduler with six cases per repetition (two rates, each with SDK-off,
SDK without Replay and SDK with Replay) and one owned process per case.
Use `--tiers light` with `--mode compare` for only the light-load matched pair;
the scheduler still owns case links, queue settlement, and the combined report.
Cocos retains its Replay-off control and Replay-on case for the selected tier.
Native iOS simulator `compare` automatically executes four fresh-process cases
with preserved storage and a fixed loopback HTTP fixture, links matching baselines,
and writes a combined report. These are exploratory differences; preserved caches
do not establish strict isolation. Physical `compare` and native iOS `matrix`
execution remain gated on whole-round SDK delivery. Matrix planning still describes
fresh installations per case. iOS single runs retain storage and finish after
observed queue settlement. Subsequent iOS single runs use fresh processes with
preserved caches; discarded batches or drain timeouts block continuation. Queue settlement does not authorize fresh-install deletion.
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
| iOS/native | Single/compatibility/network on both targets; simulator compare with retained storage; physical compare and matrix execution gated on delivery confirmation |
| Android/native | Single/compatibility; one-device compare and same-process upload-only recovery; matrix/network/fresh-install pending |
| iOS/Cocos | Single/compare on physical devices and existing booted simulators; shared preserved-process scheduling; optional verified iOS gate; matrix planning |
| Android/Cocos | Single/compare on physical devices and existing emulators; shared preserved-process scheduling; optional verified iOS gate; matrix planning |
| iOS or Android/Unity, Flutter | Reserved framework names; adapters pending |

Unsupported combinations fail before any device operation. Legacy Android
`scenario=all/stress` are blocked by the app; historical data remains readable. Explicit Android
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
| No mode provided | `single`, `sdk_light` | Legacy Android ADB `all` is now blocked |
| Compare | Rate-matched 20/s and 80/s baselines; 4 native cases per repeat | iOS simulator and Android use settled queues and retained storage; iOS physical execution remains gated |
| Default duration | 60 seconds per case | Excludes warmup, cooldown and finalization |
| Warmup | 10 seconds per case; range 0–60 | Existing Android UI preferences remain in effect only for UI/legacy ADB |
| Repetitions / cooldown | 3 / 15 seconds | Only accepted in compare/matrix modes |
| Light / medium / threads | 20/s / 80/s / 2 | Rate is total per producer workload, not per thread or individual SDK event |
| Duration/rate bounds | 1–1800 seconds / 1–500 samples per second | Physical iOS matrices retain a minimum 60-second measurement |
| Baseline override | `--baseline-rate` only for single baseline | Compare uses rate-matched light/medium baselines |
| Sampling | CLI percentages 0–100 | Android intent/SDK fractions 0–1; iOS SDK integers 0–100 |
| Settings precedence | Explicit CLI > selected profile > bundled defaults | Android bridge sends all supported settings so saved UI state cannot leak into CLI runs |
| Connection | Same `FT_PERF_DATAKIT_URL`, `FT_PERF_DATAWAY_URL`, `FT_PERF_CLIENT_TOKEN`, `FT_PERF_RUM_APP_ID`, `FT_PERF_HTTP_URL` environment variables | No private credentials in profiles or launcher logs |
| HTTP fixture | `FT_PERF_HTTP_WORKLOAD_ID` identifies a controlled response fixture for native Android/iOS runs | Missing IDs remain `unverified`; a supplied ID is a claim until the fixture is checked |
| Invalid input | Reject before device operations | Legacy Android ADB still normalizes numeric inputs; unified commands and Android settings form validate their exposed fields |
| Compatibility | Run platform-specific functional checks | Android dependency/API probes differ from iOS UIKit/WKWebView navigation |
| Memory / network | Preserve source and units | Android PSS/UID traffic are not iOS footprint/device or workload traffic |
| Report | Preserve every case ID and repetition, never merge light/medium baselines | Native host compare emits one parent report with linked per-process runs |
| Finalization | Not counted as measured duration | Hosts retain SDK storage after observed queue settlement. Shared reports confirm upload when matching SDK transport success and a complete empty queue boundary are present; backend ingestion is outside test scope. |

SDK switch details remain in platform profiles: FileDataStore is Android-specific;
Replay privacy and iOS cache controls must not be silently reinterpreted on Android.
The CLI's same sampling percentage does not imply the same SDK sampling unit or
identical event counts. Cocos `compare` remains exploratory because SDK storage is preserved. Native
Android compare retains storage across fresh processes and is also exploratory. iOS isolation alone is not device acceptance or proof of
server ingestion.

## Versioned Android/iOS/Cocos profiles

`parameter_registry.json` owns the versioned common defaults, units, bounds and
mode applicability. `profile_contract.py` loads it for v2 configuration
resolution and legacy host adapters. Maintained defaults live under each project's
`configs/`; project `capabilities.json` files are read before device access.
Their `parameter-mappings.json` files are maintained mappings checked against the
resolver. Android accepts its original flat profile and v2 canonical profiles;
both resolve to the original Android intent fields. Existing run artifacts remain
readable.

V2 separates `platform` (OS) and `framework`; SDK settings live under
`extensions.android`, `extensions.ios` or `extensions.cocos`. Log/Trace sampling is
0–100. Android converts it to SDK fractions at the intent boundary, and Cocos
receives a fraction after explicit conversion. Cocos must select one producer
thread; eight logical lanes do not mean eight threads. Unknown or unsupported
settings fail before installation. Partial profiles inherit validated project
defaults; explicit CLI values take precedence. Routing stays in CLI arguments.
The Android settings form shows sampling as integer percentages and rejects invalid
entries before saving; it converts to the existing native fractional fields at the
form boundary.
Existing valid saved settings remain in use until the user restores defaults.

Each invocation writes `resolved-config.json` with requested/resolved inputs,
sources and unknown applied values. iOS places it in `invocations/<id>/` beneath
the output root; Android places it beside `launch.json` and Cocos places it beside
the plan/execution. Runtime credentials
are never accepted by these schemas. Raw host formats and historical outputs are
preserved. See the [adoption record](../../docs/adoption/ios-cocos-standard-adoption.md)
for report-format migration gaps and acceptance checks.

Android example (rebuild the APK after the runner changes):

```sh
python3 tools/perf/run.py --platform android --framework native \
  --target simulator --device emulator-5554 \
  --app android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk \
  --mode single --scenario sdk_light --duration-seconds 60 \
  --warmup-seconds 10 --light-rate 20 --threads 2
```

For a physical Android device, change target to `device` and use its ADB serial.
Android requires an explicit serial and an app process that is not already running;
finish any active test and close the process first. Omit `--app` to use an already
installed, updated host. Results are pulled by an exact generated launch ID to
`perf-results/android/<launch-id>/run`, with `launch.json` beside it. A timeout leaves
the app running and prints the exact remote directory for later collection.
Fresh-install and automatic resume are not yet implemented for this adapter.

The direct Android Word command uses the shared eight-section model for runs
with a platform marker. `--legacy-layout` or a custom `--template` selects the
historical fixed-template renderer; unversioned exports use it automatically.
That template assumes three scenarios and rejects compare and pending-delivery
runs. Historical compare HTML and legacy three-scenario Word reports remain
readable. The shared Word generator accepts Android raw run directories:

```sh
python3 tools/perf/generate_word_report.py perf-results/android/<launch-id>/run \
  --output perf-results/android/<topic>/analysis.docx
```

Pass multiple raw run directories for grouped repetitions. The adapter reads
Android's recorded scenario/rate and `sample_count` fields without relabeling
missing requested settings as applied values. The DOCX includes only completed
workloads with usable measurements; invalid input reasons remain in the adjacent
`.analysis.json`. No DOCX is produced when none qualify. Formal acceptance is evaluated only with an
explicit versioned profile and complete evidence.
For native and Cocos Android/iOS hosts, shared HTML and Word preserve the normalized SDK traffic
model from `sdk_diagnostics.json` for readable pending runs and display its
partial or missing observations in Core Performance. Explicitly completed
workloads may contribute exploratory repetitions and matched differences while
delivery remains pending. Pending status without explicit workload completion,
stopped work and failed exports remain excluded. Strict delivery eligibility is
evaluated separately. A readable pending run therefore
keeps the same execution, measurement, delivery and verdict dimensions in the
shared single HTML and Word models. Its sanitized device/configuration context
and available per-run CPU, memory and workload observations also remain visible
in Word, explicitly labeled as partial evidence. The same retention applies to
readable pending iOS runs, using physical footprint rather than Android PSS.
When `sdk_proxy_traffic.json` is present, shared Word also shows the same
run-identified external mitmproxy HTTP body observations as shared single HTML:
per-channel TX/RX, tagged/mixed/unattributed flow counts, response counts and
scope. It rejects a proxy file for another run and never treats proxy HTTP
responses as whole-round ingestion receipts.
Android SDK-on runs also export `sdk_applied_config.json`, keyed to the same
`run_id`. The shared analyzer checks its schema and run identity, includes its
hash in the analysis sources and groups on its sanitized public SDK API
arguments. These arguments confirm which initialization calls returned; they
do not read SDK internal state or confirm upload. Explicitly completed pending
workloads can enter exploratory groups; strict delivery eligibility remains separate.

Matrix HTML stress evidence shows measured completion records first, with warmup
completion and the full source-order event stream in separate expandable tables.
Event values retain their metric names and are not relabeled as sample counts:
Android start markers and progress records do not carry phase-end quantiles or
HTTP failure totals. Explicit sample counts remain separate, and missing fields
stay N/A. SDK-off baselines have no SDK call-group timing operation.

Merge independently collected iOS scenarios without rerunning them:

```sh
python3 tools/perf/generate_matrix_report.py \
  <baseline_run_dir> <sdk_light_run_dir> <sdk_medium_run_dir> \
  --output perf-results/ios/<topic> --lang zh
```

Attach independently collected compatibility evidence to a comparison:

```sh
# Run from the repository root with an installed current test APK and configured
# ignored environment file. Replace target/device together for a physical device.
(
  set -e
  source .env.local
  python3 tools/perf/run.py --platform android --target simulator \
    --device emulator-5554 --profile android/configs/native-default.json --preflight
  REPORT_RUN="perf-results/android/compare-light-compat-$(date +%Y%m%d-%H%M%S)"
  python3 tools/perf/run.py --platform android --target simulator \
    --device emulator-5554 --mode compare --tiers light \
    --profile android/configs/native-default.json \
    --repetitions 3 --duration-seconds 60 --warmup-seconds 10 \
    --cooldown-seconds 15 --light-rate 20 --threads 2 \
    --output "$REPORT_RUN/compare"
  python3 tools/perf/run.py --platform android --target simulator \
    --device emulator-5554 --mode compatibility \
    --profile android/configs/native-default.json \
    --output "$REPORT_RUN/compatibility"
  python3 tools/perf/generate_matrix_report.py \
    --matrix "$REPORT_RUN/compare/matrix.json" \
    --compatibility-run "$REPORT_RUN"/compatibility/*/run \
    --output "$REPORT_RUN/report" --lang zh
)
```

`compare` and `compatibility` are separate modes; `--compatibility` is not an
add-on to `--mode compare`. Run them sequentially on the same device. The native
default profile enables SDK upload compression; use an explicit local profile
for another configuration. Compatibility keeps destructive Crash/ANR probes
disabled and requires reachable configured workload/upload endpoints. The report
is `report/matrix_report.html` under the newly created result directory.

Both `generate_matrix_report.py` and `generate_word_report.py` accept
`--compatibility-run <raw_run_dir> [<raw_run_dir> ...]` (repeatable). Word uses the
same arguments but requires `--output <report.docx>`. Supply raw directories with
`run.json`, `summary.json` and `compatibility.jsonl`, not an older HTML report.
The shared `compatibility_evidence.py` model retains every case name, status,
duration, reason, redacted observed values, source timestamp and source hashes.
Passed, failed, unsupported and skipped are counted separately. Missing evidence
remains explicit. Recorded environment matching does not prove the same physical
device or runtime configuration, and a historical attachment does not become a
current-run result. Supplemental runs never enter performance repetitions,
baseline deltas or the performance acceptance gate. Compatibility conclusions
must be reviewed separately, especially failed, unsupported and skipped probes.

Shared HTML/Word resource models also retain measured Java heap used, Native heap
allocated and private dirty memory when recorded. These scopes are not additive
with PSS. Matrix resource charts show medians of per-run means and peaks; linked
peak differences use the same paired-run rules as mean differences. Phase evidence
retains metric-specific samples and coverage. Missing or insufficient coverage
does not become zero. Historical heap capacity fields are not relabeled as usage.
Native in-app renderers are not migrated by this generator change.

The iOS matrix HTML displays observed workload HTTP RX/TX for every exact
configuration, using the normalized per-run duration-weighted rates and repeated-run
medians. These observations remain visible when baseline comparisons are unavailable.
Positional directories do not establish baseline links. Use recorded links or a
`--matrix` manifest with `baseline_run_id` to request pairing; shared eligibility
checks still apply. Light and medium require controls at their respective workload
rates. Unavailable comparisons show their reasons instead of empty matched-pair
charts. Workload HTTP traffic excludes SDK uploads; missing SDK transport byte
measurements cannot be recovered by merging reports or substituting device traffic.
Likewise, iOS CPU/memory and runtime-handle delta panels show an explicit
unavailability message when all paired metrics are missing. Observed resource
values remain in the core charts and expandable metric evidence; they are not
relabeled as SDK overhead and do not bypass baseline eligibility.

HTML charts use two equal columns on viewports wider than 1000 px, including
Cocos comparisons and the matrix scenario comparison. Narrow screens use one
column; an unpaired chart keeps its half-width slot on desktop. Compact SVG
canvases keep axis labels legible, and dense plots scroll within their cards.
The matrix scenario comparison places total network and SDK HTTP body traffic
in one chart with a shared left byte axis. Android uses application UID TX + RX;
iOS native integrates recorded physical-interface rates, and Cocos iOS derives
intervals from contiguous physical-interface snapshots. iOS device totals include
other applications and are labeled explicitly. Available process observations
use a separate process scope; missing process intervals never use device values.
The shared model adds `metrics.network_total` and `network_rate`, preserving
historical `uid` fields as Android evidence. Raw artifacts remain unchanged.
Each SDK case includes a signed total-network delta against its validated paired
baseline only for complete observations with the same scope. Missing pairs,
partial observations and scope mismatches give N/A. Device differences are not
isolated SDK overhead. HTML and Word consume the same totals, scope and delta.
This mapping covers shared single/matrix HTML and Word, plus Android entry points
using the shared projection. Native in-app exports have not adopted this chart;
this change does not certify those exports or older generated reports. Summary-only
iOS exports without interval evidence retain N/A; workload/SDK bytes are not used
as a replacement. Regenerate from retained raw samples to populate this chart.
Matrix charts and summary tables use `C1 baseline`, `C2 sdk_light`, and the same
short label pattern for further cases. The opening configuration overview maps
those labels to load, phase durations, threads, Replay state, and source case IDs;
chart axes omit repeated configuration text.
Traffic comparisons use the same configuration groups as resource charts: each
bar is the median of the per-run measured totals, not a sum of repetitions.
Traffic deltas are calculated for each validated baseline pair before taking
their median. The traffic evidence table records observed/expected repetition
counts and min/max for each metric; partial subtotals retain their marker, and
missing observations are excluded without becoming zero. Individual runs remain
in a separate evidence table in manifest order. HTML and Word use this same
grouped projection, including scope checks and missing/partial states.
Matrix HTML follows a chart-first reading path: resource/traffic comparisons,
throughput/duration, then measured-phase timelines in Core Performance. Identical
displayed environments share one card, while configuration and statistical groups
remain separate. Tables in the reading flow add configuration, pairing, completion,
delivery or disk context; chart values are not repeated in adjacent summary tables.
Exact metric medians, ranges, valid counts, paired differences, phase costs and
traffic bytes remain in expandable Evidence and Reproduction groups. Chart-side
links open the corresponding evidence group, including when following a direct
fragment URL. These presentation changes do not change the normalized JSON or Word
calculations. The same layout applies to Android, iOS and Cocos matrix HTML; other
report entry points keep their existing presentation.
Print layouts also use two columns. Regenerate HTML from retained inputs to
update existing reports.
These layouts and labels are implemented in the maintained shared generators,
not in a saved HTML file. Android, native iOS, and Cocos matrix runs invoke
`tools/perf/generate_matrix_report.py`; future reports from those entry points
use the same stress, common resource, traffic-unit, case-label, and overlaid
measured-phase timeline components. iOS workload HTTP and Cocos frame/scene
observations remain additional scoped metrics, with Cocos frame charts in
Specialized Results. Existing report files
remain historical snapshots until explicitly regenerated. A platform can omit
a chart when it has no corresponding measurement, but missing values retain
the shared N/A semantics and its exact configuration remains in the overview.

The current Android and iOS/Cocos single-run HTML, iOS/Cocos matrix HTML, and
iOS App comparison HTML and native `PerfReport` preview renderer use the eight-section order in
`report_assets/sections.json` (`report_sections.py` loads the same catalog).
The shared
Android/iOS/Cocos Word generator uses those section names and order and includes
the four normalized statuses for every readable run in its parent status. The
legacy Android Word command retains its fixed-template calculations and limits.
Android matrix HTML reports read each included run's `sdk-inner.log` with the same
signal parser as the legacy Android single-run HTML report. Missing and empty files are
shown separately from zero observed matches; iOS and Cocos adapters do not export
this structured signal summary. SDK debug logging is a collection setting, not
proof that a particular signal occurred or that the backend ingested an event.
The App comparison report normalizes the four status dimensions per case and
records a conservative parent verdict. It records shared strict-pair prerequisite
failures but does not issue strict acceptance. Synthetic previews are visibly labeled and
must not be used for performance acceptance.

Measured resource averages, peaks, valid-sample counts and coverage, plus
repeated-run median/min/max/count statistics, now use the same `report_core.js`
calculation in the host reports and iOS offline App. Measured frame windows,
render callback FPS, slow-frame ratio and merged nearest-rank P95/P99 frame
intervals also use this source in host reports, Cocos frame charts and the
active iOS App comparison report. Scoped sample, SDK call-group and HTTP
duration interpretation, including legacy Android/iOS `api_call` provenance and
missing-value reasons, also uses this source. Per-case status dimensions
share this source too, including conservative legacy aliases and unsupported
whole-round delivery claims. Workload validity for repeated runs is shared
between the matrix analyzer and iOS App: only a completed run with one full
workload event, a measured duration at least as long as requested, a generated
sample count, and no recorded SDK/HTTP or compatibility failures can enter
repeat statistics. An `upload_pending` run with explicit completed workload and
passing quality checks can enter exploratory statistics; delivery stays pending
and strict pairing remains ineligible. Workload
throughput uses the same portable core in matrix reports and the iOS App: it
recomputes completed samples per measured duration, then divides by the target
rate. If a historical event lacks completion count, the result is explicitly
marked as an attempted-count fallback in JSON and the reports. A recorder's
precalculated rate does not override the raw count and duration. Contract-level
pair reasons (measurement contract, build, environment and requested workload)
are shared by the host and App.
Strict-pair prerequisites for completed execution, valid measurement, eligible
delivery and matching versioned workload definitions also use this core. The
host passes only selected status evidence and a workload-definition hash to
Node; the App evaluates its recorded definitions offline. Shared pair identity
checks cover recorded baseline run/case links, SDK-off baseline scenario and
fresh-install cache isolation, or the explicitly recorded iOS settled-process
boundary for exploratory pairs. Preserved pairs require distinct launch IDs,
SDK-uninitialized process evidence, settled history and an immediately preceding
linked baseline. Strict eligibility still rejects preserved storage. The host hashes run/case IDs before invoking
Node. Workload-pair checks compare common workload fields, measurement sampling
interval, controlled HTTP identity, run completion and HTTP fixture definitions;
the host hashes HTTP identities before invoking Node. Pair context checks compare
OS, device, engine/build, HTTP workload identity and initial thermal/power state;
the host hashes their detailed values before invoking Node. Replay increment
pairs use the same core for on/off switches, SDK versions, requested groups and
applied SDK settings; the host hashes private configuration groups. Eligible scalar pairs also
use it for absolute and relative differences; a zero reference leaves the
relative percentage unavailable. An explicit nonnegative relative floor is
supported for metrics whose measurement resolution requires one. Host
Python invokes it through `report_core_cli.js` and requires Node.js on `PATH`
(or `FT_PERF_NODE` pointing to a Node executable); the iOS app bundles the same
source and runs it with system JavaScriptCore. Missing core/runtime errors stop
host analysis or mark the App summary unavailable rather than silently falling
back to a second calculation. The iOS in-app same-process pairs remain
exploratory; its current comparison UI does not create Replay increment pairs.
The host still owns pair-result assembly and matrix association. Raw duration
quantiles remain collector-produced, with their recorded algorithm and counts;
the report core does not recompute them without raw duration samples. Shared
report-level status aggregation now records execution, measurement, delivery,
verdict and reasons for shared single-run, matrix and active iOS App reports. Raw `pass`
or `fail` claims and a threshold version string cannot establish a verdict.
The single-run HTML, matrix/Word and active iOS App comparison paths now use
the same workload-validity reasons to downgrade invalid measurements. Same-input
regressions cover Android, iOS and Cocos valid, pending, incomplete and missing
metric cases, plus matched pairs and compatibility failure. Native App runtime
parity, specialized content outside the common model, historical fallback
layouts and visual rendering still have the limits recorded below.

### Report entry points and remaining limits

SDK traffic completeness uses per-channel outstanding attempts only when the
schema-1 start/end counters reconcile with the collector's global in-flight
count. Older or inconsistent exports retain the conservative global fallback.
Sparse completion counters with reconciled evidence are labeled as no completed
uploads in the window; byte values remain N/A, not fabricated zeroes. Matrix
evidence preserves that reason across repetitions. Measured, drain and full-session
bytes remain separate: uploads deferred until drain must not be moved into measured
traffic or interpreted as measured-phase upload overhead.
For explicitly identified iOS simulator runs, physical-interface traffic is
normalized as `host_physical_interfaces`: host background observations excluding
loopback, not application total traffic. Preserve those bytes but omit the
baseline-difference bar and explain the unavailable difference in evidence.
This matters for local SDK receivers: their body bytes travel over loopback and
are absent from the physical-interface counters. Available process counters and
physical-device observations keep their existing scopes and pairing rules.

The native simulator runner now records `process-network/metadata.json`, raw
`nettop.csv`, and timestamped `samples.jsonl` using one continuous macOS `nettop`
subscription to the PID returned by `simctl launch`. It covers TCP/UDP on all
interfaces, including loopback and completed connections. The shared
`process_network_evidence.py` adapter verifies run/launch/PID/bundle identity and
gives these counters precedence over background interfaces for traffic totals.
Both baseline and SDK cases use the same collector; no SDK-body or workload-byte
sum substitutes for the process counter. Collector failure remains unavailable.

This is 1 Hz sampled process traffic, not packet-level wire accounting. Each
measured boundary selects the first following sample (maximum 1500 ms offset);
subtract actual counters without interpolation. Preserve observed start/end,
duration and boundary offsets in normalized evidence and HTML/Word tables.
Reject clock discontinuities, resets, missing intervals over 1500 ms, mismatched
collectors and uncovered boundaries. Sampling offsets can include a small part
of the upload tail; SDK body bytes remain independently completion-attributed.
Do not interpret a small paired delta as precise overhead below this resolution.
Old exports without this sidecar retain their recorded scope and values.

SDK traffic details in single/matrix HTML and shared Word expose the same
diagnostic whole-session and per-phase durations, measured Replay body-byte
subtotal, and run-identity-checked `upload_completion.json` evidence. A queue
probe that is unreadable leaves backlog and delivery unverified; drain timeout
alone is not evidence of an HTTP upload failure. The shared report core marks
delivery `confirmed` when matching run evidence records SDK upload success and
complete queue settlement with no rejection or discard. Validated v3/v4 boundaries
and identity-verified v4 recovery are supported. Queue emptiness alone, workload
HTTP success, and unverified status claims remain insufficient. Backend ingestion
receipts are not required. Historical summaries remain unchanged; their evidence
is evaluated during report generation. Performance acceptance still requires its
own measurement and threshold checks. No recovery attempt is displayed explicitly
as such instead of implying missing upload evidence.
SDK uploaded event counts (`uploaded_count`) remain a separate report metric.
They require SDK-side event evidence and stay N/A when unavailable; successful
upload request counts and HTTP body bytes cannot substitute for event counts.
For native Android `1.7.6-alpha08` and iOS `1.6.8-alpha.8`, the shared
`report_core.js` reconstructs Log + RUM counts from complete
`sdk-diagnostics/events.jsonl` exports. Each channel must have an unambiguous
serial `batch(count) -> upload_start(attempt_id) -> upload_end(success, 2xx)`
sequence. The stopped summary must match the run/session, event count and channel
counters, with no omitted/pending records or unfinished requests. Retries,
discards, concurrent/unmatched batches, unsupported SDK versions and multi-case
sessions stay unavailable with a reason. This conservative historical adapter
does not infer a batch identity that the exporter did not record.

The report labels these counts **Log + RUM, whole session**: warmup and drain are
included, Replay is excluded, and retained-cache records may be included. They
count records in successful requests, not unique generated events, workload API
calls, or measured-phase uploads. Baselines display **Not applicable**. Historical
non-null `stress.jsonl` counts remain readable with their unverified scope marked;
they are not relabeled as reconstructed evidence. Python HTML/Word and iOS App
comparison exports use the same core operation. The network table omits the
uncollected process RX/TX counter columns; existing traffic charts retain their
explicit UID/process/device scope.

Run `python3 -m unittest test_uploaded_events test_report_details test_portable_report_core`
from `tools/perf` to check reconstruction guards, raw preservation, report model
parity and the macOS JavaScriptCore bridge. Debug log files and successful-looking
SDK log messages are not event-count evidence on their own.

Server-received counts (`accepted_count`) and backend ingestion status are outside
the test scope and are omitted from new results, report metrics and acceptance
checks. Historical raw fields remain readable and unchanged. Controlled local
receiver counts are retained only for the dedicated transport diagnostics.
Word resource comparisons reuse the shared metric catalog for units, including
UID rates, collector duration, file descriptors, and observed peaks.

| Entry point | Default path and model | Preserved fallback / limit |
| --- | --- | --- |
| `generate_report.py` | Android/iOS/Cocos raw single or linked baseline → shared `report_summary.json` and eight-section HTML | Unmarked historical Android export delegates to the direct legacy HTML command; a multi-scenario historical run retains its recorded status scope. |
| Direct Android `generate_perf_report.py` | Platform-marked Android run → shared single HTML and companion model | `--legacy-layout` or unmarked input → historical HTML and `report_measurement.json`. |
| `generate_matrix_report.py` | Android/iOS/Cocos raw runs or manifests → shared repeated analysis, `matrix_summary.json` and eight-section HTML | No independent acceptance claim without an explicit versioned profile. |
| `generate_word_report.py` | Android/iOS/Cocos raw runs or manifests → the same grouped analysis in `.analysis.json` and eight-section DOCX | Pagination and medium-specific detail differ; no in-app DOCX path. |
| Direct Android `generate_perf_word_report.py` | Platform-marked Android run → shared Word analysis | `--legacy-layout`, custom `--template`, or unmarked input → historical fixed-template calculation and its documented scenario/pending limits. |
| `generate_ios_network_report.py` | iOS network matrix → grouped network facts, analyzed statuses, `network_summary.json` and eight-section HTML | Proxy HTTP body observations remain partial; no whole-round upload total or acceptance result. |
| iOS App comparison export | Nested iOS runs → bundled `report_core.js`, comparison summary and eight-section HTML | Same-process comparison is exploratory; detailed presentation still has native assembly and no strict acceptance profile. |
| Compatibility and iOS App single run | Shared single CLI renders compatibility with functional scope; native App single runs are exported as raw artifacts for host reporting | Historical reports remain readable; a native single-run App HTML export is not implemented. |

Run `python3 -m unittest test_report_entry_parity` from `tools/perf` for
same-input model checks. It uses temporary sanitized runs and does not touch
device state or retained raw exports.

Environment/version sections list SDK packages individually using recorded run
metadata, including SDK-off baselines. Android displays `ft-sdk`, `ft-native`,
and `ft-session-replay`, plus recorded diagnostics/plugin versions; iOS displays
one `GuanceSDK` version because Agent, Replay, and Diagnostics share a release.
Cocos displays both
wrapper packages from `sdk_versions` and OS-qualified packages from
`native_sdk_versions`. Additional recorded package-map entries remain visible.
Missing versions are N/A; generators never substitute the current checkout's
dependency versions into historical results. Matrix grouping retains native and
diagnostics versions so different integrations do not collapse into one row.
The shared HTML/Word paths, Android legacy templates, specialized iOS network
HTML, and iOS in-app comparison export display these package versions. Native
iOS uses its own table assembly. Verify host presentation and grouping with
`python3 -m unittest test_sdk_versions` from `tools/perf`.

Shared host HTML generated with `--lang zh` contains translated report text at
generation time, including section and chart headings, so its initial Chinese
view is readable without JavaScript. The offline language switch uses an
embedded copy of the English presentation; it does not recalculate metrics or
change the companion JSON. Technical metric IDs, units and raw evidence remain
in their recorded form. Native iOS App report markup has its own presentation
path and is not changed by this host HTML localization behavior.

The portable core has an explicit versioned acceptance evaluator. A rule names
an exact platform/device tier and recorded device model, case, metric definition
(version, unit, scope and method), bound, minimum valid repetitions and minimum
per-run coverage. It requires at least three distinct round IDs, physical Release
evidence, fresh-process clean-storage isolation with distinct verified launch IDs,
the declared delivery policy
and strict comparison eligibility where applicable. An observed repeat range
entirely on the passing or failing side of a bound yields that result; a range
crossing the bound remains inconclusive. `report_status` consumes this shared
evaluation. Matrix HTML and shared Word accept `--acceptance-profile <json>`;
without it they evaluate no acceptance rules. The file must contain
`schema_version: 1`, a `profile_id`, a `version`, a `target` with `platform`,
`device_tier` and explicit `device_models`, and `cases` keyed by `group_id` from
the generated `matrix_summary.json`. Each case declares a delivery policy,
whether strict comparison is required, and one or more metric rules. Supported
metric definitions are listed in `report_assets/acceptance_metric_catalog.json`.
The profile does not supply measured values: the report derives each fact from
raw runs, checks its recorded measurement contract, and retains a hashed round
identity in the companion JSON. The target tier is accepted only when the
recorded model belongs to that profile's explicit model list. A new profile is
needed if the grouped condition ID changes.

No production acceptance profile or threshold values are configured. The
current native runs also lack a complete proof chain for fresh-process clean-
storage isolation and whole-round SDK delivery, so this opt-in path cannot
certify them as passing. `fixtures/acceptance_rules.json` is synthetic test
input, never a production threshold profile. The matrix command's numeric
review lines stay separate from acceptance rules.

Native Android/iOS SDK transport traffic is normalized by `sdk_traffic.py` from
`sdk_diagnostics.json` and phase snapshots in `stress.jsonl`. The shared
single-run, matrix HTML and Word entry points consume the same `sdk_traffic`
records, including Cocos hosts. iOS GuanceSDK `1.6.8-alpha.8` Diagnostics uses the
same schema-1 counters and phase-window envelope as Android FTDiagnostics;
`collector_source` and `collector_version` retain the actual collector provenance.
The matrix HTML compares total application traffic, validated baseline differences,
and RUM/Log/Replay SDK HTTP body bytes in one chart, with a separate average/peak
observed bandwidth chart across completed cases. SDK body bytes retain a distinct
scope from application totals; SDK-off cases omit SDK channel bars. Network presentation
omits workload HTTP, separate SDK direction/channel detail, proxy tables, phase breakdowns and counter
timelines. Diagnostic observations remain in raw artifacts and companion JSON.
HTML and Word reuse `network_summary_presentation`; bandwidth repeats use medians
of per-run duration-weighted means and per-run sampled peaks, with independent
counts and ranges. Device/host interface observations cannot fill missing app
traffic or bandwidth. The evidence table retains only runs
with usable completed-workload measurements. The Word report uses the same case
projection in an overview table. Interrupted or unexecuted cases remain in the
execution manifest; if no run qualifies, no comparison report is generated. Workload labels
use the applied `config.rate_per_second`; the legacy baseline selector is only a
fallback when the applied rate is absent. A new platform
must feed raw semantic `bytes` or `B/s` values to `sdk_traffic_bar` / `bars` in
`report_presentation.py`, not format chart units in its adapter. The shared
renderer formats each traffic tick, bar label, tooltip, and overview card as
B/KB/MB/GB using 1000-based conversion. Matrix traffic evidence tables use the same
conversion in HTML and Word; HTML cell hover text retains exact byte counts.
Normalized values remain raw bytes, including signed baseline differences. Run
`python3 -m unittest test_report_details test_sdk_traffic test_cocos_sdk_traffic test_report_entry_parity`
from `tools/perf` when changing traffic normalization or presentation. These
fixtures check native Android/iOS and Cocos hosts, including missing, partial,
and pending traffic, the rendered unit, and HTML/Word model parity.
No proxy or workload byte count substitutes for a missing diagnostic observation.
Reports expose normalized identity (`platform: android|ios`, `framework: cocos|native`)
while preserving raw legacy `platform: cocos` and `native_platform` artifacts.
When a Cocos export omits `device.simulator`, a matching owned-run `launch.json`
may supply the runner's verified target. The normalized device records this
provenance, and Word includes the consumed sidecar hash. Mismatched or absent
launch evidence leaves the value unknown; raw device identity is never rewritten.
Word's historical `android_sdk_traffic` key remains an Android-only compatibility
alias; new consumers use `sdk_traffic`. Malformed optional diagnostic artifacts
remain unavailable without discarding otherwise usable workload observations.

For Android, the shared
`generate_report.py` CLI, `android_runner.py`, and the direct Android
`generate_perf_report.py` command use the eight-section single-run HTML model
for Android runs carrying a platform marker. The direct command accepts
`--legacy-layout` for its historical renderer; unversioned Android exports
without a platform marker retain that fallback. The shared HTML evidence is
written to `report_summary.json`; the historical renderer writes
`report_measurement.json`. Both HTML paths and the shared/legacy Word paths preserve the traffic model's
scope notes and availability rules. This counts
completed SDK HTTP body observations, separately from UID/device/workload bytes;
window averages are not bandwidth peaks. Default Android HTML and the shared
Word entry point now show the combined app/SDK traffic overview and average/peak bandwidth.
The specialized iOS network HTML uses this same compact projection. UID rates
use recorded samples and shared duration-weighted statistics, preserving case
identity and repetitions. The explicit historical Android layout and native iOS
in-app renderer have not completed this presentation migration; use shared HTML
or Word regeneration for the compact network comparison. Native iOS app-total
availability still depends on exported process observations; workload or device
bytes cannot replace them. These gaps do not imply SDK capability limitations. `measurement_contract.uid_rates` supplies both deltas
and rates for cumulative UID exports, using only contiguous counter intervals.
Explicit missing values, counter resets, missing directions and gaps remain N/A.
See [Android traffic coverage](../../android/README.md#sdk-transport-traffic)
for versions, raw exports and current report limitations.

For iOS real uploads, `ios/tools/mitmproxy_capture.py` records sanitized external
HTTP observations while forwarding to Dataway. Import a capture with
`ios_mitmproxy_evidence.py` and regenerate the HTML report to display tagged
traffic, response status, attribution gaps and the incomplete-delivery limit.
The specialized `generate_ios_network_report.py` also reads imported
`sdk_proxy_traffic.json` from its matrix run directories. It shows attributable
HTTP body bytes per run and channel in the shared eight-section layout, while
keeping the whole-round SDK upload total unavailable until completion and full
transport coverage can be verified. Pass `--lang en` or `--lang zh` when
generating this specialized report; the numeric JSON is language independent.
See the [iOS external capture instructions](../../ios/README.md#external-mitmproxy-traffic-observation-for-real-uploads).

### SDK upload settlement and recovery

The common `upload_drain` policy defaults to a 120-second soft window, 30-second
progress extensions, a 300-second hard limit, one-second samples, and three
readable empty samples. Canonical v2 profiles or matching `--upload-*` CLI options
may override it; values are resolved before device work and recorded with the run.
The host collection deadline includes the hard limit and export slack. A timeout
stops observation while preserving the SDK uploader and storage.

Use `--mode recover-uploads --run-id <original-run-id> --device <id>` for upload-only
same-process re-observation. Android also accepts `--recover-uploads` as an alias.
Recovery requires the original uploader still running on that device; it never
installs an app, repeats measured work, or rewrites the original summary. Each
attempt appends `upload-recovery.jsonl` and `upload-recovery-drain.jsonl` evidence.
Cold restart recovery remains blocked until an adapter proves retained-queue
compatibility. A locally empty queue is not a backend ingestion receipt.


### Phase and capture diagnostics

Shared single-run HTML, matrix HTML and Word now retain `resource_phases` for
warmup, measured work and drain. Each phase uses the same interval-weighted
resource calculation; the tables expose per-metric sample counts and coverage.
Only measured values enter core performance comparisons. Missing tail samples
remain unavailable, and tail observations do not establish ingestion.

Cocos Replay summaries retain observer-covered attempts, saved images, skipped
captures, near-static/duplicate skips and the outcome balance within the measured
window. The balance can include callbacks across phase boundaries and is not a
failure count. Recording-duration metrics still require recording-duration data.
Throughput availability is derived from both the value and its unavailable reason;
its count-source column retains legacy attempted-count provenance. SDK traffic
keeps absent byte samples unknown while identifying explicit not-required/disabled
configuration and observed zero-completion windows separately.

Regenerate historical matrices into a new ignored output directory with the
existing HTML/Word commands; do not rewrite the original runs to add newer host
metadata. HTML and Word companion analysis must agree on phase/capture values,
missingness, pairing and report status.

### Starting after unfinished uploads

New host-driven performance runs accept `--pending-upload-policy wait|fail|force`. The default
is `wait`. Canonical v2 profiles can set `pending_upload_policy`; precedence is
explicit CLI, profile, then shared default. This policy applies to native Android,
native iOS and Cocos launches, including boundaries inside supported comparisons.
It does not bypass capability, workload, configuration or installation checks.

- `wait`: observe the previous uploader again using the existing upload-only
  recovery path. Progress on stderr reports elapsed time, queued records, Replay
  files and in-flight requests every five seconds where observable. Unknown counts
  remain unknown. The resolved `upload_drain` policy bounds observation. Once
  verified, launch the requested test automatically.
- `fail`: stop immediately when prior uploads have not settled.
- `force`: start a fresh process with retained SDK storage after verifying that
  previous measured workloads and producers have finished. Record the pending
  run IDs and `forced_preserved_process_v1` in the new run's process boundary.
  No cache is cleared and no original summary is rewritten. This does not promise
  preservation of an old process's in-memory queues. Reports mark carryover,
  suppress affected overhead comparisons and keep acceptance inconclusive.

For example, append one of these options to an existing supported run command:

```sh
--pending-upload-policy wait
--pending-upload-policy fail
--pending-upload-policy force
```

Force never permits overlapping measured workloads. Missing summaries, mismatched
identities or unverified producer closure still block launch. It also cannot be
combined with `--fresh-install`. A completed SDK-off baseline cannot settle an
older SDK queue. A later verified shared-queue drain may cover explicitly recorded
carryover; the original results remain unchanged.

Automatic waiting requires the original uploader to remain alive; cold recovery
is still unsupported. A timeout does not silently select force. The runner retains
collected evidence and the comparison plan, and reports how to retry or explicitly
choose force. A single run whose own upload tail remains pending still returns a
nonzero exit status; its completed measured workload can be retained by a
comparison while the next launch applies the selected policy. General comparison
checkpoint resume and a destructive reset command are not introduced by this
policy; after a stopped comparison, use a new output directory. Native manual UI
starts retain their own lifecycle restrictions; these options are host CLI controls.
