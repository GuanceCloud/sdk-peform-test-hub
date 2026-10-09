# Single-device native and Cocos performance test design

Date: 2026-09-25
Last reviewed: 2026-10-08
Status: maintained workflow design with explicitly scoped runtime verification below.
Owner: shared performance runner, with native iOS/Android adapters and Cocos hosts.
Lifecycle: maintained, Git-tracked workflow design; implementation status remains explicit.

## User constraint and scope

Use one existing device for an entire platform test session. Never create, clone,
erase, uninstall, or switch devices to get past pending SDK uploads. iOS and
Android use their own existing device; measurements from different operating
systems are not pooled. Execute cases serially, including repetitions. At most
one virtual device may be running across both operating systems at a time. The
Cocos runner checks this condition before its virtual-device session; select only
an existing device. A process restart never authorizes creating a device.

The [shared standard](performance-project-standard.md) remains authoritative, especially sections 4–6. This design
selects a conservative queue-settlement gate for scheduling exploratory tests.
Observed empty queues do not establish backend ingestion or clean disk caches.

## Experiment

The native report has three scenario groups: baseline, sdk_light, sdk_medium.
Each native repetition has four cases, because baseline must match the SDK case's load.

| Order | Scenario | Producer rate | SDK state | Comparison |
| --- | --- | --- | --- | --- |
| 1 | baseline | 20/s | Never initialized in this process | Reference for case 2 |
| 2 | sdk_light | 20/s | Requested complete configuration | Case 2 minus case 1 |
| 3 | baseline | 80/s | Never initialized in this process | Reference for case 4 |
| 4 | sdk_medium | 80/s | Requested complete configuration | Case 4 minus case 3 |

The table records shared 20/80 defaults, not mandatory loads. The maintained
Android `native-usage-stress-sqlite.json` profile selects Light 3/s and Medium 50/s;
native iOS uses its own profile with explicit rate overrides (verified Light: 3/s).
The corresponding baseline always uses the selected tier's rate. A Light-only
comparison has two cases per repetition, hence six cases over three repetitions.

Rates remain configurable through the existing light/medium parameters. Match
build, controlled workload bytes, thread count, measurement interval, module
requests and other workload settings within each pair. Light and medium identify
load levels, not assumed independent SDK modules. Never compare medium at 80/s
against baseline at 20/s. Do not average the two baseline loads into one number.

Use 10 seconds warmup, 60 seconds measured work, a 120-second soft drain window
with 30-second progress extensions up to a 300-second hard limit, and 15
seconds cooldown by default. Start validation with one repetition; retain the
standard three repetitions for repeated experiments. These are pilot durations,
not accuracy guarantees. Fixed baseline-first order remains a reported limitation.

### Cocos case composition

Cocos uses the same load levels and lifecycle, adding an explicit Replay control
at each rate. One repetition runs the following six cases, each in a new process
on the same existing device and installation:

| Rate | Cases in order | Explicit comparisons |
| --- | --- | --- |
| light, default 20/s | baseline → SDK with Replay off → SDK with Replay on | SDK/off versus its baseline; Replay/on versus SDK/off |
| medium, default 80/s | baseline → SDK with Replay off → SDK with Replay on | SDK/off versus its baseline; Replay/on versus SDK/off |

Thus two rates × three configurations × three default repetitions yield 18
Cocos cases. Requested settings and controlled workload contents must match
within each declared pair. A Replay difference is not a native-versus-Cocos
bridge overhead estimate. The Cocos engine executes one producer thread with
explicit logical lanes; do not label those lanes as native producer threads.

Cocos exploratory execution can proceed while iOS G1 is pending. Supplying a
G1 file invokes validation of that file; strict acceptance registration continues
to require its documented evidence. The run records the absence of verified
acceptance and remains exploratory. The broader matrix suite still uses its
explicit plan/stage/register workflow; compare execution does not imply all
suite variants or resume/recovery paths are implemented.

## Device and process ownership

