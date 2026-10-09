# FT SDK Performance Test Hub

`ft-sdk-perform-test-hub` is a standalone performance test hub for the
Guance mobile SDK. It is organized as a platform-indexed workspace for
repeatable SDK compatibility and stress testing.

The runtime implementation contains Android and iOS host apps, Creator 3.8.8 and
2.4.9 Cocos test projects, and host-side report tools. Native Android physical-device repeated
comparisons and native iOS alpha.9 simulator Light comparisons have been verified
with the shared workload/evidence report view. iOS physical-device acceptance
remains pending; Cocos exploratory measurements use their documented workflow.
Shared report tools support individual HTML runs, repeated-run summaries and
English/Chinese Android/iOS/Cocos Word analyses with matched baselines; see each platform's
report commands below.

## Platform Index

| Platform | Status | Entry Point | Scope |
| --- | --- | --- | --- |
| Android | Repeated device workflow verified for documented SQLite profiles | [android/README.md](android/README.md) | Android host app, shared serial comparisons, run export, HTML and Word reports |
| iOS | Repeated simulator Light workflow verified; device acceptance pending | [ios/README.md](ios/README.md) | UIKit host, CPU/memory/frame metrics, UIKit/WKWebView functional probes, export, HTML and Word evidence reports |
| Cocos | Creator 3 exploratory workflow; Creator 2 native export/integration verified; device acceptance pending | [cocos/README.md](cocos/README.md) | Native iOS/Android workload, render FPS/quality and Replay configuration; [2.4.9 setup](cocos/creator2/README.md) |

The iOS Xcode project and workspace are generated locally and are not checked
into Git. Start with [Xcode project generation](ios/README.md#xcode-project-generation)
for the source-of-truth files, regeneration commands and toolchain compatibility
policy before changing iOS project settings.

## Shared runtime environment

All platform/framework runners use the root [.env.example](.env.example) template.
Create a private copy once, then edit the connection values for the SDK under test:

```sh
# Run from the repository root. Preserve an existing local configuration.
test -f .env.local || (umask 077; cp .env.example .env.local)
# Edit .env.local before loading it.
. ./.env.local
```

Run the usual `python3 tools/perf/run.py ...` command in the same shell after
loading the file. `.env.local` is ignored by Git and is not loaded automatically.
All assignments use `export`, so Python runners and their child processes receive
the values. Use Dataway URL + client token, or Datakit URL; the template documents
both choices. Set the RUM app ID for the selected SDK/application, which may differ
between native and framework hosts.

For multiple environments or SDK app IDs, keep additional ignored `.env.<name>.local`
copies and explicitly source the intended one. Workload HTTP overrides are optional
and separate from SDK upload settings; unset `FT_PERF_HTTP_URL` and
`FT_PERF_HTTP_WORKLOAD_ID` when returning to runner defaults in a reused shell.
See the [runner environment contract](tools/perf/README.md#runtime-environment)
for variable meanings and adapter requirements. New platforms/frameworks must
reuse this template and vocabulary.

## Documentation Model

Start with the [documentation index](docs/README.md). Maintained guides are grouped
under `standards/`, `templates/`, `adoption/` and platform directories inside
`docs/`. Historical design, validation and handoff records stay in ignored
`docs/local/<task>/` directories.

New platform/framework projects and changes to configuration, measurements, or
reports must follow the repository-wide
[Performance project standard](docs/standards/performance-project-standard.md) and
[New project onboarding template](docs/templates/new-performance-project-template.md).
These define the target contract and migration gates; they do not imply that
existing SDKs have independently switchable modules or that migration is complete.

- Root [README.md](README.md): repository overview, platform index, and common
  navigation.
- Platform README files: platform-specific setup, build, run, export, and report
  workflows.
- Root [CHANGELOG.md](CHANGELOG.md): one reverse-chronological release timeline,
  with each release grouped by `Shared`, `Android`, `iOS`, and future platform
  sections as needed.
- Platform-specific changelogs should only be added when a platform needs an
  independent release cadence. Link them from the root changelog if that happens.


## Shared Capabilities

The [shared test runner](tools/perf/README.md) exposes common platform/framework,
device, mode and workload arguments for native Android, native iOS and Cocos. Its capability
table records which additional matrix/functional modes each adapter supports.
Versioned iOS/Cocos input adapters and their current acceptance boundaries are
documented in the [standard adoption record](docs/adoption/ios-cocos-standard-adoption.md).

- Structured run output, including JSON, JSONL, SDK inner logs, and resource
  summaries.
- Host-side scripts for pulling test runs, collecting platform metrics, and
  generating reports.
- Product and operation documents for repeatable SDK performance-test workflows.

## Useful Links

- [Android app guide](android/README.md)
- [Documentation index](docs/README.md)
- [Performance test app target](docs/android/performance-test-app-target.md)
- [Operation guide](docs/android/performance-test-app-operation-guide.md)
- [Android Gradle project](android/ft-perf-test-app)

## Quick Android Build

```bash
cd android/ft-perf-test-app
./gradlew :perf-test-app:assembleDebug
```

The Android app consumes Guance SDK artifacts from Maven. Its TBS WebView
compatibility JAR is checked into the app module under
`android/ft-perf-test-app/perf-test-app/libs/`, so a local `ft-sdk-android`
source checkout is not required.

## License

This project is licensed under the Apache License 2.0. See [LICENSE](LICENSE).

## Measurement contract v1

Native runs now record a measurement contract and build identity. Resource means
use measured-phase duration weights; headline CPU uses all recorded cores. Stress
output separates sample, SDK call-fragment and HTTP durations, with scope, count and
quantile method. Legacy api_call fields retain their platform-specific meaning.
Legacy or mismatched runs remain readable but cannot establish isolated SDK overhead.

Shared requirements: [Result and measurement contract](docs/standards/performance-project-standard.md#5-result-and-measurement-contract).

## Performance report presentation

iOS App reports and desktop single-run/matrix reports share offline styles and
English/Chinese controls. Scenario tables include mean/peak resources, explicit
sample/SDK-fragment/HTTP timings, generated calls, disk observations and network
availability. Repeated runs retain separate workload rates and show median,
min–max and valid counts. See [iOS report usage](ios/README.md#export-and-reports).
