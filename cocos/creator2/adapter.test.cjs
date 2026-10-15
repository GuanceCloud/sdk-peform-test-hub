const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const { harness } = require('../creator3/runner-harness.cjs');
const { sceneHarness } = require('../creator3/scene-harness.cjs');
const { validateProfile } = require('./build/tests/PerfProfile.js');
const fixture = path.join(__dirname, '../../tools/perf/fixtures/cocos-legacy-profile.json');
const profile = () => ({...JSON.parse(fs.readFileSync(fixture)), creator_version: '2.4.9'});
const options = extra => ({projectRoot: __dirname, typescript: ts,
  scriptsDirectory: path.join(__dirname, 'assets/scripts/shared'),
  profilePath: fixture, creatorVersion: '2.4.9', ...extra});

test('Creator 2 profile rejects a profile for another engine and unsupported threads', () => {
  assert.equal(validateProfile(profile()).creator_version, '2.4.9');
  const wrong = profile(); wrong.creator_version = '3.8.8';
  assert.throws(() => validateProfile(wrong), /2.4.9/);
  const threaded = profile(); threaded.workload.thread_count = 2;
  assert.throws(() => validateProfile(threaded), /Single engine thread/);
});

for (const [scenario, replay] of [['baseline', false], ['sdk_light', false], ['sdk_medium', true]]) {
  test(`${scenario} shares the actual scheduler, workload and raw export contract`, async () => {
    const h = harness(false, options({httpDelay: 5}));
    Object.assign(h.profile.workload, {duration_seconds: 2, warmup_seconds: 0});
    h.start(scenario, scenario === 'sdk_medium' ? 80 : 20, replay);
    assert.equal(h.files['run.json'].cache_isolation, 'preserved');
    assert.equal(h.files['run.json'].storage_initialization.first_run_in_host_storage, true);
    for (let ms = 0; ms <= 2300; ms += 1000/60) { await h.advance(ms); h.runner.update(1/60); }
    await h.advance(10000);
    assert.equal(h.files['run.json'].creator_version, '2.4.9');
    assert.equal(h.files['run.json'].native_platform, 'ios');
    assert.equal(h.files['run.json'].measurement_contract.scheduler, 'cocos_js_logical_lanes_bounded_frame_admission_v2');
    assert.equal(h.files['summary.json'].status, 'completed');
    const stress = h.files['summary.json'].stress;
    assert.ok(stress.sample_completed_count > 0);
    assert.equal(stress.sample_failed_count, 0);
    if (scenario === 'baseline') assert.equal(stress.log_count, 0);
    assert.throws(() => h.start(scenario, 20, replay), /Restart this process/);
  });
}

test('unsettled queues preserve upload_pending', async () => {
  const h = harness(false, options({httpDelay: 5, pendingQueue: true}));
  Object.assign(h.profile.workload, {duration_seconds: 1, warmup_seconds: 0});
  h.start('sdk_light', 20, true);
  for (let ms = 0; ms <= 1300; ms += 20) { await h.advance(ms); h.runner.update(.02); }
  await h.advance(10000);
  assert.equal(h.files['summary.json'].status, 'upload_pending');
  assert.ok(h.files['summary.json'].stress.sample_completed_count > 0);
});

test('HTTP failures remain failed workload samples', async () => {
  const h = harness(false, options({httpDelay: 5, httpStatus: 500}));
  Object.assign(h.profile.workload, {duration_seconds: 1, warmup_seconds: 0});
  h.start('sdk_light', 20, false);
  for (let ms = 0; ms <= 1300; ms += 20) { await h.advance(ms); h.runner.update(.02); }
  await h.advance(10000);
  assert.ok(h.files['summary.json'].stress.sample_failed_count > 0);
  assert.equal(h.files['summary.json'].stress.sample_completed_count, 0);
});

