# FT SDK Performance Test Hub

`ft-sdk-perform-test-hub` is a standalone performance test hub for the
Guance mobile SDK. It is organized as a platform-indexed workspace for
repeatable SDK compatibility and stress testing.

The current implementation contains an Android host app and host-side report
tools. Additional platforms, such as iOS, should be added as sibling platform
directories with their own setup and operation guides.

## Platform Index

| Platform | Status | Entry Point | Scope |
| --- | --- | --- | --- |
| Android | Available | [android/README.md](android/README.md) | Android host app, ADB workflow, run export, HTML and Word reports |
| iOS | Planned | `ios/README.md` | iOS host app and platform-specific performance collection workflow |

## Documentation Model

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
