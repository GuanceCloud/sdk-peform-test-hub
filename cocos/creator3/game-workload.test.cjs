const {test} = require('node:test');
const assert = require('node:assert/strict');
const {GameWorkload, GAME_LOG_MESSAGE} = require('./build/tests/GameWorkload');
const {GameSimulation} = require('./build/tests/GameSimulation');
const {harness} = require('./runner-harness.cjs');
const {sceneHarness} = require('./scene-harness.cjs');
const profile = require('../configs/gameplay-scripted-creator3.json');

test('Light has a fixed 60-second input budget, independent of the rate selector', () => {
  const plan = new GameWorkload(60000, 'light', 1);
  assert.deepEqual(plan.budgets(), {steps:30, logs:23, actions:13, errors:0, views:2, http:30, moves:6, fires:5, rounds:2});
  assert.equal(plan.step(23).offset_ms, 45000); assert.equal(plan.step(23).command, 'results');
  assert.equal(Buffer.byteLength(GAME_LOG_MESSAGE), 256);
  assert.equal(new GameWorkload(180000, 'light', 1).size, 90);
});
test('Medium adds mixed inputs without changing business commands; errors replace synthetic actions', () => {
  const light = new GameWorkload(60000, 'light', 1), medium = new GameWorkload(60000, 'medium', 50);
  assert.deepEqual(medium.budgets(), {steps:3000, logs:3000, actions:2970, errors:30, views:2, http:3000, moves:6, fires:5, rounds:2});
  const commands = p => Array.from({length:p.size}, (_, i) => p.step(i)).filter(s => s.command);
  assert.deepEqual(commands(medium), commands(light).map(s => ({...s, log:true})));
  assert.ok(Array.from({length:medium.size}, (_, i) => medium.step(i)).every(s => !s.error || (!s.command && !s.action)));
});
test('constant-time budgets agree with admitted input definitions across supported Medium rates',()=>{
  for (const rate of [2,3,37,50,500]) {
    const p=new GameWorkload(180000,'medium',rate), expected=p.budgets();
    const observed={steps:p.size,http:p.size,logs:0,actions:0,errors:0,views:0,moves:0,fires:0,rounds:0};
    for (let i=0;i<p.size;i++) {
      const s=p.step(i); observed.logs+=Number(s.log); observed.actions+=Number(s.action); observed.errors+=Number(s.error);
      observed.views+=Number(s.view); observed.rounds+=Number(s.view);
      observed.moves+=Number(s.command==='move'); observed.fires+=Number(s.command==='fire');
    }
    assert.deepEqual(observed,expected);
  }
});
test('actual scripted play reuses projectile/effect slots and stays in results until the next cycle', () => {
  const events = [], game = new GameSimulation(25, 20260915, e => events.push(e), true);
  const plan = new GameWorkload(120000, 'light', 1); let next = 0;
  for (let frame=0; frame<7200; frame++) {
    const ms = frame / 60 * 1000;
    while (next<plan.size && plan.offsetMillis(next)<=ms) {
      const s=plan.step(next++);
      if (s.command==='battle'||s.command==='results') game.transition(s.command, s.cycle+1);
      else if (s.command) game.command(s.command,s.y,'script');
    }
    game.update(1/60);
    if (frame===3500) assert.equal(game.stage,'results');
  }
  assert.equal(events.filter(e=>e.type==='fire').length,10);
  assert.ok(events.some(e=>e.type==='hit'));
  const activity=game.takeActivity(); assert.ok(activity.pool_acquire_count>10); assert.equal(activity.pool_miss_count,0);
});
async function run(scenario, rate=1, responseText) {
  const h=harness(true,{httpDelay:1,responseText});
  Object.assign(h.profile, structuredClone(profile)); h.profile.workload.duration_seconds=60; h.profile.workload.warmup_seconds=0;
  h.runner.onGameStep=()=>true;
  h.start(scenario,rate,false); await h.advance(61000);
  return h;
}
test('matched baseline prepares identical Light inputs without SDK calls and records real 0.5/s target',async()=>{
  const base=await run('baseline'), light=await run('sdk_light');
  const row=h=>h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.deepEqual(row(base).workload_budgets,row(light).workload_budgets);
  assert.equal(base.counts().sdkStarts,0); assert.equal(row(base).log_count,0);
  assert.equal(row(light).log_count,23); assert.equal(row(light).rum_action_count,13);
  assert.equal(base.requests.length,30); assert.equal(light.requests.length,30);
  assert.equal(base.files['run.json'].workload_definition.planned_sample_count,30);
  assert.equal(row(light).workload_budgets.steps.completed,30);
  assert.equal(row(light).sample_target_count,30);
});
test('Medium generates 3000 HTTP / logs and the safe 2970 action + 30 error mix',async()=>{
  const h=await run('sdk_medium',50), r=h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.equal(h.requests.length,3000); assert.equal(r.log_count,3000);
  assert.equal(r.rum_action_count,2970); assert.equal(r.rum_error_count,30);
  assert.equal(r.workload_budgets.http.completed,3000);
});
test('wrong fixture bytes cannot satisfy scripted completion budgets',async()=>{
  const h=await run('baseline',1,'wrong bytes'), r=h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.equal(r.sample_completed_count,0); assert.equal(r.sample_failed_count,30);
  assert.equal(r.workload_budgets.http.completed,0);
});
test('a stalled engine skips expired commands without rewriting the remaining plan',async()=>{
  const h=harness(true,{httpDelay:1}); Object.assign(h.profile,structuredClone(profile));
  h.profile.scenario_workload.admission_policy='shared_v1';
  h.profile.workload.duration_seconds=60; h.profile.workload.warmup_seconds=0;
  const commands=[]; h.runner.onGameStep=s=>{commands.push(s);return true;};
  h.start('baseline',1,false); await h.advance(1); h.at(5000); await h.advance(61000);
  const r=h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.equal(r.sample_expired_count,2); assert.equal(r.sample_target_count,30);
  assert.equal(commands.filter(s=>s.offset_ms===2000).length,0);
  assert.ok(commands.some(s=>s.offset_ms===6000)); assert.equal(r.workload_budgets.moves.completed,5);
});