1. Resolve the selected existing device once, before launch. A `booted` alias must
   resolve unambiguously to exactly one device. Never pick another device after a
   disconnect or upload failure.
2. Acquire an exclusive session lock for that device and store its identifier,
   platform, target type, application identity, build digest and resolved profile
   in the session manifest. Each case and recovery action verifies those values.
3. Install or update the selected build once before the session only after prior
   work is accounted for. Keep the same installation and SDK storage throughout.
4. Start a new App process for each case. Baseline verifies that no SDK has been
   initialized in that process. New process does not mean new virtual device.
5. Stop only a process owned by this session, after its settlement evidence is
   collected. An unrelated or unverified active process must not be force-stopped.

## Lifecycle and progress

Session states: preflight, recovering_previous, running_case, cooling_down,
completed, blocked, failed, interrupted.

Case phases: prepare, warmup, measured, drain, finalize. Progress displays the
device, case index, scenario, load, phase, elapsed time, observed queue counts and
the drain deadline. Drain and cooldown do not contribute to measured CPU/memory.
Primary traffic/bandwidth spans measured-work start through drain end, excluding
warmup, when complete boundary observations are available; historical measured-only
traffic retains its explicit scope.
Only a fully exported and validated case can advance the session checkpoint.
Persist checkpoints atomically, retaining raw artifacts and failed attempts.

When workload generation ends:

- Join workload requests and producer queues, stop Replay capture and close the
  active RUM view so final updates are included in the drain boundary.
- Request SDK synchronization without treating the flush return as a receipt.
- Observe persistent SDK work, Replay files, producer queues and in-flight
  uploads through a versioned adapter. Require complete readable observations
  and three consecutive empty samples. Record observation intervals and scope.
- Fail on discarded/rejected data; a queue becoming empty after data loss must
  not authorize a successful continuation. Retried transport failures remain
  visible even when subsequent attempts empty the queue.
- At the deadline, finish with an explicit timeout or unverified result, preserve
  storage and stop scheduling further cases. Leave a still-running uploader
  available when possible. Do not leave the host command indefinitely pending.

Record execution, measurement, delivery and verdict independently. Queue
settlement may permit the next process but leaves delivery `unknown` without an
ingestion receipt. Do not promise every event reached the backend merely because
the queue is empty. Missing observations remain null with a reason.

## Shared native collection

Framework adapters reuse the operating-system implementation for process resources,
SDK self-monitoring and upload settlement. Android shares `NativeResourceProbe`,
`NativeSdkMonitor` and `NativeUploadDrain`; iOS shares `PerfSystemMetrics`,
`PerfSDKDiagnostics` and `PerfSDKUploadMonitor`. Native app wrappers retain their
existing entry points. Cocos owns only its bridge lifecycle and engine/scene/
Replay capture metrics, which are additions to the same exported run.

The native iOS integration selects GuanceSDK `1.6.8-alpha.9` with Agent,
FTSessionReplay and Diagnostics; the Cocos iOS pin remains `1.6.8-alpha.8`.
Collector management and drain run on worker queues. Cocos
starts monitoring before SDK initialization, polls status, joins producers and
stops capture/views before native drain, then stops/exports diagnostics before
finalizing the run. A diagnostics export is observation evidence, not a delivery
receipt. Stopped diagnostics do not stop the business SDK uploader or delete its
storage. An exception in the pinned queue probe ends that probe with an
unverified boundary instead of pretending the queues are empty.

Both hosts preserve `sdk_diagnostics.json`, raw `sdk-diagnostics/summary.json`
and `events.jsonl`, and phase counter snapshots in `stress.jsonl`. Reports use
the shared FTDiagnostics schema and name the actual collector source/version.
Body-byte counters exclude headers, TLS/TCP and workload requests. Attribute
bytes at completion and retain omitted records, incomplete-session flags and
unknown counters. Do not use last-observed diagnostic backlog counters as a
fresh queue-empty decision.

