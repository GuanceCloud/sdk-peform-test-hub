# Android SDK Performance Test App Target

This document defines the Android product and technical target; it is not a
record of completed acceptance. For the current standalone Maven-based build and
implemented workflows, use the [Android guide](../../android/README.md).
Repository-wide requirements are defined by the
[performance project standard](../standards/performance-project-standard.md).

## Background

This repository needs a standalone Android performance test host app that can
produce reproducible, exportable, report-ready SDK performance test results. The
app should not be layered onto an existing sample app, because sample logic,
historical test dependencies, private configuration, and performance objectives
would interfere with each other.

The target app supports two test categories:

1. Device compatibility testing: determines whether SDK features are supported
   or usable on the current device, Android version, and dependency environment.
2. Low-end device stress testing: observes bottlenecks in Log and RUM data
   production, caching, sync scheduling, and network recovery.

## Recommended Module

Add an independent Android application module:

- Module name: `:perf-test-app`
- Package name: `com.ft.perftest`
- Dependencies: prefer source modules from this repository, such as `:ft-sdk`,
  `:ft-native`, `:ft-session-replay`, `:ft-session-replay-material`, and
  `:ft-session-replay-compose`
- Do not reuse the existing sample app Activity or Service as the runtime entry
  point, although stress-test ideas may be migrated when useful.
- Do not embed real tokens, private Dataway or Datakit addresses, real RUM app
  IDs, or user-private data.

`settings.gradle` should include:

```groovy
include ':perf-test-app'
```

## Core Principles

- The app records test semantics and SDK internal state. Precise resource
  consumption should be collected by external ADB tooling when possible.
- Every run generates a `run_id`; all logs, metrics, and reports are archived
  around that ID.
- Results must be written as structured files, not only logcat.
- Stress cases must be configurable, reproducible, stoppable, and exportable.
- The default APK should be installable by other users without source code or a
  local build environment.
- Lab-grade testing can add external collection scripts, while user self-tests
  should still have a lightweight in-app summary.

## Run Artifacts

Each test run writes:

```text
Android/data/com.ft.perftest/files/ft-perf/<run_id>/
```

Recommended files:

- `run.json`: device information, system version, SDK versions, app version,
  test configuration, and start/end times
- `compatibility.jsonl`: one result per compatibility case
- `stress.jsonl`: stress scenario events and samples
- `resource_samples.jsonl`: periodic in-app CPU, memory, disk, network, thread,
  and file descriptor samples
- `resource_summary.json`: resource summary, scenario breakdown, and
  baseline-relative overhead estimate
- `sdk-inner.log`: SDK internal log
- `summary.json`: run summary
- `report.html`: optional lightweight HTML report

## Test Dimension Matrix

The app should reserve data structures and report fields for the complete matrix,
even if the first implementation only covers an MVP subset.

### 1. Device And System Environment

Purpose: identify the environment in which results occurred and separate SDK
issues from device or OS limits.

Coverage:

- Android API levels: at least 21, 23, 26, 29, 30, 31, 33, and 34, then expand
  with target SDK requirements
- CPU/ABI: `arm64-v8a`, `armeabi-v7a`, and optionally emulator `x86_64`
- Device tier: low memory, low core count, older SoC, mid-range, flagship
- Display and interaction: small screen, orientation changes, no virtual nav,
  no physical back key, gesture back unavailable
- Network: Wi-Fi, cellular, weak network, offline, proxy, VPN, DNS failure
- System limits: power saver, background restrictions, notification/foreground
  service restrictions, WebView version differences
- Permission state: network permission, device identifier access switch,
  background execution permission

Key output:

- `device.api_level`
- `device.abi`
- `device.memory_class_mb`
- `device.low_ram`
- `device.cpu_core_count`
- `device.webview_version`
- `environment.network_type`
- `environment.power_save_mode`

### 2. SDK Initialization And Configuration

Purpose: verify that SDK configuration combinations initialize, run, degrade, and
recover correctly.

Coverage:

- Base install: `FTSdk.install`
- Upload configuration: Dataway, Datakit, empty URL, invalid URL, runtime URL switch
- Log/RUM/Trace/Session Replay enabled independently and in combinations
- `autoSync`
- `FileDataStore`
- DB cache and file cache path writability
- `pageSize`, `syncSleepTime`, compression
- Total cache limit and independent Log/RUM cache limits
- Sampling rates: 0, partial, and 1
- `onlySupportMainProcess` true/false
- Remote configuration and fetch-failure fallback
- Android ID access switch

