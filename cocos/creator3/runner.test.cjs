const assert = require('node:assert/strict');
const { test } = require('node:test');
const { harness, settle } = require('./runner-harness.cjs');

for (const used of [false, true]) test(`host-history used=${used} keeps the same retained-storage policy`, () => {
  const h = harness(false, { hostStorageUsed: used }); h.start('baseline');
  const run = h.files['run.json'];
  assert.equal(run.cache_isolation, 'preserved');
  assert.equal(run.storage_initialization.first_run_in_host_storage, !used);
  assert.equal(run.performance_eligible, false);
  assert.equal(h.counts().sdkStarts, 0);
});

test('pending physical acceptance permits exploratory runs without claiming acceptance', () => {
  const h = harness(false); h.start('sdk_light');
  assert.equal(h.files['run.json'].performance_eligible, false);
  assert.equal(h.files['run.json'].acceptance_gate, 'pending');
  assert.equal(h.files['run.json'].ios_gate_evidence_digest, null);
});

test('native monitoring failure prevents SDK initialization', () => {
  const h = harness(true, { monitorFailure: true }); h.start('sdk_light');
  assert.equal(h.counts().sdkStarts, 0);
  assert.equal(h.files['summary.json'].status, 'failed');
});

test('completed workload with pending uploads keeps the SDK alive and blocks continuation', async () => {
  const h = harness(true, { pendingQueue: true, httpDelay: 0 });
  h.profile.workload.duration_seconds = 1; h.start('sdk_light'); await h.advance(6000);
  assert.equal(h.files['summary.json'].status, 'upload_pending');
  assert.equal(h.files['summary.json'].workload_status, 'completed');
  assert.equal(h.files['summary.json'].upload_completion.next_round_blocked, true);
  assert.equal(h.counts().shutdowns, 0);
  assert.ok(h.files['stress.jsonl'].find(row => row.phase === 'complete').sdk_traffic_window.start);
});

