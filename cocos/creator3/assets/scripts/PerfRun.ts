import { Camera, game, sys } from 'cc';
import { guanceSdk as baseSdk } from '@cloudcare/cocos-sdk/creator3';
import { withSessionReplay } from '@cloudcare/cocos-session-replay/creator3';
import { host, NativeRunStore } from './NativeHost';
import { PerfProfile, Scenario, validateProfile } from './PerfProfile';

const sdk = withSessionReplay(baseSdk);
type Row = Record<string, unknown>;
type ObserverGlobal = typeof globalThis & { __FT_COCOS_REPLAY_BENCHMARK_OBSERVER__?: (event: Row) => void };
export interface PrivateConnection { datakitUrl: string; rumAppId: string; httpUrl: string; httpWorkloadId: string }

export class PerfRun {
  running = false;
  hasStartedSDK = false;
  private store?: NativeRunStore;
  private profile?: PerfProfile;
  private scenario: Scenario = 'baseline';
  private phase = 'warmup';
  private started = 0;
  private measuredStarted = 0;
  private sampleStarted = 0;
  private previousCPU: number | null = null;
  private frameTimes: number[] = [];
  private counters: Record<string, number> = {};
  private replayCounters: Record<string, number> = {};
  private replayBytesKnown = true;
  private diagnosticSeen = false;
  private timer?: ReturnType<typeof setTimeout>;
  private xhr?: XMLHttpRequest;
  private stopping = false;
  private apiBuckets = new Map<number, number>();
  private apiSum = 0;
  private apiCount = 0;
  private apiMax = 0;
  private privateConnection?: PrivateConnection;
  private rate = 20;
  private nextProduce = 0;
  private pending?: Promise<void>;
  private producing = false;
  private resourceRows: Row[] = [];
  private activeReplay = false;
  private sequence = 0;
  constructor(private readonly notify: (message: string) => void) {}