test('reserved business admission tolerates a 300 ms frame stall and records the late command', async()=>{
  const h=harness(true,{httpDelay:1}); Object.assign(h.profile,structuredClone(profile));
  Object.assign(h.profile.workload,{duration_seconds:60,warmup_seconds:0});
  const commands=[]; h.runner.onGameStep=s=>{commands.push(s);return true;};
  h.start('sdk_medium',50,false); await h.advance(1990); h.at(2300); await h.advance(61000);
  const r=h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.equal(r.workload_revision,'cocos-gameplay-scripted-v2');
  assert.equal(r.workload_budgets.moves.completed,6);
  assert.equal(commands.filter(s=>s.offset_ms===2000).length,1);
  assert.equal(r.business_late_count,1); assert.equal(r.business_expired_count,0);
  assert.ok(r.pressure_expired_count>0); assert.ok(r.business_delay_max_ms>=300);
  const admitted=h.files['business-schedule.jsonl'].find(r=>r.planned_offset_ms===2000&&r.outcome==='admitted');
  assert.equal(admitted.delay_ms,300); assert.equal(admitted.measurement_phase,'measured');
  assert.equal(h.files['run.json'].workload_definition.business_admission.reserved_slots,8);
});

test('business deadlines still expire without replaying stale commands after a long stall',async()=>{
  const h=harness(true,{httpDelay:1}); Object.assign(h.profile,structuredClone(profile));
  Object.assign(h.profile.workload,{duration_seconds:60,warmup_seconds:0});
  h.runner.onGameStep=()=>true;
  h.start('baseline',50,false); await h.advance(1990); h.at(3501); await h.advance(61000);
  const r=h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.equal(r.workload_budgets.moves.completed,5); assert.equal(r.business_expired_count,1);
  assert.equal(r.business_late_count,1);
  const observations=h.files['business-schedule.jsonl'].filter(r=>r.planned_offset_ms===2000);
  assert.equal(observations.length,1); assert.equal(observations[0].outcome,'expired');
});