Key output:

- Initialization success/failure
- Enabled module state
- SDK, native, Session Replay, and plugin versions
- Initialization duration
- Initialization exceptions and internal logs

### 3. Feature Compatibility

Purpose: classify SDK features as available, unavailable, unsupported, or skipped
for the current device and dependency environment.

Coverage:

- Log: custom logs, console logs, level filtering, prefix filtering, RUM relation
- RUM View: automatic Activity tracking, automatic Fragment tracking, manual View
- RUM Action: automatic click tracking, manual Action, high-frequency Action
- RUM Resource: OkHttp Resource, failed request, slow request, request filtering
- RUM Error: manual Error, network Error, non-crash exception
- UIBlock/LongTask: main-thread block collection
- ANR: validate configuration by default, do not trigger destructive ANR by default
- Crash: validate configuration by default, do not trigger crash by default
- Trace: OkHttp header injection, TraceType, RUM relation
- WebView: system WebView JS bridge, allowed domain, basic Web RUM path
- TBS WebView / DC WebView: dependency presence and capability availability
- Session Replay: module presence, version match, privacy policy, Material and
  Compose extensions
- Device metrics: CPU, Memory, FPS, Battery
- Multi-process: main process, Service process, cross-process initialization

Key output:

- Per-capability `passed`, `failed`, `unsupported`, or `skipped`
- Unsupported reason, such as OS version, missing dependency, or disabled config
- Generated and observed data counts

### 4. Data Correctness And Correlation

Purpose: confirm that SDK output fields, counts, and relationships are correct,
not merely that APIs can run.

Coverage:

- Log content, status, service, env, and global context
- RUM View, Action, Resource, and Error base field completeness
- RUM View ownership for Action/Resource/Error
- Log-to-RUM relation fields
- Trace-to-RUM relation fields
- OkHttp Trace headers for the active TraceType
- User information bind/unbind behavior
- Custom global context, RUM context, and Log context
- Sampling rate 0 behavior
- Cache discard policy behavior

Key output:

- `generated_count`
- `accepted_count`
- `cached_count`
- `uploaded_count`
- `discarded_count`
- Field validation failures
- Missing relation fields

### 5. Stress Production

Purpose: generate SDK pressure in a controlled, reproducible way and separate
single-component bottlenecks from mixed bottlenecks.

Coverage:

- Log-only stress: 50/s, 100/s, 300/s, 500/s
- RUM Action-only stress: 50/s, 100/s, 300/s
- RUM Resource-only stress: concurrency 1, 2, 5, 10, with mixed success/failure
- View switching stress: high-frequency Activity/Fragment switches
- Low-frequency Error mix: synthetic exception, HTTP error, business error
- UIBlock mix: low-frequency main-thread blocks
- Mixed stress: Log + Action + Resource together
- Service/background stress
- Multi-thread stress: 1, 2, 4, and 8 producer threads
- Long runs: 5, 15, and 30 minutes

Key output:

- Target and actual rate
- API average, P95, and P99 latency
- Producer thread exception count
- Actual test duration
- Queueing, blocking, or rate drop signal

### 6. Cache, Sync, And Network Recovery

Purpose: identify pressure in storage, sync, retry, and recovery paths for Log
and RUM data.

Coverage:

- Online realtime upload
- Offline cache accumulation
- Invalid token or invalid address
- Weak network and request timeout
- Catch-up upload after network recovery
- Cache retention and sync continuation after app restart
- Manual `flushSyncData`
- Manual sync with `autoSync=false`
- DB cache versus FileDataStore
- Compression on/off impact on CPU and network payload size
- Small, medium, and large `pageSize`
- `syncSleepTime` impact on low-end device CPU and backlog
- Discard policy when cache limit is reached

Key output:

- Cache peak
- Remaining cache at test end
- Upload batch count
- Per-batch upload duration
- Upload success/failure/retry counts
- Time to clear cache after network recovery
- Discard count and reason

### 7. Resource Consumption

Purpose: measure device resource changes before and after SDK enablement and
across stress scenarios.

In-app collection should remain lightweight; ADB/Perfetto should provide precise
measurements.

Coverage:

- Process CPU
- Java heap, native heap, graphics, RSS/PSS
- Thread count
- File descriptor count, optional later
- GC count and GC duration, optional later
- FPS, dropped frames, slow frames
- Main-thread response delay
- Battery/current metrics when supported
- Network send volume, optional later
- Cold and warm app startup duration, optional later