  start(input: PerfProfile, scenario: Scenario, camera: Camera, effectiveEngine: Row,
        connection: PrivateConnection, replayEnabled: boolean, baselineRate?: number): void {
    if (this.running) throw new Error('A run is already active');
    if (this.hasStartedSDK && scenario === 'baseline') throw new Error('Restart the process before SDK-off baseline');
    const gate = host<Row>('gate');
    if (gate.status !== 'verified' || gate.schema_version !== 1 || gate.platform !== 'ios' || gate.verifier !== 'ft-perf-ios-gate-v1' || typeof gate.evidence_digest !== 'string' || !/^[a-f0-9]{64}$/.test(gate.evidence_digest) || !Array.isArray(gate.run_ids) || gate.run_ids.length < 12)
      throw new Error('iOS physical-device acceptance is pending. Import verified ios-gate.json before Cocos performance tests.');
    const p = validateProfile(input);
    if (p.execution?.native_platform && p.execution.native_platform !== (sys.os === sys.OS.IOS ? 'ios' : 'android'))
      throw new Error('Matrix case targets another native platform');
    const requestedBaselineRate = baselineRate ?? p.execution?.baseline_rate_per_second ?? p.workload.light_rate_per_second;
    if (!Number.isInteger(requestedBaselineRate) || requestedBaselineRate < 1 || requestedBaselineRate > 500)
      throw new Error('Baseline rate requires an integer from 1 to 500');
    if (p.execution && (p.execution.scenario !== scenario || p.execution.replay_enabled !== replayEnabled || p.execution.baseline_rate_per_second !== requestedBaselineRate))
      throw new Error('Execution controls differ from the selected matrix case');
    if (!/^https?:\/\//.test(connection.httpUrl)) throw new Error('Provide a controlled HTTP workload URL');
    if (scenario !== 'baseline' && (!/^https?:\/\//.test(connection.datakitUrl) || !connection.rumAppId))
      throw new Error('Provide test Datakit URL and platform RUM app ID privately');
    this.profile = p; this.privateConnection = connection; this.scenario = scenario;
    this.rate = scenario === 'baseline' ? requestedBaselineRate : scenario === 'sdk_medium' ? p.workload.medium_rate_per_second : p.workload.light_rate_per_second;
    const id = `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    this.store = new NativeRunStore(id);
    const device = host<Row>('metrics');
    const identity = Object.fromEntries(['native_platform', 'model', 'os_version', 'cpu_core_count', 'simulator', 'display_maximum_fps'].map(key => [key, device[key] ?? null]));
    this.previousCPU = typeof device.cpu_process_ms === 'number' ? device.cpu_process_ms : null;
    this.started = performance.now(); this.sampleStarted = this.started; this.phase = 'warmup';
    this.resetCounters(); this.frameTimes = []; this.replayCounters = {}; this.resourceRows = []; this.measuredStarted = 0; this.diagnosticSeen = false; this.replayBytesKnown = true;
    this.running = true; this.stopping = false; this.producing = false; this.pending = undefined; this.sequence = 0;
    const sdkConfig = JSON.parse(JSON.stringify(p.sdk_config)) as PerfProfile['sdk_config'];
    if (!replayEnabled) delete sdkConfig.replay;
    this.activeReplay = scenario !== 'baseline' && !!sdkConfig.replay;
    try {
    this.store.write('run.json', {
      schema_version: 2, run_id: id, platform: 'cocos', native_platform: sys.os === sys.OS.IOS ? 'ios' : 'android',
      scenario, start_time_ms: Date.now(), creator_version: p.creator_version, sdk_versions: p.dependencies,
      matrix_case_id: p.execution?.matrix_case_id ?? null, baseline_case_id: p.execution?.baseline_case_id ?? null,
      ios_gate_evidence_digest: gate.evidence_digest,
      sdk_version: '0.1.0-alpha.7', session_replay_version: '0.1.0-alpha.7', device: identity,
      build_type: device.build_type ?? null,
      environment: { thermal_state: device.thermal_state ?? null, low_power_mode: device.low_power_mode ?? null },
      requested_config: { ...p, configuration_only: false, replay_enabled: replayEnabled },
      effective_config: { engine: effectiveEngine, sdk: scenario === 'baseline' ? { sdk_initialized: false } : sdkConfig }, engine: effectiveEngine,
      http_workload_id: connection.httpWorkloadId || null, cache_isolation: this.store.cacheIsolation, performance_eligible: false,
      performance_eligibility_reason: 'Native build type, device and complete measurement gate require host-side audit',
      config: { duration_seconds: p.workload.duration_seconds, rate_per_second: this.rate, thread_count: 1,
        enable_log: !!sdkConfig.logger, enable_rum: !!sdkConfig.rum, enable_trace: !!sdkConfig.trace, enable_session_replay: !!sdkConfig.replay },
      capabilities: { diagnostics_source: 'pinned alpha.7 internal benchmark observer', sdk_inner_log: 'unavailable' },
    });
    this.store.write('summary.json', { run_id: id, status: 'running' });
      if (scenario !== 'baseline') {
        this.hasStartedSDK = true;
        sdkConfig.sdk.datakitUrl = connection.datakitUrl;
        if (sdkConfig.rum) {
          if (sys.os === sys.OS.IOS) sdkConfig.rum.iosAppId = connection.rumAppId;
          else sdkConfig.rum.androidAppId = connection.rumAppId;
        }
        (globalThis as ObserverGlobal).__FT_COCOS_REPLAY_BENCHMARK_OBSERVER__ = event => this.diagnostic(event);
        sdk.setReplayCamera(camera); sdk.start(sdkConfig);
        if (sdkConfig.rum) sdk.rum.startView(`perf.${scenario}`, { run_id: id });
      }
      this.compat('sdk.init', scenario === 'baseline' ? 'skipped' : 'passed', 'Public initialization returned; ingestion requires transport/server evidence');
      this.compat('destructive.crash_anr', 'skipped', 'Destructive triggers disabled');
      this.compat('native.sync_tuning', 'unsupported', 'Standalone JS API does not expose page size, compression or sync interval');
      this.nextProduce = performance.now(); this.produce();
      this.notify(`Warmup · ${id}`);
    } catch (error) {
      try { this.compat('sdk.init', 'failed', error instanceof Error ? error.name : 'Initialization failed'); }
      finally { this.finish('failed'); }
      throw error;
    }
  }

  private compat(caseID: string, status: string, reason: string): void {
    this.store?.append('compatibility.jsonl', { run_id: this.store.runID, case_id: caseID, name: caseID, status, reason, start_time_ms: Date.now(), duration_ms: 0, details: {} });
  }
  private resetCounters(): void {
    this.counters = { generated: 0, log_count: 0, rum_action_count: 0, rum_resource_count: 0, rum_error_count: 0, error_count: 0, http_success_count: 0, http_failure_count: 0 };
    this.apiBuckets.clear(); this.apiSum = this.apiCount = this.apiMax = 0;
  }
  private call(action: () => void): void {
    const started = performance.now(); action(); const ns = (performance.now() - started) * 1e6;
    const bucket = ns > 1 ? Math.ceil(Math.log(ns) / Math.log(1.05)) : 0;
    this.apiBuckets.set(bucket, (this.apiBuckets.get(bucket) ?? 0) + 1);
    this.apiSum += ns; this.apiMax = Math.max(this.apiMax, ns); this.apiCount++;
  }
  private quantile(q: number): number | null {
    if (!this.apiCount) return null;
    let count = 0;
    for (const key of [...this.apiBuckets.keys()].sort((a, b) => a - b)) {
      count += this.apiBuckets.get(key)!;
      if (count >= Math.ceil(this.apiCount*q)) return Math.min(this.apiMax, Math.pow(1.05, key));
    }
    return this.apiMax;
  }
  private async produce(): Promise<void> {
    if (!this.running || this.stopping || !this.profile || !this.store) return;
    this.beginMeasurementIfReady(); this.producing = true;
    const sdkOn = this.scenario !== 'baseline', config = this.profile.sdk_config;
    const index = ++this.counters.generated;
    const tags = { run_id: this.store.runID, index };
    try {
      if (config.logger && sdkOn) { this.call(() => sdk.logger.log('Synthetic performance event', 'info', tags)); this.counters.log_count++; }
      if (config.rum) {
        if (sdkOn) { this.call(() => sdk.rum.addAction('PerfStressAction', 'stress', tags)); this.counters.rum_action_count++; }
        await (this.pending = this.request(`${this.store.runID}-${++this.sequence}`, sdkOn));
        this.pending = undefined;
        if (index % 50 === 0 && sdkOn) { this.call(() => sdk.rum.addError('Synthetic error', 'No crash triggered', 'synthetic', 'run', tags)); this.counters.rum_error_count++; }
      }
    } catch { this.counters.error_count++; }
    finally { this.pending = undefined; this.producing = false; }
    if (!this.running || this.stopping) return;
    this.beginMeasurementIfReady();
    this.nextProduce += 1000/this.rate;
    if (this.nextProduce < performance.now()) this.nextProduce = performance.now()+1000/this.rate;
    this.timer = setTimeout(() => { void this.produce(); }, Math.max(0, this.nextProduce-performance.now()));
  }
  private request(key: string, sdkOn: boolean): Promise<void> {
    const url = this.privateConnection!.httpUrl;
    return new Promise(resolve => {
      const xhr = this.xhr = new XMLHttpRequest(); xhr.open('GET', url); xhr.timeout = 5000;
      if (sdkOn) {
        this.call(() => sdk.rum.startResource(key));
        if (this.profile!.sdk_config.trace) for (const [name, value] of Object.entries(sdk.trace.getHeaders(url, key))) xhr.setRequestHeader(name, value);
      }
      let finished = false;
      const end = (): void => {
        if (finished) return; finished = true;
        this.counters[xhr.status >= 200 && xhr.status < 400 ? 'http_success_count' : 'http_failure_count']++;
        if (sdkOn) {
          try { this.call(() => { sdk.rum.addResource(key, { url, httpMethod: 'GET', statusCode: xhr.status }); sdk.rum.stopResource(key); }); this.counters.rum_resource_count++; }
          catch { this.counters.error_count++; }
        }
        this.xhr = undefined; resolve();
      };
      xhr.onload = xhr.onerror = xhr.ontimeout = xhr.onabort = end;
      xhr.send();
    });
  }

  update(dt: number): void {
    if (!this.running || !this.profile || this.stopping) return;
    const now = performance.now();
    if (dt > 0) this.frameTimes.push(dt * 1000);
    this.beginMeasurementIfReady();
    if (now-this.sampleStarted >= this.profile.measurement.sample_interval_ms) this.sample();
    if (this.phase === 'measured' && now-this.measuredStarted >= this.profile.workload.duration_seconds*1000) this.stop('completed');
  }
  private beginMeasurementIfReady(): void {
    if (!this.profile || this.phase !== 'warmup' || this.producing || this.stopping || performance.now()-this.started < this.profile.workload.warmup_seconds*1000) return;
    // Transition between complete samples, never between a Resource start/stop.
    this.sample(); this.phase = 'measured'; this.measuredStarted = performance.now();
    this.resetCounters(); this.frameTimes = []; this.replayCounters = {};
    this.event('start'); this.notify(`Measuring · ${this.scenario} · ${this.rate} sample/s`);
  }
  private event(phase: string): void {
    const duration = this.measuredStarted ? performance.now()-this.measuredStarted : 0;
    this.store?.append('stress.jsonl', { run_id: this.store.runID, scenario: this.scenario, phase, time_ms: Date.now(),
      metric: 'sample.generated', value: this.counters.generated, ...this.counters, duration_ms: duration,
      actual_rate_per_second: duration > 0 ? this.counters.generated*1000/duration : 0,
      api_call_avg_ns: this.apiCount ? this.apiSum/this.apiCount : null, api_call_p95_ns: this.quantile(.95), api_call_p99_ns: this.quantile(.99),
      api_quantile_method: 'log histogram upper edge, <=5% bin width; HTTP wait excluded',
      tags: { rate_per_sec: String(this.rate), thread_count: '1' }, accepted_count: null, uploaded_count: null });
  }
  private sample(): void {
    if (!this.store || !this.profile) return;
    const now = performance.now(), elapsed = now-this.sampleStarted, native = host<Row>('metrics');
    const cpu = typeof native.cpu_process_ms === 'number' ? native.cpu_process_ms : null;
    const cpuPct = cpu !== null && this.previousCPU !== null && elapsed > 0 ? (cpu-this.previousCPU)/elapsed*100 : null;
    const base = { run_id: this.store.runID, scenario: this.scenario, phase: this.phase, time_ms: Date.now(), elapsed_ms: now-this.started };
    const row = { ...base, ...native, sample_interval_ms: elapsed,
      cpu_process_pct_single_core: cpuPct, cpu_process_pct_total: cpuPct !== null ? cpuPct / Number(native.cpu_core_count || 1) : null };
    this.store.append('resource_samples.jsonl', row);
    if (this.phase === 'measured') this.resourceRows.push(row);
    const duration = this.frameTimes.reduce((a, b) => a+b, 0);
    this.store.append('frame_samples.jsonl', { ...base, source: 'Cocos_Component.update', render_target_fps: this.profile.engine.target_fps,
      render_effective_target_fps: Number(game.frameRate), frame_count: this.frameTimes.length, foreground_duration_ms: duration,
      render_fps: duration > 0 ? this.frameTimes.length*1000/duration : null, frame_times_ms: this.frameTimes,
      slow_frame_count: this.frameTimes.filter(value => value > 1500/Number(game.frameRate)).length });
    this.store.append('replay_samples.jsonl', { ...base, capture_target_fps: this.activeReplay ? this.profile.sdk_config.replay?.captureFps ?? null : null,
      ...this.replayCounters, image_payload_bytes: this.diagnosticSeen && this.replayBytesKnown ? this.replayCounters.image_payload_bytes ?? 0 : null,
      recorded_duration_ms: null, observation_window_ms: elapsed,
      observed_saved_fps: this.diagnosticSeen && elapsed > 0 ? (this.replayCounters.image_saved_count ?? 0)*1000/elapsed : null,
      source: 'alpha.7 benchmark observer; exact sampled recording interval unavailable',
      availability: this.diagnosticSeen ? 'observed' : 'unavailable' });
    if (this.phase === 'measured') this.event('sample');
    this.frameTimes = []; this.replayCounters = {}; this.previousCPU = cpu; this.sampleStarted = now;
  }
  private diagnostic(event: Row): void {
    this.diagnosticSeen = true;
    const increment = (key: string, count = 1): void => { this.replayCounters[key] = (this.replayCounters[key] ?? 0)+count; };
    if (event.type === 'capture_attempt') increment('capture_attempt_count');
    if (event.type === 'image_saved') { increment('image_saved_count'); if (typeof event.byteSize === 'number') increment('image_payload_bytes', event.byteSize); else this.replayBytesKnown = false; }
    if (event.type === 'segment_encoded' && typeof event.byteSize === 'number') increment('segment_payload_bytes', event.byteSize);
    if (event.type === 'capture_skipped') increment(`skip_${String(event.reason)}`);
  }
  stop(status = 'stopped'): void {
    if (!this.running || this.stopping) return;
    this.stopping = true; if (this.timer) clearTimeout(this.timer);
    if (status !== 'completed') this.xhr?.abort();
    void Promise.resolve(this.pending).then(() => {
      this.sample(); if (this.phase === 'measured') this.event('complete'); this.phase = 'drain';
      if (this.scenario !== 'baseline') sdk.replay.stop();
      setTimeout(() => this.finish(status), 3000);
    }).catch(() => this.finish('failed'));
    this.notify('Draining; finalizing structured artifacts…');
  }
  private finish(status: string): void {
    try {
      if (this.scenario !== 'baseline') {
        try { sdk.rum.stopView(); } finally { sdk.shutdown(); }
      }
    } catch { status = 'failed'; }
    finally {
      delete (globalThis as ObserverGlobal).__FT_COCOS_REPLAY_BENCHMARK_OBSERVER__;
      this.running = false; this.stopping = false;
      const resourceSummary: Row = { sample_count: this.resourceRows.length };
      for (const key of ['cpu_process_pct_total', 'cpu_process_pct_single_core', 'memory_phys_footprint_bytes', 'memory_resident_bytes', 'memory_pss_kb', 'thread_count']) {
        const values = this.resourceRows.filter(row => typeof row[key] === 'number' && typeof row.sample_interval_ms === 'number');
        const coverage = values.reduce((sum, row) => sum + Number(row.sample_interval_ms), 0);
        resourceSummary[`${key}_avg`] = coverage ? values.reduce((sum,row) => sum+Number(row[key])*Number(row.sample_interval_ms),0)/coverage : null;
        resourceSummary[`${key}_max`] = values.length ? Math.max(...values.map(row => Number(row[key]))) : null;
      }
      this.store?.write('resource_summary.json', { run_id: this.store.runID, scenario_summaries: { [this.scenario]: resourceSummary } });
      this.store?.write('summary.json', { run_id: this.store.runID, status, duration_ms: performance.now()-this.started,
        stress_generated_count: this.counters.generated, performance_eligible: false, upload_evidence: 'unavailable' });
      this.notify(`${status} · ${this.store?.runID}`);
    }
  }
}
