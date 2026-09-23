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
  assert.equal(initial.filter(n=>n.destroyed).length, 8); assert.equal(scene.root.children.length, 80);
  assert.equal(scene.update(100).created_nodes, 8); // no catch-up storm after background/stall
  assert.equal(effective.churn_nodes_per_second, 8); assert.equal(effective.render_scale_effective, null);
});
test('static and moving scenes retain deterministic seeded positions and distinct motion', () => {
  for (const name of ['static_ui','moving_2d']) {
    const {scene,p} = sceneHarness(); p.engine.scene = name; scene.apply(p,{});
    const start = [...scene.root.children[0].position]; const row = scene.update(.5);
    assert.equal(row.created_nodes,0); assert.equal(row.transform_updates,80);
    assert.equal(JSON.stringify(start)===JSON.stringify(scene.root.children[0].position), name==='static_ui');
    scene.apply(p,{}); assert.deepEqual([...scene.root.children[0].position],start);
  }
});
test('unsupported 3D scene cannot silently execute 2D', () => {
  const {scene,p} = sceneHarness(); p.engine.scene='battle_3d'; assert.throws(()=>scene.apply(p,{}), /3D scene adapter/);
});
