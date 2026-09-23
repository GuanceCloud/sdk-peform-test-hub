# Changelog

This changelog is managed as one repository timeline. Keep entries in reverse
chronological order, with each release grouped by shared tooling and platform so
Android, iOS, and future platform work can evolve without losing one shared
history.

## Unreleased

### Shared

- Removed standalone iOS device/simulator launch and matrix CLIs. The unified
  runner now calls internal adapters, owns parameter semantics, and exposes
  physical preflight/checkpoint recovery and simulator interruption checks.
  Transport suites use the same entry; comparisons remain isolated per case,
  and duration overrides never implicitly change warmup.

- Added version 2 iOS/Cocos input adapters with shared workload ranges, strict
  namespaced configuration, explicit sampling conversions and retained resolution
  evidence. Registered execution/SDK/collector capabilities and parameter mappings.
- Integrated Cocos single/compare runs and offline matrix planning into the shared
  runner. Unsupported transports, scenes and modes fail before device operations;
  legacy host profiles and raw artifacts remain readable.
- Aligned iOS default producer threads with the shared preset and routed shared
  comparisons through isolated cases on both targets. Unified collection budgets
  include each case's 120-second upload drain. Cocos automated reinstall is disabled
  until pending SDK uploads can be preserved independently of run-history backups.

- Displayed raw byte amounts alongside readable binary units in exported HTML
  tables and memory overviews, including absolute deltas and Replay limits,
  without changing numeric JSON evidence.

- Aligned exported iOS/Cocos HTML reports with Android's report layout and reused
  its SVG renderers for throughput, latency, resources, baseline deltas and
  per-run timelines. Added overview cards and raw evidence sections while
  preserving statistics, pairing eligibility and platform-specific metric units.

- Added separate Cocos Replay increment comparisons against SDK-enabled
  no-Replay controls in JSON, HTML and Word, with independent reference counts,
  explicit switch labels and registered raw-artifact integrity checks.

- Added English/Chinese iOS/Cocos Word analysis output using shared raw-data
  statistics, platform-specific configuration and units, baseline comparisons,
  excluded-run evidence and a complete JSON companion with source hashes.
- Validated shared matrix input structure and rejected conflicting baseline
  links across manifests.
- Added repeated-run JSON/HTML summaries with configuration grouping, per-run
  medians/ranges, independent baseline counts and review thresholds; simulator
  results remain functional evidence and do not unlock device acceptance.
- Required matching sampling intervals for baseline comparisons and supported
  legacy numeric iOS simulator flags without accepting simulator evidence as physical.
- Added offline configuration validation for the iOS and Cocos design profiles.
- Added a platform-aware HTML evidence report entry point with weighted resource
  statistics, merged frame percentiles and paired-workload validation.
- Added an iOS acceptance evidence audit that rejects simulator/debug results,
  duplicate runs, inconsistent report statistics and missing review artifacts.

### Android

- Added configurable Log and Trace sampling rates for UI and ADB runs, and
  surfaced sampling and device capacity details in HTML and Word reports.

### iOS

- Added `ios/tools/export_latest.py` to export the latest existing simulator test
  and generate a single-run or comparison report with one command. Supports
  explicit device/run selection and read-only physical-device history transfer,
  rejects active or inconsistent snapshots, and preserves existing raw evidence.

- Added an in-app Full comparison mode with matched off/light/medium cases,
  repeat/cooldown controls, progress, partial results and one HTML/JSON/ZIP report.
  Reports explicitly identify same-process isolation and exclude incomplete cases
  from aggregates. Added history sizes, individual/bulk deletion and export-cache
  cleanup with confirmation and active-run/path protection.

- Replaced the JSON-first home screen with grouped native configuration forms,
  advanced JSON import/editing and a focused test dashboard. Added clear warmup,
  measurement/finalization and completed/stopped/failed presentation, locked run
  controls, matching baseline selection and direct result export. Specialized
  UI/network probes now have compatible profile choices.
- Standardized the iOS interface in English and aligned heading, field, action
  and helper typography with Dynamic Type. Privacy values use separate lines,
  and section descriptions adapt their height to avoid clipping.
- Added paired physical-device matrix scheduling with pinned profiles/app build,
  independent baseline references, persistent per-case launch checkpoints,
  cooldown across resumes and raw-evidence verification. Uncertain launches are
  collected without reinstallation; unsuccessful or uncertain prelaunch cases
  stop the matrix. Device acceptance remains pending physical validation.
- Fixed repeated device collection rejecting its own generated report summary;
  native evidence changes and symbolic links remain rejected.
- Added a physical-device launch/collection workflow using devicectl JSON,
  explicit device/signature checks, run-history backup before optional reinstall,
  environment-only runtime credentials and resumable collection without relaunch.
  Native document profiles and per-launch status indexes support interrupted
  recovery without overwriting prior launches; physical end-to-end validation
  remains pending device availability and signing.
