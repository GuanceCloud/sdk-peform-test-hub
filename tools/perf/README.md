# Shared performance runner

The versioned [Android browsing profile](../../android/configs/native-browsing.json)
and [iOS browsing profile](../../ios/configs/native-browsing.json) select the same
scripted Light and 50 mixed samples/s Medium with identical business/UI cadence.
Medium v5 replaces 1% of synthetic Actions with Errors at the default rate:
2,970 Actions + 30 Errors/minute; Log/HTTP counts and sample rate are unchanged.
Error input budgets contribute to workload achievement, independently of test
execution failures. Historical v4 profiles retain their original input mix.
Use the [Android workload guide](../../android/README.md#scripted-browsing-and-mixed-input-workloads)
for budgets, baseline selection and fixed-size, distinct-pixel network images.
The [iOS workload guide](../../ios/README.md#scripted-browsing-and-mixed-inputs)
documents simulator fixture automation and manual/physical-device configuration.
The workload kind maps through `extensions.android.scenario_workload.kind` or
`extensions.ios.scenario_workload.kind`; the hosts record distinct implementation
IDs with the common input plan ID `native-browsing-v5`. SDK event counts and
performance overhead remain platform-specific.
These images use the existing controlled workload fixture, not a new SDK intake
endpoint or credential. Rate overrides unsupported by a script fail before device
operations. Shared `scripted_budget_v1` assessment uses planned steps/duration and
the minimum per-operation completion ratio; historical constant-rate assessment
is unchanged. HTML/Word consume the same normalized budget/image evidence.
For manual runs, `http_fixture.py --kind browsing_v4 --host <reachable-address>
--port 8767 --output <ignored-run-dir>/http-workload.jsonl` serves the same
4 KiB/16 KiB input contract. It accepts workload GETs only, caps connection
workers at 16 by default and closes them on Ctrl-C. `--workers 256` selects a
bounded capacity comparison; supported values are 1-256 and do not change the
app's producer `--threads`. It is separate from the SDK intake URL.
Workers are created on demand for accepted connections, rather than preallocated
at the configured limit. This limit is separate from requested/effective listen
backlog and from the client's unfinished-operation limit.
The current browsing fixture sends `Connection: close` after each response so
idle keepalive connections cannot reserve all workers. Response sizes and pixels
are unchanged; each workload record declares its `connection_policy`. Start a new
comparison with a fresh matched baseline after updating the fixture: connection
reuse affects HTTP timing and wire traffic. Historical fixture kinds retain
their connection reuse behavior, and the SDK upload collector still supports
keepalive.

Browsing fixtures request a bounded listen backlog of 256 with 16 default workers.
`server_listen_backlog` reports that requested value; the operating system may
cap it at a lower value (for example, macOS `kern.ipc.somaxconn`). It does not
report the effective queue length or queue occupancy.
An independent thread records `fixture_capacity` samples every second, including
active/peak workers, whether the accept loop is waiting for a worker, and that
wait's elapsed time. `worker_limit_reached` and `worker_admitted_after_wait` events
capture shorter waits. Each workload receipt also includes admission wait time;
`fixture_response_failure` records disconnected or timed-out response writes
without URLs, payloads or error descriptions. Peaks cover the fixture lifetime;
the operating system listen queue's actual occupancy remains unobserved.
Browsing workload receipts and response-write outcomes retain only validated
synthetic `x-ft-perf-request-id` values (`warmup-<index>` / `measured-<index>`).
`fixture_response_complete` records the write duration and attempted byte count;
a successful socket write does not establish that the phone received the body.
Align IDs within the case's timestamps; IDs are reused across cases, and a new
fixture configuration requires a fresh matched baseline and complete comparison.

After restarting an older fixture to load these diagnostics, follow its existing
log in a second terminal without opening another server:

```sh
python3 tools/perf/http_fixture.py --monitor --monitor-seconds 300 \
  --output perf-results/ios/<fixture-directory>/http-workload.jsonl
```

The monitor labels the last retained sample separately, then counts new live
samples and worker-limit events. Its summary does not claim that a stall shorter
than the sampling interval was absent. The workload and SDK delivery validity
rules remain unchanged; start a new matched baseline after changing the fixture.

## Selecting the report entry point

Use maintained shared generators for current reports; treat saved HTML/DOCX as
versioned outputs, not as live views of the working tree.

| Task | Maintained entry | Evidence and limit |
| --- | --- | --- |
| One raw run or linked baseline | `generate_report.py` | Eight-section HTML and `report_summary.json`; generate in a documented copy because this entry writes beside its input. |
| Baseline/Light or repeated matrix | `generate_matrix_report.py --matrix <source-matrix.json> --output <new-ignored-dir>` | HTML and `matrix_summary.json`; recorded run IDs and baseline links determine pairing. |
| Word for the same matrix | `generate_word_report.py --matrix <same-source-matrix.json> --output <new-ignored-dir>/report.docx` | DOCX and `.analysis.json`; use the same language, acceptance policy and assessment scope as HTML. |
| Native iOS network evidence | `generate_ios_network_report.py` | Specialized HTML/JSON with the same compact application-traffic projection; no substitute for missing process observations. |

See [entry points and remaining limits](#report-entry-points-and-remaining-limits)
for direct Android dispatch, native App exports and explicit historical fallbacks.
Regenerate from preserved raw inputs into a new ignored bundle. Its index/manifest
must identify source matrix/run IDs, generator commit plus working-tree hashes,
generation options, output paths and validation. Choose primary runs by recorded
execution identity, not report mtime or a directory named `preview`. Link the
verified bundle explicitly during a review; older generated reports keep their
historical status. A current report does not establish SDK performance acceptance.

## Capacity display units

Storage charts choose a shared decimal B/KB/MB/GB/TB unit from the largest valid
absolute value in the chart. Disk evidence tables and Word rows use the same
1000-based family, preserving signed growth and unavailable observations.
Memory charts retain binary B/KiB/MiB/GiB/TiB units with 1024-based conversion.
Chart axes, legends and point tooltips use the selected display unit. Traffic
retains decimal units and `/s` for rates. Raw byte values, metric identifiers,
statistics and assessment thresholds remain unchanged.

Disk evidence uses first/last measured-phase boundary values for Run directory
growth; missing boundary samples remain unavailable. Disk sample count includes
only valid nonnegative Run directory observations. The observed span is the
time between the first and last such observations and requires at least two;
resource timestamps alone cannot establish disk coverage. Interior gaps remain
gaps, and the span does not assert continuous observation.

## Cartesian bar layout

The shared native Android/iOS HTML single-run and matrix generators place sparse
bar comparisons side by side when the containing chart grid is at least 960 CSS
pixels wide. A card qualifies when it shows at most three configuration groups
and its estimated axis, label, series and caption width fits 500 SVG units. Dense
or larger comparisons span the full report width; narrow grids also use one card
per row. Every panel retains X/Y axes, readable
ticks, case labels and numeric captions. Dense comparisons and narrower containers
use vertically stacked panels with one shared Y range; no case requires a
horizontal plot scrollbar. Responsive SVG representations are selected by the
chart container's width. CPU denominators, signed baseline differences, partial
subtotals and missing observations retain their existing meaning. Validated
baseline links place matching matrix groups next to each other while preserving
case IDs and the normalized summary order.
Matrix bar layouts also retain the boundaries of those baseline comparison
groups. A wide chart keeps a baseline and its linked SDK configurations on the
same panel when they fit; larger comparisons in narrower containers split only
within that group and show its case labels above the panels. A row never joins
the tail of one linked baseline group to another. Only unambiguous eligible pair
links establish these groups; matching rates or adjacent labels do not. All panels
retain the chart's shared Y range and the original metric values.
Native iOS matrix charts keep all configuration variants linked to the same
validated baseline together, including SDK configurations with Replay off and
on. This grouping applies to resources, workload metrics and aligned timelines;
it does not pool configurations or change comparison eligibility. Unlinked runs
retain their recorded scenario cohorts. Comparisons of up to three cases stay
in one Cartesian plot at every responsive width and in print, using wrapped
case labels and staggered captions where needed. Larger comparisons may still
use stacked panels with a shared scale.
Resource charts annotate mean and peak bars with the SDK bar value minus the
linked baseline bar value, calculated before display rounding. Eligible metric
pairs and one unambiguous baseline in the same chart are required. Missing or
ambiguous comparisons have no delta label; zero and negative differences remain
visible. CPU differences retain their own denominator and percentage-point unit.
Per-run paired difference medians remain separate analytical statistics in the
data evidence and companion JSON; they do not supply value-bar annotations.

`report_assets/svg_charts.py` owns this layout and `report_assets/report.css` owns
responsive/print selection. Cocos retains its existing geometry through the
explicit `cocos_bar_layout` context and `report_assets/cocos_bar_charts.py` until
its separate redesign, except that total network traffic and bandwidth charts
use the shared responsive layout across all hosts. Four or more configuration
groups place each of these charts on its own full row; dense captions and narrow
containers may require the same layout with fewer groups. Native in-app renderers
and Word pagination are outside
this HTML layout change. Regenerate into a new ignored output directory to update
a retained report; saved reports and raw evidence are not modified.

## Diagnostic network timeline semantics

Physical native and Cocos iOS runs default to `FT_PERF_IOS_NETWORK_CAPTURE=rvi`
(explicit `off` disables collection). `ios/tools/rvi_network.py` owns USB RVI and
Apple PKTAP capture; authenticate with `sudo -v` in the caller's terminal first.
The physical runner refreshes existing authorization with `sudo -n -v` every
60 seconds in the same terminal context for the entire workflow, including
comparison cooldown and upload drain. The helper stops on completion, failure or
interruption, never prompts for a password and never changes sudo policy. Missing
initial authorization blocks execution; refresh failure blocks the next compare
case. Plans, preflight, recollection and capture-disabled workflows do not start
the helper. Each new capture also checks authorization before device operations.
`rvi_network_evidence.py` validates launch/run/PID/bundle identity, native phase
digests, metadata and coverage, then sums attributed physical-interface IP packet
lengths. Payloads are not saved. Its `ios_rvi_pktap_v1` process observations feed
the same HTML/Word total, paired delta and bandwidth projection as simulator
nettop. IP packet totals include transport/TLS/ACK/retransmission overhead but
exclude link/radio and delegated/unattributed traffic; do not compare byte layers
across collectors. Peaks use complete nonoverlapping 1000 ms windows, including
observed zero windows. Drops, parse failures and missing phase coverage remain
partial and ineligible for deltas. Host evidence lives in `rvi-network/` and has
its own native-artifact binding; reimporting identical native data preserves it.
Run `python3 -m unittest test_rvi_network test_process_network test_ios_device_runner`
from `tools/perf` to validate these paths offline.

Retained diagnostic or historical network-rate timelines use the same
duration-weighted measured means as resource summaries. Current shared rendered
reports use application totals and bandwidth instead of network detail timelines. A short terminal interval with no completed workload request
remains a genuine zero point on the curve; it does not represent the run's rate.
Missing observations break the curve. Concatenated multi-run rate series show
labels only, while cumulative-counter legends identify the last observed count.
Workload HTTP includes SDK-added Trace headers and excludes independent SDK
uploads. Total process traffic and SDK transport bodies retain their separate
scopes, collection windows and evidence. Traffic labels use decimal KB/MB/GB;
raw calculations remain in bytes.

## Publishing reports to the OSS viewing site

Name comparison batch directories consistently across platforms:
`perf-results/<platform-or-framework>/<target>-<tier>-<replay-mode>-<YYYYMMDD-HHMMSS>/`.
Use `device` or `simulator` for target; `light`, `medium` or `both` for tier;
and `replay` for a Replay comparison, or `no-replay` for a comparison without
Replay. The timestamp records local batch creation time. Do not substitute a
device model for target or append a process ID. Keep device identity in recorded
metadata. Choose a new timestamp if the directory already exists; never reuse
a prior batch for a new run. Pass the selected directory explicitly through
`--output "<batch>/compare"`; directory naming does not change CLI defaults.
Cocos comparisons on Android and iOS use this explicit output directory directly,
including both Creator versions and the shared/direct runner entry points. Their
report is `<batch>/compare/matrix_report.html`, with per-case artifacts under
`<batch>/compare/runs/`. A new or empty destination is required before device
operations. Cocos single runs, offline matrix plans and automatically selected
outputs retain their existing layouts; historical comparison bundles are not moved.
Renamed local batches retain an old-path alias when existing manifests contain
absolute paths. Preserve raw bytes, internal case/run IDs and archive revisions.
Already-published archive URLs remain historical paths; naming changes do not
relocate or delete them.

Each report describes the tested SDK combination, not a single SDK package.
The publisher archives the entire report batch directory, including the final
HTML, companion JSON, matrix plans, profiles, raw runs, sampling streams and logs.
It preserves relative paths and original file bytes. Only `.DS_Store` files are
excluded. Keep the original local evidence; publication does not delete it.

Set `FT_PERF_REPORT_OSS_BUCKET`, `FT_PERF_REPORT_OSS_PREFIX`, and
`FT_PERF_REPORT_BASE_URL` in an ignored `.env.local` copy of the root
[environment template](../../.env.example), then source that file explicitly.
The HTTPS base URL must end in the same path as the OSS prefix. The publisher
requires a locally configured `ossutil` identity with `ListObjects` and
`PutObject` access. Credentials are not stored in this repository.

```sh
# Preflight and show the complete archive's final report URL without uploading.
python3 tools/perf/publish_report_oss.py perf-results/android/<run>
# Upload the archive and refresh the English viewing homepage.
python3 tools/perf/publish_report_oss.py perf-results/android/<run> --publish
# An explicit final HTML selects the same enclosing perf-results batch.
python3 tools/perf/publish_report_oss.py perf-results/android/<run>/compare/matrix_report.html --publish
```

Directory inputs select `compare/matrix_report.html` or `matrix_report.html`, or
`report.html` for a single-run directory. If there are multiple final matrices,
pass the intended HTML explicitly. For HTML within
`perf-results/<platform-or-framework>/<run>/`, the entire `<run>` directory is
archived even when the HTML lives in `compare/` or an individual-run directory.
Outside that layout, an explicit HTML archives its containing directory.

Paths under the configured OSS prefix retain the platform/framework layout:

- Native: `<platform>/<run>/archive-<hash>/<original-relative-path>`.
- Framework integration: `<framework>/<platform>/<run>/archive-<hash>/<original-relative-path>`
  (including historical `cocos/<native-platform>/...` archives).
- Cocos: `cocos/<native-platform>/<creator-version>/<run>/archive-<hash>/<original-relative-path>`.

The publisher reads Cocos `creator_version` from recorded report conditions;
it does not infer the engine version from a batch name or SDK package version.
For example, Creator 2.4.9 Android reports use `cocos/android/2.4.9/`, while
Creator 3.8.8 reports use `cocos/android/3.8.8/`. iOS uses the corresponding
`cocos/ios/2.4.9/` or `cocos/ios/3.8.8/` prefix. Matrices mixing Creator versions,
or recorded and missing versions, fail preflight. Historical reports with no
Creator version retain the unversioned `cocos/<native-platform>/<run>/` layout
and appear under `Version not recorded`; existing archives are not moved.

For example, the final report for the Pixel 10 batch is at
`android/device-light-replay-20261009-154318/archive-<hash>/compare/matrix_report.html`.
Its JSON remains at `compare/matrix_summary.json`; raw evidence retains the
`compare/runs/` layout. Platform and framework come from recorded metadata;
historical Cocos exports use their recorded `native_platform`. Directory inputs
use the directory name as the run name. Explicit HTML uses the enclosing batch
name, or outside that layout the matrix directory / recorded single-run ID.
Multiple SDK combinations or versions in a same-target matrix are supported;
comparison validity remains the report generator's responsibility.

Before any OSS operation, the publisher snapshots the directory into a temporary
location and scans all UTF-8 artifacts for obvious credentials/private endpoints,
including decoded JSON/JSONL fields. It rejects symlinks, non-regular files,
mixed targets and missing/escaping final-page file references. Incomplete raw
JSON/JSONL evidence is retained without repair. `publication.json` at the archive
root is reserved for publication metadata. Inspect the entire directory before
publishing because every retained file becomes reachable through the viewing
domain; the scan is not a complete privacy review. Binary evidence is retained
without a text scan. Private-object signing is not implemented: the viewing
domain must serve HTML, JSON and raw artifacts without individual signed URLs.

The revision hash includes the final entry point and every retained file's path,
size and SHA-256. Any raw log, profile, SDK version metadata or report change
creates a new immutable archive. Identical republication skips existing objects
and fills missing ones. Uploads and HTTPS hash verification run sequentially;
temporary snapshots are removed when the command exits. HTML and presentation
assets are served inline; JSON, JSONL, logs and binary downloads use attachment
headers and matching content types.

Only after every archived file is verified does the publisher write and verify
`publication.json`, containing the final report entry point and full file/hash
inventory. The English `SDK Combination Performance Reports` homepage reads
completed manifests and links directly to each final report, without listing
all individual-run HTML files. Incomplete archives are not indexed. The publisher
rebuilds both `index.html` and the exact trailing-slash homepage object. Earlier
report-only and SDK/version paths remain linked with platform/framework/run
labels; existing objects are retained without relocation or deletion.
The homepage uses a compact responsive grid: multiple operating-system sections
on desktop and one column on phones. Sections and framework filters are discovered
from published reports. Cocos has a separate section with Android and iOS
subsections, plus any additional recorded operating systems. Its reports are
grouped and labeled by recorded Creator version; an empty Cocos platform displays
`No published reports yet.` until its first publication. Search, OS and framework
filters combine locally across these sections; without JavaScript every report
remains accessible. Framework badges and batch creation times accompany each run,
sorted newest first within each platform/version. Archive hashes remain in URLs
but are omitted from visible labels. Rebuilding the index follows current OSS
paths, including manually renamed report-only directories.

The publisher accepts safe OS/framework identifiers from recorded metadata.
HarmonyOS, Windows and macOS are operating systems; Flutter, React Native and
Unity are integration frameworks under their recorded OS. New names use readable
fallback labels; optional display-name mappings do not control publication
eligibility. Completed manifests are authoritative for arbitrary new identifiers.
Direct report-only paths follow the native/framework layouts above; legacy
four-component paths use known OS/framework names to resolve their ambiguous
layout. This publication support does not implement a test host or runner adapter
for a new target; those still require the standard's capability and provenance
contracts. Existing report URLs and raw artifacts remain unchanged.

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
does not replace the configured real endpoint in normal runs. The collector reads
complete bounded Content-Length or chunked request framing before acknowledging
a body, including SDK streaming compression. Receipt byte counts retain the
compressed body size and exclude transfer framing. Compressed Replay check JSON
is decoded only for the response; bodies and asset identifiers are never logged.
Malformed/ambiguous framing and bodies above 16 MiB are rejected. Replay resource
checks return `content` mappings with every requested image marked absent, so
the SDK sends the image bodies before retiring its batches. Receipts retain
operation/count/byte metadata only, not images or resource identifiers. HTTP
receipt and queue drainage establish local transport behavior, not backend
ingestion or playable server-side Replay. On the Android emulator, an opt-in
loopback SDK receiver can use `http://10.0.2.2:<host-port>` with
`FT_PERF_DATAKIT_URL`; leave Dataway URL/token unset and keep its HTTP listener bound to host `127.0.0.1`.
This leaves only the workload's ADB reverse mapping and was verified as a
workaround for an ADB 37 abort with two reverse destinations. It is specific to
emulator host routing and does not establish physical-device connectivity.
Stop the collector after the uploader settles. Validate its protocol with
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
| `--compare-replay` | Native/Cocos compare: baseline → SDK Replay off → SDK Replay on per selected tier and repetition |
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
native Android uses the same one-device, four-process scheduler. Native Android
physical-device comparisons with SQLite and compressed uploads were verified on
2026-10-07; native iOS alpha.9 simulator Light comparison was verified on
2026-10-08. These recorded workflows passed the workload/evidence report view;
other profiles and strict physical acceptance retain their documented status.
Historical Android comparisons used one process. Cocos uses
the same scheduler with six cases per repetition (two rates, each with SDK-off,
SDK without Replay and SDK with Replay) and one owned process per case.
Use `--tiers light` with `--mode compare` for only the light-load matched pair;
the scheduler still owns case links, queue settlement, and the combined report.
Cocos retains its Replay-off control and Replay-on case for the selected tier.
Native Android and native iOS comparisons on devices and simulators also support `--compare-replay`.
RUM must remain enabled; all other profile settings remain identical. Each tier
and repetition gets one SDK-off baseline, one SDK case with Replay disabled and
one SDK case with Replay enabled. Both SDK cases link to that round's baseline;
the Replay-on case also links to its immediately preceding Replay-off control.
`--tiers light --repetitions 3 --compare-replay` schedules nine sequential cases;
selecting both tiers schedules eighteen. Omitting the option retains the existing
two-case pair per tier. The option is CLI scheduling metadata, recorded in the
resolution and matrix; it is unavailable in single/matrix, preflight, fresh-install,
or unsupported framework modes. Case profiles are retained under the comparison output.
Cocos also accepts `--compare-replay` to explicitly request its existing three-case
schedule; omitting it retains the same Cocos schedule. Cocos uses its SDK configuration
groups and does not acquire native independent module switching semantics.
The shared HTML/Word model reports both SDK-versus-baseline differences and the
validated Replay-on-versus-off difference, with independent per-round links.
Missing applied configuration, different non-Replay settings or mismatched
controls invalidate the Replay difference. Preserved storage remains exploratory.
Native iOS `compare` automatically executes four fresh-process cases by default
with preserved storage, links matching baselines,
and writes a combined report. These are exploratory differences; preserved caches
do not establish strict isolation. Simulator compare owns a temporary loopback
fixture; physical compare requires an explicit device-reachable controlled fixture,
a signed Release app and one selected connected device. Its per-launch checkpoints
retain collection-only recovery while the shared scheduler owns case links and
the combined report. Native iOS `matrix` and fresh-install comparisons
remain gated on whole-round SDK delivery. Matrix planning still describes
fresh installations per case. iOS single runs retain storage and finish after
observed queue settlement. Subsequent iOS single runs use fresh processes with
preserved caches; discarded batches or drain timeouts block continuation. Queue settlement does not authorize fresh-install deletion.
The continuation check accepts the legacy native iOS v4 `next_round_blocked: 0`
encoding as `false`, while retaining all identity, producer and queue checks.
It does not rewrite historical artifacts or resume a failed comparison manifest.
Cocos currently supports matrix planning only. `compatibility` and `network` select functional checks, requiring the
appropriate profile and runtime endpoints. Neither compare nor core means all
functional checks or all suites.

Native Android `matrix` reuses the preserved-process scheduler for sequential
configuration suites: `core`, `modules`, `sampling` and `storage`. It supports
both execution on one explicitly selected existing device/emulator and device-free
`--plan-only`. Every variant has matched Light/Medium baseline pairs in each
repetition. Generated profiles and resolved per-case overrides remain with the
manifest; measurements use the same shared report model as compare. Output
directories containing `matrix.json` are preserved and rejected for a new run;
saved-plan execution/resume is not implemented. See the
[Android suite overview](../../android/README.md#configuration-matrices).
Android sampling sweeps Log/Trace only; RUM/Replay sampling remains fixed by its
host. Storage varies only supported compression, page size, sync sleep and
datastore switches. Unsupported suites, conflicting sampling CLI overrides and
browsing matrix profiles fail before device access. Planning is not measurement
evidence, and preserved storage does not establish strict isolated overhead.

Target must not change the requested test content. Capability differences must
be validated explicitly, never silently mapped to another mode. Suite catalogs
and profile schemas can differ by framework; the parameter names, units and
meanings must stay the same. Result validity still depends on environment and
measurement quality. Native iOS physical matrices require at least 60 seconds
per measured case; simulator results cannot establish physical performance.

Explicit CLI values override profile values; otherwise profile defaults apply.
`--seconds`/`--cooldown` and the previous iOS mode flags remain legacy aliases.
Use canonical `--mode` and unit-bearing arguments in new documentation/scripts.

For an Android native normal-use reference and sustained stress comparison, use
[`android/configs/native-usage-stress-sqlite.json`](../../android/configs/native-usage-stress-sqlite.json).
It explicitly selects Light at 3 samples/s, Medium at 50 samples/s and SQLite;
see the [Android workflow and sample contents](../../android/README.md#run-your-own-test).
The scheduler pairs each tier with its same-rate baseline. These inputs are an
active-use proxy and a sustained stress preset, not production event-rate evidence.

## Adapter availability

| Platform/framework | Shared entry point |
| --- | --- |
| iOS/native | Single/compatibility/network and retained-storage compare on both targets, including `--compare-replay`; physical compare requires an external controlled fixture; matrix/fresh-install execution gated on delivery confirmation |
| Android/native | Single/compatibility; one-device compare/matrix, device-free matrix planning and same-process upload-only recovery; network/fresh-install pending |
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

Cocos accepts the registered Creator versions 3.8.8 and 2.4.9. Select 2.4.9 with
`cocos/configs/gameplay-scripted-creator2.json` for either operating system.
The shared runner defaults to `gameplay-scripted-creator3.json` (3.8.8), matching
the bundled scripted UI workload: Light is 30 inputs/minute, Medium is 50/s,
measurement is 180 seconds and warmup is 60 seconds. The old default and
OS-specific Cocos runner profiles have been removed; historical run snapshots
remain readable and may be passed explicitly. Legacy matrix planning requires an
explicit retained full profile; the scripted profiles support single/compare. Build the matching example with `cocos/tools/build.py --creator-version
2.4.9`. The app rejects a mismatched engine profile, and shared reports reject
cross-version SDK-overhead baselines. See the [Creator 2 guide](../../cocos/creator2/README.md)
for build evidence and pending runtime checks.

`fixtures/cocos-legacy-profile.json` is a sanitized regression input for retained
uniform workloads and matrix compatibility. It is test-owned and is never loaded
as a production default. Python Cocos matrix/runner tests and the Creator JS
harnesses use it to preserve historical semantics after retiring the old profiles.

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

For Android tail diagnosis, add `--sample-timings`. This opt-in diagnostic sends
`diagnostic_sample_timings=true` and records `config.android_diagnostics.sample_timings`.
Baseline comparisons reject different or invalid sample-timing flags. Historical
exports without this opt-in field are treated as having sample timings disabled.
It buffers up to 10,000 records per phase in memory and exports
`sample-timings.jsonl` after the phase completion boundary; it does not write JSON
on measured callbacks. Records identify sample index, producer, explicit Log /
Action / Error calls, HTTP callback/body completion and HTTP accounting time on
the same monotonic clock. `sample_timing_evidence` declares omissions and scope.
An optional diagnostic watchdog captures one caller stack when a synthetic SDK
Error call is still active after 30 ms. Stack inspection is itself diagnostic
overhead; retain the separate run identity and do not use it as an acceptance run.
Automatic SDK HTTP instrumentation remains inside HTTP timing. These diagnostic
observations do not replace common summary metrics or establish delivery. Resource
samples retain probe start/duration on that clock for temporal correlation; overlap
alone does not establish causation. Keep a diagnostic run's identity separate and
retest original conditions after any repair.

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

The native iOS comparison aliases for footprint, threads, file descriptors and
workload network peaks now use the same median of per-run measured maxima as
the shared charts. The maximum across repetitions remains in `statistics.max`.
Weighted means accumulate deviations from an observed value so constant byte
counters stay exactly constant. FPS annotations use relative percent, while
absolute CPU differences use percentage points. Relative changes below 0.01%
are shown as a display bound; normalized evidence retains their exact values.
SQLite charts measure existing files, including retained cache when storage was
not reset; a baseline with SDK initialization disabled can still have those files.
Native iOS and Cocos iOS CPU peaks and timelines use the shared complete-window
calculation at the recorded cadence, including short boundary samples by duration.
Incomplete windows and uncovered intervals remain gaps. Overlay windows relative to each run's first
measured interval start. The shared overlay legend shows duration-weighted means;
native concatenated timelines use series labels with per-run statistics in evidence.
Historical records without window timing retain an explicit legacy label. Raw
samples, measured means, summary peaks and acceptance thresholds are preserved.

Workload HTTP RX/TX remains a diagnostic observation in companion JSON, with
recorded scope, duration-weighted rates and repeated-run medians. It includes SDK
Trace headers and excludes independent SDK uploads. Rendered shared reports use
total application traffic and average/peak bandwidth instead of this breakdown.
Positional directories do not establish baseline links. Use recorded links or a
`--matrix` manifest with `baseline_run_id`; shared eligibility checks still apply.
Light and medium require controls at their respective workload rates. Missing
comparisons explain their reasons; observed resource values do not become SDK
overhead merely because a baseline is unavailable.

HTML charts use two equal columns above 1000 px and one column on narrow screens.
The network comparison shows total application traffic and its eligible signed
baseline difference, with average/peak application bandwidth in a separate chart.
Android UID and validated iOS process counters retain their distinct scopes.
Device/host interface totals, workload bytes and SDK bodies cannot fill missing
application totals. Partial observations and scope mismatches retain N/A paired
differences. HTML and Word consume the same case projection and normalized facts;
diagnostic channel/phase evidence remains in raw artifacts and companion JSON.
Native in-app and explicit legacy layouts retain their documented presentation
limits; use maintained shared regeneration for the current compact comparison.
This does not certify native exports or older generated reports.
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
The iOS network report also consumes this shared traffic projection when source
diagnostics or process counters exist. `sdk_upload_bytes` is a compatibility
alias for complete SDK HTTP body TX + RX observations in the recorded measured
or measurement-through-drain window, excluding warmup. Its observation object
retains partial subtotals and coverage; partial totals do not fill this alias.
`combined_app_network_bytes` requires complete process or application UID
observations. Proxy availability is independent of diagnostics availability.
Matrix HTML follows a chart-first reading path: resource/traffic comparisons,
throughput/duration, then measured-phase timelines in Core Performance. Identical
displayed environments share one card, while configuration and statistical groups
remain separate. Tables in the reading flow add configuration, pairing, completion,
delivery or disk context; chart values are not repeated in adjacent summary tables.
Cocos environment cards show the recorded Creator engine version alongside the
device and framework identity. SDK package versions remain in the adjacent SDK
inventory; reports never infer dependencies from the current checkout. Different
Creator versions keep separate environment cards.
Historical Creator 2.4.9 runs can establish workload/engineering execution
provenance from an identity-matched runner `launch.json`, the recorded
`cocos2-source-sha256:` fingerprint, and the same run's caller-process PID in
`sdk_diagnostics.json`. The shared reader retains the evidence sources and
failure reasons in `execution_provenance` without rewriting raw exports. A
source fingerprint is not an executable digest; this adaptation does not set
`synthetic=false`, certify clean storage, or upgrade strict performance
acceptance. Missing, conflicting, unsupported or explicitly synthetic evidence
remains unresolved, with the specific reason displayed in report diagnostics.
Exact metric medians, ranges, valid counts, paired differences, phase costs and
traffic bytes remain in expandable Evidence and Reproduction groups. Chart-side
links open the corresponding evidence group, including when following a direct
fragment URL. These presentation changes do not change the normalized JSON or Word
calculations. The same layout applies to Android, iOS and Cocos matrix HTML; other
report entry points keep their existing presentation.
Print retains two columns for timelines and legacy Cocos plots; native bar
comparisons use the same density and available-width rules. Regenerate HTML from
retained inputs to update existing reports.
These layouts and labels are implemented in the maintained shared generators,
not in a saved HTML file. Android, native iOS, and Cocos matrix runs invoke
`tools/perf/generate_matrix_report.py`; future reports from those entry points
use the same stress, common resource, traffic-unit, case-label, and overlaid
measured-phase timeline components. iOS workload HTTP remains diagnostic evidence; Cocos frame/scene
observations retain their framework-specific scope in Specialized Results. Existing report files
remain historical snapshots until explicitly regenerated. A platform can omit
a chart when it has no corresponding measurement, but missing values retain
the shared N/A semantics and its exact configuration remains in the overview.

Cocos scripted `supply_wave_v1` scene operations use the existing measured-frame
`created_nodes` and `destroyed_nodes` fields and their shared HTML/Word metrics.
Destruction counts record calls after `removeFromParent()`; Cocos performs the
final destruction at frame end. The applied `engine.node_lifecycle` definition
and scene revision distinguish this preset from retained scenes. No separate
report calculation path is needed for these counts.

Cocos pool activity uses the recorded engine `pool_activity_scope`. When the
recorded scope is `not_applicable` and no measured counters exist, single-run
and matrix HTML retain a compact explanation in place of an empty pool chart.
Scene evidence and Word use the same availability reason. Historical runs with
no recorded scope remain unavailable; a scene name or requested profile does
not establish applicability. Recorded counts, including zero, remain visible.
This changes presentation only; raw counters and normalized statistics are preserved.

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
calculation in the host reports and iOS offline App. For timed native iOS CPU,
`cpu_peak_window_ms` selects `fixed_duration_windows_v1`: integrate the recorded
interval-average values into complete windows at the configured sampling cadence,
then take each run's peak and the median of run peaks. Historical iOS exports can
supply that cadence through `run.json`'s recorded measurement configuration;
adapters add it in memory without changing raw files. CPU means keep all valid
intervals. Evidence preserves raw interval maxima, peak-window size, complete
window count/coverage and incomplete duration. CPU timelines retain the raw
interval averages, so short boundary spikes can differ from window peaks.
Untimed legacy samples keep an explicitly labeled interval maximum.
Measured frame windows,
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
OS, device, engine/build, HTTP workload identity and power state. iOS native and
Cocos hosts use `ios_nominal_fair_v1`: accumulated heat and transitions between
thermal states 0 (nominal) and 1 (fair) are permitted, including different launch
states. A recorded state 2 (serious) or 3 (critical) at launch, during warmup or
measurement rejects SDK-total and Replay-increment pairs; matching hot states do
not establish eligibility. Missing or invalid launch states remain ineligible.
Drain-only heating does not invalidate an earlier measured window. Other native
platforms retain their initial-state matching rule. The host sends only selected
iOS phase/state observations and hashes private context before invoking Node.
Matrix reports group permitted nominal/fair repetitions together and preserve
actual initial states per run. The native App applies the same thermal rule to
exploratory and strict pair analysis. Public thermal states are a conservative
performance-limit proxy, not CPU-frequency measurements: eligible pairs mean no
recorded serious/critical state, not proof of no throttling between observations.
Historical exports without thermal samples cannot establish continuous monitoring.
The scheduler retains its configured cooldown; this change does not add automatic
cooling, retries, or mid-run cancellation. Raw results and SDK storage are retained.
Replay increment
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
Matrix HTML and Word summaries include workload/evidence diagnostics with run IDs,
recorded execution/measurement/upload sources and analytical pair rejection
reasons. Explicit legacy views retain formal-verdict diagnostics. Status cards
also show their normalized source; absent source
metadata is explicitly unavailable. These are projections of existing evidence,
not a new verdict calculation or an inferred device failure.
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
and identity-verified v4 recovery are supported. Historical native iOS schema-3
exports pinned to `1.6.8-alpha.8` may encode the unblocked v4 flag as numeric zero;
readers recognize that producer-specific false value while retaining every
identity, policy, queue and transport check. New native exports use JSON booleans.
Queue emptiness alone, workload
HTTP success, and unverified status claims remain insufficient. Backend ingestion
receipts are not required. Historical summaries remain unchanged; their evidence
is evaluated during report generation. Performance acceptance still requires its
own measurement and threshold checks. No recovery attempt is displayed explicitly
as such instead of implying missing upload evidence.
SDK uploaded event counts (`uploaded_count`) remain a separate report metric.
They require SDK-side event evidence and stay N/A when unavailable; successful
upload request counts and HTTP body bytes cannot substitute for event counts.
For native Android `1.7.6-alpha08` and iOS `1.6.8-alpha.8` / `1.6.8-alpha.9`, the shared
`report_core.js` reconstructs Log + RUM counts from complete
`sdk-diagnostics/events.jsonl` exports. Each channel must have an unambiguous
serial `batch(count) -> upload_start(attempt_id) -> upload_end(success, 2xx)`
sequence. The stopped summary must match the run/session, event count and channel
counters, with no omitted/pending records or unfinished requests. Retries,
discards, concurrent/unmatched batches, unsupported SDK versions and multi-case
sessions stay unavailable with a reason. This conservative historical adapter
does not infer a batch identity that the exporter did not record.

Cocos uses its recorded `native_platform` and `native_sdk_versions.sdk` for this
native diagnostic calculation. Its framework package version remains separate.
The collector must match the native platform, and the same supported-version,
serial-batch and complete-stream checks apply. Missing native identity remains
unavailable; the adapter never substitutes a framework version or generated calls.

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
change the companion JSON. Network components and dynamic upload notes retain
canonical English markup, including native Android/iOS and Cocos 2/3 reports
on either operating system. Verify single, linked-baseline and matrix language
switching with `python3 -m unittest test_report_language` from `tools/perf`.
Technical metric IDs, units and raw evidence remain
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
evaluation. Matrix HTML and shared Word automatically resolve the maintained
project defaults when invoked through their CLIs. Preserved-storage native/Cocos
comparison runners use the same defaults for their automatic matrix reports.
No threshold input, device-tier
guess or internal group ID is required. `--acceptance-policy none` explicitly
retains data-only reporting. An explicit `--acceptance-profile <json>` overrides
the defaults; it cannot be combined with `--acceptance-policy none`.

The primary report result defaults to `--assessment-scope workload`. It reports
workload achievement and report evidence validity separately. Completed throughput
must reach at least 95% of the configured target with three distinct rounds and
at least 54 seconds of measured coverage per round. A repeat range crossing the
bound remains inconclusive. A below-target workload can still produce valid data.

For scripted workloads, `throughput_ratio` remains the minimum of the
duration-adjusted completed-step rate ratio and each nonempty operation budget's
completion ratio. `completed_throughput_ratio` and `budget_completion_ratio` expose
these components separately; `limiting_budgets` identifies budgets at the composite
minimum. Cocos gameplay reports include moves, fires and rounds as well as telemetry
and HTTP budgets. New admission counters distinguish business lateness/expiration
and capacity rejection from pressure-input loss when recorded. Missing historical
counters remain unavailable. These diagnostics do not relax the 95% threshold or
reclassify historical 17/18 game budgets as passing. HTML and Word consume the same
shared calculation and metrics.

Validity checks use completed usable runs, recorded execution provenance,
collection coverage, declared upload settlement and independent analytical
baseline pairs. Core CPU and native PSS/footprint require three covered rounds;
Cocos also requires render FPS evidence. Debug/simulator/preserved-storage results
retain their limitations without being rejected solely for formal physical-device
isolation. Missing required evidence blocks a valid-data result.

CPU, memory, FPS, latency, storage and network values and baseline differences are
shown for user judgment. Their magnitudes have no automatic overhead budget or
review flag in this view. Both HTML and Word use the same shared calculation and
save `assessment.load_verdict`, `assessment.validity_verdict` and the combined
`assessment.report_verdict`. The legacy normalized `report_status.verdict` is not
the default view's conclusion. Historical/custom threshold presentation remains
available only through explicit `engineering` or `acceptance` scope selection.

```sh
python3 tools/perf/generate_matrix_report.py \
  --matrix <recorded-matrix.json> --output <new-ignored-report-dir> \
  --lang zh --acceptance-policy default --assessment-scope workload
```

The custom file must contain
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

Maintained `android/configs/acceptance-defaults.json`,
`ios/configs/acceptance-defaults.json` and `cocos/configs/acceptance-defaults.json`
define version `2.0.0` of the workload-only policy:

| Check | Default requirement |
| --- | --- |
| Completed workload throughput / target | At least 95% |
| Required evidence | At least three independent rounds and 54 seconds covered per round; completed workloads, execution provenance, core measurement coverage, upload settlement and analytical comparison eligibility |

Resource values have no automatic performance limits. Required absent metrics
remain inconclusive; optional unavailable metrics retain N/A and their reasons.
Issued-count fallback cannot satisfy a completion rule. Mixed devices/platforms
must be reported separately. These validity requirements do not constitute an SDK
SLA or backend ingestion confirmation.

HTML saves `resolved_acceptance_profile.json`; Word saves a companion
`.acceptance-profile.json`. Both analyses retain the policy source, version,
observations, round identities and coverage. Raw measurements and historical
reports keep their original rule version; regenerate into a new ignored folder.

Run the usual report command without extra threshold arguments:

```sh
python3 tools/perf/generate_matrix_report.py --matrix <matrix.json> --output <ignored-report-dir> --lang zh
python3 tools/perf/generate_word_report.py --matrix <matrix.json> --output <ignored-report-dir>/report.docx --lang zh
```

Python library calls preserve the historical `acceptance_policy='none'` default;
pass `acceptance_policy='default'` to `summarize` or `build_analysis` to select the
same CLI policy. Native in-app exports and specialized single/network reports
retain their documented scope; regenerate their raw matrix through the shared
CLI for automatic defaults. A workload/evidence pass does not certify an SDK
performance budget or establish backend ingestion.
`fixtures/acceptance_rules.json` is synthetic test input. Numeric review-line
options remain separate and cannot silently change acceptance budgets.
`test_default_acceptance.py` verifies raw-backed automatic pass/fail/overlap,
paired coverage, distinct baselines, CLI defaults, legacy count rejection and
HTML/Word model agreement.

Native Android/iOS SDK transport traffic is normalized by `sdk_traffic.py` from
`sdk_diagnostics.json` and phase snapshots in `stress.jsonl`. The shared
single-run, matrix HTML and Word entry points consume the same `sdk_traffic`
records, including Cocos hosts. iOS GuanceSDK `1.6.8-alpha.8` / `1.6.8-alpha.9` Diagnostics uses the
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
When owned upload-drain boundaries are recorded, primary traffic charts and Word
overview tables use `lifecycle_scenario_totals`: measurement start through drain
end, excluding warmup. SDK `lifecycle_windows` difference the original cumulative
snapshots once, including completions between phase snapshots. The original
`scenario_totals` remains measured-only evidence. Network counters use the same
declared window. Missing final PID coverage remains a marked known subtotal and
cannot produce a paired delta; simulator collection now waits through drain end.
Historical inputs without drain boundaries retain their explicitly labeled
measured-only chart. Run `python3 -m unittest test_drain_traffic test_process_network`
for snapshot, phase, counter reset, partial coverage and collector stop regressions.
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
`ios_mitmproxy_evidence.py` and retain tagged
traffic, response status, attribution gaps and the incomplete-delivery limit.
The specialized `generate_ios_network_report.py` also reads imported
`sdk_proxy_traffic.json` from its matrix run directories. It shows attributable
HTTP body bytes per run and channel in the shared eight-section layout, while
keeping the whole-round SDK upload total unavailable until completion and full
transport coverage can be verified. Pass `--lang en` or `--lang zh` when
generating this specialized report; the numeric JSON is language independent.
Start and collect current iOS tests through the
[unified runner workflow](../../ios/README.md#supported-workflows). Imported proxy
captures remain optional companion evidence.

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

Cocos compare with `--pending-upload-policy wait` observes upload-only recovery
after each pending case, including the final case. Recovery exports remain under
the matrix's `upload-recovery/<case-id>/` directory; their append-only records and
attempt diagnostics are also attached to the matching case export after checking
its unchanged `run.json` identity. The matrix records the recovery source. Failed
recovery stops the comparison with its evidence retained; `force` does not invoke
this observation. Original summaries and measured samples are not rewritten.
Reports retain discard/rejection evidence from the original run and every verified
recovery attempt. A later empty queue cannot establish lossless delivery after
known transport loss; resolve the cause and rerun the affected workload.

The maintained Android, iOS and Cocos performance profiles use a Log cache limit
of 20,000 records. Light and Medium share this SDK initialization setting,
including Replay-off/on variants. Override it through
`extensions.android.sdk_config.log_cache_limit_count`,
`extensions.ios.sdk_config.FTLoggerConfig.logCacheLimitCount`, or
`extensions.cocos.sdk_config.logger.logCacheLimitCount` in v2 profiles; retained
v1 profiles use the corresponding key under `sdk_config`. The accepted range is
1,000 through 2,147,483,647 records. Resolved configuration records the chosen
value; host applied configuration records the value passed to the SDK. Explicit
cache-policy matrix overrides retain their own settings. Direct legacy
Cocos host imports that omit the field still use the native SDK default.
Treat a capacity adjustment as a new SDK configuration requiring new measurements,
not as a repair to historical discarded records.

Cocos host run-history markers are separate from SDK cache isolation. New hosts
record `cache_isolation: preserved` and a separate
`storage_initialization.first_run_in_host_storage` observation. The shared reader
adapts a historical first-baseline `fresh_install` marker only with a matching
runner launch and complete settled preserved-process evidence. The normalized
run retains `cache_isolation_evidence`, matrix rows expose the normalization
sources, and original JSON/sample files remain unchanged. This restores the
baseline repetition group without claiming clean storage or changing acceptance
requirements; unverified or conflicting history remains separate.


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

### Performance assessment presentation

The summary contains one performance conclusion card. It presents the existing
normalized report status through `report_core.js:reportAssessment`; HTML, Word,
native iOS and the Android legacy renderer reuse that presentation model.
Rendering does not reevaluate thresholds or promote an inconclusive verdict.

- No versioned rules/evaluation: neutral presentation, explicit missing rules or
  evaluation, and the steps needed before performance acceptance can be assessed.
- Evaluated with unresolved evidence: warning presentation, the specific missing
  conditions, the recorded rule version, and follow-up evidence requirements.
- A repeat range crossing a threshold: warning presentation explaining variation.
  Other unresolved conditions take precedence in the headline.
- Pass or fail: green or red presentation based on the final shared verdict,
  with the rule version and source evidence retained.

HTML exposes assessment details and links to metric/source evidence. Word uses
the same localized headline, status, reasons and next steps. Synthetic acceptance
fixtures verify these states and must be labeled as previews, never device
acceptance. `test_report_assessment.py` covers state distinctions, missing evidence,
localization and rejection of a pass when the parent report is inconclusive.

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


### Verified review annotations

Matrix HTML and Word accept the same optional `--review-context <file.json>`.
The version-1 context declares the exact report run IDs, SHA-256 identities of
source files, and bilingual table blocks assigned to the existing eight sections.
Source drift, mismatched run identity, unknown sections and malformed tables fail
generation. HTML and Word preserve the same `review_context` in their companion
JSON and render its tables in both supported languages. Review annotations never
override raw measurements, comparison eligibility, thresholds or verdicts.
They can record cross-platform scope differences, observed zero/missing/not-
applicable examples, excluded attempts, diagnostic findings and unresolved gates.
Source hashes verify identity, not the truth of arbitrary narrative; review the
annotations against their cited evidence before using them.

### Native Android/iOS additive collection alignment

Native resource adapters share `memory_resident_bytes` and
`disk_sdk_database_bytes`, preserving platform-specific PSS/footprint/heap IDs and
existing acceptance thresholds. RSS means resident pages, not footprint or PSS;
Android VmRSS is an approximate kernel counter. Database occupancy covers SDK
SQLite plus WAL/SHM/journal logical file sizes, not Replay, FileDataStore payloads
or memory queues. Measured resource means use valid-duration weighting; historical
runs without these fields stay unavailable.

`disk_sdk_event_cache_bytes` is the common SDK event-cache occupancy metric:
Android counts its pinned FileDataStore tree plus SQLite/sidecars; iOS counts
SQLite/sidecars. Retained files, event aggregates/history and storage metadata
count even in SDK-off baselines. Replay files, host outputs, memory queues and
cumulative I/O do not count. Preserve the SQLite-only component as
`disk_sdk_database_bytes` and Android's file component as
`disk_sdk_file_datastore_bytes`. Raw `sdk_event_cache_files` records storage types
and non-atomic component snapshots. Missing or scan-budget-exceeded observations
remain N/A with coverage; old exports are not backfilled from SQLite or write
counters. Measured duration weighting and per-run sampled peaks use the common
report core; HTML, Word and native iOS timelines use the same metric definition.

Both native frame collectors feed `report_core.js::frameTimings`: callback FPS
uses summed foreground callback intervals, P95/P99 use nearest rank, and slow
intervals exceed 25 ms. Android follows display cadence; iOS requests 60
callbacks/s. Source and cadence remain explicit, and callback observations do
not imply presented frames or Replay recording FPS.

Workload HTTP encoded bodies use `network_workload_{rx,tx}_body_bytes` counters
and `network_workload_{rx,tx}_body_bytes_per_sec` rates, with combined
`network_workload_body_bytes_per_sec`. Android OkHttp callbacks observe encoded
network bodies; iOS transaction metrics also expose header components. Android
header-plus-body totals remain unavailable. Rates count completed metric receipts
at both bounds and require no new missing observation. Pending requests and their
bytes are excluded; Android records their counts separately. Originating phases are preserved,
SDK uploads excluded, and genuine zero body bytes retained. These metrics are
available in raw/companion report evidence; primary network presentation continues
to show application UID/PID traffic and SDK channel bodies only. Device-wide
traffic cannot fill missing application traffic.

`report_core.js::compatibilityCases` owns common probe identities, criteria,
status meanings and evidence scopes for host HTML/Word and native iOS reports.
Contract-version-1 common hosts skip disabled APIs, fail exceptions and require
nonempty Trace headers. Synthetic manual-resource probes are separate from
automatic HTTP probes. Legacy console Log and automatic-resource cases retain
their original identities and status, and do not acquire public-API proof.
Observed/pending cases retain those statuses. Each API/module case has unknown
delivery status: use separate upload evidence rather than inferring ingestion.

Cocos adds explicit `extensions.cocos.scenario_workload.kind=gameplay_scripted_v1`
profiles for Creator 2.4.9 and 3.8.8. Light's integer rate 1 selects a fixed 30-step
minute; `--light-rate` is rejected before device operations. The shared report uses
recorded script and operation budgets, including game commands and safe errors.
Medium defaults to 50 total inputs/s with matched game cadence. The local fixture
serves 4 KiB ASCII state responses without network images. See
[`cocos/README.md`](../../cocos/README.md#scripted-gameplay-light-and-medium) for
profiles, payload scope, baseline mapping, default timing and UI behavior.
