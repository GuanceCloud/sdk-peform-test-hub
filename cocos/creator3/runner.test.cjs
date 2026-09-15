const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const profileModule = require('./build/tests/PerfProfile.js');
const source = ts.transpileModule(fs.readFileSync('assets/scripts/PerfRun.ts', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019 },
}).outputText;

// In-memory runner tests. They never call Creator/native SDKs or create real runs.
function harness(verified = true) {
  let now = 0, createCount = 0, sdkStarts = 0, shutdowns = 0;
  const files = {}, timers = [], requests = [], resourceKeys = [];
  const sdk = {
    start() { sdkStarts++; }, shutdown() { shutdowns++; }, setReplayCamera() {},
    logger: { log() {} }, trace: { getHeaders() { return {}; } }, replay: { stop() {} },
    rum: { startView() {}, stopView() {}, addAction() {}, addError() {}, addResource() {}, stopResource() {},
      startResource(key) { resourceKeys.push(key); } },
  };
  class FakeXHR {
    status = 200;
    open() {} setRequestHeader() {} send() { requests.push(this); }
    abort() { this.status = 0; this.onabort(); }
  }
  const native = {
    host(action) {
      if (action === 'gate') return { status: verified ? 'verified' : 'pending', schema_version: 1, platform: 'ios',
        verifier: 'ft-perf-ios-gate-v1', evidence_digest: 'a'.repeat(64), run_ids: Array.from({ length: 12 }, (_, i) => String(i)) };
      return { cpu_process_ms: now / 10, cpu_core_count: 2, memory_phys_footprint_bytes: 1024 };
    },
    NativeRunStore: class {
      constructor(id) { this.runID = id; createCount++; }
      write(file, value) { files[file] = JSON.parse(JSON.stringify(value)); }
      append(file, row) { (files[file] ??= []).push(JSON.parse(JSON.stringify(row))); }
    },
  };
  const exports = {};
  vm.runInNewContext(source, { exports, require(name) {
    if (name === 'cc') return { game: { frameRate: 60 }, sys: { os: 'iOS', OS: { IOS: 'iOS' } } };
    if (name === './NativeHost') return native;
    if (name === './PerfProfile') return profileModule;
    if (name.includes('cocos-session-replay')) return { withSessionReplay: () => sdk };
    if (name.includes('cocos-sdk')) return { guanceSdk: sdk };
    throw new Error(name);
  }, performance: { now: () => now }, XMLHttpRequest: FakeXHR, Promise,
  setTimeout(callback) { const timer = { callback }; timers.push(timer); return timer; },
  clearTimeout(timer) { timer.cancelled = true; } });
  const runner = new exports.PerfRun(() => {});
  const profile = JSON.parse(fs.readFileSync('../configs/standalone-default.json', 'utf8'));
  profile.workload.warmup_seconds = 1;
  const start = (scenario, baselineRate, replayEnabled = scenario !== 'baseline') => runner.start(profile, scenario, {}, {}, {
    datakitUrl: 'http://fixture.invalid/', rumAppId: 'private-test', httpUrl: 'http://fixture.invalid/workload', httpWorkloadId: 'unit-test',
  }, replayEnabled, baselineRate);
  return { runner, profile, start, files, requests, resourceKeys, timers, at: value => { now = value; },
    counts: () => ({ createCount, sdkStarts, shutdowns }) };
}
const settle = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };

test('pending iOS acceptance blocks SDK initialization and artifact creation', () => {
  const h = harness(false); assert.throws(() => h.start('sdk_light'), /acceptance is pending/);
  assert.deepEqual(h.counts(), { createCount: 0, sdkStarts: 0, shutdowns: 0 });
});
test('warmup HTTP sample finishes before measurement; resource keys remain unique', async () => {
  const h = harness(); h.start('sdk_light'); h.at(1100); h.runner.update(.016);
  assert.equal(h.files['stress.jsonl'], undefined);
  h.requests[0].onload(); await settle();
  const start = h.files['stress.jsonl'].find(row => row.phase === 'start');
  assert.equal(start.value, 0); assert.equal(start.http_success_count, 0);
  h.at(1200); h.timers.shift().callback(); h.requests[1].onload(); await settle();
  assert.equal(new Set(h.resourceKeys).size, 2);
  h.runner.stop('completed'); await settle();
  const complete = h.files['stress.jsonl'].find(row => row.phase === 'complete');
  assert.equal(complete.value, 1); assert.equal(complete.http_success_count, 1);
});
test('baseline never initializes SDK; stopping aborts HTTP and finalizes after drain', async () => {
  const h = harness(); h.start('baseline'); h.runner.stop(); await settle();
  assert.equal(h.requests[0].status, 0);
  assert.equal(h.files['summary.json'].status, 'running');
  h.timers.find(timer => !timer.cancelled).callback();
  assert.equal(h.files['summary.json'].status, 'stopped');
  assert.equal(h.counts().sdkStarts, 0); assert.equal(h.counts().shutdowns, 0);
});
test('private connection values never enter run metadata', () => {
  const h = harness(); h.start('sdk_light');
  const json = JSON.stringify(h.files['run.json']);
  assert.equal(json.includes('private-test'), false); assert.equal(json.includes('fixture.invalid'), false);
});
test('medium baseline matches SDK medium workload without initializing SDK', () => {
  const baseline = harness(); baseline.start('baseline', 80);
  const enabled = harness(); enabled.start('sdk_medium');
  assert.equal(baseline.files['run.json'].config.rate_per_second, 80);
  assert.equal(baseline.files['run.json'].config.rate_per_second, enabled.files['run.json'].config.rate_per_second);
  assert.equal(baseline.files['run.json'].requested_config.replay_enabled, false);
  assert.equal(baseline.counts().sdkStarts, 0);
});
test('invalid baseline rate or conflicting planned execution creates no artifacts', () => {
  const h = harness(); assert.throws(() => h.start('baseline', 0), /Baseline rate/);
  h.profile.execution = { scenario: 'sdk_medium', replay_enabled: true, baseline_rate_per_second: 80,
    matrix_case_id: 'medium-1', baseline_case_id: 'medium-1-baseline' };
  assert.throws(() => h.start('sdk_light'), /Execution controls/);
  assert.deepEqual(h.counts(), { createCount: 0, sdkStarts: 0, shutdowns: 0 });
  h.start('sdk_medium');
  assert.equal(h.files['run.json'].matrix_case_id, 'medium-1');
  assert.equal(h.files['run.json'].baseline_case_id, 'medium-1-baseline');
  assert.equal(h.files['run.json'].ios_gate_evidence_digest, 'a'.repeat(64));
});
test('planned native platform must match before creating a run', () => {
  const h = harness();
  h.profile.execution = { scenario: 'sdk_light', replay_enabled: true, baseline_rate_per_second: 20, native_platform: 'android' };
  assert.throws(() => h.start('sdk_light'), /another native platform/);
  assert.equal(h.counts().sdkStarts, 0); assert.equal(h.counts().createCount, 0);
});