Current native Android and native iOS enable Diagnostics for SDK-off baselines
and SDK-on runs. All SDK business modules remain uninitialized in a valid
baseline. Fixed collection costs may partly cancel in matched native pairs,
while activity-dependent costs remain. Historical native/framework exports with
`status=not_required` retain their recorded policy; inspect actual activation and
collector identity for each run rather than relabeling earlier evidence. Neither
cross-OS absolute observations nor an unqualified pure-SDK cost claim follows
from matching an activation flag.

Stop a test path after five consecutive identical error signatures and preserve
its attempts/logs. Existing operations may stop on the first failure; this bound
does not require retrying an unchanged failure five times. Never replace the
device or erase storage to reset the error count.

## Existing history and recovery on the same device

Preflight distinguishes historical evidence from the current unresolved boundary.
Do not permanently block every future session merely because an old run once had
pending status; do not relabel that old run as delivered either.

If the original uploader is alive, observe it and export its final state without
starting another workload. If it exited, a supported native recovery operation
must reopen the retained storage with a compatible SDK and matching connection,
disable workload production, drain and export new evidence. That recovery process
is separate from all measured cases and must exit before baseline starts.

Recovery evidence links to the unresolved run IDs and storage ownership, records
configuration/build compatibility and captures any newly generated lifecycle
events. Never infer zero backlog from an absent marker, absent summary, deleted
file, or incomplete diagnostic stream. Unknown legacy storage stays blocked until
the adapter can inspect it on this device. No automatic marker deletion, database
cleanup or virtual-device replacement is a recovery action.

A resume request reuses the session manifest and its device. It first collects
or recovers the interrupted case; it never starts a duplicate case while the old
one may still be active. If recovery changes a pair's context, keep the earlier
attempt as evidence and rerun the complete affected baseline/SDK pair under new
run IDs. Never silently reuse an incompatible baseline. Unsupported recovery
returns a concrete reason and retained paths rather than pretending to succeed.

## One report

Use the existing shared normalization and comparison implementation. Link each
SDK run to its adjacent same-rate baseline by run ID and repetition. Preserve
every run, including failures, in raw artifacts and execution manifests; aggregate
eligible paired differences before computing repetition medians and ranges.
Comparison presentations use completed workloads with usable measurements; preserve
excluded reasons in companion JSON. Preserve each distinct baseline load within
the single baseline scenario group instead of pooling 3/50 or 20/80 observations.

Show measured observations even when comparison is ineligible. State the precise
reason beside unavailable deltas: missing samples, unmatched load/build/device,
incomplete execution, unknown process boundary, or missing baseline. Do not fill
missing data with zero or display empty charts without explanations. Use Android
PSS and iOS footprint with their actual names and units. Keep workload network,
SDK transport and process/UID network separate.

Generate a partial report when the session stops. Report planned/completed case
counts, pair eligibility, phase coverage, uploads and explicit limitations.
Retained-storage comparisons are exploratory; simulator/debug observations do
not establish physical-device performance acceptance.

The shared matrix HTML and Word default view evaluates workload achievement and
report evidence validity separately. Completed throughput must reach 95% of target;
default evidence requirements include three independent rounds and 54 seconds of
covered throughput/CPU/native-memory observations per round. Baseline links and
upload settlement remain required where applicable. CPU, memory, latency, storage,
frames, network and paired deltas have no automatic resource budgets in this view.
Users judge their practical impact. Formal acceptance remains a separate scope.

## Implementation and acceptance

Extend the existing shared comparison scheduler, platform launchers and native
upload adapters. Do not introduce another report generator or a second CLI.
Retain the existing `--mode compare` vocabulary. A compare-session resume
interface must be implemented and documented before advertising it as available.

Required checks:

- Exactly one fixed device identifier across all four native or six Cocos cases per repetition;
  another session cannot acquire its lock. No create/clone/erase/uninstall calls.
- Same installation and build; a distinct process identity per case; SDK-off
  baseline evidence; explicit same-load baseline and Cocos Replay-control links;
  unchanged raw history.