Key output:

- Baseline versus SDK scenario deltas
- CPU average and peak
- PSS average and peak
- FPS average and slow-frame ratio
- Thread count peak
- Main-thread jank count

### 8. Stability And Limits

Purpose: ensure the app and SDK do not crash, deadlock, retry indefinitely, or
make the device unusable under pressure.

Coverage:

- No crash during sustained high pressure
- No ANR in default scenarios
- No obvious deadlock or un-stoppable test
- Memory growth is detectable in the report
- Upload failures do not create unbounded high-frequency retries
- Cache limit triggers the expected discard policy
- Foreground/background transitions preserve or terminate test state cleanly
- Orientation changes preserve operation entry points
- Low battery and power saver behavior is recorded

Key output:

- Crash/ANR/OOM count
- Last heartbeat time
- Whether the running page can stop the test
- Exception stack summary
- Whether the app required a force stop

### 9. Installability, Configuration, And Export

Purpose: make the test app installable by other users and make results easy to
retrieve and analyze.

Coverage:

- Runnable default configuration without real tokens
- In-app Dataway/Datakit/RUM app ID configuration
- ADB-parameterized test start
- JSON configuration import/export
- Result directory or ZIP export
- Run history list
- Complete operation flow without relying on system back navigation
- Preserve generated results after interruption
- No plaintext sensitive tokens in result files

Key output:

- APK installability
- Configuration source
- Exported file list
- Result directory size
- Sensitive field redaction check

### 10. Comparison And Regression

Purpose: make reports useful for version comparison, not only single-run review.

Coverage:

- Same-device baseline versus SDK
- Same-device old SDK versus new SDK
- Same-SDK configuration comparison
- Same-scenario device tier comparison
- DB versus FileDataStore
- Compression on/off comparison
- `pageSize` and `syncSleepTime` comparison

Key output:

- Relative delta, such as CPU +12%, PSS +8 MB, upload duration +30%
- Threshold breach flag
- Regression risk level
- Recommended configuration or risk note

## Compatibility MVP

Initial compatibility cases:

- SDK base initialization: `FTSdk.install`
- Log initialization and custom log write
- RUM initialization plus View, Action, Resource, and Error writes
- Trace initialization and OkHttp trace header injection
- Session Replay module presence, version match, and enabled state
- Automatic Activity View tracking
- Automatic Fragment View tracking
- Basic WebView JS bridge capability
- TBS WebView / DC WebView dependency presence, recorded as `unsupported` when absent
- CPU, Memory, FPS, and Battery metric collection availability
- ANR, Crash, and UIBlock configuration availability, with destructive triggers skipped by default
- Main process and Service process initialization behavior
- FileDataStore and DB cache write capability

Recommended per-case result:

```json
{
  "run_id": "20260509-153000-abc123",
  "case_id": "compat.rum.action",
  "name": "RUM Action write",
  "status": "passed",
  "reason": "",
  "start_time_ms": 1778321400000,
  "duration_ms": 123,
  "details": {
    "generated": 1,
    "observed": 1
  }
}
```

`status` values:

- `passed`: capability is available and expected behavior was observed
- `failed`: capability should be supported but failed
- `unsupported`: current device, OS, or dependency environment does not support it
- `skipped`: disabled by this run's configuration or skipped as destructive

## Low-End Device Stress MVP

Initial stress scenarios:

- `baseline`: run only host test actions without SDK calls
- `sdk_light`: low-rate mixed Log + RUM + Resource writes
- `sdk_medium`: medium-rate mixed writes to observe cache and sync stability
- `sdk_heavy`: high-rate Log, Action, and Resource writes
- `offline_cache`: disable upload or use an invalid upload address to observe cache accumulation and discard
- `network_recovery`: recover upload after offline accumulation to observe catch-up behavior
- `storage_compare`: compare DB cache and FileDataStore
- `sync_tuning`: compare `pageSize`, `syncSleepTime`, and compression settings

Initial focus areas:

- Log: count, rate, enqueue latency, remaining cache, discard count
- RUM Action: count, enqueue latency, View relation
- RUM Resource: request count, success/failure, latency distribution, trace header
- RUM Error/UIBlock: low-frequency mixed pressure input

Recommended stress event:

```json
{
  "run_id": "20260509-153000-abc123",
  "scenario": "sdk_medium",
  "phase": "produce",
  "time_ms": 1778321401234,
  "metric": "log.generated",
  "value": 1000,
  "tags": {
    "rate_per_sec": "100",
    "thread_count": "2"
  }
}
```

