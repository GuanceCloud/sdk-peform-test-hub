# Single-device native performance test design

Date: 2026-09-25
Status: implementation design, not runtime acceptance evidence.
Owner: shared performance runner, with native iOS and Android adapters.
Lifecycle: maintained, Git-tracked workflow design; implementation status remains explicit.

## User constraint and scope

Use one existing device for an entire platform test session. Never create, clone,
erase, uninstall, or switch devices to get past pending SDK uploads. iOS and
Android use their own existing device; measurements from different operating
systems are not pooled. Execute cases serially, including repetitions.

The [shared standard](performance-project-standard.md) remains authoritative, especially sections 4–6. This design
selects a conservative queue-settlement gate for scheduling exploratory tests.
Observed empty queues do not establish backend ingestion or clean disk caches.

## Experiment

The report has three scenario groups: baseline, sdk_light, sdk_medium. Each
repetition has four cases, because baseline must match the SDK case's load.

| Order | Scenario | Producer rate | SDK state | Comparison |
| --- | --- | --- | --- | --- |
| 1 | baseline | 20/s | Never initialized in this process | Reference for case 2 |
| 2 | sdk_light | 20/s | Requested complete configuration | Case 2 minus case 1 |
| 3 | baseline | 80/s | Never initialized in this process | Reference for case 4 |
| 4 | sdk_medium | 80/s | Requested complete configuration | Case 4 minus case 3 |

Rates remain configurable through the existing light/medium parameters. Match
build, controlled workload bytes, thread count, measurement interval, module
requests and other workload settings within each pair. Light and medium identify
load levels, not assumed independent SDK modules. Never compare medium at 80/s
against baseline at 20/s. Do not average the two baseline loads into one number.

Use 10 seconds warmup, 60 seconds measured work, up to 120 seconds drain, and 15
seconds cooldown by default. Start validation with one repetition; retain the
standard three repetitions for repeated experiments. These are pilot durations,
not accuracy guarantees. Fixed baseline-first order remains a reported limitation.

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
every run, including failures; aggregate eligible paired differences before
computing repetition medians and ranges. Preserve baseline subgroups at 20/s and
80/s within the single baseline scenario group.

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

## Implementation and acceptance

Extend the existing shared comparison scheduler, platform launchers and native
upload adapters. Do not introduce another report generator or a second CLI.
Retain the existing `--mode compare` vocabulary. A compare-session resume
interface must be implemented and documented before advertising it as available.

Required checks:

- Exactly one fixed device identifier across all four cases and repetitions;
  another session cannot acquire its lock. No create/clone/erase/uninstall calls.
- Same installation and build; four distinct process identities; SDK-off baseline
  evidence; explicit two-pair association; unchanged raw history.
- Interrupted execution, device disconnect, missing diagnostics, rejection,
  nonempty backlog and timeout stop the sequence without starting another case.
- Recovery works on the original device and storage, produces separate evidence,
  and cannot clear a blocker without validated queue observations.
- At least two eligible same-rate exploratory pairs with measured CPU/memory
  values appear in one report. Ineligible data retain reasons; strict overhead
  acceptance is not manufactured from preserved storage.
- Verify both native adapters separately on their original existing devices,
  one active device at a time. Export evidence before reporting runtime success.

Current implementation status: the shared scheduler records one resolved device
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
