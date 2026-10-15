import type { GameEvent } from './GameSimulation';
import { Camera, game, sys } from 'cc';
import { guanceSdk as baseSdk } from '@cloudcare/cocos-sdk/creator3';
import { withSessionReplay } from '@cloudcare/cocos-session-replay/creator3';
import { host, NativeRunStore } from './NativeHost';
import { PerfProfile, Scenario, validateProfile } from './PerfProfile';
import { BUSINESS_SCHEDULER, DurationHistogram, LoadScheduler, SCHEDULER, WORKLOAD_REVISION } from './LoadScheduler';
import { BUSINESS_ADMISSION, GAME_LOG_MESSAGE, GAME_WORKLOAD, GAME_WORKLOAD_RESERVED, GameBudgetKey, GameStep, GameWorkload } from './GameWorkload';

const sdk = withSessionReplay(baseSdk);
type Row = Record<string, unknown>;
type ObserverGlobal = typeof globalThis & { __FT_COCOS_REPLAY_BENCHMARK_OBSERVER__?: (event: Row) => void };
export interface PrivateConnection { datakitUrl: string; datawayUrl: string; clientToken: string; rumAppId: string; httpUrl: string; httpWorkloadId: string }
export type RunStatus = 'completed' | 'stopped' | 'failed' | 'upload_pending';
export interface RunLinks { baselineRunId?: string; replayControlRunId?: string }

export class PerfRun {
  running = false;
  hasStartedSDK = false;
  onGameStep: (step: GameStep) => boolean = () => false;
  onGamePhase: () => void = () => {};
  private gamePlan?: GameWorkload;
  private preparedBudget: Partial<Record<GameBudgetKey, number>> = {};
  private get scripted(): boolean { return this.profile?.scenario_workload?.kind === 'gameplay_scripted_v1'; }
  private get reservedBusiness(): boolean { return this.profile?.scenario_workload?.admission_policy === 'business_reserved_v2'; }
  private get schedulerIdentity(): string { return this.reservedBusiness ? BUSINESS_SCHEDULER : SCHEDULER; }
  private get workloadRevision(): string { return this.scripted ? (this.reservedBusiness ? GAME_WORKLOAD_RESERVED : GAME_WORKLOAD) : WORKLOAD_REVISION; }
  private get gameTier(): 'light' | 'medium' { return this.rate === 1 ? 'light' : 'medium'; }
  get gameplayPhase(): string { return this.running && !this.stopping && this.scheduler ? this.phase : 'idle'; }
  private store?: NativeRunStore;
  private profile?: PerfProfile;
  private scenario: Scenario = 'baseline';
  private phase = 'warmup';
  private started = 0;
  private drainStarted?: number;
  private uploadDrain = { version: 1, soft_seconds: 120, step_seconds: 30,
    hard_seconds: 300, sample_seconds: 1, empty_samples: 3 };
  private sampleStarted = 0;
  private previousCPU: number | null = null;
  private frameTimes: number[] = [];
  private counters: Record<string, number> = {};
  private replayCounters: Record<string, number> = {};
  private replayBytesKnown = true;
  private replaySegmentBytesKnown = true;
  private diagnosticSeen = false;
  private requests = new Map<XMLHttpRequest, () => void>();
  private stopping = false;
  private scheduler?: LoadScheduler;
  private sampleDurations = new DurationHistogram();
  private sdkDurations = new DurationHistogram();
  private httpDurations = new DurationHistogram();
  private privateConnection?: PrivateConnection;
  private rate = 20;
  private generation = 0;
  private engineWindow: Record<string, number> = {};
  private engineDurations = new DurationHistogram();
  private finalStress: Row = {};
  private resourceRows: Row[] = [];
  private activeReplay = false;
  private sequence = 0;
  private hostLaunchID?: string;
  private gameState = { round: 1, score: 0, player_y: 0, stage: 'battle' };
  private trafficStart: Row | null = null;
  private uploadCompletion: Row | null = null;
  private monitorFinishing = false;
  private stopReason?: string;
  private runsInProcess = 0;
  constructor(private readonly notify: (message: string) => void,
              private readonly completed: (status: RunStatus, runID?: string) => void = () => {}) {}

