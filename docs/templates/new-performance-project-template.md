# New Performance Test Project Onboarding Template

Copy this template to `docs/adoption/<project-name>-onboarding.md`, complete it in
English, and explicitly include it in version control when appropriate.
Keep unfinished drafts in `docs/local/<task>/` until they are ready to promote.
Reference: [Performance Test Project Standard](../standards/performance-project-standard.md).
This is not an executable profile. Explain unsupported or unfinished items;
blank entries do not imply acceptance.

## 1. Project Identity and Status

| Item | Value |
| --- | --- |
| Project name / directory | TODO |
| platform × framework | TODO; list each supported combination separately |
| SDK package and underlying dependency versions | TODO |
| Framework / toolchain / architecture | TODO |
| Current status | planned / implemented / smoke_verified / performance_verified |
| Build and run entry points | TODO; label unimplemented commands planned |
| Configuration / case / measurement / report model versions | TODO; list separately |

## 2. Capabilities and SDK Design Differences

| Capability or configuration | SDK support | Adapter implementation | Independent switch | Dependencies / coupling | Verification evidence |
| --- | --- | --- | --- | --- | --- |
| SDK entirely uninitialized | TODO | TODO | TODO | TODO | TODO |
| Log | TODO | TODO | TODO | TODO | TODO |
| RUM | TODO | TODO | TODO | TODO | TODO |
| Trace | TODO | TODO | TODO | TODO | TODO |
| Replay | TODO | TODO | TODO | TODO | TODO |
| Threads / lifecycle / delivery confirmation | TODO | TODO | TODO | TODO | TODO |

List complete configurations that can actually be compared. Identify which
conclusions are valid: total overhead, configuration difference, module increment,
or version regression. Describe factors that cannot be isolated. Do not invent
SDK switches to satisfy the template.

## 3. Parameter Mappings

Cover every common parameter in Section 3 of the standard, then list extensions.

| Common CLI/profile field | Actual SDK/host field | Unit conversion | Default source | Unsupported behavior | Applied-value verification |
| --- | --- | --- | --- | --- | --- |
| TODO | TODO | TODO | shared/profile | Reject before launch with reason | TODO |

- Configuration precedence verification: TODO.
- UI/CLI consistency and isolation from persisted settings: TODO.
- Sampling population and policy for each percentage: TODO.
- Sample contents, API call counts, payload, seed, scheduler: TODO.
- Extension namespaces, necessary deviations, and reasons: TODO.
- Credential injection and export sanitization: TODO.
- Shared environment adoption: TODO; reuse root [.env.example](../../.env.example)
  with an explicitly sourced, ignored `.env.local` or `.env.<name>.local` copy.
  Document mappings for the shared `FT_PERF_*` connection variables, SDK-specific
  RUM app identity, required workload fixture inputs, and unsupported settings.

## 4. Initial Cases

| case_id / version | Purpose and workload | Required capabilities | Complete configurations / controls | Required metrics and assertions | Termination criteria |
| --- | --- | --- | --- | --- | --- |
| TODO | TODO | TODO | TODO | TODO | TODO |

Start with baseline, initialization, steady load, network recovery, and one typical
host scenario, selected according to capabilities. For each case, specify phase
durations, repetitions, applicable devices, build mode, isolation strategy, and
upload preservation. Explain inapplicable items. Keep destructive scenarios disabled
by default.

## 5. Collection and Results

| Metric ID | Source/API | Unit / denominator / scope | Phase / frequency | Coverage and aggregation | Missing-data reason |
| --- | --- | --- | --- | --- | --- |
| TODO | TODO | TODO | TODO | TODO | TODO |

- Raw artifact layout, schemas, and normalization adapter: TODO.
- Requested/resolved/applied configuration evidence: TODO.
- Execution, measurement, delivery, and verdict status mappings: TODO.
- Baseline matching, version comparison exceptions, and ineligibility rules: TODO.
- Legacy compatibility: TODO; use not_applicable if there is no historical data.

### SDK Upload Settlement Adapter

| Channel / upload path | SDK capability | Adapter observation | Collector evidence | Producer closure | Missing-evidence behavior |
| --- | --- | --- | --- | --- | --- |
| Log, RUM/resources/errors, Trace, Replay metadata/images, other | TODO | TODO | TODO | TODO | Unknown; never zero |

- Map the common soft/step/hard/sample/empty policy and record requested,
  resolved, and applied values: TODO.
- Implement or document gaps for `close_producers`, `flush`, `queue_snapshot`,
  `transport_snapshot`, `recover_original_run`, and `export_evidence`: TODO.
- State which persistent queues, in-memory producers, in-flight requests,
  rejection/discard counters, and resource files are observed: TODO.
- Record monotonic sample/deadline/progress evidence, three readable empty
  samples, queue coverage, and missing-evidence reasons without payloads: TODO.
- Describe live and cold recovery compatibility, run/build/config/storage checks,
  append-only attempt artifacts, and original-summary immutability: TODO.
- State strict next-case gating and any implemented exploratory carryover policy:
  TODO. A pending local queue never authorizes storage deletion.

## 6. Shared Report Integration

- Generation entry points and formats, including platform scripts, app exports,
  previews and sample generators; known contract gaps and migration work: TODO.
- Shared report model, generator, styles, and translations: TODO.
- Traffic chart integration: use the shared semantic `bytes`/`B/s` projection and
  binary-unit renderer; show planned baseline/light/medium cases together while
  retaining distinct load baselines, Replay variants, pending N/A, and partial
  subtotals. Record the shared HTML/Word fixture and rendered-unit check: TODO.
- Field sources and N/A behavior for the eight required sections: TODO.
- Specialized metric extensions: TODO.
- Threshold version, applicable targets, and noise handling: TODO;
  absent thresholds imply inconclusive.
- Supported HTML/Word/in-app outputs and consistency evidence: TODO.
- Preview/sample provenance labels and consistency with production report paths: TODO.
- Links between reports, raw data, and reproduction commands: TODO.

## 7. Acceptance Record

| Check | Status (pass/fail/blocked/not_applicable) | Command / fixture / evidence | Blocker or inapplicability reason |
| --- | --- | --- | --- |
| Common parameters, precedence, conversions, unknown-field rejection | TODO | TODO | TODO |
| Shared environment template, exported connection mappings, and credential sanitization | TODO | TODO | TODO |
| Capabilities and unsupported combinations checked before launch | TODO | TODO | TODO |
| Build and export smoke checks | TODO | TODO | TODO |
| Reports for valid/failed/unsupported/missing-data fixtures | TODO | TODO | TODO |
| Numbers and statuses consistent across output formats | TODO | TODO | TODO |
| Traffic matrix order, rendered binary units, N/A and partial markers across supported outputs | TODO | TODO | TODO |
| All generation entry points covered, including previews and sample reports | TODO | TODO | TODO |
| Invalid baseline rejection and legacy compatibility | TODO | TODO | TODO |
| Repeated target-device measurements and isolation evidence | TODO | TODO | TODO |
| Delivery evidence and pending-upload preservation | TODO | TODO | TODO |
| Upload drain early-empty/progress/stall/hard-limit/rejection/unreadable fixtures | TODO | TODO | TODO |
| Same-process recovery, interrupted attempt, wrong identity/configuration, legacy reading | TODO | TODO | TODO |
| Original timeout and later recovery agree across HTML/Word/in-app outputs | TODO | TODO | TODO |

Onboarding conclusion: TODO. Distinguish completed project integration from passing
performance thresholds.
Remaining adapter, collector, or report implementation gaps: TODO.