- Interrupted execution, device disconnect, missing diagnostics, rejection,
  nonempty backlog and timeout stop the sequence without starting another case.
- Recovery works on the original device and storage, produces separate evidence,
  and cannot clear a blocker without validated queue observations.
- At least two eligible same-rate exploratory pairs with measured CPU/memory
  values appear in one report. Ineligible data retain reasons; strict overhead
  acceptance is not manufactured from preserved storage.
- Verify both native adapters separately on their original existing devices,
  one active device at a time. Export evidence before reporting runtime success.

### Current native workflow verification

On 2026-10-07, native Android physical-device comparisons completed three
baseline/SDK pairs at Light 3/s and three at Medium 50/s using SDK
`1.7.6-alpha08`, SQLite and compressed real uploads. The recorded sessions and
shared workload/evidence reports completed with both assessments passing.
On 2026-10-08, native iOS `1.6.8-alpha.9` simulator comparison completed three
Light baseline/SDK pairs at 3/s, likewise passing both assessments. These are
scoped checks of preserved-storage workflows, not full suite or iOS physical
acceptance. See the platform READMEs for reproducible current commands.

Automatic comparison checkpoint resume remains unavailable. Current iOS recovery
can observe the original live uploader through `recover-uploads`; cold recovery
after its exit remains blocked. Android supports its documented retained-storage
recovery. Neither path permits erasing unconfirmed SDK storage.

### Historical validation (2026-09-25)

The following dated failures and integration results remain historical evidence;
the compressed-upload and runtime gaps they describe are not the current native
validation status above. Cocos has its own verification scope.

Earlier native implementation evidence (retained, not a new Cocos validation):
the shared scheduler records one resolved device
and one build identity, writes atomic checkpoints, validates measured cases and
generates a platform-specific combined report. Synthetic Android tests establish
two eligible CPU/PSS pairs. The Android host now exposes `--recover-uploads` for
an exited uploader on the same installation; its native adapter generates no
measured workload and retains recovery-source records and SDK storage. Compilation
and unit tests pass. On 2026-09-25, recovery completed on the original Android
emulator with intake compression disabled. The subsequent four-case session
recorded all four measured workloads on that same device and build, producing
two CPU/PSS exploratory pairs. The medium workload completed, but its upload
drain failed while waiting for a busy SDK producer queue; retained data and the
uploader remain available. The report preserves that workflow failure and
unverified upload status alongside the completed measurements. This is not
successful whole-session delivery or performance acceptance.

Attaching recovery to an active uploader, automatic comparison checkpoint resume,
and equivalent iOS storage recovery remain implementation gaps. Default compressed
Android intake encountered an SDK interceptor exception when flushing a closed
sink. The successful recovery and four measurements apply only to the explicit
uncompressed profile. Temporary validation devices were removed at the user's request;
future validation must use the original device. No incomplete operation is
reported as runtime acceptance.


2026-09-25 Cocos integration update: the shared scheduler now accepts the six-case
Cocos composition, and Cocos uses native Android/iOS monitoring and transport
primitives. Native iOS resolves the alpha.8 Diagnostics component; its generic
simulator application/test targets, including the Cocos bridge, compile. Host-side
collector tests exercise the actual Diagnostics lifecycle/export and native queue
rejection handling. Build and synthetic/unit-test results establish integration
behavior only. Subsequent Cocos iOS ARM64 simulator validation completed a
six-case pilot and the default 18-case campaign (three repetitions, 60/10/15-second
measurement/warmup/cooldown). All 12 SDK-enabled cases exported Diagnostics and
reached queue empty; six SDK-off boundaries were not required. HTML and Word
models agree. These local synthetic-intake observations remain exploratory;
complete backend delivery and physical acceptance are unverified. The Android
smoke retained three light-workload observations, but its Replay queue probe
failed and prevented the three medium cases from starting. The corrected Android
build has not replaced that preserved uploader; its boundary remains unverified.
The existing recovery gaps above still apply; Cocos inherits no unsupported
recovery ability merely by sharing the collectors.
