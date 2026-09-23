const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const source = ts.transpileModule(fs.readFileSync('assets/scripts/PerfController.ts', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019, experimentalDecorators: true },
}).outputText;
const original = JSON.parse(fs.readFileSync('../configs/standalone-default.json', 'utf8'));

// UI state tests use fake scene/native adapters. They never start Cocos or SDKs.
function harness(imported, launchOptions = {}, runnerOptions = {}) {
  const nodes = [], starts = [], delayed = []; let finish;
  class Transform { setContentSize() {} }
  class Label { static Overflow = { SHRINK: 1 }; }
  class Camera { static ProjectionType = { ORTHO: 1 }; }
  class Canvas {}
  class EditBox { static InputFlag = { PASSWORD: 1 }; static InputMode = { SINGLE_LINE: 1 }; }
  class Node {
    static EventType = { TOUCH_END: 'touch' };
    components = new Map(); handlers = {};
    constructor(name) { this.name = name; nodes.push(this); }
    addChild() {} setPosition() {}
    addComponent(Type) { const component = new Type(); component.node = this; this.components.set(Type, component); return component; }
    getComponent(Type) { return this.components.get(Type); }
    on(name, action) { this.handlers[name] = action; }
  }
  const cc = { _decorator: { ccclass: () => value => value }, Camera, Canvas, Color: class {}, Component: class {},
    EditBox, Game: { EVENT_HIDE: 'hide' }, game: { on() {}, off() {} }, JsonAsset: class {}, Label,
    Layers: { Enum: { UI_2D: 1 } }, Node, resources: { load(name, Type, callback) { callback(null, { json: original }); } },
    sys: { os: 'iOS', OS: { IOS: 'iOS', ANDROID: 'Android' } }, UITransform: Transform,
    view: { setDesignResolutionSize() {} }, ResolutionPolicy: { SHOW_ALL: 1 } };
  const exports = {};
  vm.runInNewContext(source, { exports, require(name) {
    if (name === 'cc') return cc;
    if (name === './PerfProfile') return require('./build/tests/PerfProfile.js');
    if (name === './PerfRun') return { PerfRun: class {
      running = false; hasStartedSDK = false;
      constructor(notify, completed) { finish = completed; }
      start(...args) {
        if (runnerOptions.startError) throw new Error(runnerOptions.startError);
        starts.push(args); this.running = true; if (args[1] !== 'baseline') this.hasStartedSDK = true;
      }
      stop() { this.running = false; }
    } };
    if (name === './PerfScene') return { PerfScene: class { root = new Node('scene'); apply() { return {}; } } };
    if (name === './NativeHost') return { host(action) {
      if (action === 'load_case') return imported === undefined ? { available: false } : { available: true, profile: imported };
      if (action === 'launch_options') return launchOptions;
      return {};
    } };
    throw new Error(name);
  }, setTimeout(callback) {
    if (runnerOptions.deferTimers) { delayed.push(callback); return delayed.length; }
    callback(); return 1;
  }, clearTimeout(identifier) { delayed[identifier - 1] = undefined; } });
  const controller = new exports.PerfController(); controller.node = { scene: new Node('root') }; controller.onLoad();
  const click = name => { const node = nodes.find(node => node.name === name); assert.ok(node, name); node.handlers.touch(); };
  return { controller, starts, click, labels: () => controller.configLabels.map(label => label.string),
    complete(status = 'completed') { controller.runner.running = false; finish(status, `run-${starts.length}`); },
    fireTimer() { const callback = delayed.shift(); assert.ok(callback); callback(); },
    setImported(value) { imported = value; } };
}
function planned() {
  const p = structuredClone(original); p.engine.target_fps = 30; p.engine.quality = 'low';
  p.execution = { scenario: 'baseline', replay_enabled: false, baseline_rate_per_second: 80,
    matrix_case_id: 'ios-medium-baseline', native_platform: 'ios' };
  return p;
}
test('import applies execution and displays actual config without starting a run', () => {
  const h = harness(planned());
  assert.equal(h.starts.length, 0);
  assert.deepEqual(Array.from(h.labels()).slice(0, 4), ['baseline · 80/s', 'Replay: off (baseline)', 'Game FPS: 30', 'Game quality: low']);
  h.click('Start');
  assert.equal(h.starts[0][1], 'baseline'); assert.equal(h.starts[0][5], false); assert.equal(h.starts[0][6], 80);
});
test('manual changes clear planned identity and preserve independent Replay settings', () => {
  const h = harness(planned()); const replay = JSON.stringify(h.controller.profile.sdk_config.replay);
  h.click('Game FPS: 60');
  assert.equal(h.controller.profile.execution, undefined);
  assert.equal(h.controller.profile.engine.target_fps, 60);
  assert.equal(JSON.stringify(h.controller.profile.sdk_config.replay), replay);
  assert.match(h.controller.status.string, /identity cleared/);
});
test('invalid or missing explicit import prevents reuse of previous profile', () => {
  const h = harness(planned()); h.setImported({ invalid: true }); h.click('Import next case'); h.click('Start');
  assert.equal(h.starts.length, 0); assert.equal(h.controller.profile, undefined);
  h.setImported(undefined); h.click('Import next case'); assert.match(h.controller.status.string, /Copy a profile/);
});
test('wrong-platform import is rejected and absent startup file uses bundled defaults', () => {
  const wrong = planned(); wrong.execution.native_platform = 'android';
  const h = harness(wrong); h.click('Start'); assert.equal(h.starts.length, 0);
  const defaults = harness(); assert.equal(defaults.controller.profile.engine.target_fps, 60); assert.equal(defaults.starts.length, 0);
});

