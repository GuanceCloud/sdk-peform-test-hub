# FT SDK Performance Test Hub

A workspace for testing how Guance mobile SDK configurations affect application
performance on Android, iOS and Cocos hosts.

Browse the [performance reports](https://static.guance.com/ft-sdk-package/perform_report/).

## Why this project exists

Collecting more telemetry can improve observability, but it also consumes CPU,
memory, storage and network capacity. The right configuration depends on the
application's workload and the device running it, especially on low-end, older
or otherwise resource-constrained devices.

This project makes those tradeoffs visible through configurable, repeatable
experiments. Run the same workload with the SDK disabled and with selected SDK
configurations, then compare the recorded results to:

- **Understand configuration costs:** observe how supported module switches,
  sampling rates, cache/upload settings and Session Replay options affect resource
  usage, frame timing and workload completion.
- **Find a device's comfortable operating range:** increase workload or collection
  intensity gradually and identify configurations that fit the application's
  resource and responsiveness budgets.
- **Balance useful data and runtime cost:** choose collection settings that retain
  the telemetry you need while keeping performance acceptable on target devices.
- **Make tuning reproducible:** retain configuration, build/device identity, raw
  measurements and reports so changes can be compared and investigated later.

Use the evidence to choose settings for your target devices and application.
A device's comfortable range is specific to its workload, SDK version and host
build. Reports separate workload completion, measurement validity and upload
status; resource budgets and final configuration choices remain yours.

## Choose a test host

Start with the relevant README for prerequisites, a runnable test and the
collection technology behind its metrics.

| Directory | Host and purpose | Current evidence boundary |
| --- | --- | --- |
| [android/](android/README.md) | Native Android app; compatibility, workload and SDK configuration comparisons | Repeated physical-device SQLite comparisons verified for documented profiles |
| [ios/](ios/README.md) | Native UIKit app; workload comparisons and UIKit/WKWebView probes | Repeated simulator Light comparisons verified; physical performance acceptance pending |
| [cocos/](cocos/README.md) | Creator 3.8.8 and [2.4.9](cocos/creator2/README.md) hosts on Android/iOS; gameplay and Replay comparisons | Native builds and selected exploratory runs verified; physical performance acceptance pending |
| [tools/perf/](tools/perf/README.md) | Shared CLI, configuration validation, normalization, HTML and Word reports | Supported modes and collector limits are documented per adapter |

Android and iOS identify operating systems; Cocos identifies an integration
framework running on either OS. SDK capabilities and measurement sources differ,
so compare matched runs within a host before drawing conclusions across hosts.

## How a comparison works

1. **Choose one device and a workload.** Start with a small workflow check, then
   use repeated measurements on representative physical hardware.
2. **Select a profile and change one configuration dimension.** Keep device,
   workload, host build and collection method consistent across the comparison.
3. **Run matched cases.** The shared runner schedules cases sequentially, records
   baseline/control links, observes upload settlement and collects raw artifacts.
4. **Read the report.** Compare CPU, memory, frame timing, storage, traffic and
   achieved workload where available. Review missing data and delivery status
   before using the result to choose a configuration.

Single runs are useful for debugging; repeated matched runs provide stronger
comparison evidence. Simulator results and settled queues alone do not establish
physical-device performance or backend ingestion.

## Shared runtime environment

All hosts use [.env.example](.env.example). From the repository root:

```sh
test -f .env.local || (umask 077; cp .env.example .env.local)
# Edit .env.local with your test connection values before loading it.
. ./.env.local
```

Select Dataway URL + client token, or Datakit URL, and set the RUM app ID for the
SDK/application under test. The template exports its variables; runners do not
load it automatically. Keep credentials in ignored `.env.local` or
`.env.<name>.local` files and source the intended file in the runner's shell.
Workload HTTP fixtures are configured separately from SDK upload endpoints.
See the [environment contract](tools/perf/README.md#runtime-environment).

## Further reading

- [Documentation index](docs/README.md): shared standards and platform guidance.
- [Performance project standard](docs/standards/performance-project-standard.md):
  configuration, measurement, comparison and report contracts.
- [New project template](docs/templates/new-performance-project-template.md):
  requirements for adding a host or framework.
- [CHANGELOG.md](CHANGELOG.md): one reverse-chronological repository release
  timeline. Use annotated `v<major>.<minor>.<patch>` tags; introduce platform tags
  only after documenting an independent release cadence.

Raw runs and generated reports belong in ignored `perf-results/` directories.
Keep source profiles credential-free and preserve the evidence behind comparisons.

Licensed under [Apache License 2.0](LICENSE).