test('slow HTTP cannot consume reserved business capacity or increase the total input budget',async()=>{
  const h=harness(true,{httpDelay:6000}); Object.assign(h.profile,structuredClone(profile));
  Object.assign(h.profile.workload,{duration_seconds:60,warmup_seconds:0});
  h.runner.onGameStep=()=>true;
  h.start('sdk_medium',50,false); await h.advance(70000);
  const r=h.files['stress.jsonl'].find(r=>r.phase==='complete');
  assert.equal(r.sample_target_count,3000); assert.ok(r.sample_attempted_count<3000);
  assert.ok(r.pressure_backpressure_count>0); assert.equal(r.business_backpressure_count,0);
  assert.equal(r.workload_budgets.moves.completed,6); assert.equal(r.workload_budgets.fires.completed,5);
  assert.equal(r.workload_budgets.rounds.completed,2); assert.equal(r.business_completed_count,13);
  assert.ok(r.sample_inflight_peak<=256); assert.equal(r.sample_failed_count,0);
  const ids=h.files['workload-inputs.jsonl'].map(r=>r.index);
  assert.equal(new Set(ids).size,ids.length); assert.equal(h.requests.length,r.sample_attempted_count);
});

test('exhausted total capacity remains a business failure and shutdown accounts for future commands',async()=>{
  const h=harness(); Object.assign(h.profile,structuredClone(profile));
  Object.assign(h.profile.workload,{duration_seconds:60,warmup_seconds:0,max_inflight_samples:9});
  h.runner.onGameStep=()=>true;
  h.start('sdk_medium',50,false); await h.advance(35000);
  const scheduler=h.runner.scheduler, before=scheduler.snapshot();
  assert.equal(before.sample_inflight_peak,9); assert.ok(before.business_backpressure_count>0);
  scheduler.close(); const r=scheduler.snapshot();
  assert.ok(r.business_phase_closed_count>0);
  assert.equal(r.business_target_count,r.business_attempted_count+r.business_expired_count+
    r.business_backpressure_count+r.business_phase_closed_count);
});

test('baseline, SDK and Replay export identical measured node lifecycle counts', async () => {
  for (const [scenario, replay, warmup] of [['baseline',false,60], ['sdk_medium',false,0], ['sdk_medium',true,0]]) {
    const {scene,p} = sceneHarness(); Object.assign(p,structuredClone(profile));
    Object.assign(p.workload,{duration_seconds:60,warmup_seconds:warmup});
    const applied=scene.apply(p,{}), h=harness(true,{httpDelay:1,effectiveEngine:applied});
    Object.assign(h.profile,p);
    h.runner.onGamePhase=()=>scene.resetGameplay(); h.runner.onGameStep=s=>scene.applyGameStep(s);
    scene.onGameEvent=e=>h.runner.gameEvent(e); h.start(scenario,50,replay);
    for (let frame=0; frame<=(warmup+61)*60; frame++) {
      await h.advance(frame*1000/60);
      const row=scene.update(1/60,h.runner.gameplayPhase!=='idle');
      scene.dispatchGameEvents(); h.runner.update(1/60,row);
    }
    await h.advance((warmup+70)*1000);
    assert.equal(h.files['summary.json'].status,'completed');
    const measured=h.files['frame_samples.jsonl'].filter(r=>r.phase==='measured');
    assert.equal(measured.reduce((n,r)=>n+r.created_nodes,0),4);
    assert.equal(measured.reduce((n,r)=>n+r.destroyed_nodes,0),4);
    assert.equal(h.files['run.json'].engine.scene_workload_revision,'space-patrol-scripted-lifecycle-v1');
    assert.equal(h.files['summary.json'].stress.sample_completed_count,3000);
    assert.equal(scene.root.children.length,123);
    if (warmup) {
      const rows=h.files['frame_samples.jsonl'].filter(r=>r.phase==='warmup');
      assert.equal(rows.reduce((n,r)=>n+r.created_nodes,0),4);
      assert.equal(rows.reduce((n,r)=>n+r.destroyed_nodes,0),4);
    }
  }
});
