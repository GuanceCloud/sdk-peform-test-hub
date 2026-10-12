// Deterministic engine-thread clock; executes the production runner/scheduler.
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
function harness(verified = true, options = {}) {
  const ts = options.typescript || require('typescript');
  const project = options.projectRoot || __dirname;
  const scripts = options.scriptsDirectory || path.join(project, 'assets/scripts');
  const profileModule = require(path.join(project, 'build/tests/PerfProfile.js'));
  let now = 0, createCount = 0, sdkStarts = 0, shutdowns = 0;
  const files = {}, timers = [], requests = [], resourceKeys = [], callbacks = [], completions = [];
  const schedule = (callback, delay = 0) => { const timer = { callback, at: now + delay }; timers.push(timer); return timer; };
  const sdk = {
    start() { sdkStarts++; }, shutdown() { shutdowns++; }, setReplayCamera() {},
    logger: { log() { if (options.sdkThrow) throw Error('synthetic'); now += options.syncDelay ?? 0; } },
    trace: { getHeaders() { return {}; } }, replay: { stop() {} },
    rum: { startView() {}, stopView() {}, addAction() {}, addError() {}, addResource() {}, stopResource() {},
      startResource(key) { resourceKeys.push(key); } },
  };
  class FakeXHR {
    status = 200; responseText = options.responseText ?? 'x'.repeat(4096);
    open(method,url) { this.method=method;this.url=url; if (options.openThrow) throw Error('synthetic open'); }
    setRequestHeader() {}
    send() {
      requests.push(this);
      if (options.sendThrow) throw Error('synthetic send');
      if (options.httpDelay !== undefined) schedule(() => { if (!this.aborted) { this.status = options.httpStatus ?? 200; this.onload(); } }, options.httpDelay);
    }
    abort() { this.aborted = true; this.status = 0; this.onabort(); }
  }
  let monitorState = 'active', uploadCompletion;
  const native = {
    host(action, payload) {
      if (action === 'monitoring_start') { monitorState = options.monitorFailure ? 'failed' : 'active'; return { state: monitorState }; }
      if (action === 'monitoring_drain') {
        uploadCompletion = { version: 3, policy: 'preserved_storage_queue_drain_v1', run_id: payload.run_id,
          status: runner.scenario === 'baseline' ? 'not_required' : options.pendingQueue ? 'timeout' : 'queue_empty',
          next_round_blocked: !!options.pendingQueue, consecutive_empty_samples: 3 };
        return { state: 'draining' };
      }
      if (action === 'monitoring_finish') { monitorState = 'finished'; return { state: monitorState }; }
      if (action === 'monitoring_status') return { state: monitorState, upload_completion: uploadCompletion,
        snapshot: { elapsed_realtime_ms: now, summary: { schema_version: 1, session_id: 'fixture', counters: {} } } };
      if (action === 'gate') return { status: verified ? 'verified' : 'pending', schema_version: 1, platform: 'ios',
        verifier: 'ft-perf-ios-gate-v1', evidence_digest: 'a'.repeat(64), run_ids: Array.from({ length: 12 }, (_, i) => String(i)) };
      return { cpu_process_ms: now / 10, cpu_core_count: 2, memory_phys_footprint_bytes: 1024 };
    },
    NativeRunStore: class {
      constructor(id) {
        this.runID = id; this.cacheIsolation = 'preserved';
        this.firstRunInHostStorage = !options.hostStorageUsed && createCount === 0; createCount++;
      }
      write(file, value) { files[file] = JSON.parse(JSON.stringify(value)); }
      append(file, row) { (files[file] ??= []).push(JSON.parse(JSON.stringify(row))); }
    },
  };
  const modules = {};
  const context = vm.createContext({ performance: { now: () => now }, XMLHttpRequest: FakeXHR, Promise,
    setTimeout: schedule, clearTimeout(timer) { timer.cancelled = true; }, require(name) {
      if (name === 'cc' || name === '../Creator2Engine') return { game: { frameRate: 60 }, sys: { os: 'iOS', OS: { IOS: 'iOS' } } };
      if (name === './NativeHost') return native;
      if (name === './PerfProfile') return profileModule;
      if (name === './GameWorkload') return require(path.join(project, 'build/tests/GameWorkload.js'));
      if (name === './LoadScheduler') return modules.scheduler;
      if (name.includes('cocos-session-replay')) return { withSessionReplay: () => sdk };
      if (name.includes('cocos-sdk')) return { guanceSdk: sdk };
      throw new Error(name);
    } });
  for (const [name, file] of [['scheduler', 'LoadScheduler'], ['runner', 'PerfRun']]) {
    context.exports = {};
    vm.runInContext(ts.transpileModule(fs.readFileSync(path.join(scripts, `${file}.ts`), 'utf8'), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019 },
    }).outputText, context);
    modules[name] = context.exports;
  }
  const runner = new modules.runner.PerfRun(message => callbacks.push(message),
    (status, runID) => completions.push({ status, runID }));
  const profile = JSON.parse(fs.readFileSync(options.profilePath || path.join(__dirname, '../../tools/perf/fixtures/cocos-legacy-profile.json'), 'utf8'));
  if (options.creatorVersion) profile.creator_version = options.creatorVersion;
  profile.workload.warmup_seconds = 1;
  const start = (scenario, baselineRate, replayEnabled = scenario !== 'baseline', links = {}) => runner.start(profile, scenario, {}, options.effectiveEngine ?? {}, {
    datakitUrl: 'http://fixture.invalid/', rumAppId: 'private-test', httpUrl: 'http://fixture.invalid/workload', httpWorkloadId: 'unit-test',
  }, replayEnabled, baselineRate, links);
  async function advance(target) {
    await settle();
    for (let iterations = 0; ; iterations++) {
      if (iterations > 100000) throw Error('Unbounded scheduler');
      const timer = timers.filter(t => !t.cancelled && !t.fired && t.at <= target).sort((a,b) => a.at-b.at)[0];
      if (!timer) break;
      now = Math.max(now, timer.at); timer.fired = true; timer.callback(); await settle();
    }
    now = Math.max(now, target); await settle();
  }
  return { runner, profile, start, files, requests, resourceKeys, timers, callbacks, completions, context, advance,
    at: value => { now = value; }, now: () => now, counts: () => ({ createCount, sdkStarts, shutdowns }) };
}
module.exports = { harness, settle };
