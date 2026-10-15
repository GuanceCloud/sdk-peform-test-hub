const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const { validateProfile, setReplayQuality } = require('./build/tests/PerfProfile.js');
const original = JSON.parse(fs.readFileSync('../configs/gameplay-scripted-creator3.json', 'utf8'));
const profile = () => JSON.parse(JSON.stringify(original));

test('business reservation validates explicit policies and preserves omitted historical policy',()=>{
  const old=profile(); delete old.scenario_workload.admission_policy;
  assert.equal(validateProfile(old).scenario_workload.admission_policy,undefined);
  for (const policy of ['unknown',null,3]) {
    const p=profile();p.scenario_workload.admission_policy=policy;
    assert.throws(()=>validateProfile(p),/Reserved business/);
  }
  const small=profile();small.workload.max_inflight_samples=8;
  assert.throws(()=>validateProfile(small),/at least 9/);
});

test('default profile and bundled profile stay in sync', () => {
  validateProfile(original);
  assert.deepEqual(JSON.parse(fs.readFileSync('assets/resources/perf-profile.json', 'utf8')), JSON.parse(fs.readFileSync('../configs/gameplay-scripted-creator3.json', 'utf8')));
});
test('render FPS cannot be used as Replay capture FPS', () => {
  const p = profile(); p.sdk_config.replay.captureFps = 60;
  assert.throws(() => validateProfile(p), /captureFps/);
});
test('quality switches replace stale explicit limits', () => {
  const p = profile(); setReplayQuality(p, 'high');
  assert.equal(p.sdk_config.replay.maxImageDimension, 960);
  assert.equal(p.sdk_config.replay.imagePolicy.maxFrameBytes, 81920);
  setReplayQuality(p, 'low');
  assert.equal(p.sdk_config.replay.maxImageDimension, 480);
  assert.equal(p.sdk_config.replay.imagePolicy.maxFrameBytes, 20480);
});
test('native-only tuning cannot silently pass through standalone config', () => {
  const p = profile(); p.sdk_config.sdk.autoSync = false;
  assert.throws(() => validateProfile(p), /unsupported native setting/);
});
test('public logger cache capacity defaults to 20000 and accepts an explicit override', () => {
  const p = profile(); p.sdk_config.logger.logCacheLimitCount = 1000;
  validateProfile(p);
  for (const value of [999, 2147483648, 1000.5, null, '20000', true]) {
    const invalid = profile(); invalid.sdk_config.logger.logCacheLimitCount = value;
    assert.throws(() => validateProfile(invalid), /logger.logCacheLimitCount/);
  }
  assert.equal(original.sdk_config.logger.logCacheLimitCount, 20000);
  delete p.sdk_config.logger.logCacheLimitCount;
  validateProfile(p);
});
test('retired rolling quota and wrong sampling units are rejected', () => {
  const p = profile(); p.sdk_config.replay.maxBytesPerMinute = 1024;
  assert.throws(() => validateProfile(p), /Unsupported Replay field/);
  delete p.sdk_config.replay.maxBytesPerMinute; p.sdk_config.logger.sampleRate = 100;
  assert.throws(() => validateProfile(p), /0–1/);
});
test('requires the pinned pair and the iOS prerequisite', () => {
  const p = profile(); p.dependencies['@cloudcare/cocos-session-replay'] = '^0.1.0-alpha.7';
  assert.throws(() => validateProfile(p), /pinned/);
  const q = profile(); q.required_gate = 'none';
  assert.throws(() => validateProfile(q), /prerequisite/);
});
test('execution metadata rejects invalid baselines and case identities', () => {
  const p = profile();
  p.execution = { scenario: 'baseline', replay_enabled: false, baseline_rate_per_second: 50, matrix_case_id: 'medium-base-1' };
  validateProfile(p);
  for (const patch of [{ replay_enabled: true }, { baseline_case_id: 'another' }, { matrix_case_id: 123 }, { baseline_rate_per_second: 0 }]) {
    const invalid = structuredClone(p); Object.assign(invalid.execution, patch);
    assert.throws(() => validateProfile(invalid));
  }
  for (const value of [null, false, [], 'baseline']) { const invalid = profile(); invalid.execution = value; assert.throws(() => validateProfile(invalid)); }
});

test('logical concurrency is independent from the single engine thread', () => {
  for (const patch of [{producer_count:0},{producer_count:33},{max_inflight_samples:0},{max_inflight_samples:4097},{thread_count:8}]) {
    const p = profile(); Object.assign(p.workload,patch); assert.throws(()=>validateProfile(p));
  }
  const p=profile(); delete p.workload.producer_count; delete p.workload.max_inflight_samples; validateProfile(p);
});

test('node lifecycle presets are explicit and restricted to scripted gameplay', () => {
  const old = profile(); delete old.engine.node_lifecycle; validateProfile(old);
  const disabled = profile(); disabled.engine.node_lifecycle = 'none'; validateProfile(disabled);
  for (const patch of [{node_lifecycle:'unknown'}, {node_lifecycle:null}, {node_lifecycle:4}]) {
    const p = profile(); Object.assign(p.engine, patch);
    assert.throws(() => validateProfile(p), /Node lifecycle/);
  }
  const legacy = profile(); legacy.scenario_workload = {kind:'legacy'};
  assert.throws(() => validateProfile(legacy), /Node lifecycle/);
});

test('forced continuation records retained carryover without claiming settlement', () => {
  const p = profile();
  p.execution = {scenario:'sdk_light', replay_enabled:false, baseline_rate_per_second:1,
    process_boundary:{version:1, policy:'forced_preserved_process_v1', launch_id:'launch',
      history_settled:false, sdk_storage_retained:true, previous_run_id:'prior',
      pending_upload_policy:'force', carryover_run_ids:['prior']}};
  validateProfile(p);
  for (const patch of [{history_settled:true}, {carryover_run_ids:[]},
      {pending_upload_policy:'wait'}, {sdk_storage_retained:false}, {carryover_run_ids:['../outside']}]) {
    const invalid = structuredClone(p);
    Object.assign(invalid.execution.process_boundary, patch);
    assert.throws(() => validateProfile(invalid), /process settlement/);
  }
});
