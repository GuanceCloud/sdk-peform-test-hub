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
