const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const {validateProfile} = require('./build/tests/PerfProfile');
const {sceneHarness}=require('./scene-harness.cjs');
test('node churn destroys and recreates a bounded subset without leaking active nodes', () => {
  const {scene,p} = sceneHarness(); p.engine.scene = 'node_churn'; validateProfile(p);
  const effective = scene.apply(p, {}); const initial = [...scene.root.children];
  const row = scene.update(1);
  assert.equal(row.created_nodes, 8); assert.equal(row.destroyed_nodes, 8);
  assert.equal(initial.filter(n=>n.destroyed).length, 8); assert.equal(scene.root.children.length, 88);
  assert.equal(scene.update(100).created_nodes, 8); // no catch-up storm after background/stall
  assert.equal(effective.churn_nodes_per_second, 8); assert.equal(effective.render_scale_effective, null);
});
test('static and moving scenes retain deterministic seeded positions and distinct motion', () => {
  for (const name of ['static_ui','moving_2d']) {
    const {scene,p} = sceneHarness(); p.engine.scene = name; scene.apply(p,{});
    const start = [...scene.root.children.find(n=>n.name==='Player ship').position]; const row = scene.update(.5);
    assert.equal(row.created_nodes,0); assert.equal(row.transform_updates,87);
    assert.equal(JSON.stringify(start)===JSON.stringify(scene.root.children.find(n=>n.name==='Player ship').position), name==='static_ui');
    scene.apply(p,{}); assert.deepEqual([...scene.root.children.find(n=>n.name==='Player ship').position],start);
  }
});
test('unsupported 3D scene cannot silently execute 2D', () => {
  const {scene,p} = sceneHarness(); p.engine.scene='battle_3d'; assert.throws(()=>scene.apply(p,{}), /3D scene adapter/);
});

test('game content uses the parent camera layer with bounded visible geometry', () => {
  const {scene,p}=sceneHarness(); const applied=scene.apply(p,{});
  assert.equal(applied.scene_workload_revision,'space-patrol-2d-v2');
  assert.equal(applied.drawable_node_count,88);
  assert.equal(scene.root.children.filter(n=>n.name.startsWith('Enemy')).length,20);
  assert.equal(scene.root.children.filter(n=>n.name.startsWith('Projectile')).length,6);
  assert.ok(scene.root.children.every(n=>n.layer===33554432));
  for(let i=0;i<1000;i++) scene.update(.1);
  assert.equal(scene.root.children.length,88);
  for(const n of scene.root.children.filter(n=>n.position)) {
    assert.ok(Math.abs(n.position[0])<=420 && Math.abs(n.position[1])<=112);
  }
});

test('gameplay telemetry dispatch is outside scene-update timing and clears on reset',()=>{
 const {scene,p}=sceneHarness();p.engine.scene='gameplay_2d';const events=[];scene.onGameEvent=e=>events.push(e);scene.apply(p,{});
 scene.update(1/60);assert.equal(events.length,0);scene.dispatchGameEvents();assert.ok(events.some(e=>e.type==='fire'));
 const before=events.length;scene.dispatchGameEvents();assert.equal(events.length,before);
 scene.update(.1);scene.resetGameplay();scene.dispatchGameEvents();assert.equal(events.length,before);
});


test('gameplay complexity is bounded and pool reuse is distinct from node creation',()=>{
 const {scene,p}=sceneHarness();p.engine.scene='gameplay_2d';const applied=scene.apply(p,{});
 assert.equal(applied.scene_workload_revision,'space-patrol-gameplay-v3');assert.equal(applied.particle_count,100);
 assert.equal(scene.root.children.filter(n=>n.name.startsWith('Enemy')).length,25);
 assert.equal(applied.drawable_node_count,123);assert.equal(applied.gameplay.max_projectiles,8);
 const initial=[...scene.root.children];let acquisitions=0,returns=0,maxActive=0;
 for(let i=0;i<60*60;i++) {const r=scene.update(1/60);acquisitions+=r.pool_acquire_count;returns+=r.pool_release_count;
  maxActive=Math.max(maxActive,r.active_nodes);assert.equal(r.created_nodes,0);assert.equal(r.destroyed_nodes,0);
  assert.equal(r.active_nodes,scene.root.children.filter(n=>n.active).length);scene.dispatchGameEvents();}
 assert.ok(acquisitions>0);assert.ok(returns>0);assert.ok(maxActive<applied.drawable_node_count);
 assert.deepEqual(scene.root.children,initial);assert.equal(scene.root.children.length,123);
 const reapplied=scene.apply(p,{});assert.equal(reapplied.initialized_nodes,123);
 assert.equal(scene.root.children.length,123);assert.ok(initial.every(node=>node.destroyed));
});
