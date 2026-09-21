# FT SDK Performance Test Hub

`ft-sdk-perform-test-hub` is a standalone performance test hub for the
Guance mobile SDK. It is organized as a platform-indexed workspace for
repeatable SDK compatibility and stress testing.

The runtime implementation contains Android and iOS host apps, a Creator 3 Cocos
test project, and host-side report tools. iOS simulator smoke runs and initial
Cocos native builds have passed. iOS physical-device acceptance is pending, so
Cocos performance measurements remain gated.
Shared report tools support individual HTML runs, repeated-run summaries and
English/Chinese iOS/Cocos Word analyses with matched baselines; see each platform's
report commands below.

## Platform Index

| Platform | Status | Entry Point | Scope |
| --- | --- | --- | --- |
| Android | Available | [android/README.md](android/README.md) | Android host app, ADB workflow, run export, HTML and Word reports |
| iOS | Implemented; device acceptance pending | [ios/README.md](ios/README.md) | UIKit host, CPU/memory/frame metrics, UIKit/WKWebView functional probes, export, HTML and Word evidence reports |
| Cocos | Creator 3 implementation; measurements gated | [cocos/README.md](cocos/README.md) | Native iOS/Android workload, render FPS/quality and Replay configuration |

The iOS Xcode project and workspace are generated locally and are not checked
into Git. Start with [Xcode project generation](ios/README.md#xcode-project-generation)
for the source-of-truth files, regeneration commands and toolchain compatibility
policy before changing iOS project settings.

## Documentation Model

New platform/framework projects and changes to configuration, measurements, or
reports must follow the repository-wide
[Performance project standard](docs/performance-project-standard.md) and
[New project onboarding template](docs/new-performance-project-template.md).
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

## Release And Tagging

- Use repository-level tags by default, even when a release only changes one
  platform.
- Tag format: `v<major>.<minor>.<patch>`, for example `v0.1.0`.
- Tags must point to a commit whose [CHANGELOG.md](CHANGELOG.md) contains the
  matching `## <version> - YYYY-MM-DD` section.
- Use annotated tags:

```bash
git tag -a v0.1.0 -m "Release v0.1.0"
```

- Keep `Unreleased` at the top of the changelog. When cutting a release, move
  completed entries into the new version section and leave empty platform
  sections out unless they are useful placeholders.
- If a future platform needs an independent release cadence, document that in the
  platform README before introducing platform-specific tags.

## Shared Capabilities

- Structured run output, including JSON, JSONL, SDK inner logs, and resource
  summaries.
- Host-side scripts for pulling test runs, collecting platform metrics, and
  generating reports.
- Product and operation documents for repeatable SDK performance-test workflows.

## Useful Links

- [Android app guide](android/README.md)
- [Performance test app target](docs/en/performance-test-app-target.md)
- [Operation guide](docs/en/performance-test-app-operation-guide.md)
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

Shared requirements: [Result and measurement contract](docs/performance-project-standard.md#5-result-and-measurement-contract).

## Performance report presentation

iOS App reports and desktop single-run/matrix reports share offline styles and
English/Chinese controls. Scenario tables include mean/peak resources, explicit
sample/SDK-fragment/HTTP timings, generated calls, disk observations and network
availability. Repeated runs retain separate workload rates and show median,
min–max and valid counts. See [iOS report usage](ios/README.md#export-and-reports).
