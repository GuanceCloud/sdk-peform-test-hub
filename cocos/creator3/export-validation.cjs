/** Export raw production-runner outputs using the deterministic fake engine/XHR.
 * Never installs a native gate or calls a native SDK. Not device measurements. */
const fs = require('node:fs');
const path = require('node:path');
const {sceneHarness}=require('./scene-harness.cjs');
const {harness} = require('./runner-harness.cjs');
async function main() {
  const output=path.resolve(process.argv[2] || path.join(__dirname,'../../perf-results/cocos-parallel-validation'));
  if (fs.existsSync(output)) throw Error('Use a new validation output directory');
  fs.mkdirSync(output,{recursive:true});
  const controls = [
    ['baseline-light','baseline',20,false],['baseline-medium','baseline',80,false],
    ['sdk-light','sdk_light',20,false],['sdk-medium','sdk_medium',80,false],
    ['replay-light','sdk_light',20,true],['replay-medium','sdk_medium',80,true]];
  const cases = ['moving_2d','node_churn'].flatMap(scene => controls.map(([name,...rest]) =>
    [scene==='moving_2d'?name:`node-churn-${name}`,...rest,false,scene]));
  cases.push(['failed-medium','sdk_medium',80,false,true,'moving_2d']);
  for (const [name,scenario,rate,replay,failure,sceneName] of cases) {
    const h=harness(true,{httpDelay:200,httpStatus:failure?503:200});
    Object.assign(h.profile.workload,{warmup_seconds:1,duration_seconds:10,producer_count:2,repetitions:1});
    const {scene}=sceneHarness(); h.profile.engine.scene=sceneName;
    const effectiveEngine=scene.apply(h.profile,{});
    h.start(scenario,rate,replay);
    // No synthetic CPU/frame values are promoted as hardware evidence.
    for(let ms=0;ms<=11500;ms+=1000/60) {await h.advance(ms);h.runner.update(1/60,scene.update(1/60));}
    await h.advance(16000);
    const run=h.files['run.json']; run.evidence_kind='synthetic_report_fixture';
    run.build_type='debug';run.build_identity='synthetic-production-runner-validation';
    run.device={model:'FAKE_ENGINE_CLOCK_NOT_A_DEVICE',simulator:true};
    run.environment={thermal_state:null,low_power_mode:null};
    run.engine=run.effective_config.engine=effectiveEngine;
    run.synthetic_fixture={clock:'deterministic',http_delay_ms:200,sdk_call_duration:'not_modeled',scene_update_duration:'not_modeled'};
    const prefix=sceneName==='node_churn'?'node-churn-':'';
    if(scenario!=='baseline') run.baseline_run_id=prefix+(rate===20?'baseline-light':'baseline-medium');
    if(replay) run.replay_control_run_id=prefix+(rate===20?'sdk-light':'sdk-medium');
    // Fake synchronous calls never advance the fake clock. Their zero elapsed
    // values are not timing measurements; expose this limitation in raw files.
    for(const row of [...(h.files['stress.jsonl']??[]),h.files['summary.json'].stress]) {
      for(const name of ['avg','p95','p99']) row[`sdk_api_duration_${name}_ns`]=null;
      row.sdk_api_duration_count=0;
      row.sdk_api_duration_availability_reason=scenario==='baseline'?'SDK disabled':'Not measured: mock SDK calls do not advance the synthetic clock';
    }
    for(const row of h.files['frame_samples.jsonl']??[]) {
      for(const name of ['avg','p95','p99']) row[`scene_update_duration_${name}_ns`]=null;
      row.scene_update_duration_count=0;
    }
    const directory=path.join(output,name);fs.mkdirSync(directory);
    for(const [file,data] of Object.entries(h.files)) {
      const normalize=row=>{row.run_id=name;return row;};
      if(Array.isArray(data)) fs.writeFileSync(path.join(directory,file),data.map(row=>JSON.stringify(normalize(row))).join('\n')+'\n');
      else { normalize(data);if(data.stress)normalize(data.stress);fs.writeFileSync(path.join(directory,file),JSON.stringify(data,null,2)+'\n'); }
    }
    const row=h.files['summary.json'].stress;
    console.log(JSON.stringify({case:name,attempted:row.sample_attempted_count,completed:row.sample_completed_count,
      failed:row.sample_failed_count,issued_rate:row.issued_rate_per_second,completed_rate:row.completed_rate_per_second,peak:row.sample_inflight_peak}));
  }
  console.log(output);
}
main().catch(error=>{console.error(error.message);process.exitCode=1;});