  start(input: PerfProfile, scenario: Scenario, camera: Camera, effectiveEngine: Row,
        connection: PrivateConnection, replayEnabled: boolean, baselineRate?: number, links: RunLinks = {},
        hostLaunchID?: string): void {
    if (this.running) throw new Error('A run is already active');
    if (this.runsInProcess) throw new Error('Restart this process through the host runner after verified upload settlement');
    if (this.hasStartedSDK && scenario === 'baseline') throw new Error('Restart the process before SDK-off baseline');
    const gate = host<Row>('gate');
    const p = validateProfile(input);
    if (p.execution?.native_platform && p.execution.native_platform !== (sys.os === sys.OS.IOS ? 'ios' : 'android'))
      throw new Error('Matrix case targets another native platform');
    const requestedBaselineRate = baselineRate ?? p.execution?.baseline_rate_per_second ?? p.workload.light_rate_per_second;
    if (!Number.isInteger(requestedBaselineRate) || requestedBaselineRate < 1 || requestedBaselineRate > 500)
      throw new Error('Baseline rate requires an integer from 1 to 500');
    if (p.scenario_workload?.kind === 'gameplay_scripted_v1' && ![1, p.workload.medium_rate_per_second].includes(requestedBaselineRate))
      throw new Error('Scripted baseline must match Light or Medium');
    if (p.execution && (p.execution.scenario !== scenario || p.execution.replay_enabled !== replayEnabled || p.execution.baseline_rate_per_second !== requestedBaselineRate))
      throw new Error('Execution controls differ from the selected matrix case');
    if (!/^https?:\/\//.test(connection.httpUrl)) throw new Error('Provide a controlled HTTP workload URL');
    if (connection.datakitUrl && (connection.datawayUrl || connection.clientToken))
      throw new Error('Datakit and Dataway connection inputs conflict');
    if (connection.clientToken && !connection.clientToken.trim()) throw new Error('Client token must not be blank');
    if (!!connection.datawayUrl !== !!(connection.clientToken ?? '').trim())
      throw new Error('Dataway URL and client token must be supplied together');
    if (connection.datakitUrl && !/^https?:\/\//.test(connection.datakitUrl)) throw new Error('Datakit URL must be HTTP(S)');
    if (connection.datawayUrl && !/^https?:\/\//.test(connection.datawayUrl)) throw new Error('Dataway URL must be HTTP(S)');
    if (scenario !== 'baseline' && (!(connection.datakitUrl || connection.datawayUrl) || !connection.rumAppId.trim()))
      throw new Error('Provide an SDK connection and platform RUM app ID privately');
    this.profile = p; this.privateConnection = connection; this.scenario = scenario; this.hostLaunchID = hostLaunchID;
    this.uploadDrain = p.execution?.upload_drain ?? this.uploadDrain;
    this.rate = scenario === 'baseline' ? requestedBaselineRate : scenario === 'sdk_medium' ? p.workload.medium_rate_per_second : p.workload.light_rate_per_second;
    const id = `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    this.store = new NativeRunStore(id);
    this.runsInProcess++;
    const device = host<Row>('metrics', { run_id: id });
    const identity = Object.fromEntries(['native_platform', 'model', 'os_version', 'cpu_core_count', 'simulator', 'display_maximum_fps'].map(key => [key, device[key] ?? null]));
    this.previousCPU = typeof device.cpu_process_ms === 'number' ? device.cpu_process_ms : null;
    this.started = performance.now(); this.sampleStarted = this.started; this.phase = 'warmup';
    this.resetCounters(); this.frameTimes = []; this.replayCounters = {}; this.resourceRows = []; this.drainStarted = undefined; this.diagnosticSeen = false; this.replayBytesKnown = true; this.replaySegmentBytesKnown = true;
    this.running = true; this.stopping = false; this.sequence = 0; this.generation++; this.finalStress = {};
    this.requests.clear(); this.scheduler = undefined; this.engineWindow = {}; this.engineDurations = new DurationHistogram();
    this.trafficStart = null; this.uploadCompletion = null; this.monitorFinishing = false; this.stopReason = undefined;
    const sdkConfig = JSON.parse(JSON.stringify(p.sdk_config)) as PerfProfile['sdk_config'];
    if (!replayEnabled) delete sdkConfig.replay;
    this.activeReplay = scenario !== 'baseline' && !!sdkConfig.replay;
    const publicSDKConfig = JSON.parse(JSON.stringify(sdkConfig));
    try {
    const metadata: Row = {
      schema_version: 3, run_id: id, platform: 'cocos', native_platform: sys.os === sys.OS.IOS ? 'ios' : 'android',
      scenario, package: device.package ?? null, host_launch_id: hostLaunchID ?? null,
      start_time_ms: Date.now(), creator_version: p.creator_version, sdk_versions: p.dependencies,
      matrix_case_id: p.execution?.matrix_case_id ?? null, baseline_case_id: p.execution?.baseline_case_id ?? null,
      baseline_run_id: links.baselineRunId ?? p.execution?.baseline_run_id ?? null,
      replay_control_run_id: links.replayControlRunId ?? p.execution?.replay_control_run_id ?? null,
      ios_gate_evidence_digest: gate.status === 'verified' ? gate.evidence_digest : null,
      acceptance_gate: gate.status ?? 'pending', execution_policy: 'exploratory_preserved_storage_v1',
      process_boundary: p.execution?.process_boundary ?? null,
      isolation_evidence: { version: 1, launch_id: hostLaunchID ?? null,
        process_id: device.process_id ?? null,
        sdk_initialized_before_run: this.hasStartedSDK, performance_runs_in_process: this.runsInProcess },
      native_sdk_versions: device.native_sdk_versions ?? null,
      sdk_connection_mode: scenario === 'baseline' ? 'not_initialized' : connection.datawayUrl ? 'dataway' : 'datakit',
      sdk_version: '0.1.0-alpha.7', session_replay_version: '0.1.0-alpha.7', device: identity,
      build_type: device.build_type ?? null, build_identity: device.build_identity ?? null,
      measurement_contract: { version: 1, collector_version: 'cocos-native-collectors-v4',
        cpu_total_denominator: 'cpu_core_count', resource_phase: 'measured', resource_aggregation: 'duration_weighted',
        scheduler: this.schedulerIdentity, execution_model: 'single_engine_thread_logical_lanes_async_http',
        sample_unit: p.engine.scene === 'gameplay_2d' ? 'game_state_sync_request' : 'producer_iteration_attempt', event_count_scope: 'generated_calls_not_delivery',
        throughput_window: 'measured_including_inflight_completion', warmup_seconds: p.workload.warmup_seconds, drain_seconds: this.uploadDrain.hard_seconds,
        workload_revision: this.workloadRevision, producer_count: p.workload.producer_count ?? 8,
        ...(this.scripted ? { sample_unit: 'scripted_input_attempt' } : {}),
        max_inflight_samples: p.workload.max_inflight_samples ?? 256, http_fixture: connection.httpWorkloadId || 'unverified' },
      environment: { thermal_state: device.thermal_state ?? null, low_power_mode: device.low_power_mode ?? null },
      requested_config: { ...p, configuration_only: false, replay_enabled: replayEnabled },
      resolved_config: { engine: effectiveEngine, sdk: publicSDKConfig,
        rate_per_second: this.rate, producer_threads: 1, producer_count: p.workload.producer_count ?? 8 },
      applied_config: { schema_version: 1, evidence_level: 'initialization_not_completed',
        sdk_initialized: false, runtime_verified: false },
      workload_definition: { schema_version: 1, implementation_id: this.workloadRevision,
        ...(this.scripted ? { tier: this.gameTier, load_basis: 'scripted_budget_v1', cycle_seconds: 60,
          battle_seconds: 45, results_seconds: 15, light_rate_semantics: 'tier_selector_1_not_issued_rate',
          budget_scope: 'prepared_inputs_and_completed_HTTP_not_SDK_delivery', log_message_bytes: 256,
          planned_budgets: new GameWorkload(p.workload.duration_seconds * 1000, this.gameTier, this.rate, this.reservedBusiness).budgets(),
          http_response_body_bytes: 4096, network_images: 0, graphics: 'procedural_no_downloaded_textures',
          late_input_policy: this.reservedBusiness ? 'business_1000ms_pressure_250ms_reserved_capacity' : 'skip_after_250ms_no_catch_up_business_commands',
          ...(this.reservedBusiness ? { business_admission: { ...BUSINESS_ADMISSION, deadline_scope: 'admission_not_HTTP_completion' } } : {}),
          touch_during_run: 'disabled' } : {}),
        sample_unit: p.engine.scene === 'gameplay_2d' ? 'game_state_sync_request' : 'producer_iteration_attempt', target_rate_scope: 'total_across_logical_lanes',
        scheduler: this.schedulerIdentity, admission_limit_per_turn: 32, producer_threads: 1,
        producer_count: p.workload.producer_count ?? 8, max_inflight_samples: p.workload.max_inflight_samples ?? 256,
        http_fixture_id: connection.httpWorkloadId || 'unverified', http_method: 'GET',
        http_request_body_bytes: 0, http_timeout_ms: 5000, http_response_body_policy: this.scripted ? 'require_exact_4096_ASCII_bytes' : 'xhr_completion_without_byte_collector',
        http_requests_per_sample: this.scripted || sdkConfig.rum ? 1 : 0, sdk_error_index_modulus: this.scripted ? 100 : p.engine.scene === 'gameplay_2d' ? null : 50,
        gameplay_telemetry: this.scripted ? 'fixed_business_script_medium_mixed_inputs_safe_errors_replace_synthetic_actions' : p.engine.scene === 'gameplay_2d' ? 'command_actions_hit_and_round_logs_battle_results_views_no_synthetic_errors' : null,
        log_message: p.engine.scene === 'gameplay_2d' ? 'gameplay_outcome' : 'Synthetic performance event', log_operation: sdkConfig.logger ? (p.engine.scene === 'gameplay_2d' ? 'game_hits_and_rounds_when_sdk_on' : 'manual_logger_when_sdk_on') : 'disabled',
        action_operation: sdkConfig.rum ? (p.engine.scene === 'gameplay_2d' ? 'actual_game_commands_and_outcomes_when_sdk_on' : 'manual_rum_action_when_sdk_on') : 'disabled',
        resource_operation: sdkConfig.rum ? 'manual_start_add_stop_xhr_when_sdk_on' : 'disabled',
        trace_operation: sdkConfig.trace && sdkConfig.rum ? 'manual_headers_when_sdk_on' : 'disabled',
        error_operation: this.scripted ? 'medium_safe_errors_replace_synthetic_actions_protect_business' : sdkConfig.rum && p.engine.scene !== 'gameplay_2d' ? 'manual_error_after_http_completion_when_index_multiple_of_50' : 'disabled',
        phase_policy: 'separate_warmup_and_measured', scene: effectiveEngine,
        ...(this.scripted ? { sample_unit: 'scripted_input_attempt',
          planned_sample_count: new GameWorkload(p.workload.duration_seconds * 1000, this.gameTier, this.rate, this.reservedBusiness).size,
          planned_duration_ms: p.workload.duration_seconds * 1000,
          log_message: GAME_LOG_MESSAGE, log_operation: 'scripted_prepared_logs_manual_logger_when_sdk_on',
          action_operation: 'scripted_prepared_actions_manual_rum_when_sdk_on',
          trace_operation: sdkConfig.trace && sdkConfig.rum ? 'manual_headers_when_sdk_on' : 'disabled' } : {}) },
      effective_config: { engine: effectiveEngine, sdk: scenario === 'baseline' ? { sdk_initialized: false } : publicSDKConfig }, engine: effectiveEngine,
      http_workload_id: connection.httpWorkloadId || null, cache_isolation: this.store.cacheIsolation, performance_eligible: false,
      storage_initialization: { schema_version: 1, source: 'native_host_run_history_marker',
        first_run_in_host_storage: this.store.firstRunInHostStorage },
      performance_eligibility_reason: 'Native build type, device and complete measurement gate require host-side audit',
      config: { duration_seconds: p.workload.duration_seconds, rate_per_second: this.rate, thread_count: 1,
        producer_count: p.workload.producer_count ?? 8, max_inflight_samples: p.workload.max_inflight_samples ?? 256,
        enable_log: !!sdkConfig.logger, enable_rum: !!sdkConfig.rum, enable_trace: !!sdkConfig.trace, enable_session_replay: !!sdkConfig.replay },
      capabilities: { diagnostics_source: 'shared_native_FTDiagnostics', replay_capture_source: 'alpha.7 benchmark observer', sdk_inner_log: 'unavailable' },
    };
    this.store.write('run.json', metadata);
    this.store.write('summary.json', { run_id: id, host_launch_id: hostLaunchID ?? null, status: 'running' });
    const monitoring = host<Row>('monitoring_start', { run_id: id, sdk_enabled: scenario !== 'baseline' });
    this.awaitMonitor(monitoring, ['active', 'not_required'], () => {
      if (this.stopping) return;
      try {
      this.trafficStart = host<Row>('monitoring_status', { run_id: id }).snapshot as Row ?? null;
      if (scenario !== 'baseline') {
        this.hasStartedSDK = true;
        if (connection.datawayUrl) {
          sdkConfig.sdk.datawayUrl = connection.datawayUrl;
          sdkConfig.sdk.clientToken = connection.clientToken;
        } else {
          sdkConfig.sdk.datakitUrl = connection.datakitUrl;
        }
        if (sdkConfig.rum) {
          if (sys.os === sys.OS.IOS) sdkConfig.rum.iosAppId = connection.rumAppId;
          else sdkConfig.rum.androidAppId = connection.rumAppId;
        }
        const generation = this.generation;
        (globalThis as ObserverGlobal).__FT_COCOS_REPLAY_BENCHMARK_OBSERVER__ = event => {
          if (this.running && generation === this.generation) this.diagnostic(event);
        };
        sdk.setReplayCamera(camera); sdk.start(sdkConfig);
        if (sdkConfig.rum) sdk.rum.startView(`perf.${scenario}`, { run_id: id });
      }
      metadata.applied_config = { schema_version: 1,
        evidence_level: scenario === 'baseline' ? 'sdk_not_initialized' : 'public_initialization_returned',
        source: 'PerfRun.start public API boundary', runtime_verified: false,
        sdk_initialized: scenario !== 'baseline', engine: effectiveEngine,
        sdk: scenario === 'baseline' ? { sdk_initialized: false } : publicSDKConfig };
      this.store!.write('run.json', metadata);
      this.compat('sdk.init', scenario === 'baseline' ? 'skipped' : 'passed', 'Public initialization returned; ingestion requires transport/server evidence');
      this.compat('destructive.crash_anr', 'skipped', 'Destructive triggers disabled');
      this.compat('native.sync_tuning', 'unsupported', 'Standalone JS API does not expose page size, compression or sync interval');
      this.compat('cocos.scene.configuration', 'passed', `Applied ${String(effectiveEngine.scene)}; requested/applied engine settings are recorded`);
      this.compat('cocos.replay.capture', this.activeReplay ? 'pending' : 'skipped', 'Recorder observations are reported separately from requested capture FPS');
      this.beginPhase(false);
      this.notify(`Warmup · ${id}`);
      } catch { this.finish('failed'); }
    });
    } catch (error) {
      try { this.compat('sdk.init', 'failed', error instanceof Error ? error.name : 'Initialization failed'); }
      finally { if (this.scheduler) this.stop('failed'); else this.finish('failed'); }
      throw error;
    }
  }

  private awaitMonitor(initial: Row, ready: string[], done: (state: Row) => void, failed?: () => void): void {
    const generation = this.generation, deadline = performance.now() + 10000;
    const poll = (state: Row): void => {
      if (!this.running || generation !== this.generation) return;
      if (ready.includes(String(state.state))) { done(state); return; }
      if (state.state === 'failed' || performance.now() >= deadline) {
        this.compat('native.diagnostics', 'failed', String(state.reason ?? 'Native diagnostics timed out'));
        this.uploadCompletion = { run_id: this.store!.runID, status: 'monitoring_failed', next_round_blocked: true };
        if (failed) failed(); else this.finish('failed');
        return;
      }
      setTimeout(() => {
        try { poll(host<Row>('monitoring_status', { run_id: this.store!.runID })); }
        catch { poll({ state: 'failed', reason: 'Native diagnostics unavailable' }); }
      }, 100);
    };
    poll(initial);
  }

  private compat(caseID: string, status: string, reason: string): void {
    this.store?.append('compatibility.jsonl', { run_id: this.store.runID, case_id: caseID, name: caseID, status, reason, start_time_ms: Date.now(), duration_ms: 0, details: {} });
  }
  private resetCounters(): void {
    this.counters = { generated: 0, log_count: 0, rum_action_count: 0, rum_resource_count: 0, rum_error_count: 0, error_count: 0, http_success_count: 0, http_failure_count: 0 };
    this.gameState = { round: 1, score: 0, player_y: 0, stage: 'battle' };
    this.preparedBudget = {};
    if (this.profile?.engine.scene === 'gameplay_2d') {
      for (const name of ['move', 'fire', 'hit', 'round_start', 'round_complete']) this.counters[`game_${name}_count`] = 0;
    }
    this.sampleDurations = new DurationHistogram(); this.sdkDurations = new DurationHistogram(); this.httpDurations = new DurationHistogram();
  }
  private call(action: () => void): void {
    const started = performance.now();
    try { action(); } finally { this.sdkDurations.add(performance.now()-started); }
  }
  private beginPhase(measured: boolean): void {
    if (this.stopping || !this.running || !this.profile) return;
    if (measured) {
      this.trafficEvent('warmup');
      this.sample(); this.phase = 'measured';
      this.resetCounters(); this.frameTimes = []; this.replayCounters = {}; this.engineWindow = {};
      this.engineDurations = new DurationHistogram(); this.diagnosticSeen = false; this.replayBytesKnown = true; this.replaySegmentBytesKnown = true;
      this.trafficStart = host<Row>('monitoring_status', { run_id: this.store!.runID }).snapshot as Row ?? null;
    }
    const generation = this.generation;
    const duration = (measured ? this.profile.workload.duration_seconds : this.profile.workload.warmup_seconds)*1000;
    this.gamePlan = this.scripted ? new GameWorkload(duration, this.gameTier, this.rate, this.reservedBusiness) : undefined;
    const scheduler = new LoadScheduler(this.rate,
      duration,
      this.profile.workload.producer_count ?? 8, this.profile.workload.max_inflight_samples ?? 256,
      (index, lane) => this.produce(index, lane), this.gamePlan,
      row => this.store!.append('business-schedule.jsonl', { ...row, run_id: this.store!.runID,
        measurement_phase: this.phase, workload_revision: this.workloadRevision,
        deadline_scope: 'admission_not_HTTP_completion', operation: this.gamePlan!.step(row.index - 1).name }));
    this.scheduler = scheduler;
    this.onGamePhase();
    // start event precedes the first admission and uses an explicit empty count.
    scheduler.start(() => { if (measured) {
      this.event('start'); this.notify(`Measuring · ${this.scenario} · ${this.scripted && this.gameTier === 'light' ? '30 steps/min' : `${this.rate} sample/s`}`);
    } });
    void scheduler.done.then(() => {
      if (this.stopping || !this.running || this.generation !== generation || this.scheduler !== scheduler) return;
      if (measured) this.stop('completed'); else this.beginPhase(true);
    });
  }
  gameEvent(event: GameEvent): void {
    if (this.gameplayPhase === 'idle' || this.profile?.engine.scene !== 'gameplay_2d') return;
    this.gameState = {round: event.round, score: event.score, player_y: event.player_y ?? 0, stage: event.stage ?? 'battle'};
    const key = `game_${event.type}_count`; this.counters[key] = (this.counters[key] ?? 0) + 1;
    this.store!.append('gameplay.jsonl', {run_id: this.store!.runID, phase: this.phase, ...event});
    if (this.scenario === 'baseline') return;
    if (this.scripted) return; // Collision evidence stays separate from the fixed SDK input budget.
    const tags = {run_id: this.store!.runID, round: event.round, score: event.score, input_source: event.source};
    try {
      if (this.profile.sdk_config.rum) {
        if (event.type === 'round_start' || event.type === 'round_complete') {
          this.call(() => { sdk.rum.stopView(); sdk.rum.startView(event.type === 'round_start' ? 'game.battle' : 'game.results', tags); });
        }
        this.call(() => sdk.rum.addAction(`game.${event.type}`, event.source === 'touch' ? 'touch' : 'gameplay', tags));
        this.counters.rum_action_count++;
      }
      if (this.profile.sdk_config.logger && ['hit','round_start','round_complete'].includes(event.type)) {
        this.call(() => sdk.logger.log(`game.${event.type}`, 'info', tags)); this.counters.log_count++;
      }
    } catch { this.counters.error_count++; }
  }
  private async produceGame(index: number, lane: number, sdkOn: boolean): Promise<boolean> {
    const step = this.gamePlan!.step(index - 1), config = this.profile!.sdk_config;
    const tags = { run_id: this.store!.runID, index, logical_lane: lane, cycle: step.cycle,
      phase: this.phase, workload_revision: this.workloadRevision, operation: step.name };
    const prepared = (key: GameBudgetKey) => { this.preparedBudget[key] = (this.preparedBudget[key] ?? 0) + 1; };
    if (step.command && !this.onGameStep(step)) throw new Error('Game command adapter unavailable');
    if (step.command === 'move') prepared('moves'); if (step.command === 'fire') prepared('fires');
    if (step.view) {
      prepared('views'); prepared('rounds');
      if (sdkOn && config.rum) this.call(() => {
        sdk.rum.stopView(); sdk.rum.startView(`patrol.${step.command}`, tags);
      });
    }
    if (step.log) {
      prepared('logs');
      if (sdkOn && config.logger) { this.call(() => sdk.logger.log(GAME_LOG_MESSAGE, 'info', tags)); this.counters.log_count++; }
    }
    if (step.action) {
      prepared('actions');
      if (sdkOn && config.rum) { this.call(() => sdk.rum.addAction(step.name, step.command ? 'gameplay' : 'synthetic', tags)); this.counters.rum_action_count++; }
    }
    if (step.error) {
      prepared('errors');
      if (sdkOn && config.rum) {
        this.call(() => sdk.rum.addError('Synthetic patrol error', 'Safe benchmark input; no exception thrown', 'synthetic', 'run', tags));
        this.counters.rum_error_count++;
      }
    }
    this.store!.append('workload-inputs.jsonl', { ...step, ...tags, prepared: true, sdk_enabled: sdkOn });
    const success = await this.request(`${this.store!.runID}-${++this.sequence}`, sdkOn && !!config.rum);
    if (success) { prepared('http'); prepared('steps'); }
    return success;
  }

  private async produce(index: number, lane: number): Promise<boolean> {
    const started = performance.now();
    const sdkOn = this.scenario !== 'baseline', config = this.profile!.sdk_config;
    this.counters.generated++;
    const gameplay = this.profile!.engine.scene === 'gameplay_2d';
    const tags = { run_id: this.store!.runID, index, logical_lane: lane };
    try {
      if (this.gamePlan) return await this.produceGame(index, lane, sdkOn);
      if (config.logger && sdkOn && !gameplay) { this.call(() => sdk.logger.log('Synthetic performance event', 'info', tags)); this.counters.log_count++; }
      if (config.rum) {
        if (sdkOn && !gameplay) { this.call(() => sdk.rum.addAction('PerfStressAction', 'stress', tags)); this.counters.rum_action_count++; }
        const success = await this.request(`${this.store!.runID}-${++this.sequence}`, sdkOn);
        if (index % 50 === 0 && sdkOn && !gameplay) { this.call(() => sdk.rum.addError('Synthetic error', 'No crash triggered', 'synthetic', 'run', tags)); this.counters.rum_error_count++; }
        return success;
      }
      return true;
    } catch { this.counters.error_count++; return false; }
    finally { this.sampleDurations.add(performance.now()-started); }
  }
  private request(key: string, sdkOn: boolean): Promise<boolean> {
    const base = this.privateConnection!.httpUrl;
    const url = this.profile!.engine.scene === 'gameplay_2d'
      ? `${base}${base.includes('?') ? '&' : '?'}game_op=state_sync&sequence=${this.sequence}&round=${this.gameState.round}&score=${this.gameState.score}&player_y=${Math.round(this.gameState.player_y)}&stage=${this.gameState.stage}` : base;
    return new Promise(resolve => {
      const xhr = new XMLHttpRequest();
      let finished = false, resourceStarted = false, httpStarted: number | undefined;
      const end = (success: boolean): void => {
        if (finished) return; finished = true;
        if (httpStarted !== undefined) this.httpDurations.add(performance.now()-httpStarted);
        this.counters[success ? 'http_success_count' : 'http_failure_count']++;
        if (resourceStarted) {
          try { this.call(() => {
            try { sdk.rum.addResource(key, { url, httpMethod: 'GET', statusCode: xhr.status }); }
            finally { sdk.rum.stopResource(key); }
          }); this.counters.rum_resource_count++; }
          catch { this.counters.error_count++; success = false; }
        }
        this.requests.delete(xhr); resolve(success);
      };
      this.requests.set(xhr, () => { try { xhr.abort(); } finally { end(false); } });
      xhr.onload = () => end(xhr.status >= 200 && xhr.status < 400 &&
        (!this.scripted || (typeof xhr.responseText === 'string' && xhr.responseText.length === 4096 && /^[\x00-\x7f]*$/.test(xhr.responseText))));
      xhr.onerror = xhr.ontimeout = xhr.onabort = () => end(false);
      try {
        xhr.open('GET', url); xhr.timeout = 5000;
        if (sdkOn) {
          this.call(() => sdk.rum.startResource(key)); resourceStarted = true;
          if (this.profile!.sdk_config.trace) this.call(() => {
            for (const [name, value] of Object.entries(sdk.trace.getHeaders(url, key))) xhr.setRequestHeader(name, value);
          });
        }
        httpStarted = performance.now(); xhr.send();
      } catch { end(false); }
    });
  }

  update(dt: number, engine?: Record<string, number>): void {
    if (!this.running || !this.profile || this.stopping) return;
    if (dt > 0) this.frameTimes.push(dt * 1000);
    if (engine) {
      this.engineDurations.add(engine.update_ms);
      for (const key of ['created_nodes', 'destroyed_nodes', 'transform_updates'])
        this.engineWindow[key] = (this.engineWindow[key] ?? 0) + (engine[key] ?? 0);
      for (const key of ['pool_acquire_count', 'pool_release_count', 'pool_miss_count'])
        if (typeof engine[key] === 'number') this.engineWindow[key] = (this.engineWindow[key] ?? 0) + engine[key];
      if (typeof engine.active_nodes === 'number')
        this.engineWindow.active_nodes = Math.max(this.engineWindow.active_nodes ?? 0, engine.active_nodes);
      if (typeof engine.scene_child_nodes === 'number') this.engineWindow.scene_child_nodes = engine.scene_child_nodes;
    }
    if (performance.now()-this.sampleStarted >= this.profile.measurement.sample_interval_ms) this.sample();
  }
  private event(phase: string): void {
    const stats = this.scheduler?.snapshot() ?? {};
    const row = { run_id: this.store!.runID, scenario: this.scenario, phase, time_ms: Date.now(),
      metric: 'sample.generated', value: this.counters.generated, ...this.counters, ...stats,
      measurement_contract_version: 1, scheduler: this.schedulerIdentity,
      ...(this.gamePlan ? { workload_revision: this.workloadRevision, load_basis: 'scripted_budget_v1',
        planned_duration_ms: this.gamePlan.duration_ms, workload_budgets: Object.fromEntries(
          Object.entries(this.gamePlan.budgets()).map(([key, planned]) => [key, { planned, completed: this.preparedBudget[key as GameBudgetKey] ?? 0 }])) } : {}),
      ...this.sampleDurations.fields('sample_duration', 'admitted_sample_including_http_and_sdk_calls'),
      ...this.sdkDurations.fields('sdk_api_duration', 'logger_log_rum_action_error_resource_groups_trace_headers_excluding_http_wait'),
      ...this.httpDurations.fields('http_duration', 'xhr_send_to_load_error_timeout_abort'),
      tags: { rate_per_sec: String(this.rate), thread_count: '1' }, uploaded_count: null,
      measurement_phase: this.phase,
      sdk_traffic_window: phase === 'complete' ? { start: this.trafficStart ?? {},
        end: host<Row>('monitoring_status', { run_id: this.store!.runID }).snapshot ?? {} } : undefined };
    this.store!.append('stress.jsonl', row);
    if (phase === 'complete') this.finalStress = row;
  }
  private trafficEvent(phase: string): void {
    const end = host<Row>('monitoring_status', { run_id: this.store!.runID }).snapshot ?? {};
    this.store!.append('stress.jsonl', { run_id: this.store!.runID, scenario: this.scenario,
      phase: 'diagnostics_window', measurement_phase: phase, time_ms: Date.now(),
      sdk_traffic_window: { start: this.trafficStart ?? {}, end } });
    this.trafficStart = end as Row;
  }
  private sample(): void {
    if (!this.store || !this.profile) return;
    const now = performance.now(), elapsed = now-this.sampleStarted, native = host<Row>('metrics', { run_id: this.store.runID });
    const cpu = typeof native.cpu_process_ms === 'number' ? native.cpu_process_ms : null;
    const cpuPct = cpu !== null && this.previousCPU !== null && elapsed > 0 ? (cpu-this.previousCPU)/elapsed*100 : null;
    const base = { run_id: this.store.runID, scenario: this.scenario, phase: this.phase, time_ms: Date.now(), elapsed_ms: now-this.started };
    const row = { ...base, ...native, sample_interval_ms: elapsed,
      cpu_process_pct_single_core: cpuPct, cpu_process_pct_total: cpuPct !== null ? cpuPct / Number(native.cpu_core_count || 1) : null };
    this.store.append('resource_samples.jsonl', row);
    if (this.phase === 'measured') this.resourceRows.push(row);
    const duration = this.frameTimes.reduce((a, b) => a+b, 0);
    this.store.append('frame_samples.jsonl', { ...base, sample_interval_ms: elapsed,
      slow_frame_threshold_ms: 1500/Number(game.frameRate),
      source: 'Cocos_Component.update', render_target_fps: this.profile.engine.target_fps,
      render_effective_target_fps: Number(game.frameRate), frame_count: this.frameTimes.length, foreground_duration_ms: duration,
      render_fps: duration > 0 ? this.frameTimes.length*1000/duration : null, frame_times_ms: this.frameTimes,
      cocos_scene: this.profile.engine.scene, ...this.engineWindow,
      ...this.engineDurations.fields('scene_update_duration', 'PerfScene.update_engine_thread_excluding_render_and_sdk'),
      slow_frame_count: this.frameTimes.filter(value => value > 1500/Number(game.frameRate)).length });
    this.store.append('replay_samples.jsonl', { ...base, capture_target_fps: this.activeReplay ? this.profile.sdk_config.replay?.captureFps ?? null : null,
      ...this.replayCounters,
      image_saved_count: this.diagnosticSeen ? this.replayCounters.image_saved_count ?? 0 : null,
      segment_payload_bytes: this.diagnosticSeen && this.replaySegmentBytesKnown ? this.replayCounters.segment_payload_bytes ?? 0 : null,
      payload_scope: 'saved_image_and_encoded_segment_before_transport',
      upload_bytes: null, upload_availability: 'not_collected',
      image_payload_bytes: this.diagnosticSeen && this.replayBytesKnown ? this.replayCounters.image_payload_bytes ?? 0 : null,
      recorded_duration_ms: null, observation_window_ms: elapsed,
      observed_saved_fps: this.diagnosticSeen && elapsed > 0 ? (this.replayCounters.image_saved_count ?? 0)*1000/elapsed : null,
      source: 'alpha.7 benchmark observer; exact sampled recording interval unavailable',
      availability: this.diagnosticSeen ? 'observed' : 'unavailable' });
    if (this.phase === 'measured') this.event('sample');
    this.frameTimes = []; this.replayCounters = {}; this.replayBytesKnown = true; this.replaySegmentBytesKnown = true; this.engineWindow = {}; this.engineDurations = new DurationHistogram(); this.previousCPU = cpu; this.sampleStarted = now;
  }
  private diagnostic(event: Row): void {
    this.diagnosticSeen = true;
    const increment = (key: string, count = 1): void => { this.replayCounters[key] = (this.replayCounters[key] ?? 0)+count; };
    if (event.type === 'capture_attempt') increment('capture_attempt_count');
    if (event.type === 'image_saved') { increment('image_saved_count'); if (typeof event.byteSize === 'number' && Number.isFinite(event.byteSize) && event.byteSize >= 0) increment('image_payload_bytes', event.byteSize); else this.replayBytesKnown = false; }
    if (event.type === 'segment_encoded') { if (typeof event.byteSize === 'number' && Number.isFinite(event.byteSize) && event.byteSize >= 0) increment('segment_payload_bytes', event.byteSize); else this.replaySegmentBytesKnown = false; }
    if (event.type === 'capture_skipped') increment(`skip_${String(event.reason)}`);
  }
  stop(status: RunStatus = 'stopped', reason?: string): void {
    if (!this.running || this.stopping) return;
    this.stopReason = reason;
    this.stopping = true; this.scheduler?.close();
    if (status !== 'completed') for (const cancel of [...this.requests.values()]) {
      try { cancel(); } catch { /* The one-shot settle still runs in finally. */ }
    }
    const generation = this.generation;
    void Promise.resolve(this.scheduler?.done).then(() => {
      if (!this.running || generation !== this.generation) return;
      this.sample(); if (this.phase === 'measured') this.event('complete'); this.phase = 'drain'; this.drainStarted = performance.now();
      this.trafficStart = host<Row>('monitoring_status', { run_id: this.store!.runID }).snapshot as Row ?? null;
      if (this.hasStartedSDK) { sdk.replay.stop(); sdk.rum.stopView(); }
      host('monitoring_drain', { run_id: this.store!.runID, replay_enabled: this.activeReplay,
        upload_drain: this.uploadDrain,
        rum_enabled: this.scenario !== 'baseline' && !!this.profile!.sdk_config.rum });
      const poll = (): void => {
        if (!this.running || generation !== this.generation) return;
        try {
          const state = host<Row>('monitoring_status', { run_id: this.store!.runID });
          if (state.upload_completion && typeof state.upload_completion === 'object') {
            this.uploadCompletion = state.upload_completion as Row;
            this.finish(status); return;
          }
          if (performance.now()-this.drainStarted! >= (this.uploadDrain.hard_seconds+30)*1000 || state.state === 'failed') {
            this.uploadCompletion = { run_id: this.store!.runID, status: 'monitoring_failed', next_round_blocked: true };
            this.finish(status); return;
          }
          setTimeout(poll, 1000);
        } catch { this.finish('failed'); }
      };
      setTimeout(poll, 1000);
    }).catch(() => this.finish('failed'));
    this.notify('Draining; finalizing structured artifacts…');
  }
  private finish(status: RunStatus): void {
    if (this.monitorFinishing) return;
    this.monitorFinishing = true;
    try {
      if (this.phase === 'drain') this.trafficEvent('drain');
      const state = host<Row>('monitoring_finish', { run_id: this.store!.runID });
      this.awaitMonitor(state, ['finished', 'not_required'], () => this.finalize(status), () => this.finalize(status));
    } catch { this.finalize('failed'); }
  }
  private finalize(status: RunStatus): void {
    const workloadStatus = status;
    const settled = this.uploadCompletion?.next_round_blocked === false &&
      ['queue_empty', 'not_required'].includes(String(this.uploadCompletion?.status));
    if (!settled && status !== 'failed') status = 'upload_pending';
    try {
      // The host terminates its owned process only after native settlement.
      // Keep the uploader alive here; SDK shutdown could generate a new tail.
    } catch { status = 'failed'; }
    finally {
      if (this.phase === 'drain') this.sample();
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
      this.store?.write('summary.json', { run_id: this.store.runID, host_launch_id: this.hostLaunchID ?? null, status, duration_ms: performance.now()-this.started,
        ...(this.stopReason ? { stop_reason: this.stopReason } : {}),
        workload_status: workloadStatus, workflow_status: settled ? workloadStatus : 'failed', upload_completion: this.uploadCompletion,
        measurement_status: workloadStatus === 'completed' ? 'exploratory' : 'invalid',
        delivery_status: this.scenario === 'baseline' ? 'not_required' : 'unknown', verdict: 'inconclusive',
        stress_generated_count: this.counters.generated, stress: this.finalStress, sdk_drain_target_ms: this.uploadDrain.hard_seconds*1000, sdk_drain_duration_ms: this.drainStarted === undefined ? 0 : performance.now()-this.drainStarted, performance_eligible: false, upload_evidence: 'queue_observation_not_ingestion' });
      const runID = this.store?.runID;
      this.notify(`${status} · ${runID}`);
      this.completed(status, runID);
    }
  }
}
