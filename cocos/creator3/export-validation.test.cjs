const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {execFileSync}=require('node:child_process');

test('exported scene fixtures have complete controls and never claim mock SDK timing',()=>{
  const temporary=fs.mkdtempSync(path.join(os.tmpdir(),'cocos-fixture-'));
  try {
    const output=path.join(temporary,'runs');
    execFileSync(process.execPath,[path.join(__dirname,'export-validation.cjs'),output],{stdio:'pipe',timeout:30000});
    assert.equal(fs.readdirSync(output).length,13);
    for(const prefix of ['', 'node-churn-']) {
      for(const name of ['baseline-light','baseline-medium','sdk-light','sdk-medium','replay-light','replay-medium']) {
        const dir=path.join(output,prefix+name);
        const run=JSON.parse(fs.readFileSync(path.join(dir,'run.json')));
        const summary=JSON.parse(fs.readFileSync(path.join(dir,'summary.json')));
        assert.equal(run.evidence_kind,'synthetic_report_fixture');
        assert.equal(run.synthetic_fixture.sdk_call_duration,'not_modeled');
        assert.equal(run.engine.scene,prefix?'node_churn':'moving_2d');
        assert.equal(summary.status,'completed');
        assert.equal(summary.stress.sdk_api_duration_p99_ns,null);
        assert.equal(summary.stress.sdk_api_duration_absolute_error_floor_ns,1);
        assert(summary.stress.sdk_api_duration_availability_reason);
        assert(summary.stress.sample_completed_count>0);
        if(run.scenario!=='baseline')assert.equal(run.baseline_run_id,prefix+(run.scenario==='sdk_medium'?'baseline-medium':'baseline-light'));
      }
    }
  } finally {fs.rmSync(temporary,{recursive:true,force:true});}
});
