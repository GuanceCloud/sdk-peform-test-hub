const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const source = ts.transpileModule(fs.readFileSync('assets/scripts/PerfController.ts', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019, experimentalDecorators: true },
}).outputText;
const original = JSON.parse(fs.readFileSync('../../tools/perf/fixtures/cocos-legacy-profile.json', 'utf8'));

// UI state tests use fake scene/native adapters. They never start Cocos or SDKs.
function harness(imported, launchOptions = {}, runnerOptions = {}) {
  const nodes = [], starts = [], delayed = [], sceneLoads = []; let finish;
  class Transform { setContentSize(width, height) { this.size = [width, height]; } }
  class Graphics { roundRect() {} fill() {} }
  class Label { static Overflow = { SHRINK: 1 }; static HorizontalAlign = {CENTER:1,LEFT:0}; static VerticalAlign = {CENTER:1}; }
  class Camera { static ProjectionType = { ORTHO: 1 }; static ClearFlag = {SOLID_COLOR:7}; }
  class Canvas {}
  class EditBox { static InputFlag = { PASSWORD: 1 }; static InputMode = { SINGLE_LINE: 1 }; }
  class Node {
    static EventType = { TOUCH_END: 'touch' };
    components = new Map(); handlers = {};
    constructor(name) { this.name = name; nodes.push(this); }
    addChild(node) { node.parent=this; } removeFromParent() { this.parent=null; } setPosition(...at) { this.at = at; } setScale(...scale) { this.scale = scale; }
    addComponent(Type) { const component = new Type(); component.node = this; this.components.set(Type, component); return component; }
    getComponent(Type) { return this.components.get(Type); }
    on(name, action) { this.handlers[name] = action; }
  }
  const cc = { _decorator: { ccclass: () => value => value }, Camera, Canvas, Color: class {}, Component: class {},
    director: { loadScene(name, callback) {
      sceneLoads.push(name);
      if (runnerOptions.sceneLoadFailure) { callback(new Error('scene load failed')); return false; }
      return true;
    } },
    Graphics, EditBox, Game: { EVENT_HIDE: 'hide' }, game: { on() {}, off() {} }, JsonAsset: class {}, Label,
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
  const controller = new exports.PerfController(); controller.node = { scene: new Node(runnerOptions.sceneName ?? 'root') }; controller.onLoad();
  const click = name => { const node = nodes.find(node => node.name === name); assert.ok(node, name); node.handlers.touch(); };
  return { controller, starts, click, sceneLoads, nodes, labels: () => controller.configLabels.map(label => label.string),
    enterLoadedScene() { controller.onDestroy(); const next = new exports.PerfController(); next.node = { scene: new Node(sceneLoads.at(-1)) }; next.onLoad(); return next; },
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

test('legacy full autostart is rejected before any case can consume the process', () => {
  const h = harness(planned(), { auto_run: true, mode: 'full' });
  assert.equal(h.starts.length, 0);
  assert.match(h.controller.status.string, /host --mode compare/);
  assert.equal(h.controller.profile.execution.matrix_case_id, 'ios-medium-baseline');
});

test('native single autostart applies private inputs and permits only one case per process', () => {
  const profile = structuredClone(original); delete profile.execution;
  const launchID = '12345678-1234-1234-1234-123456789abc';
  const h = harness(profile, { auto_run: true, mode: 'single', scenario: 'sdk_medium',
    replay_enabled: false, baseline_rate: 75, datakit_url: 'https://datakit.test', rum_app_id: 'rum-id',
    http_url: 'https://fixture.test', http_workload_id: 'fixture-v1', launch_id: launchID });
  assert.equal(h.starts.length, 1);
  assert.equal(h.starts[0][1], 'sdk_medium');
  assert.equal(h.starts[0][5], false);
  assert.equal(h.starts[0][6], 75);
  assert.equal(h.starts[0][8], launchID);
  assert.equal(h.controller.datakit.string, 'https://datakit.test');
  assert.equal(h.controller.http.string, 'https://fixture.test');
  h.complete(); h.click('Start');
  assert.equal(h.starts.length, 1);
  assert.equal(h.controller.hostLaunchID, undefined);
  assert.match(h.controller.status.string, /Restart the process/);
});

test('a staged host case retains comparison identities and run links during autostart', () => {
  const profile = planned();
  profile.execution = { scenario: 'sdk_medium', replay_enabled: true, baseline_rate_per_second: 80,
    matrix_case_id: 'ios-medium-replay', native_platform: 'ios', baseline_case_id: 'ios-medium-baseline',
    baseline_run_id: 'baseline-run', replay_control_run_id: 'no-replay-run' };
  const h = harness(profile, { auto_run: true, mode: 'single', scenario: 'sdk_medium', replay_enabled: true, baseline_rate: 80 });
  assert.equal(h.starts[0][0].execution.matrix_case_id, 'ios-medium-replay');
  assert.equal(h.starts[0][7].baselineRunId, 'baseline-run');
  assert.equal(h.starts[0][7].replayControlRunId, 'no-replay-run');
});

test('common settings apply native units and convert integer sampling percent exactly once', () => {
  const h = harness(planned()); h.click('Common settings');
  const values = { duration_seconds: '120', warmup_seconds: '0', cooldown_seconds: '20', repetitions: '2',
    light_rate_per_second: '25', medium_rate_per_second: '100', sample_interval_ms: '2000',
    log_sample_percent: '25', trace_sample_percent: '0' };
  for (const [key, value] of Object.entries(values)) h.controller.commonFields[key].string = value;
  h.click('Apply settings');
  const profile = h.controller.profile;
  assert.equal(profile.workload.duration_seconds, 120); assert.equal(profile.workload.warmup_seconds, 0);
  assert.equal(profile.workload.cooldown_seconds, 20); assert.equal(profile.workload.repetitions, 2);
  assert.equal(profile.workload.light_rate_per_second, 25); assert.equal(profile.workload.medium_rate_per_second, 100);
  assert.equal(profile.measurement.sample_interval_ms, 2000);
  assert.equal(profile.sdk_config.logger.sampleRate, .25); assert.equal(profile.sdk_config.trace.sampleRate, 0);
  assert.equal(profile.execution, undefined);
  assert.equal(h.controller.baselineRate, 100);
  assert.equal(h.controller.settingsPanel.active, false);
  h.click('Common settings');
  assert.equal(h.controller.commonFields.log_sample_percent.string, '25');
  h.controller.commonFields.log_sample_percent.string = '100'; h.click('Apply settings');
  assert.equal(h.controller.profile.sdk_config.logger.sampleRate, 1);
});

test('invalid common settings are rejected atomically without modifying the selected profile', () => {
  const h = harness(planned()); const original = JSON.stringify(h.controller.profile);
  h.click('Common settings');
  h.controller.commonFields.duration_seconds.string = '120';
  h.controller.commonFields.sample_interval_ms.string = '999'; h.click('Apply settings');
  assert.match(h.controller.status.string, /sample_interval_ms/);
  assert.equal(JSON.stringify(h.controller.profile), original);
  assert.equal(h.controller.settingsPanel.active, true);
  h.controller.commonFields.sample_interval_ms.string = '1000';
  h.controller.commonFields.trace_sample_percent.string = '101'; h.click('Apply settings');
  assert.match(h.controller.status.string, /trace_sample_percent/);
  assert.equal(JSON.stringify(h.controller.profile), original);
  h.controller.commonFields.trace_sample_percent.string = '0.25'; h.click('Apply settings');
  assert.match(h.controller.status.string, /requires an integer/);
});

test('cancelled or unchanged common settings preserve imported case identity', () => {
  const h = harness(planned()); const original = JSON.stringify(h.controller.profile);
  h.click('Common settings'); h.controller.commonFields.duration_seconds.string = '999'; h.click('Cancel settings');
  assert.equal(JSON.stringify(h.controller.profile), original);
  h.click('Common settings'); h.click('Apply settings');
  assert.equal(JSON.stringify(h.controller.profile), original);
  assert.match(h.controller.status.string, /unchanged/);
});

test('active workload prevents editing common settings and stopping schedules no next case', () => {
  const h = harness(planned()); h.click('Start'); h.click('Common settings');
  assert.equal(h.controller.settingsPanel.active, false);
  h.click('Stop'); h.complete('stopped');
  assert.equal(h.starts.length, 1);
  assert.match(h.controller.status.string, /restart the process/);
});

test('recorder startup detaches inactive settings and connection inputs from scene traversal',()=>{
 const h=harness();h.click('Start');
 assert.equal(h.controller.settingsPanel.parent,null);
 for(const name of ['datakit','rum','http','workloadID'])assert.equal(h.controller[name].node.parent,null);
 assert.equal(h.controller.detachedInputs.length,5);
 h.complete();assert.equal(h.controller.detachedInputs.length,0);
 for(const name of ['datakit','rum','http','workloadID'])assert.ok(h.controller[name].node.parent);
});

test('failed startup restores detached inputs without starting a recorder',()=>{
 const h=harness(undefined,{}, {startError:'startup failed'});h.click('Start');
 assert.equal(h.controller.detachedInputs.length,0);
 assert.ok(h.controller.settingsPanel.parent);assert.ok(h.controller.datakit.node.parent);
});

test('connection tab hides the preview and common settings return to the selected tab',()=>{
 const h=harness(); assert.equal(h.controller.testPanel.active,true); assert.equal(h.controller.connectionPanel.active,false);
 h.click('Connection'); assert.equal(h.controller.testPanel.active,false); assert.equal(h.controller.scene.root.active,false);
 assert.equal(h.controller.connectionPanel.active,true);
 h.click('Common settings'); h.click('Cancel settings'); assert.equal(h.controller.connectionPanel.active,true);
 h.click('Test settings'); assert.equal(h.controller.scene.root.active,true); assert.equal(h.controller.connectionPanel.active,false);
});

test('scripted UI shows the business budget and preserves its scene when cycling is rejected',()=>{
 const p=JSON.parse(fs.readFileSync('../configs/gameplay-scripted-creator3.json','utf8'));
 const h=harness(p); assert.equal(h.labels()[0],'baseline · 30 steps/min');
 h.click('Scene: switch gameplay / moving / static'); assert.equal(h.controller.profile.engine.scene,'gameplay_2d');
 assert.match(h.controller.status.string,/Scripted gameplay/);
 h.click('Common settings'); assert.equal(h.controller.commonFields.light_rate_per_second.enabled,false);
 h.controller.commonFields.duration_seconds.string='61'; h.click('Apply settings');
 assert.equal(h.controller.profile.workload.duration_seconds,180); assert.match(h.controller.status.string,/60-second/);
});

test('configuration controls and connection fields fit without overlapping neighboring rows',()=>{
 const h=harness();
 const labels=h.controller.configLabels;
 for(let i=0;i<labels.length;i++) for(let j=i+1;j<labels.length;j++) {
   const a=labels[i].node,b=labels[j].node;
   assert.ok(Math.abs(a.at[0]-b.at[0])>=430 || Math.abs(a.at[1]-b.at[1])>=56);
 }
 const preview=h.controller.scene.root;
 assert.deepEqual(preview.scale,[.36,.36,1]); assert.deepEqual(preview.at,[0,-90]);
 const card=h.nodes.find(n=>n.name==='Configuration card');
 const size=[...card.components.values()].find(v=>v.size).size;
 assert.ok(card.at[1]+size[1]/2 < 435-22/2, 'card must not obscure tab captions');
 assert.ok(preview.at[1]+700*preview.scale[1]/2 < 52-12, 'preview must not obscure its caption');
});

test('gameplay autostart loads a separate scene before initializing the run and preserves case links',()=>{
 const profile=planned();profile.engine.scene='gameplay_2d';
 profile.execution={scenario:'sdk_light',replay_enabled:true,baseline_rate_per_second:20,native_platform:'ios',
  matrix_case_id:'game-replay',baseline_run_id:'game-baseline',replay_control_run_id:'game-off'};
 const h=harness(profile,{auto_run:true,mode:'single',scenario:'sdk_light',replay_enabled:true,baseline_rate:20,
  dataway_url:'https://private.test',client_token:'private-token',rum_app_id:'private-rum',http_url:'https://fixture.test'});
 assert.deepEqual(h.sceneLoads,['Gameplay']);assert.equal(h.starts.length,0);
 const next=h.enterLoadedScene();assert.equal(h.starts.length,1);assert.equal(next.gameScene,true);
 assert.equal(h.starts[0][0].execution.matrix_case_id,'game-replay');assert.equal(h.starts[0][7].baselineRunId,'game-baseline');
 assert.equal(h.starts[0][4].clientToken,'private-token');assert.equal(next.settingsPanel.active,false);
 assert.throws(()=>next.returnToSettings(),/Restart the process/);assert.equal(h.sceneLoads.length,1); // no scene escape after SDK initialization
});

test('opening the independent game is SDK-off preview and clears only a changed workload identity',()=>{
 const h=harness(planned());h.click('Open game');assert.deepEqual(h.sceneLoads,['Gameplay']);assert.equal(h.starts.length,0);
 const game=h.enterLoadedScene();assert.equal(game.profile.engine.scene,'gameplay_2d');assert.equal(game.profile.execution,undefined);
 assert.equal(game.gameScene,true);assert.equal(h.starts.length,0);game.returnToSettings();assert.deepEqual(h.sceneLoads,['Gameplay','Performance']);
});

test('failed scene load can be retried without consuming a run or leaking the handoff',()=>{
 const p=structuredClone(original);p.engine.scene='gameplay_2d';const h=harness(p,{}, {sceneLoadFailure:true});
 h.click('Start');assert.equal(h.starts.length,0);assert.equal(h.controller.loadingScene,false);
 h.click('Start');assert.equal(h.sceneLoads.length,2);assert.equal(h.controller.processUsed,false);
});
