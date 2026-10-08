const {test}=require('node:test');
const assert=require('node:assert/strict');
const {GameSimulation}=require('./build/tests/GameSimulation');
function run(){const events=[];const game=new GameSimulation(20,20260915,e=>events.push(e));for(let i=0;i<60*60;i++)game.update(1/60);return {game,events};}
test('automated gameplay produces real collisions, scores and round transitions deterministically',()=>{
 const a=run(), b=run();assert.deepEqual(a.events,b.events);
 for(const type of ['move','fire','hit','round_start','round_complete'])assert.ok(a.events.some(e=>e.type===type),type);
 assert.equal(a.game.score,a.events.filter(e=>e.type==='hit').length*100);
 assert.equal(a.game.enemies.length,20);assert.equal(a.game.bullets.length,8);
 assert.ok(a.events.filter(e=>e.type==='round_complete').length>=3);
});
test('touch commands use gameplay state and pause automatic input; stalls cannot grow pools',()=>{
 const events=[];const game=new GameSimulation(20,1,e=>events.push(e));
 game.command('move',999,'touch');game.command('fire',0,'touch');assert.equal(game.playerY,105);
 assert.equal(game.bullets.filter(b=>b.active).length,1);
 game.update(10000);assert.equal(game.round,1);assert.ok(events.every(e=>e.time_ms<200));
 assert.equal(game.playerY,105);assert.equal(game.bullets.length,8);
});

test('30 and 60 FPS drive the same fixed-step automatic commands and outcomes',()=>{
 const outputs=[];
 for(const fps of [30,60]){const events=[];const game=new GameSimulation(20,20260915,e=>events.push(e));for(let i=0;i<60*fps;i++)game.update(1/fps);outputs.push(events);}
 assert.deepEqual(outputs[0],outputs[1]);
});


test('projectile and hit effect slots are bounded and reuse activity balances live slots',()=>{
 const {game,events}=run(); const activity=game.takeActivity();
 assert.ok(activity.pool_acquire_count>0);assert.ok(activity.pool_release_count>0);
 assert.equal(activity.pool_acquire_count-activity.pool_release_count,
  game.bullets.filter(b=>b.active).length+game.effects.filter(e=>e.active).length);
 assert.equal(game.effects.length,12);assert.ok(events.some(e=>e.type==='hit'));
 assert.equal(game.takeActivity().pool_acquire_count,0);
});
