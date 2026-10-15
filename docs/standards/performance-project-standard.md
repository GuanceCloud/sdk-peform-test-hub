# Performance Test Project Standard

Standard version: 2. Scope: all current and future operating systems, framework
hosts, test scripts, and reports in this repository.

This standard governs new projects and subsequent changes. It does not certify
existing implementations; migrate them using Section 8. “Must” denotes an
acceptance requirement. Recommendations may be adjusted with a recorded reason.
Version this standard separately from each file's `schema_version` and
`measurement_contract.version`; these versions are not interchangeable.

## 1. Goals and Boundaries

Standardize test inputs, execution semantics, evidence, and reports while allowing
SDK implementations and capabilities to differ.

- `platform` identifies the operating system, such as Android, iOS, or Windows.
  `framework` identifies the host integration: native, cocos, unity, or flutter.
  Register an adapter and capability mapping when adding a supported value.
- SDKs need not follow an incremental base/RUM/Replay architecture or expose a
  common native API.
- Log-only, RUM-only, and independently disabled Replay configurations are not
  universally required. Compare coupled configurations as complete configurations;
  do not attribute their difference to the independent cost of one module.
- Record SDK package versions, underlying native SDK versions, framework version,
  build mode, and architecture.
- Declare SDK capabilities, execution adapter capabilities, and metric collection
  capabilities separately. An unimplemented adapter does not mean an unsupported SDK.

## 2. Responsibilities and Required Deliverables

The shared layer owns parameter definitions and validation, case planning, result
normalization, comparison eligibility, report data, and presentation. OS adapters
own installation, launch, collection, export, and environment evidence. Framework
hosts own scenarios, SDK calls, and framework metrics. Report generators must not
operate devices or manufacture execution evidence.

Follow the existing root layout for new projects. Do not move existing projects
solely for directory consistency. Each project must provide:

1. A README with supported combinations, build/run/export commands, evidence
   status, and limitations.
2. `configs/` with credential-free default profiles, capability mappings, and
   parameter mappings.
3. An adapter for the shared runner. Platform scripts may be thin wrappers but
   must not define a separate vocabulary for common parameters.
4. Stable case IDs, versions, workload definitions, execution status, and structured
   raw results.
5. A normalization adapter and shared report integration, with sanitized fixtures
   for valid results, missing metrics, unsupported cases, and failures.
6. An acceptance record based on the onboarding template. Build or simulator smoke
   success alone does not establish physical-device performance acceptance.

Write all engineering documentation in English, including standards, design notes,
implementation guidance, onboarding records, and READMEs. Keep project guidance in
root `docs/` and platform operation guides in project READMEs. Update references
when changing this standard. Generated reports may retain their supported language
options; report localization is separate from engineering documentation language.

## 3. Parameter Contract

### 3.1 Common Parameters

Reuse the vocabulary in `tools/perf/runner_cli.py`. The table fixes semantics;
the shared layer continues to own range validation. When adding parameters, update
shared definitions, profile validation, adapter mappings, help, documentation, and
verification together. Do not duplicate defaults.

| CLI | Normalized profile key | Unit / meaning | Default |
| --- | --- | --- | --- |
| `--platform` | `platform` | Operating system | Required |
| `--framework` | `framework` | Host integration | native |
| `--target` | `target` | device / simulator; a physical desktop is device | Required |
| `--device` | `device` | Target identifier uniquely resolved by the adapter | Adapter validation; no guessing among devices |
| `--mode` | `mode` | single / compare / matrix / compatibility / network | single; matrix when only suite is supplied |
| `--suite` | `suite` | Case collection; matrix only | core in matrix mode |
| `--tiers` | `tiers` | Light and/or medium workload tiers in compare; also Cocos matrix | both in compare |
| `--compare-replay` | `invocation.compare_replay` | CLI-only native/Cocos compare schedule: baseline, Replay off, Replay on per tier/repetition; native overrides only Replay in retained per-case profiles; Cocos retains its existing three-case schedule | false |
| `--scenario` | `scenario` | baseline / sdk_light / sdk_medium in single mode | sdk_light |
| `--duration-seconds` | `workload.duration_seconds` | Seconds in the measured phase | 60 |
| `--warmup-seconds` | `workload.warmup_seconds` | Warmup seconds | 10 |
| `--cooldown-seconds` | `workload.cooldown_seconds` | Seconds between cases; compare/matrix | 15 |
| `--repetitions` | `workload.repetitions` | Repetitions per configuration; compare/matrix | 3 |
| `--baseline-rate` | `workload.baseline_rate_per_second` | Workload samples/second for a single baseline | 20 |
| `--light-rate` | `workload.light_rate_per_second` | Total workload samples/second across producers | 20 |
| `--medium-rate` | `workload.medium_rate_per_second` | Total workload samples/second across producers | 80 |
| `--threads` | `workload.thread_count` | Producer threads that execute the workload | 2 |
| `--log-sample-rate` | `sampling.log_percent` | Integer percentage, 0–100 | 100 |
| `--trace-sample-rate` | `sampling.trace_percent` | Integer percentage, 0–100 | 100 |
| `--pending-upload-policy` | `pending_upload_policy` | Pre-launch wait / fail / force with retained storage | wait |
| `--upload-soft-seconds` | `upload_drain.soft_seconds` | Initial queue observation window | 120 |
| `--upload-step-seconds` | `upload_drain.step_seconds` | Progress-based extension | 30 |
| `--upload-hard-seconds` | `upload_drain.hard_seconds` | Absolute observation limit | 300 |
| `--upload-sample-seconds` | `upload_drain.sample_seconds` | Queue sample interval | 1 |
| `--upload-empty-samples` | `upload_drain.empty_samples` | Consecutive readable empty samples | 3 |