test('host launch identity is persisted in run and summary artifacts', async () => {
  const h = harness();
  h.runner.start(h.profile, 'baseline', {}, {}, {
    datakitUrl: '', rumAppId: '', httpUrl: 'http://fixture.invalid/workload', httpWorkloadId: 'unit-test',
  }, false, 20, {}, '12345678-1234-1234-1234-123456789abc');
  assert.equal(h.files['run.json'].host_launch_id, '12345678-1234-1234-1234-123456789abc');
  assert.equal(h.files['summary.json'].host_launch_id, '12345678-1234-1234-1234-123456789abc');
  h.runner.stop(); await h.advance(5000);
  assert.equal(h.files['summary.json'].host_launch_id, '12345678-1234-1234-1234-123456789abc');
});
test('warmup HTTP sample finishes before measurement; resource keys remain unique', async () => {
  const h = harness(); h.start('sdk_light'); h.at(1100); h.runner.update(.016);
  assert.equal(h.files['stress.jsonl'], undefined);
  h.requests[0].onload(); await h.advance(1100);
  const start = h.files['stress.jsonl'].find(row => row.phase === 'start');
  assert.equal(start.value, 0); assert.equal(start.http_success_count, 0);
  h.at(1200); h.requests[1].onload(); await settle();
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
  assert.deepEqual(h.completions, [{ status: 'stopped', runID: h.files['summary.json'].run_id }]);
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
test('full comparison run links are preserved for baseline and Replay pairing', () => {
  const h = harness();
  h.start('sdk_light', undefined, true, { baselineRunId: 'baseline-run', replayControlRunId: 'sdk-run' });
  assert.equal(h.files['run.json'].baseline_run_id, 'baseline-run');
  assert.equal(h.files['run.json'].replay_control_run_id, 'sdk-run');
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

function conservation(row) {
  assert.equal(row.sample_target_count, row.sample_attempted_count+row.sample_not_started_count);
  assert.equal(row.sample_attempted_count, row.sample_completed_count+row.sample_failed_count+row.sample_inflight_count);
  assert.equal(row.sample_inflight_count, 0);
}
for (const rate of [20, 80]) test(`200ms asynchronous HTTP sustains ${rate} sample/s with two logical lanes`, async () => {
  const h = harness(true, { httpDelay: 200 });
  Object.assign(h.profile.workload, { warmup_seconds: 0, duration_seconds: 10, producer_count: 2 });
  h.start('baseline', rate); await h.advance(14000);
  const row = h.files['summary.json'].stress;
  conservation(row);
  assert.equal(row.sample_target_count, rate*10); assert.equal(row.sample_completed_count, rate*10);
  assert.ok(row.issued_rate_per_second >= rate*.95); assert.ok(row.sample_inflight_peak >= rate*.2);
  assert.equal(row.sample_backpressure_count, 0); assert.equal(row.sdk_api_duration_p95_ns, null);
  assert.ok(row.sample_duration_p95_ns >= 200e6);
  // Old runner waited 200ms and an extra period after every request.
  const serial = 1000/(200+1000/rate); assert.ok(serial < rate*.25);
  assert.equal(Object.hasOwn(row, 'accepted_count'), false); assert.equal(row.uploaded_count, null);
});
test('capacity four rejects excess admissions without growing the pending set', async () => {
  const h = harness(true, { httpDelay: 200 });
  Object.assign(h.profile.workload, { warmup_seconds: 0, duration_seconds: 2, max_inflight_samples: 4 });
  h.start('baseline', 80); await h.advance(6000);
  const row = h.files['summary.json'].stress; conservation(row);
  assert.equal(row.sample_inflight_peak, 4); assert.ok(row.sample_backpressure_count > 0);
  assert.equal(row.sample_backpressure_count, row.sample_not_started_count);
});
for (const fault of [{httpStatus: 503}, {openThrow: true}, {sendThrow: true}, {sdkThrow: true}])
test(`failure recycles all slots: ${JSON.stringify(fault)}`, async () => {
  const h = harness(true, {httpDelay: 200, ...fault});
  Object.assign(h.profile.workload, { warmup_seconds: 0, duration_seconds: 1 });
  h.start('sdk_light'); await h.advance(5000);
  const row = h.files['summary.json'].stress; conservation(row);
  assert.equal(row.sample_failed_count, 20); assert.equal(row.sample_completed_count, 0);
  assert.equal(row.completed_rate_per_second, 0); assert.ok(row.actual_rate_per_second > 0);
});
test('timeout, cancellation and duplicate terminal callbacks settle each sample once', async () => {
  const h = harness(); h.profile.workload.warmup_seconds = 0;
  h.start('sdk_light'); await h.advance(120);
  h.requests[0].ontimeout(); h.requests[0].onload(); await settle();
  h.runner.stop(); await h.advance(4000);
  const row = h.files['summary.json'].stress; conservation(row);
  assert.equal(row.sample_failed_count, 3); assert.equal(row.sample_completed_count, 0);
  const count = h.requests.length; await h.advance(9000); assert.equal(h.requests.length, count);
  const old = h.requests[1], before = JSON.stringify(h.files['summary.json']);
  assert.throws(() => h.start('sdk_light'), /Restart this process/);
  old.onload(); old.onerror(); await settle();
  assert.equal(JSON.stringify(h.files['summary.json']), before);
});
test('slow synchronous SDK work does not add an idle period; yields every admission', async () => {
  const h = harness(true, {httpDelay: 0, syncDelay: 80});
  Object.assign(h.profile.workload, {warmup_seconds: 0, duration_seconds: 1});
  h.start('sdk_light'); await h.advance(5000);
  const row = h.files['summary.json'].stress; conservation(row);
  assert.equal(row.sample_attempted_count, 13); // 0,80,...,960 rather than 0,130,...
  assert.ok(row.issued_rate_per_second < 20); assert.ok(row.production_duration_ms >= 1000);
});
test('warmup drains every outstanding request before measured counters reset', async () => {
  const h = harness(true, {httpDelay: 200}); h.start('sdk_medium');
  await h.advance(1000); assert.equal(h.files['stress.jsonl'], undefined);
  await h.advance(1200);
  const start = h.files['stress.jsonl'].find(r => r.phase === 'start');
  assert.equal(start.sample_attempted_count, 0); assert.equal(start.http_success_count, 0);
  assert.equal(start.duration_ms, 0);
  assert.equal(new Set(h.resourceKeys).size, h.resourceKeys.length);
  h.runner.stop(); await h.advance(5000); conservation(h.files['summary.json'].stress);
});
test('missing concurrency fields migrate without mutating imported profile identity', () => {
  const h = harness(); delete h.profile.workload.producer_count; delete h.profile.workload.max_inflight_samples;
  h.start('baseline'); const run = h.files['run.json'];
  assert.equal(run.config.producer_count, 8); assert.equal(run.config.max_inflight_samples, 256);
  assert.equal(run.requested_config.workload.producer_count, undefined);
  assert.equal(run.config.thread_count, 1);
});
test('Cocos frame windows preserve actual scene operations and Replay observations', async () => {
  const h = harness(true, {httpDelay: 200});
  Object.assign(h.profile.workload, {warmup_seconds:0,duration_seconds:2});
  h.start('sdk_light'); await settle();
  const observer = h.context.__FT_COCOS_REPLAY_BENCHMARK_OBSERVER__;
  observer({type:'capture_attempt'}); observer({type:'image_saved',byteSize:512});
  await h.advance(1000);
  h.runner.update(.016,{update_ms:2,created_nodes:8,destroyed_nodes:8,transform_updates:80,active_nodes:80});
  const row = h.files['frame_samples.jsonl'].find(r=>r.phase==='measured');
  assert.equal(row.sample_interval_ms,1000);
  assert.equal(row.slow_frame_threshold_ms,1500/row.render_effective_target_fps);
  assert.equal(row.created_nodes,8); assert.equal(row.scene_update_duration_p99_ns,2e6);
  const replay = h.files['replay_samples.jsonl'].find(r=>r.phase==='measured');
  assert.equal(replay.image_payload_bytes,512); assert.equal(replay.observed_saved_fps,1);
  assert.equal(replay.recorded_duration_ms,null);
  await h.advance(6000); const before = JSON.stringify(h.files['replay_samples.jsonl']);
  observer({type:'image_saved',byteSize:999});
  assert.equal(JSON.stringify(h.files['replay_samples.jsonl']), before);
  assert.throws(() => h.start('sdk_light'), /Restart this process/);
});

test('Replay payload windows retain zeros, unknown bytes and drain separately', async () => {
  const h = harness(true, {httpDelay: 10});
  Object.assign(h.profile.workload, {warmup_seconds:0,duration_seconds:10});
  h.start('sdk_light'); await settle();
  const observer = h.context.__FT_COCOS_REPLAY_BENCHMARK_OBSERVER__;
  observer({type:'image_saved',byteSize:512}); observer({type:'segment_encoded',byteSize:128});
  await h.advance(1000); h.runner.update(.016);
  let rows = h.files['replay_samples.jsonl'];
  assert.equal(rows.at(-1).image_payload_bytes,512); assert.equal(rows.at(-1).segment_payload_bytes,128);
  await h.advance(2000); h.runner.update(.016);
  assert.equal(rows.at(-1).image_saved_count,0); assert.equal(rows.at(-1).segment_payload_bytes,0);
  observer({type:'image_saved'}); observer({type:'segment_encoded',byteSize:-1});
  await h.advance(3000); h.runner.update(.016);
  assert.equal(rows.at(-1).image_payload_bytes,null); assert.equal(rows.at(-1).segment_payload_bytes,null);
  observer({type:'image_saved',byteSize:256}); observer({type:'segment_encoded',byteSize:64});
  await h.advance(4000); h.runner.update(.016);
  assert.equal(rows.at(-1).image_payload_bytes,256); assert.equal(rows.at(-1).segment_payload_bytes,64);
  h.runner.stop(); await settle();
  observer({type:'segment_encoded',byteSize:32});
  await h.advance(8000);
  assert.equal(rows.at(-1).phase,'drain'); assert.equal(rows.at(-1).segment_payload_bytes,32);
  assert.equal(rows.at(-1).upload_bytes,null);
  assert.equal(rows.at(-1).recorded_duration_ms,null);
});


test('versioned workload matches same-rate baseline and applied metadata stays sanitized', () => {
  const baseline = harness(); baseline.start('baseline', 80);
  const enabled = harness(); enabled.start('sdk_medium');
  assert.deepEqual(baseline.files['run.json'].workload_definition, enabled.files['run.json'].workload_definition);
  assert.equal(enabled.files['run.json'].workload_definition.schema_version, 1);
  assert.equal(enabled.files['run.json'].workload_definition.admission_limit_per_turn, 32);
  assert.equal(baseline.files['run.json'].applied_config.sdk_initialized, false);
  assert.equal(enabled.files['run.json'].applied_config.evidence_level, 'public_initialization_returned');
  assert.equal(enabled.files['run.json'].applied_config.runtime_verified, false);
  assert.equal(JSON.stringify(enabled.files['run.json']).includes('private-test'), false);
  assert.equal(JSON.stringify(enabled.files['run.json']).includes('fixture.invalid'), false);
});

test('gameplay telemetry follows operations while baseline keeps identical HTTP without SDK calls', async () => {
 for (const scenario of ['baseline','sdk_light']) {
  const h=harness(true,{httpDelay:1});h.profile.engine.scene='gameplay_2d';h.profile.workload.warmup_seconds=0;
  h.start(scenario);
  await h.advance(10);
  for(const type of ['move','fire','hit','round_complete']) h.runner.gameEvent({type,source:'automatic',round:1,score:100,time_ms:1});
  const rows=h.files['gameplay.jsonl'];assert.equal(rows.length,4);
  assert.equal(h.runner.counters.game_hit_count,1);
  assert.equal(h.runner.counters.rum_action_count,scenario==='baseline'?0:4);
  assert.equal(h.runner.counters.log_count,scenario==='baseline'?0:2);
  assert.equal(h.runner.counters.rum_error_count,0);
  await h.advance(100);assert.ok(h.requests.some(r=>r.url.includes('game_op=state_sync') && r.url.includes('score=100')));
 }
});


test('scene windows preserve active peaks and sum pool reuse independently of node creation',async()=>{
 const h=harness();h.start('baseline');h.at(500);
 h.runner.update(.016,{active_nodes:120,scene_child_nodes:123,created_nodes:0,destroyed_nodes:0,transform_updates:100,
  pool_acquire_count:2,pool_release_count:1,pool_miss_count:0,update_ms:1});
 h.at(1001);h.runner.update(.016,{active_nodes:110,scene_child_nodes:123,created_nodes:0,destroyed_nodes:0,transform_updates:100,
  pool_acquire_count:3,pool_release_count:2,pool_miss_count:0,update_ms:1});
 const row=h.files['frame_samples.jsonl'][0];assert.equal(row.active_nodes,120);
 assert.equal(row.pool_acquire_count,5);assert.equal(row.pool_release_count,3);assert.equal(row.created_nodes,0);
 h.runner.stop();await settle();
});
