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
function harness(imported) {
  const nodes = [], starts = [];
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
    if (name === './PerfRun') return { PerfRun: class { running = false; start(...args) { starts.push(args); } stop() {} } };
    if (name === './PerfScene') return { PerfScene: class { root = new Node('scene'); apply() { return {}; } } };
    if (name === './NativeHost') return { host(action) {
      if (action === 'load_case') return imported === undefined ? { available: false } : { available: true, profile: imported };
      return {};
    } };
    throw new Error(name);
  } });
  const controller = new exports.PerfController(); controller.node = { scene: new Node('root') }; controller.onLoad();
  const click = name => { const node = nodes.find(node => node.name === name); assert.ok(node, name); node.handlers.touch(); };
  return { controller, starts, click, labels: () => controller.configLabels.map(label => label.string),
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