These profile keys define the target normalized interface, not a claim that legacy
profiles can already run in this format. `--profile`, `--app`, `--output`,
`--plan-only`, and `--fresh-install` retain their shared entry-point semantics.
Reserved targets such as Windows require implementation before documentation may
present their commands as executable and supported.

Defaults form a steady-state preset, not a universal protocol. Startup, burst, and
soak cases must override it explicitly through versioned suites/profiles. Adapters
must not silently change duration, rate, or repetitions. Frameworks supporting only
one producer must explicitly select 1 in their profiles and reject a request for 2.
Do not reinterpret threads as tasks or per-thread rates, or silently reduce them.

Versioned scripted workloads may explicitly declare rate inputs unsupported.
The Android and iOS native `browsing_v4`/`browsing_v5` profiles reserve the legacy light value
`1` only for tier selection; it does not mean one completed business step per second. Reject
explicit `--light-rate` overrides before device operations. Its measured plan
contains 30 meaningful steps per 60-second cycle, each with one HTTP request;
two requests load images in place of ordinary response bodies. Idle ticks are not samples.
Record the plan count, duration, budget and actual completion. Medium retains
the common total mixed-samples/second meaning, defaulting to 50 in that profile.
Medium v5 replaces synthetic Actions with safe Error inputs at up to 1% of
mixed slots (30 Errors/minute at 50 samples/s); business Actions remain intact.
Record an Error budget, including zero for Light. Error inputs are distinct from
execution failures. SDK wire bytes are not guaranteed equal across event types.
Keep historical v4 definitions unchanged and reject mismatched baseline revisions.
Reports derive scripted target rates from the versioned plan, never the reserved
legacy light value. Baselines select the same script and tier as their SDK run.

Cocos `gameplay_scripted_v1` input composition supports versioned admission policies.
The maintained `business_reserved_v2` policy records implementation
`cocos-gameplay-scripted-v2`: reserve eight existing in-flight slots for business
commands, retain the total capacity, and use an independent business cursor with
a 1,000 ms admission deadline. Record business delays over 250 ms; pressure inputs
retain the 250 ms expiration rule. These deadlines do not bound HTTP completion.
Record planned, admitted, completed, failed, expired, capacity-rejected and
phase-closed business inputs, with per-command timing evidence. Missing commands
remain budget shortfalls. Preserve `shared_v1` for explicit historical profiles
without this policy and reject baseline pairs across these workload revisions.
Report completed-rate and budget ratios separately without changing their minimum
as the scripted workload achievement or changing the acceptance threshold.

### 3.2 Precedence and Mapping

- Common field precedence: explicit CLI > explicit profile > shared defaults.
- UI inputs use the same semantics and validation. Saved UI settings apply only
  to UI-launched runs and must not affect CLI runs.