test('engine adapter forwards FPS, UI geometry and jsb reflection to Creator 2', () => {
  let fps = 60; const calls = [];
  class Component {}
  const cc = {_decorator:{ccclass:()=> value=>value}, Component,
    sys:{isNative:true,os:'Android',OS_IOS:'iOS',OS_ANDROID:'Android'},
    game:{getFrameRate:()=>fps,setFrameRate:value=>{fps=value},on(){},off(){},EVENT_HIDE:'hide'},
    v2:(x,y)=>({x,y})};
  const exports = {};
  const context = vm.createContext({cc,exports,require(name){assert.equal(name,'./RuntimeCompat');return {};},
    jsb:{reflection:{callStaticMethod(...args){calls.push(args);return 'ok';}}}});
  const source = fs.readFileSync(path.join(__dirname,'assets/scripts/Creator2Engine.ts'),'utf8');
  vm.runInContext(ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,
    target:ts.ScriptTarget.ES2017,experimentalDecorators:true}}).outputText,context);
  exports.game.frameRate = 30;
  assert.equal(fps,30); assert.equal(exports.game.frameRate,30);
  const shape = new exports.UITransform();
  shape.node={setContentSize:(w,h)=>calls.push([w,h]),convertToNodeSpaceAR:p=>p};
  shape.setContentSize(960,1280);
  assert.equal(shape.convertToNodeSpaceAR({x:9,y:8,z:0}).x,9);
  assert.equal(exports.native.reflection.callStaticMethod('Host','invoke:','{}'),'ok');
  assert.equal(calls.length,2);
});

test('profile bundled in the editor matches the maintained default', () => {
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(__dirname,'assets/resources/perf-profile.json'))),
    JSON.parse(fs.readFileSync(path.join(__dirname,'../configs/gameplay-scripted-creator2.json'))));
});

test('Creator 2 runs the shared scripted Medium budget through its SDK bindings', async () => {
  const h = harness(false, options({httpDelay: 1}));
  Object.assign(h.profile, JSON.parse(fs.readFileSync(path.join(__dirname,'../configs/gameplay-scripted-creator2.json'))));
  Object.assign(h.profile.workload,{duration_seconds:60,warmup_seconds:0});
  h.runner.onGameStep=()=>true; h.start('sdk_medium',50,true); await h.advance(61000);
  const row=h.files['summary.json'].stress;
  assert.equal(row.sample_completed_count,3000); assert.equal(row.rum_action_count,2970);
  assert.equal(row.rum_error_count,30); assert.equal(row.workload_budgets.views.completed,2);
  assert.equal(h.files['run.json'].workload_definition.implementation_id,'cocos-gameplay-scripted-v2');
  assert.equal(row.business_completed_count,13);
  assert.equal(h.files['business-schedule.jsonl'].filter(r=>r.outcome==='admitted').length,13);
});

test('Creator 2 adapter retains visible node creation, detachment and destruction', () => {
  const {scene,p}=sceneHarness(options());
  Object.assign(p,JSON.parse(fs.readFileSync(path.join(__dirname,'../configs/gameplay-scripted-creator2.json'))));
  const applied=scene.apply(p,{}); scene.resetGameplay();
  assert.equal(applied.scene_workload_revision,'space-patrol-scripted-lifecycle-v1');
  let created=0,destroyed=0;
  for (let second=0;second<180;second++) {
    const row=scene.update(1,true); created+=row.created_nodes;destroyed+=row.destroyed_nodes;
    assert.ok(scene.root.children.length<=127);
  }
  assert.equal(created,12);assert.equal(destroyed,12);assert.equal(scene.root.children.length,123);
});

test('JSB helpers preserve zero, symbol keys and an own __proto__ property', () => {
  const context = vm.createContext({});
  vm.runInContext('globalThis = undefined; Object.fromEntries = undefined;', context);
  const source = fs.readFileSync(path.join(__dirname,'assets/scripts/RuntimeCompat.ts'),'utf8');
  vm.runInContext(ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2017}}).outputText,context);
  assert.equal(vm.runInContext('globalThis === this',context),true);
  assert.equal(vm.runInContext('Object.fromEntries([["zero",0]]).zero',context),0);
  assert.equal(vm.runInContext('var key = Symbol("fixture"); Object.fromEntries([[key, 8]])[key]',context),8);
  assert.equal(vm.runInContext('Object.hasOwnProperty.call(Object.fromEntries([["__proto__", 7]]),"__proto__")',context),true);
});