test('full mode runs both baselines before SDK and covers Replay off and on', () => {
  const profile = structuredClone(original); profile.workload.repetitions = 1; profile.workload.cooldown_seconds = 0;
  const h = harness(profile);
  h.controller.datakit.string = 'https://datakit.test'; h.controller.rum.string = 'rum-id';
  h.click('Mode: single'); h.click('Start');
  for (let index = 0; index < 5; index++) h.complete();
  assert.deepEqual(h.starts.map(args => [args[1], args[5], args[6]]), [
    ['baseline', false, profile.workload.light_rate_per_second],
    ['baseline', false, profile.workload.medium_rate_per_second],
    ['sdk_light', false, profile.workload.light_rate_per_second],
    ['sdk_light', true, profile.workload.light_rate_per_second],
    ['sdk_medium', false, profile.workload.medium_rate_per_second],
    ['sdk_medium', true, profile.workload.medium_rate_per_second],
  ]);
  assert.equal(h.starts[2][7].baselineRunId, 'run-1');
  assert.equal(h.starts[3][7].baselineRunId, 'run-1');
  assert.equal(h.starts[3][7].replayControlRunId, 'run-3');
  assert.equal(h.starts[4][7].baselineRunId, 'run-2');
  assert.equal(h.starts[5][7].baselineRunId, 'run-2');
  assert.equal(h.starts[5][7].replayControlRunId, 'run-5');
  h.complete();
  assert.match(h.controller.status.string, /Full comparison completed · 6\/6/);
});

test('native full autostart applies private launch fields without user interaction', () => {
  const profile = structuredClone(original); profile.workload.repetitions = 1;
  const launchID = '12345678-1234-1234-1234-123456789abc';
  const h = harness(profile, { auto_run: true, mode: 'full', datakit_url: 'https://datakit.test',
    rum_app_id: 'rum-id', http_url: 'https://fixture.test', http_workload_id: 'fixture-v1', launch_id: launchID });
  assert.equal(h.starts.length, 1);
  assert.equal(h.starts[0][1], 'baseline');
  assert.equal(h.controller.datakit.string, 'https://datakit.test');
  assert.equal(h.controller.rum.string, 'rum-id');
  assert.equal(h.controller.http.string, 'https://fixture.test');
  assert.equal(h.starts[0][8], launchID);
  for (let index = 0; index < 6; index++) h.complete();
  assert.match(h.controller.status.string, /Full comparison completed · 6\/6/);
});

test('native single autostart applies scenario Replay and baseline rate options', () => {
  const profile = structuredClone(original); delete profile.execution;
  const h = harness(profile, { auto_run: true, mode: 'single', scenario: 'sdk_medium',
    replay_enabled: false, baseline_rate: 75, datakit_url: 'https://datakit.test', rum_app_id: 'rum-id' });
  assert.equal(h.starts.length, 1);
  assert.equal(h.starts[0][1], 'sdk_medium');
  assert.equal(h.starts[0][5], false);
  assert.equal(h.starts[0][6], 75);
  h.complete(); h.click('Start');
  assert.equal(h.starts[1][8], undefined);
});

test('full mode honors cooldown and exits cleanly when a case cannot start', () => {
  const profile = structuredClone(original); profile.workload.repetitions = 1;
  const launch = { datakit_url: 'https://datakit.test', rum_app_id: 'rum-id' };
  const cooldown = harness(profile, launch, { deferTimers: true });
  cooldown.click('Mode: single'); cooldown.click('Start'); cooldown.complete();
  assert.equal(cooldown.starts.length, 1); assert.match(cooldown.controller.status.string, /cooldown/);
  cooldown.fireTimer(); assert.equal(cooldown.starts.length, 2);

  const failed = harness(profile, launch, { startError: 'synthetic gate failure' });
  failed.click('Mode: single'); failed.click('Start');
  assert.equal(failed.starts.length, 0);
  assert.equal(failed.controller.fullActive, false);
  assert.match(failed.controller.status.string, /Full comparison failed.*synthetic gate failure/);
});

test('stopping full mode cancels every remaining case', () => {
  const profile = structuredClone(original); profile.workload.repetitions = 1;
  const h = harness(profile, { datakit_url: 'https://datakit.test', rum_app_id: 'rum-id' });
  h.click('Mode: single'); h.click('Start'); h.click('Stop'); h.complete();
  assert.equal(h.controller.fullActive, false);
  assert.equal(h.starts.length, 1);
  assert.match(h.controller.status.string, /Full comparison stopped/);
});