- Supply credentials and private endpoints through runtime environment variables
  or secure input. Exclude them from shareable profiles, reports, and logs.
  For shell-launched runs, reuse the root [.env.example](../../.env.example)
  and the [shared runtime environment contract](../../tools/perf/README.md#runtime-environment).
  Keep real values in ignored `.env.local` or `.env.<name>.local` copies and source
  the selected file explicitly; export all runtime assignments. New adapters must
  map the same `FT_PERF_*` connection names to their SDKs, document unsupported
  inputs, and extend the shared template when introducing common connection fields.
- Put native SDK settings under `extensions.<platform_or_framework_or_sdk_name>`;
  extensions must not override common keys. For a native API using fractional
  sampling, explicitly map `sampleRate=1` to 100% and record the sampling population
  and policy. Equal percentages do not imply equal event counts. Reject common
  requests that cannot be translated without changing semantics.
- Save sanitized `requested_config`, `resolved_config`, `applied_config`, and their
  sources. Mark unverifiable applied values as unknown with an evidence level;
  never present requested values as verified applied values.
- Reject unknown fields, out-of-range values, conflicting arguments, and unsupported
  combinations before device operations. Normalize legacy aliases before validation.
- Define each workload's sample contents, payload size, API calls per sample,
  random seed, network fixture, scheduler policy, and version. Record planned rate,
  actual rate, and missed scheduling opportunities, not just light/medium labels.

## 4. Cases and Configuration Groups

Each case defines at least `case_id`, `case_version`, purpose, preconditions,
required capabilities, workload, configuration groups, phases, repetitions,
required metrics, correctness assertions, comparison rules, and termination criteria.
`case_id` identifies a stable logical case; `variant_id` identifies a parameter
combination; `run_id` identifies one execution; `repetition` identifies its repeat
index. Display titles must not be the sole basis for baseline association.

Declare the comparison type explicitly:

| Type | Required conditions | Permitted conclusion |
| --- | --- | --- |
| Total SDK overhead | Matched workload; uninitialized-SDK baseline and complete SDK configuration | Cost of this SDK configuration relative to its host |
| Configuration difference | Explicit differences between two complete applied configurations | Overall difference between those configurations |
| Module increment | Independently switchable capability; all other conditions and settings match with evidence | Increment caused by that switch under these conditions |
| Version regression | Same target and workload; recorded old/new SDK versions and build differences | Regression or improvement associated with the version change |

If the SDK cannot remain entirely uninitialized, declare the baseline limitation;
results establish configuration differences or exploratory findings only. Do not
sum module costs to infer total cost. Do not subtract unlike native/framework
workloads and label the difference as bridge cost. Version comparisons permit SDK
version and necessary build artifact changes; do not apply overhead pairing rules
that require identical SDK versions to such comparisons.

Standard phases: prepare → warmup → measured → drain → finalize. Cooldown occurs
between cases. Special cases such as cold startup must define their timing boundaries
separately so generic warmup does not exclude the operation being measured.
Keep upload drain time separate from measured time. A flush return or successful
workload HTTP request does not prove whole-run SDK delivery. Choose isolation based
on SDK lifecycle and record evidence; a fresh process does not prove clean disk
caches. Reinstallation or database cleanup must satisfy existing upload preservation
rules before proceeding. Never delete unconfirmed SDK data to enable automation.

### Exploratory Performance Experiments

Performance trends may be evaluated with bounded experimental uncertainty;
whole-round delivery confirmation is not a prerequisite for exploratory
measurement, aggregation, or comparison. The user-selected exploratory workflow
does not depend on completing the strict delivery protocol. Keep delivery
status separate from workload completion. An explicit completed workload with
`status=upload_pending` may contribute measured observations and matched
exploratory differences. Interrupted work, failed exports, missing phase
boundaries, and incompatible workloads remain excluded. Historical pending
exports without explicit workload completion do not supply that evidence.

Use matched workload rates, payloads, builds and collector settings. Start with
the common 10-second warmup, 60-second measurement and three repetitions;
retain per-run observations and show median and range. Treat effects within the
observed variation as unresolved. These are pilot settings, not a promise of a
particular error bound. Define any numeric tolerance before evaluating results.
Balance case order where the host can provide equivalent initial conditions;
when SDK hooks require baseline-first execution, record that order limitation.

iOS native and framework pressure comparisons permit accumulated heat within
the nominal/fair band (`NSProcessInfo.thermalState` 0/1). Initial states need not
match within that band. Record actual launch states and warmup/measured thermal
observations; aggregate allowed-band repetitions without splitting solely on
0 versus 1. A recorded serious/critical state (2/3) at launch or during warmup or
measurement excludes the pair from non-thermally-limited comparisons, including
when both sides share that state. Drain-only heating does not invalidate earlier
measurement. Missing/invalid launch evidence remains ineligible; historical
missing samples cannot prove continuous monitoring. Public thermal states are a
conservative performance-limit proxy, not evidence of actual CPU clocks or proof
that no throttling occurred between samples. Preserve all raw results. This rule
does not itself add automatic cooldown, retries or mid-run termination, and does
not change power-mode, workload, delivery or storage-isolation requirements.

Keep measured-phase CPU/memory separate from upload-tail observations. A fixed
tail window or observed quiet interval may guide exploratory scheduling, with
the policy, remaining work and observed tail recorded; neither is a delivery
receipt. A new process or retained shared storage must be described as actually
used. Pending status alone need not block an exploratory next round, but an
adapter must implement workload settlement and record carryover before exposing
that continuation. This policy does not authorize automatic cache deletion.
Strict complete-delivery and isolated-overhead claims retain their stronger
evidence requirements as a separate optional protocol.

### Pending Upload Continuation

Host launchers default to bounded `wait`: reuse the existing uploader, show
sanitized queue progress and continue after verified settlement. `fail` preserves
immediate blocking. Explicit `force` requires a completed workload and evidence
that its producers closed; it cannot override active work or authorize deletion.
Record pending run identities under `process_boundary.carryover_run_ids`, policy
`forced_preserved_process_v1`, `history_settled=false`, and retained storage. An
SDK-off baseline does not resolve older queues. A later verified shared-queue
drain can cover its explicitly recorded carryover without rewriting prior runs.

Every report format must identify carryover, exclude affected isolated overhead
pairs, and keep acceptance inconclusive even if the new run's queues later empty.
Cold recovery, comparison checkpoint resume and destructive resets require
separate implemented workflows; the continuation option does not imply them.

### SDK Upload Settlement and Recovery

Each host must inventory every SDK upload path produced by a case, including Log,
RUM resources/errors, Trace, Replay metadata/images, and any new channel. Declare
SDK, adapter, and collector capabilities separately. An aggregate queue may cover
multiple channels; never invent per-channel counts. Unobserved required channels,
unreadable storage, or an unknown transport path make settlement unknown.

Close all case producers, including final view/resource updates, before the drain.
Observe persistent queues, in-memory producers, in-flight requests, resource files,
and transport rejection/discard evidence where the pinned SDK adapter supports them.
Use monotonic time. The default v1 policy observes until 120 seconds; extend by 30
seconds only when pending work fell or a real upload completed in the preceding
window; stop by 300 seconds. Require three readable empty samples with no rejection
or discard. A generic HTTP 200 for a resource check is not useful progress. A hard
limit ends observation, not the SDK uploader. Preserve SDK storage and retain the
process when the boundary remains pending.

Record requested, resolved, and applied policy, queue coverage, producer closure,
pending/in-flight counts, successful/rejected/discarded transport counts, progress,
deadline, and missing-evidence reasons in a versioned append-only sample stream.
Keep credentials, URLs, payloads, and resource identifiers out of that stream.
For equal inputs, HTML, Word, and in-app report status and values must agree. Keep
execution, measurement, delivery, and verdict separate; an empty local queue is
neither server ingestion nor permission to clear storage.

For this test, delivery `confirmed` means a successful SDK upload was observed
and the same run's complete queue boundary settled without rejection or discard.
Validate run identity, queue readability and coverage, closed producers for v4,
and the required consecutive empty samples. Backend ingestion receipts are outside
the test scope and are not required. A workload/resource-check HTTP success or
an empty queue without SDK upload success is insufficient. Transient failures
followed by successful retries do not prevent confirmation when no data was lost.
Apply this rule in the shared report core, including historical v3/v4 evidence;
keep original artifacts unchanged. Verified recovery may supply the boundary,
but must retain the original timeout and measurement results. Upload confirmation
does not imply performance acceptance or change threshold requirements.

Expose upload-only recovery for a specific original `run_id`. It must not generate
measured work, install or replace an app, rewrite an original summary, or delete SDK
data. Verify run/build/SDK and applied connection/module identity, process and
storage ownership, and live versus cold compatibility before observing. Prefer the
retained same-process uploader. Cold recovery is blocked unless its adapter proves
retained-queue compatibility. Give each attempt an ID and append evidence and a new
traffic observation window. A strict next-case gate accepts a recovery only after
the same complete boundary checks pass. Exploratory continuation requires a
separate implemented carryover policy and workload-settlement evidence.

A new adapter should provide operations equivalent to `close_producers`, `flush`,
`queue_snapshot`, `transport_snapshot`, `recover_original_run`, and
`export_evidence`. Each operation must state its evidence scope, failure behavior,
and supported SDK versions. Contract fixtures must cover early empty, progress
extensions, stalls, hard-limit pending, rejection/discard, unreadable/uncovered
queues, same-process recovery, interrupted recovery, wrong identity/configuration,
and legacy boundary reading.

## 5. Result and Measurement Contract

Preserve existing raw files such as `run.json`, `summary.json`, `stress.jsonl`, and
`compatibility.jsonl`; do not require historical files to be rewritten. Versioned
adapters normalize them into a shared report model containing at least:

| Object | Required contents |
| --- | --- |
| identity | Run/case/variant IDs, repetition, platform, framework, SDK and build identities |
| configuration | Requested, resolved, and applied configuration with sources/evidence |
| environment | Device, OS, architecture, thermal/power state, physical/virtual target, collector version |
| execution | Phase times, workload status, errors, termination reason |
| metrics | Metric ID, value, unit, scope, source, method, sample count, coverage, availability reason |
| comparison | Comparison type, baseline run ID, matching conditions, eligibility and reasons |
| delivery | SDK upload status/evidence; observable generated calls, uploaded events, request outcomes, drops, and queue backlog |
| verdict | Decision, threshold version, validity, and failure/inconclusive reasons |

Record four status dimensions independently instead of using one success flag:

- Execution: completed / stopped / failed / skipped / unsupported.
- Measurement: valid / exploratory / invalid.
- Delivery: confirmed / pending / unknown / not_required.
- Verdict: pass / fail / inconclusive / not_applicable.

This is the target vocabulary. Adapters explicitly map historical aliases; missing
evidence cannot be upgraded. Results without thresholds may display data but cannot
receive a pass verdict. Declare in advance whether delivery confirmation is required
for the case to pass.

SDK uploaded event counts (`uploaded_count`) are in scope and require SDK-side
evidence. Keep them separate from upload request counts and generated API calls;
one request may contain multiple events. Unavailable uploaded event counts remain
null, never inferred from queue emptiness or HTTP success. Server-received event
counts and backend ingestion checks are outside this project's test scope. New
results must not emit `accepted_count` or backend ingestion status placeholders;
reports and acceptance gates must not expose or require them. Readers may accept
historical fields without projecting them into report metrics; preserve raw files.
Controlled local receiver counts remain scoped transport diagnostics, not backend
acceptance metrics.

Metrics must follow these rules:

- Missing values are null with a reason, never zero. Distinguish N/A from true zero
  in every output.
- Specify single-core/all-core CPU denominators. Preserve specific memory metric
  IDs such as PSS, footprint, and working set.
- When both process CPU denominators appear in a resource chart, place them as
  distinct labeled series for each case. Keep each baseline delta tied to its own
  denominator; the bars' different denominators are not themselves an overhead
  comparison. A one-core percentage may exceed 100%.
- Distinguish frame callbacks, rendered frames, and presented frames rather than
  labeling all of them actual FPS. Record frame timing, jank definitions, and refresh rate.
- Identify network scope: workload requests, SDK transport, process/UID, or device.
  Separate disk occupancy from actual I/O.
  Common SDK event-cache occupancy (`disk_sdk_event_cache_bytes`) measures logical
  file sizes of the SDK event store, including retained history and storage
  metadata. Record storage types and components: Android FileDataStore tree plus
  SQLite/WAL/SHM/journal, iOS SQLite/WAL/SHM/journal. Keep SQLite-only occupancy
  (`disk_sdk_database_bytes`) separate. Exclude Replay files, host outputs,
  in-memory queues and cumulative write counters. Do not initialize SDK storage
  to measure an SDK-off baseline. Incomplete or bounded-out scans remain null;
  historical SQLite observations do not establish historical event-cache totals.
  Workload HTTP includes SDK-added Trace headers but excludes independent SDK
  uploads; label this distinction explicitly. Per-run network-rate timeline
  legends show duration-weighted measured means, never an unlabeled final sample.
  Concatenated multi-run rate series use labels rather than pooling unlike runs.
  Cumulative-counter legends identify the final observed counter, not transferred
  bytes. Preserve true zero-transfer intervals and break curves at missing
  observations. Use decimal B/KB/MB/GB consistently for traffic presentation,
  retaining raw byte values and observation coverage in evidence.
- Record sample, SDK call-fragment, and HTTP duration scopes separately; do not
  combine them into a purported single-API latency.
- Format disk capacity with decimal B/KB/MB/GB/TB units, choosing a readable
  chart-wide unit from valid absolute values. Memory charts use binary
  B/KiB/MiB/GiB/TiB units. Axes, legends and tooltips agree on each chart's
  display unit. Disk evidence tables use the decimal family across HTML, Word
  and native exports. Preserve raw values, signed growth, nulls and thresholds.
- Include units in time fields and use monotonic clocks for durations. Record
  quantile algorithms and sample counts.
- Weight steady-state resource means by valid measured-phase duration. Show peaks,
  sampling intervals, and coverage alongside means.
  Native iOS CPU peaks use `fixed_duration_windows_v1`: integrate recorded
  interval-average CPU into complete, non-overlapping windows at the recorded
  `measurement.sample_interval_ms`, aligned to the first measured interval's
  start. This is an estimate from sampled CPU counters, not an instantaneous
  hardware maximum. Short phase-boundary intervals contribute by duration;
  incomplete or uncovered windows do not produce a peak. Preserve raw interval
  maxima, window size, complete-window count/coverage and incomplete duration in
  report evidence. Duration-weighted CPU means retain every valid interval.
  Primary native iOS CPU timelines use the same complete-window calculation;
  incomplete windows and uncovered intervals remain gaps. Overlay CPU windows
  relative to each run's first measured interval start. Their legend values are
  explicitly scoped duration-weighted means, or series labels when several runs
  share one series; never present the final boundary sample as a run result.
  Keep original interval samples available as evidence.
  Untimed historical data retain an explicitly labeled legacy interval maximum;
  never infer a cadence or change acceptance thresholds to obtain a result.
- Show repeated-run medians, min–max, and valid run counts. Preserve failed and
  unexecuted cases in execution manifests and raw artifacts, outside comparison
  reports. Produce a comparison report only when at least one workload completed
  with usable measurement evidence. Compute valid paired differences
  before aggregating; averaging quantiles does not produce a pooled quantile.
- Preserve platform-specific measurement definitions. Do not rank absolute values
  from different memory types or frame sources as equivalent measurements.

## 6. Report Contract

This contract and the metric rules in Section 5 apply to every generated
performance report in this repository, across all of the following dimensions:

- Hosts: Android, iOS, Cocos and every future platform/framework integration.
- Presentations: HTML, Word, in-app reports and any additional export format.
- Operations: single runs, baseline comparisons, repeated runs, matrices,
  compatibility checks and other specialized reports.
- Entry points: shared tools, platform-specific scripts, app export actions,
  automated workflows and one-off report generators.
- Uses: actual runs, previews, demos and sample reports, in every supported
  language and output location.

Preview status does not permit alternate metric calculations, missing-data
semantics, baseline eligibility, status decisions or section order. Identify
synthetic/sample inputs and limitations visibly; a preview cannot establish
performance acceptance. Unsupported or unavailable sections retain their place
with an explicit reason. Formatting and pagination may adapt to each medium.

Normative requirements live in this tracked standard. Reusable implementation,
templates and assets live with the maintained report tools. Local preview bundles
are ignored artifacts; their names and source platform do not restrict this
contract's scope. Use `perf-results/<platform-or-framework>/report-preview-<topic>/`
for retained previews, preserving internal case/run IDs and relative references.

This clarification does not certify existing generators or rewrite historical
artifacts. Inventory generation entry points, record gaps and migrate explicitly
under Section 8. For the same normalized input and options, verify agreement on
numbers, units, missing values, comparisons, statuses and conclusions across
supported presentations, including preview generation.

Use one shared report data model and calculation path. HTML, Word, and in-app
reports are presentations of that model. Reuse normalization, comparison, and
presentation assets in `tools/perf`. Pagination and interaction may differ, but
conclusions must agree. New projects must not duplicate metric calculations,
baseline matching, translations, or status decisions.

Use this section order in all reports. Retain sections with no data and explain why:

1. Summary: target, execution/measurement/delivery/verdict status, findings, limitations.
2. Environment and versions: device, OS, framework, SDK, build, collector, configuration identity.
3. Cases and configuration: workload, phases, groups, requested/applied differences,
   capabilities, missing items.
4. Core performance: CPU, memory, frames where applicable, throughput, duration, disk, network.
5. Comparisons: baseline association, comparison type, absolute/relative differences,
   valid pair counts, ineligibility reasons.
6. Specialized results: framework/OS metrics using the same metric row structure.
7. Correctness and stability: completion, drops, backlog, delivery, soak behavior, errors.
8. Evidence and reproduction: sanitized configuration, raw file references, commands,
   rule/model/report generator versions.

Network presentation retains one combined chart for total application traffic
(TX + RX), its validated baseline difference, and RUM/Log/Replay SDK HTTP body
bytes, plus one chart for average/peak observed bandwidth. SDK body bytes and
application totals have different scopes and must not be treated as an accounting
equality. Show SDK channel bars only for SDK-enabled cases. Use the same
recorded scope and phase window for traffic and bandwidth. Repeated bandwidth
values are medians of per-run duration-weighted means and per-run sampled peaks,
not pooled rates or the maximum across repetitions. Device/host interface totals
must not substitute for missing application observations. Keep missing values,
partial coverage, observation counts and ranges explicit in the summary evidence.
Omit workload HTTP charts, separate SDK direction/channel detail, per-phase transport
tables, proxy details and network counter timelines from rendered reports.
Preserve those observations in raw artifacts and companion JSON for diagnostics;
this presentation rule does not remove delivery/correctness evidence or change
comparison eligibility and acceptance calculations.

Standardize units, metric names, N/A semantics, precision, and status colors. Color
must not be the only status indicator. English and Chinese report views share
translation keys. Charts identify axis units, phases, series, and missing intervals;
do not fabricate data across gaps. Avoid misleading percentages when baselines
approach zero. Version thresholds by device tier, case, and metric definition.
Compare releases only for matching targets; mark conclusions inconclusive when
measurement noise prevents a defensible decision.

Shared matrix HTML and Word CLIs default to `--assessment-scope workload`.
Automatic assessment is limited to two independent questions:

- **Workload achievement:** completed samples per measured second divided by the
  configured target must reach at least 95%. Use completed counts, never issued
  or legacy attempted-count fallback. Report pass, fail or inconclusive from the
  independent repeat range; a range crossing the bound needs more evidence.
  For `scripted_budget_v1`, also require planned/completed counts for business
  steps, logs, actions, views, scrolling, HTTP and displayed network images.
  Derive the target from planned steps / planned duration; assess the minimum
  of duration-adjusted completed-step achievement and each nonempty budget's
  completion ratio. Missing or inconsistent budgets are inconclusive. Reading
  time does not create successful samples. Use the same shared calculation in
  HTML and Word; these semantics do not change historical rate workloads.
- **Report evidence validity:** require completed usable workloads, recorded
  execution provenance, matching targets, the declared upload settlement policy,
  independent analytical baseline pairs where comparisons are reported, and
  sufficient collection coverage. Require at least three distinct rounds and
  54 seconds per round for completed throughput and core CPU/native-memory
  observations; Cocos also requires render FPS evidence. Missing required
  observations are inconclusive. Optional unavailable metrics remain N/A with
  their reason and do not become zero.

Workload failure does not invalidate otherwise complete measurements. Conversely,
a reached target does not make a report valid when required evidence is missing.
Show both results and their reasons. CPU, memory, frames, disk, network, API
latency and baseline differences remain descriptive values and ranges. Do not
apply automatic overhead budgets, review flags, pass/fail colors or performance
compliance conclusions to their magnitudes in the default workload view. Users
judge the practical performance impact.

Maintain version `2.0.0` workload-only defaults in the owning project's
`configs/acceptance-defaults.json` and metric definitions in the shared catalog.
Save the resolved device/case profile and both assessment results with each run's
report artifacts. HTML, Word and native presentations use the same shared core.
The validity result describes the recorded environment: Debug builds, simulators
and preserved storage retain visible provenance and comparison limitations, but
are not rejected solely for lacking formal physical-device isolation. Queue
settlement remains distinct from a backend ingestion receipt.

For compatibility, explicit `--assessment-scope engineering` or `acceptance`
can render historical/custom threshold policies. They are opt-in legacy views;
new default policies contain no CPU, memory or FPS budgets. Existing normalized
formal verdict fields remain readable for historical consumers and are not the
workload view's conclusion. Current presentation uses
`assessment.load_verdict`, `assessment.validity_verdict` and the combined
`assessment.report_verdict`. Never overwrite raw exports or previously generated
reports to change their historical rule version. Rebuild into a new result
bundle when changing assessment policy.

Use one short case label (`C1 baseline`, `C2 sdk_light`, and so on) consistently
across a matrix report's charts and summary tables. Put the label-to-configuration
mapping, including target load, phase durations, thread count, Replay state, and
source case IDs, in the opening cases/configuration section. Repeated raw runs may
append a repetition suffix when plotted separately; do not repeat configuration
details on chart axes. Retain exact raw identities in evidence.
Bar comparisons retain complete Cartesian axes and readable values. Fit each
panel to the available report width. Sparse comparisons may share a row when
their axes and captions remain readable; larger or denser comparisons span the
full row, and narrow report containers use one card per row. Use vertically
stacked panels for dense groups instead of requiring horizontal scrolling. Panels of the same metric
share one Y range and preserve all cases, zero values, signed deltas and missing
observations. Place validated baseline pairs next to each other without changing
their case IDs or comparison eligibility. The shared Android/iOS/Cocos HTML
generators implement this layout; native in-app geometry remains an explicit
presentation migration gap until its separately scoped redesign.
Resource mean and peak bar annotations show the SDK bar value minus its linked
baseline bar value, calculated before display rounding. Require eligible metric
pairs and one unambiguous baseline displayed in the same chart. Preserve zero
and negative differences and CPU denominators; missing or ambiguous comparisons
have no annotation. Keep analytical paired statistics separate: subtract each
run's linked baseline before aggregating, then show the paired difference median
and range in explicitly labeled evidence. These statistics may differ from the
bar-value differences and must not be used as annotations on absolute-value bars.
Render common workload, resource, traffic, and measured-phase timeline metrics
with the same chart components and section placement on every host. Keep
platform-specific measurements in clearly scoped additional charts; place
framework-only frame and scene evidence in Specialized Results. A missing or
unsupported metric must not be presented as a zero or as another metric's value.
When independent measured-phase runs are overlaid on a time-series plot, show
matching metrics as distinct labeled series. Align each run to its own first
measured sample and label the axis as relative time; runs are independent, not
simultaneous observations. Keep run IDs available beside the charts, show missing
series as N/A, and never join paths across runs.
Charts for SDK call-group duration and SDK-generated event counts show SDK-enabled
cases only. SDK-off baselines have no corresponding SDK operation, so their zero or
N/A placeholders are not comparison bars. Throughput, sample/HTTP duration and
device/resource metrics may retain matched baseline comparisons. Keep every case
and its raw evidence in detail tables.

### Traffic report presentation contract

This contract applies to Android, iOS, Cocos, and every new host that reports
network or SDK transport traffic. Normalize each fact once with a raw numeric
value, semantic unit (`bytes` or `B/s`), phase, scope, case/run identity, coverage,
and availability reason. UID/process traffic, workload HTTP, device interfaces,
and SDK HTTP body observations remain separate diagnostic facts; they are not
interchangeable or an accounting equality.

- Render total application traffic (TX + RX), its eligible paired baseline
  difference and RUM/Log/Replay SDK HTTP body bytes together on one byte axis,
  plus average/peak observed application bandwidth. SDK channels appear only for
  SDK-enabled cases and retain their distinct HTTP body scope. Use the shared
  `network_summary_presentation` projection for HTML and Word. Omit workload HTTP,
  separate SDK direction/channel detail, per-phase transport tables, proxy details and
  network counter timelines from rendered reports. Preserve these observations,
  including SDK-off baseline channel evidence, in raw artifacts and companion
  JSON. Keep delivery and correctness evidence in its existing report sections.
- Format traffic with decimal B/KB/MB/GB/TB units using 1000-based conversion and
  a space before the unit; bandwidth adds `/s`. Retain raw bytes/B/s in the model.
  Preserve signed differences, true zeros, N/A reasons and `>=`/`≥` known-subtotal
  markers. HTML and Word must agree on units, phase, scope and availability.
  Memory uses the separate binary unit family; display conversion never changes
  recorded values, normalized statistics, baseline eligibility or thresholds.
- For exports with recorded upload-drain boundaries, primary traffic and
  bandwidth cover measured-work start through upload-drain end, excluding warmup.
  Keep measured-only observations separately in companion evidence. Historical
  exports without drain boundaries retain an explicitly labeled measured-only
  window. Difference original cumulative snapshots once; do not add overlapping
  windows, sum absolute counters, interpolate bytes or replace missing data with
  zero. CPU, memory, frames and throughput keep their measured-phase windows.
- Application totals require application UID or validated process observations.
  Device-wide or host physical-interface counters cannot substitute for missing
  application traffic or produce an application baseline difference. Preserve
  their actual scope in diagnostic JSON. On iOS simulators these host-interface
  counters exclude loopback. Available PID TCP/UDP counters may include loopback
  after run/launch/PID identity validation; both cases use the same collector.
- Physical native iOS may use RVI/PKTAP IP packet lengths with verified
  run/launch/PID attribution. Record the IP byte layer, physical tap interfaces,
  coverage, parse failures and kernel drops; exclude loopback/VPN duplicate taps
  and do not claim delegated or unattributed traffic. IP headers, transport/TLS
  overhead, ACKs and observed retransmissions are included, while link/radio
  overhead is not. Use complete fixed one-second buckets for observed peaks.
  Render these totals in the same application-traffic area as simulator counters,
  disclose their different byte layers and never pair across collectors.
- Disclose cadence, observed duration, boundary offsets, sample counts and
  coverage. Counter resets, missing directions, internal gaps and collector errors
  remain unavailable/partial. A historical export ending before drain end retains
  its validated subtotal and missing-tail reason, but cannot provide a paired
  delta. A settled new runner collects a counter at or after drain end before
  stopping its process. Sampling offsets limit exploratory comparison precision.
- Repeated comparisons preserve configuration groups, case labels and manifest
  identities. Plot medians of per-run traffic totals, duration-weighted bandwidth
  means and sampled bandwidth peaks, with observed/expected counts and min/max.
  Compute each eligible traffic difference against its recorded, rate-matched
  baseline first, then take the median of those differences; never subtract group
  medians or pool incompatible scopes or phases. Missing/ineligible pairs and
  incomplete observations produce N/A differences, never fabricated zeros.
- Preserve true observed zero separately from absent, not-yet-available,
  unsupported and not-applicable observations. An SDK-off baseline has no SDK
  upload operation; an empty queue or successful HTTP request does not establish
  uploaded event counts. Completed usable workloads alone enter comparison
  presentations. Invalid, interrupted or unexecuted runs stay in the execution
  manifest and raw evidence. Known partial values keep their subtotal marker.
- New adapters pass valid, zero, missing, not-applicable and partial fixtures
  through maintained single-run, matrix HTML and Word entry points. Check the
  normalized facts and rendered units/labels, eligible paired differences,
  section order and unchanged formal verdict. A correct JSON model cannot excuse
  a misleading chart. Document preserved native/legacy presentation gaps; a
  migrated shared generator does not certify existing App or historical reports.

## 7. New Project Acceptance

Provide the following checks and evidence. Record blockers where checks cannot run;
pending verification is not a pass:

- Equivalent CLI/profile values resolve identically. Verify precedence, unit
  conversion, and rejection of unknown fields and conflicts.
- Unsupported combinations fail before installation/launch. Record actual applied
  configuration and capabilities after execution.
- Valid, failed, unsupported, and missing-metric fixtures generate shared reports;
  historical fixtures remain readable.
- The same fixture produces consistent numbers, statuses, comparisons, and section
  order in HTML, Word, and in-app reports where provided.
- Traffic fixtures render the shared matrix case order and decimal
  B/KB/MB/GB/TB units in HTML, with the same raw byte values, true zeros,
  not-applicable reasons and N/A/partial states in Word tables.
- Reject mismatched baselines. Missing values stay missing, absent thresholds cannot
  pass, and coupled configuration differences are not attributed to one module.
- Complete build/export smoke checks. Formal performance conclusions additionally
  require target-device evidence, the appropriate build, and repeated measurements.

Initial enforcement is through documentation and review. Executable schemas,
capability registries, and consistency tests must be implemented as migration work;
do not claim automated enforcement before they exist.

## 8. Current State and Migration Order

The shared CLI supports Android/native and iOS/native modes plus Cocos single and
compare execution and matrix planning. iOS/Cocos v2 configuration adapters resolve
common workload/sampling fields and namespaced extensions into preserved v1 host
inputs. Routing remains CLI-only and native Android retains its legacy profile
schema. Cocos matrix execution still uses manual plan/stage/register workflows.
Common parameters do not yet cover every legacy UI and specialized SDK probe.
Shared reporting tools and assets coexist with legacy Android, specialized iOS,
and in-app report paths.
See the [iOS/Cocos adoption record](../adoption/ios-cocos-standard-adoption.md) for tested
coverage and remaining work; the following migration milestones are not a blanket
certification of all implementations.

| Order | Work | Completion criteria |
| --- | --- | --- |
| P0 | This standard, AGENTS rules, onboarding template | One reference entry point for new projects; delivered in this change |
| P1 | Versioned common configuration schema, capability registry, mappings | Existing three projects normalize inputs; default/precedence checks pass |
| P2 | Shared report model and legacy adapters | The same fixtures produce matching values and verdicts across formats |
| P3 | Runner integration and real execution evidence | Supported combinations pass acceptance; automation explicitly rejects unsupported requests |
| P4 | Windows/Unity/Flutter integration | Reuse P1/P2 and pass the same checklist before publishing performance conclusions |

Current Android same-process comparisons cannot be upgraded automatically to
isolated overhead evidence. iOS physical-device acceptance and delivery evidence,
and Cocos measurement gates, retain the status documented in their project READMEs.
This standard does not waive those requirements.

Migration must retain readers for legacy formats and preserve raw evidence. Add
new fields to adapters, models, and fixtures before report integration. Document
replacement commands and deprecation scope before removing old entry points.
Do not rename all historical fields or rebuild every host in a single migration.
