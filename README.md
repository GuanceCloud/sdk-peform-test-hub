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
- Root [CHANGELOG.md](CHANGELOG.md): release history grouped by shared tooling
  and platform sections.
- Platform-specific changelogs should only be added when a platform needs an
  independent release cadence. Link them from the root changelog if that happens.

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

The Android app depends on a local `ft-sdk-android` checkout for the TBS WebView
JAR. Configure it through `android/ft-perf-test-app/local.properties`,
`-PsdkSourceRoot=/path/to/ft-sdk-android`, or `FT_SDK_ANDROID_ROOT`.

## License

This project is licensed under the Apache License 2.0. See [LICENSE](LICENSE).
