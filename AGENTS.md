# AGENTS.md

Guidance for coding agents working in this repository.

## Cross-Platform Project Contract (Required)

Before creating a platform/framework host, adding a scenario, changing performance
parameters, or changing result/report formats, read
[Performance project standard](docs/performance-project-standard.md).
Use [New project template](docs/new-performance-project-template.md) for onboarding.
These are repository-wide requirements; the Android guidance below is platform-specific.

- Write all engineering documentation in English, including READMEs, standards,
  design notes, implementation guidance, and onboarding records. Generated report
  localization is separate and may retain supported language options.

- Separate operating system (`platform`) from integration framework (`framework`).
- SDKs are independent implementations. Do not assume independently switchable
  modules, additive costs, identical sampling semantics, or a common SDK API.
  Declare capabilities and actual applied configuration; unsupported requests fail
  before device operations. Missing adapters are not missing SDK capabilities.
- Reuse the shared runner vocabulary and normalization. Keep common parameter
  names, units, defaults, and precedence aligned across CLI, profiles, and host UI.
  Put SDK/platform-specific configuration in explicit namespaced extensions.
- Preserve raw artifacts. Normalize them into a versioned shared report model;
  HTML, Word, and in-app reports must use the same metrics, comparisons, status,
  and section order. Do not introduce a new independent report calculation path.
- New projects must document capability mappings, parameter mappings, measurement
  provenance, baseline eligibility, acceptance evidence, and unsupported features.
- The standard is a target contract, not a claim of completed migration. Existing
  runs remain readable; migrate adapters explicitly rather than relabeling old data.
- Keep guidance under root `docs/`. These two normative documents are intentional
  shared exceptions to the local-doc convention; include them explicitly with
  `git add -f docs/performance-project-standard.md docs/new-performance-project-template.md`
  when preparing a commit. Other local docs remain ignored.

## Project Snapshot

This repository contains a standalone Android performance test host app for the
Guance mobile Android SDK.

- `android/ft-perf-test-app`: Android Gradle project root.
- `android/ft-perf-test-app/perf-test-app`: single Android application module.
- `android/ft-perf-test-app/tools/perf`: host-side scripts for collecting device
  metrics and generating HTML reports from run outputs.
- `docs/en/performance-test-app-target.md`: product/technical target for
  the performance test app.

The app package is `com.ft.perftest`. It records compatibility and stress-test
runs under the app external files directory, usually:

```text
Android/data/com.ft.perftest/files/ft-perf/<run_id>/
```

## Build Environment

- The checked-in Gradle project is rooted at `android/ft-perf-test-app`, not the
  repository root.
- This repository includes a Gradle wrapper. Prefer `./gradlew` from
  `android/ft-perf-test-app`.
- Android Gradle Plugin version is configured in
  `android/ft-perf-test-app/build.gradle`.
- Java source/target compatibility for the app module is Java 8.
- SDK artifact versions are configured in root `ext.sdkVersions` inside
  `android/ft-perf-test-app/build.gradle`.
- The app consumes Guance SDK artifacts from Maven. The TBS WebView JAR is
  checked into `android/ft-perf-test-app/perf-test-app/libs/`; a local
  `ft-sdk-android` source checkout is not required for this app.
- `local.properties` may contain local SDK paths or private credentials. Do not
  commit it or print secrets.

## Common Commands

Run commands from `android/ft-perf-test-app` unless noted otherwise.

- Assemble debug APK: `./gradlew :perf-test-app:assembleDebug`
- Assemble release APK: `./gradlew :perf-test-app:assembleRelease`
- Clean generated build output: `./gradlew clean`
- Generate a report from a pulled run directory:
  `python3 tools/perf/generate_perf_report.py <run_dir>`
- Collect host-side Android metrics while the app is running:
  `tools/perf/collect_android_metrics.sh <run_id> [out_dir]`

## Release And Tagging

- Follow the root `README.md` release and tagging rules.
- Keep `CHANGELOG.md` as one reverse-chronological repository timeline.
- Use annotated repository-level tags by default: `v<major>.<minor>.<patch>`.
- Only introduce platform-specific tags after documenting that platform's
  independent release cadence.

## App Entry Points

- `MainActivity.java`: simple native Android UI, configuration form, run history,
  run export, and manual run controls.
- `PerfConfig.java`: persisted and intent-driven test configuration.
- `PerfTestRunner.java`: compatibility and stress scenario execution, SDK setup,
  JSON/JSONL result writing, and summary generation.
- `RunStore.java`: per-run file layout and zip export.
- `DeviceSnapshot.java`: device and environment metadata collection.
- `PerfTestApplication.java`: application class placeholder.

## Runtime Data And Reports

Each run is expected to produce structured artifacts such as:

- `run.json`
- `compatibility.jsonl`
- `stress.jsonl`
- `sdk-inner.log`
- `summary.json`
- optional `report.html`

Keep run data structured and machine-readable. Do not rely only on logcat for
new result fields.

## Coding Guidelines

- Preserve the existing plain Java Android style and package structure.
- Keep UI changes lightweight; the app intentionally uses simple platform views
  instead of a larger UI framework.
- Keep destructive Crash/ANR triggers disabled by default. Only add or run
  destructive test actions when the user explicitly asks.
- Do not hard-code real client tokens, RUM app IDs, Dataway/Datakit addresses, or
  user/private data.
- Avoid adding runtime dependencies unless they are needed for a test dimension
  from `docs/en/performance-test-app-target.md`.
- When adding a new scenario, update both the runner output and report generation
  if the new data needs to be visible in HTML.
- Prefer explicit JSON keys and backward-compatible result fields so historical
  run directories remain readable.

## Testing Notes

- For app code changes, at minimum assemble the debug APK when the Android SDK
  and local SDK dependency path are available.
- For report script changes, run
  `python3 tools/perf/generate_perf_report.py <sample_run_dir>`.
- For device-facing behavior, verify with `adb` on a real device or emulator
  when practical.
- If validation cannot run because Gradle, Android SDK, private Maven access, or
  device access is unavailable, report the exact command attempted and the
  blocker.

## Repository Hygiene

- Do not commit generated build output, `.gradle`, `.external-build`, APKs,
  zipped run outputs, `local.properties`, IDE workspace files, or private
  credentials.
- Leave unrelated untracked files alone; this repository may contain local test
  artifacts.
- Use `rg` for searches.
- Keep docs and code in sync when changing test scope, output schema, or run
  workflow.
