# Android SDK Performance Tests

A native Java app for comparing Guance Android SDK configurations on one device.
Use it to observe Log, RUM, Trace and Session Replay costs under controlled load,
or to check SDK compatibility. App name: **FT Perf Test**; package: `com.ft.perftest`.

## Quick start

### 1. Prepare and install

You need an Android SDK, `adb`, a compatible JDK, Python 3 and one connected
device with USB debugging authorized or an existing emulator. Gradle resolves SDK
dependencies from Maven; no local SDK source checkout is needed. Run all commands
below from the repository root.
Check available memory/disk before building and reuse one target for the session.

```sh
adb devices -l
DEVICE_SERIAL='<device-serial>'
TARGET=device # Use simulator for an existing emulator.

(cd android/ft-perf-test-app && ./gradlew --no-daemon --max-workers=2 \
  '-Dorg.gradle.jvmargs=-Xmx1024m -XX:MaxMetaspaceSize=384m -Dfile.encoding=UTF-8' \
  :perf-test-app:assembleDebug)
adb -s "$DEVICE_SERIAL" install -r \
  android/ft-perf-test-app/.external-build/_perf-test-app/outputs/apk/debug/perf-test-app-debug.apk
```

Prepare and load the [shared runtime environment](../README.md#shared-runtime-environment)
with your test Dataway/Datakit connection and Android RUM app ID. Update the app
only when no test or pending uploader is active.

### 2. Run a first comparison

```sh
. ./.env.local
RUN_DIR="perf-results/android/${TARGET}-light-replay-$(date +%Y%m%d-%H%M%S)"

python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --preflight \
  --profile android/configs/native-usage-stress-sqlite.json

python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light \
  --repetitions 1 --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

Preflight checks readiness without starting a test. The comparison runs an
SDK-off baseline followed by the selected SDK configuration, both at 3 samples/s,
with 10 seconds warmup and 60 measured seconds. This profile enables Replay,
SQLite storage and compressed uploads. The runner supplies the controlled HTTP
fixture, waits for upload settlement, collects results and generates HTML.
One repetition checks the workflow; use at least three for repeated observations.

### 3. Read the result

Open `$RUN_DIR/compare/matrix_report.html`. The same directory contains
`matrix.json`; raw runs are under `runs/<launch_id>/run/`. Keep the entire batch.
Check workload achievement and evidence validity before interpreting resource
changes. Debug builds and retained SDK storage remain exploratory evidence.

For a Word view of the same comparison, install the optional dependencies in
[requirements-word.txt](../tools/perf/requirements-word.txt), then run:

```sh
python3 tools/perf/generate_word_report.py --matrix "$RUN_DIR/compare/matrix.json" \
  --output "$RUN_DIR/android-analysis.docx" --lang en \
  --acceptance-policy default --assessment-scope workload
```

## Run your own test

Copy a profile into ignored `android/configs/local/`, edit the desired settings
and pass it explicitly with `--profile`. CLI overrides take precedence; saved app
settings do not override automated runs. Change one dimension at a time and use
a new output directory for each comparison.

| What to investigate | Starting point |
| --- | --- |
| Lower-input reference versus sustained load | [native-usage-stress-sqlite.json](configs/native-usage-stress-sqlite.json): Light 3/s, Medium 50/s |
| Browsing with page changes, scrolling and images | [native-browsing.json](configs/native-browsing.json) |
| Replay's incremental cost | Add `--compare-replay`: baseline → Replay off → Replay on per tier and repetition |
| Sampling or module/storage combinations | `--mode matrix --suite core\|modules\|sampling\|storage`; inspect a `--plan-only` run first |
| Manual exploration | Open the app, configure the connection/workload, select Light/Medium and SDK on/off, then start; use History to export |

The performance profiles initialize the Log cache with a 20,000-record limit,
shared by Light/Medium and Replay-off/on cases. Use
`extensions.android.sdk_config.log_cache_limit_count` for an explicit profile
override. The host records the requested capacity and the value passed to the SDK.

For three matched rounds at both rates, reuse the installed app and environment:

```sh
RUN_DIR="perf-results/android/${TARGET}-both-replay-$(date +%Y%m%d-%H%M%S)"
python3 tools/perf/run.py --platform android --framework native \
  --target "$TARGET" --device "$DEVICE_SERIAL" --mode compare --tiers light medium \
  --repetitions 3 --profile android/configs/native-usage-stress-sqlite.json \
  --output "$RUN_DIR/compare"
```

This schedules 12 sequential cases. Adding `--compare-replay` produces 18 cases.
The SQLite profile uses two producers, 100% Log/Trace sampling and SDK debug
logging; these are synthetic workload samples, not uploaded events/s.

### Scripted browsing and mixed-input workloads

The browsing profile uses `native-browsing-v5`: 180 measured seconds, 60 seconds
warmup and three repetitions. Each measured minute has:

| Input | Light | Medium |
| --- | ---: | ---: |
| Steps / HTTP requests | 30 | 3,000 (50/s) |
| Prepared Logs | 23 | 3,000 |
| Actions / safe synthetic Errors | 13 / 0 | 2,970 / 30 |
| Page entries / scrolls | 3 / 8 | 3 / 8 |
| Ordinary 4 KiB responses / 16 KiB PNG images | 28 / 2 | 2,998 / 2 |

Baseline runs execute the same UI and HTTP inputs without SDK initialization.
Images have distinct decoded pixels. Use complete 60-second measured cycles and
warmup of 0 or 60 seconds; `--light-rate` is unsupported for this fixed script.
The shared runner supplies the fixture through ADB reverse. See the
[workload and fixture contract](../tools/perf/README.md) for manual fixture setup.

### Configuration matrices

Matrices support the legacy uniform workload, including the SQLite profile;
scripted browsing supports single/compare only. Suites vary module combinations,
Log/Trace sampling, or storage/upload settings. Android RUM/Replay sampling is
host-fixed. Inspect the generated profiles before execution; `--tiers`,
`--compare-replay` and fresh installation are unavailable in native matrix mode.
See the [shared CLI](../tools/perf/README.md#common-argument-contract).

## Collection technology

| Layer | Technology and observations |
| --- | --- |
| Test host | Java 8 source, Android platform views, Gradle; Guance SDKs from Maven and OkHttp workload requests |
| CPU and memory | `Process.getElapsedCpuTime`, `Debug.MemoryInfo`, heap counters and `/proc/self/status`; process CPU, PSS, RSS and heap usage |
| Frame timing | `Choreographer` callback intervals; callback FPS, P95/P99 and slow-interval ratio |
| Storage and process state | Read-only file sizes for SDK SQLite/FileDataStore and run outputs; `/proc` thread/FD counts |
| Network and delivery | UID `TrafficStats`, workload OkHttp metrics, SDK Diagnostics and queue probes |
| Orchestration and reports | Python shared runner + ADB; JSON/JSONL raw data and shared HTML/Word calculations |

### SDK transport traffic

App traffic is UID-scoped and may include other processes sharing that UID.
Workload HTTP body bytes, SDK upload body bytes and device-wide counters have
separate scopes; none substitutes for missing app traffic. Frame callbacks are
not presented frames or Replay recording FPS. SDK cache file sizes are occupancy,
not cumulative writes. See the [measurement contract](../docs/standards/performance-project-standard.md#5-result-and-measurement-contract).

## Support and further reading

Repeated physical-device SQLite comparisons have been verified for the documented
profiles. `single`, `compare`, supported matrices and compatibility checks use the
shared runner; standalone network and fresh-install automation are unsupported.
Crash/ANR triggers remain disabled in automated runs.

If uploads remain pending, preserve the app process and storage and follow
[upload recovery](../tools/perf/README.md#starting-after-unfinished-uploads).
Comparison checkpoint resume is unavailable; after recovery, start complete pairs
in a new batch. Empty queues do not prove backend ingestion.

- [Detailed operation guide](../docs/android/performance-test-app-operation-guide.md)
- [Test scope](../docs/android/performance-test-app-target.md)
- [Shared runner and report reference](../tools/perf/README.md)
- [SDK versions and build inputs](ft-perf-test-app/build.gradle)
- [Repository overview](../README.md)
