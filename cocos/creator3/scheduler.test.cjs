const {test} = require('node:test');
const assert = require('node:assert/strict');
const {LoadScheduler} = require('./build/tests/LoadScheduler');
for (const rate of [20,80]) test(`real event loop: ${rate}/s with fixed 200ms completion`, async () => {
  const scheduler = new LoadScheduler(rate, 2000, 2, 256, () => new Promise(resolve=>setTimeout(()=>resolve(true),200)));
  scheduler.start(); await scheduler.done; const row = scheduler.snapshot();
  assert.ok(row.issued_rate_per_second>=rate*.95, JSON.stringify(row));
  assert.equal(row.sample_completed_count, row.sample_attempted_count);
  assert.ok(row.sample_inflight_peak>=4); assert.equal(row.sample_inflight_count,0);
});

for (const fps of [30, 60]) test(`native frame timers sustain 80/s at ${fps} FPS`, async () => {
  const vm = require('node:vm'), fs = require('node:fs');
  let now = 0, id = 0, peakTurn = 0, thisTurn = 0;
  const timers = new Map();
  const context = {exports: {}, performance: {now: () => now}, Promise,
    setTimeout: (callback, delay) => {timers.set(++id, {callback, due: now+delay}); return id;},
    clearTimeout: id => timers.delete(id)};
  vm.runInNewContext(fs.readFileSync(require.resolve('./build/tests/LoadScheduler'), 'utf8'), context);
  const runner = new context.exports.LoadScheduler(80, 60000, 8, 256, async () => {thisTurn++; return true;});
  runner.start();
  for (let frame = 1; frame <= fps*60+1; frame++) {
    now = frame*1000/fps; thisTurn = 0;
    for (const [key, timer] of [...timers]) if (timer.due <= now) {timers.delete(key);timer.callback();}
    peakTurn = Math.max(peakTurn, thisTurn);
    await Promise.resolve();
  }
  await runner.done;
  const row = runner.snapshot();
  assert.ok(row.completed_rate_per_second >= 79.9, JSON.stringify(row));
  assert.equal(row.sample_failed_count, 0); assert.equal(row.sample_backpressure_count, 0);
  assert.ok(peakTurn <= Math.ceil(80/fps)+1);
});
test('long stalls bound catch-up and preserve the in-flight limit', async () => {
  const vm = require('node:vm'), fs = require('node:fs');
  let now = 0, callback, attempts = 0;
  const context = {exports: {}, performance: {now: () => now}, Promise,
    setTimeout: cb => {callback=cb; return 1;}, clearTimeout: () => {}};
  vm.runInNewContext(fs.readFileSync(require.resolve('./build/tests/LoadScheduler'), 'utf8'), context);
  const runner = new context.exports.LoadScheduler(500, 60000, 8, 8, () => {attempts++; return new Promise(() => {});});
  runner.start(); now = 10000; callback();
  const row = runner.snapshot();
  assert.equal(attempts, 8); assert.equal(row.sample_inflight_peak, 8);
  assert.ok(row.sample_backpressure_count <= 32); assert.ok(row.sample_not_started_count > 29000);
});