- Added Replay off / three privacy controls with actual multipart segment decoding,
  native wireframe reconstruction, fixture geometry checks and RUM session/view
  linkage. Allowed images require matching resource-check and upload receipts;
  Web RUM events require the native Replay container ID. Evidence retains synthetic
  classifications and hashes instead of raw recordings or images.
- Unified compatibility transport observation at 20 seconds with a 45-second
  deadline, covering the independent Replay resource scheduler in all controls.
- Added automatic UIKit / manual-view controls with independent uploaded-event
  reconciliation: native lifecycle order and final views, exact WebView fixture
  IDs, shared sessions, native referrers and bridge flags. Dismissal now completes
  before the final flush while tracking remains active. Replay and device/backend
  acceptance remain separate checks.
- Added RUM/Trace network probes with linking-on/off controls, actual HTTP header
  reconciliation, Resource identity/status/size checks, and shared-session /
  distinct-view verification for manual View/Action/Resource/nonfatal Error events.
- Extended the synthetic collector to handle quoted multiline SDK fields while
  retaining only allowlisted association identifiers and counters.
- Added a Log-only network probe and isolated loopback transport suite for
  automatic/manual sync, identity/deflate receipt, page sizing, connection resets
  and retained-cache recovery after relaunch. Reports reconcile synthetic IDs and
  surface observed request spacing separately from configured syncSleepTime;
  backend ingestion and physical network transitions remain unverified.
- Added a separate UIKit/WKWebView compatibility sequence with navigation,
  document-load and bridge-invocation evidence, Replay context observations,
  stop/interruption handling and a compatibility-only HTML report. RUM association,
  recorded privacy and backend acceptance remain independently reviewable.
- Protected clean baselines after SDK initialization through any host entry point.
- Added native SDK performance configuration aligned with Android workload
  parameters; physical-device validation remains pending.
- Added a UIKit performance host using the pinned GuanceSDK release, configurable
  baseline/light/medium workloads, CPU/footprint/RSS/frame collection, stopping,
  interrupted-run recovery, JSON import, run history and ZIP export.
- Added isolated simulator launch/pull/report tooling; physical-device acceptance
  and the full performance matrix remain pending.
- Added a simulator matrix scheduler with paired light/medium baselines,
  configured repetitions, fresh installations and cooldown intervals.
- Added native cache limits/discard policies and all public Replay privacy enum
  mappings, with backward-compatible defaults for earlier v1 profiles and
  configuration getter evidence that excludes disabled module groups.
- Added module, sampling, storage and privacy configuration suites with an
  independent baseline for each variant; device acceptance remains pending.

### Cocos

- Added a single `--suite full` matrix option that combines core, Replay,
  engine, Cocos-scene and extended coverage; full plans default to both workload
  tiers and can target Android or iOS independently.
- Added `--full-comparison` to the shared Cocos Android/iOS runner instead of a
  full-only script. One launch runs both SDK-off loads before SDK light/medium
  with Replay off/on, honoring repetitions, cooldown and cancellation.
- Added atomic result registration against immutable planned profiles and
  freshly audited iOS acceptance evidence, preserving raw runs and both control links.

- Added staged core, Replay, engine and extended matrix plans with same-rate
  SDK-off references, no-Replay controls, independent repetitions and duration estimates.
- Added bounded native `next-case.json` import, platform/identity validation and
  explicit manual-configuration identity reset; importing never starts a run.
- Fixed medium-load baseline selection and refreshed FPS/quality labels from
  the selected profile. iOS acceptance still blocks all Cocos measurements.

- Aligned generated iOS engine/static-library deployment targets with the test
  app, and emitted native device flags as JSON booleans.
- Added configuration examples for the separate Cocos SDK and Session Replay
  packages, with render FPS/quality and Replay capture/image settings.
- Defined iOS device acceptance as a prerequisite for Cocos performance testing.
- Added a Creator 3.8.8 test project using both pinned public npm packages,
  independent game FPS/quality and Replay FPS/image quality controls, deterministic
  2D workloads, native resource bridges, structured artifacts and ZIP export.
- Added configuration and in-memory runner tests for gate enforcement, warmup
  isolation, stopping, baseline SDK isolation and private connection redaction.

## 0.1.0 - 2026-05-20

### Shared

- Added repository-level open-source metadata and navigation.
- Added structured performance-test artifact conventions.

### Android

- Added a standalone Android performance test app for SDK compatibility and
  low-end device stress testing.
- Added Android run export and host-side pull/metrics scripts.
- Added HTML and Word report generation for Android performance-test outputs.
- Added Android usage, operation, and target documentation.