## In-App Collection Boundary

Keep default in-app collection low-interference:

- Test start/end events
- Target and actual generated counts per scenario
- SDK API call exceptions
- SDK internal key logs
- Lightweight summary every 1 to 5 seconds
- Current cache count or file size when the SDK exposes it or it can be read cheaply

Do not collect CPU, memory, or FPS at high frequency in the app by default.
Precise resource results should come from external collection scripts.

## External ADB Collection

Use:

```text
tools/perf/
```

Initial scripts:

- `collect_android_metrics.sh`: collect `top`, `meminfo`, `gfxinfo`, and `logcat`
  by `run_id`
- `pull_perf_run.sh`: pull `/ft-perf/<run_id>/` from the device
- `generate_perf_report.py`: merge app structured logs and ADB samples into the
  final report

Useful external commands:

```bash
adb shell top -b -d 1 -p <pid>
adb shell dumpsys meminfo com.ft.perftest
adb shell dumpsys gfxinfo com.ft.perftest framestats
adb logcat
```

Use Perfetto or simpleperf only when deeper analysis is needed.

## Configuration Sources

The app should support configuration sources in this priority order:

1. ADB launch arguments
2. In-app configuration page
3. Scanned or imported JSON configuration
4. Local defaults

Required options:

- Dataway URL / client token, optional
- Datakit URL, optional
- RUM app ID, optional
- Enable Log, RUM, Trace, and Session Replay
- Enable FileDataStore
- Enable automatic sync
- `pageSize`
- `syncSleepTime`
- Log and Trace sampling rates
- Compression
- Stress scenario, duration, rate, and thread count
- Allow destructive tests such as Crash and ANR

Default configuration must not contain real secrets.

## UI Goals

Keep the first UI tool-oriented:

- Home screen shows device info, SDK versions, and current configuration summary
- One action to run all tests
- Separate actions for compatibility and stress tests
- Realtime status, current scenario, progress, and error count
- Summary after completion with result directory export or ZIP sharing
- Complete in-app navigation and flow control without relying on system virtual
  keys, physical back keys, or gesture back
- Clear back, close, home, or stop actions on every secondary page, detail page,
  running page, and result page
- In-app stop action during a running test, returning to the result page or home
- No deep page that can only be exited by system back

The UI should prioritize stability, clarity, and field testing over marketing polish.

## Interaction Requirements

The app must work in environments with no virtual navigation bar, no physical
back key, unavailable gesture back, or limited remote-control input. Treat it as
a self-contained tool:

- The home screen is the stable main entry for configuration, running tests,
  history, and export.
- Use in-app navigation components such as a top-bar back button, bottom
  navigation, tabs, or explicit text buttons.
- Do not make system Back the only exit path.
- The running page must always show current state, remaining progress, a stop
  button, and home/result navigation.
- The completion page must support summary viewing, detail viewing, rerun,
  export, and home navigation.
- The configuration page must provide save, cancel, and restore-default actions.
- Error pages must provide retry, export-current-log, and home actions.
- Long-running tests must not lose operation entry points after screen-on,
  foreground/background, or orientation changes.
- Automatic test startup must still expose visible abort and resume controls.

## MVP Acceptance Criteria

The first acceptable version includes:

- A new installable `:perf-test-app` module
- SDK initialization with configurable Log/RUM/Trace switches
- Full compatibility run with `compatibility.jsonl`
- At least `baseline`, `sdk_light`, and `sdk_medium` stress scenarios
- `run.json`, `stress.jsonl`, and `summary.json`
- ADB result pulling
- Offline stress testing without real tokens
- Safe behavior when upload configuration is empty or invalid, with cache/failure records
- Complete core flows through in-app buttons, without relying on system back or
  virtual navigation keys

## Non-Goals

The first version does not:

- Turn the existing sample `app` into a performance test tool
- Trigger Crash or ANR by default
- Upload real user data by default
- Collect high-frequency in-app CPU/FPS samples by default
- Require fully automatic reconciliation between report data and SDK backend data
- Introduce large third-party performance monitoring dependencies

## Suggested Next-Session Prompt

```text
Implement the :perf-test-app MVP in the current Android SDK repository based on docs/android/performance-test-app-target.md. Create a standalone application module and leave the existing sample app unchanged. For the first version, generate run.json, compatibility.jsonl, stress.jsonl, and summary.json, and implement the baseline/sdk_light/sdk_medium stress scenarios.
```
