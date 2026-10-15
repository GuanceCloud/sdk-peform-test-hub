import type { FTCocosReplayConfig } from '@cloudcare/cocos-session-replay/creator3';

export type Quality = 'low' | 'medium' | 'high';
export type Scenario = 'baseline' | 'sdk_light' | 'sdk_medium';
export interface PerfExecution {
  scenario: Scenario;
  replay_enabled: boolean;
  baseline_rate_per_second: number;
  matrix_case_id?: string;
  baseline_case_id?: string;
  baseline_run_id?: string;
  replay_control_run_id?: string;
  process_boundary?: { version: number; policy: string; launch_id: string;
    history_settled: boolean; sdk_storage_retained: boolean; previous_run_id: string | null;
    pending_upload_policy?: string; carryover_run_ids?: string[] };
  native_platform?: 'ios' | 'android';
  upload_drain?: { version: number; soft_seconds: number; step_seconds: number;
    hard_seconds: number; sample_seconds: number; empty_samples: number };
}
export interface PerfProfile {
  schema_version: number;
  platform: 'cocos';
  mode: 'standalone';
  dependencies: Record<string, string>;
  creator_version: string;
  required_gate: string;
  workload: { duration_seconds: number; light_rate_per_second: number; medium_rate_per_second: number;
    thread_count: number; producer_count?: number; max_inflight_samples?: number; warmup_seconds: number; cooldown_seconds: number; repetitions: number; allow_destructive: boolean };
  measurement: { sample_interval_ms: number };
  engine: { target_fps: number; quality: Quality; scene: 'static_ui' | 'moving_2d' | 'node_churn' | 'gameplay_2d' | 'battle_3d'; seed: number; dynamic_resolution: boolean;
    node_lifecycle?: 'none' | 'supply_wave_v1' };
  sdk_config: FTCocosReplayConfig;
  scenario_workload?: { kind: 'legacy' | 'gameplay_scripted_v1'; admission_policy?: 'shared_v1' | 'business_reserved_v2' };
  execution?: PerfExecution;
}

export const replayPresets = {
  low: { maxImageDimension: 480, imagePolicy: { quality: 'low' as const, maxFrameBytes: 20480 } },
  medium: { maxImageDimension: 720, imagePolicy: { quality: 'medium' as const, maxFrameBytes: 40960 } },
  high: { maxImageDimension: 960, imagePolicy: { quality: 'high' as const, maxFrameBytes: 81920 } },
};
export const scenePresets = {
  low: { renderScale: 0.75, particles: 40, shadows: false, postProcess: false },
  medium: { renderScale: 1, particles: 80, shadows: false, postProcess: false },
  high: { renderScale: 1, particles: 160, shadows: true, postProcess: true },
};

/** Small visible node lifecycle workload, identical across tiers and SDK switches. */
export const gameplayNodeLifecycle = {
  kind: 'supply_wave_v1', cycle_seconds: 60, spawn_seconds: 10, remove_destroy_seconds: 20,
  nodes_per_cycle: 4, max_live_nodes: 4,
  time_basis: 'phase_frame_elapsed_seconds', phase_scope: 'warmup_and_measured_separately',
  late_policy: 'skip_expired_waves_no_catch_up',
  operation: 'new_Node_addChild_removeFromParent_destroy',
  destroyed_nodes_scope: 'destroy_calls_deferred_engine_cleanup',
};

function integer(value: unknown, low: number, high: number, name: string): void {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < low || value > high)
    throw new Error(`${name} requires integer ${low}–${high}`);
}
function rate(value: unknown, name: string): void {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 1)
    throw new Error(`${name} requires 0–1`);
}
export function validateProfile(value: unknown): PerfProfile {
  if (!value || typeof value !== 'object') throw new Error('Expected a JSON profile');
  const p = value as PerfProfile;
  if (p.platform !== 'cocos' || p.mode !== 'standalone' || p.schema_version !== 1) throw new Error('Expected standalone Cocos profile v1');
  if (p.required_gate !== 'G1_ios_native_verified') throw new Error('iOS acceptance prerequisite missing');
  if (p.dependencies['@cloudcare/cocos-sdk'] !== '0.1.0-alpha.7' || p.dependencies['@cloudcare/cocos-session-replay'] !== '0.1.0-alpha.7')
    throw new Error('Profile must match the two pinned 0.1.0-alpha.7 packages');
  if (p.creator_version !== '3.8.8') throw new Error('This project targets Creator 3.8.8');
  if (p.workload.allow_destructive !== false || p.workload.thread_count !== 1) throw new Error('Single engine thread; destructive triggers disabled');
  integer(p.workload.producer_count ?? 8, 1, 32, 'producer_count');
  integer(p.workload.max_inflight_samples ?? 256, 1, 4096, 'max_inflight_samples');
  integer(p.workload.duration_seconds, 1, 1800, 'duration_seconds');
  integer(p.workload.warmup_seconds, 0, 60, 'warmup_seconds');
  integer(p.workload.cooldown_seconds, 0, 120, 'cooldown_seconds');
  integer(p.workload.repetitions, 1, 20, 'repetitions');
  integer(p.engine.seed, 0, 2147483647, 'seed');
  integer(p.workload.light_rate_per_second, 1, 500, 'light_rate_per_second');
  integer(p.workload.medium_rate_per_second, 1, 500, 'medium_rate_per_second');
  const kind = p.scenario_workload?.kind ?? 'legacy';
  const admission = p.scenario_workload?.admission_policy === undefined ? 'shared_v1' : p.scenario_workload.admission_policy;
  if (!['legacy', 'gameplay_scripted_v1'].includes(kind) ||
      (p.scenario_workload && Object.keys(p.scenario_workload).some(key => !['kind', 'admission_policy'].includes(key)))) throw new Error('Unknown scenario workload');
  if (!['shared_v1', 'business_reserved_v2'].includes(admission) ||
      (admission === 'business_reserved_v2' && (kind !== 'gameplay_scripted_v1' || (p.workload.max_inflight_samples ?? 256) <= 8)))
    throw new Error('Reserved business admission requires scripted gameplay and at least 9 in-flight slots');
  if (kind === 'gameplay_scripted_v1') {
    if (p.engine.scene !== 'gameplay_2d') throw new Error('Scripted gameplay requires gameplay_2d');
    if (p.workload.light_rate_per_second !== 1 || p.workload.medium_rate_per_second < 2)
      throw new Error('Scripted Light uses selector 1; Medium requires at least 2 samples/s');
    if (p.workload.duration_seconds % 60 || ![0, 60].includes(p.workload.warmup_seconds))
      throw new Error('Scripted gameplay requires full 60-second cycles and warmup 0 or 60');
    if (p.execution && ![1, p.workload.medium_rate_per_second].includes(p.execution.baseline_rate_per_second))
      throw new Error('Scripted baseline must select Light (1) or the configured Medium rate');
  }
  const lifecycle = p.engine.node_lifecycle === undefined ? 'none' : p.engine.node_lifecycle;
  if (!['none', 'supply_wave_v1'].includes(lifecycle) ||
      (lifecycle !== 'none' && (kind !== 'gameplay_scripted_v1' || p.engine.scene !== 'gameplay_2d')))
    throw new Error('Node lifecycle requires scripted gameplay and a supported preset');
  integer(p.measurement.sample_interval_ms, 1000, 5000, 'sample_interval_ms');
  if (![30, 60, 90, 120].includes(p.engine.target_fps)) throw new Error('Unsupported render FPS');
  if (!Object.hasOwnProperty.call(scenePresets, p.engine.quality)) throw new Error('Unknown game quality');
  if (!['static_ui', 'moving_2d', 'node_churn', 'gameplay_2d', 'battle_3d'].includes(p.engine.scene)) throw new Error('Unknown scene');
  if (p.engine.dynamic_resolution !== false) throw new Error('Adaptive resolution must be off');
  if (p.execution !== undefined) {
    const e = p.execution;
    if (!e || typeof e !== 'object' || Array.isArray(e)) throw new Error('Expected execution object');
    if (!['baseline', 'sdk_light', 'sdk_medium'].includes(e.scenario) || typeof e.replay_enabled !== 'boolean')
      throw new Error('Invalid execution scenario or Replay switch');
    integer(e.baseline_rate_per_second, 1, 500, 'baseline_rate_per_second');
    for (const key of Object.keys(e)) {
      if (!['scenario', 'replay_enabled', 'baseline_rate_per_second', 'matrix_case_id', 'baseline_case_id', 'native_platform', 'baseline_run_id', 'replay_control_run_id', 'process_boundary', 'upload_drain'].includes(key))
        throw new Error(`Unsupported execution field: ${key}`);
    }
    if (e.upload_drain) {
      const d = e.upload_drain;
      if (d.version !== 1) throw new Error('Unsupported upload drain policy');
      integer(d.soft_seconds, 1, 3600, 'upload soft seconds');
      integer(d.step_seconds, 1, 600, 'upload step seconds');
      integer(d.hard_seconds, d.soft_seconds, 7200, 'upload hard seconds');
      integer(d.sample_seconds, 1, 10, 'upload sample seconds');
      integer(d.empty_samples, 2, 10, 'upload empty samples');
    }
    if (e.native_platform !== undefined && !['ios', 'android'].includes(e.native_platform)) throw new Error('Invalid native platform');
    if (e.process_boundary) {
      const b = e.process_boundary;
      const settled = b.policy === 'settled_preserved_process_v1' && b.history_settled === true;
      const forced = b.policy === 'forced_preserved_process_v1' && b.history_settled === false &&
        b.pending_upload_policy === 'force' && Array.isArray(b.carryover_run_ids) && b.carryover_run_ids.length > 0 &&
        b.carryover_run_ids.every(id => typeof id === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$/.test(id));
      if (b.version !== 1 || typeof b.launch_id !== 'string' || !b.sdk_storage_retained || (!settled && !forced))
        throw new Error('Invalid process settlement evidence');
    }
    for (const id of [e.matrix_case_id, e.baseline_case_id, e.baseline_run_id, e.replay_control_run_id]) {
      if (id !== undefined && (typeof id !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,159}$/.test(id))) throw new Error('Invalid matrix case identity');
    }
    if (e.scenario === 'baseline' && (e.replay_enabled || e.baseline_case_id || e.baseline_run_id || e.replay_control_run_id)) throw new Error('Baseline cannot enable Replay or reference another baseline');
    if (e.replay_enabled && !p.sdk_config.replay) throw new Error('Replay configuration missing for this case');
  }
  const config = p.sdk_config;
  if (config.rum && ('iosAppId' in config.rum || 'androidAppId' in config.rum))
    throw new Error('RUM app IDs must be supplied through private runtime fields');
  for (const module of [config.sdk, config.rum, config.logger]) {
    if (module?.globalContext && Object.keys(module.globalContext).length) throw new Error('Keep private/global context outside benchmark profiles');
  }
  for (const key of Object.keys(config.sdk)) {
    if (!['env', 'serviceName', 'debug', 'globalContext'].includes(key)) throw new Error(`Private connection or unsupported native setting: ${key}`);
  }
  for (const [name, module] of Object.entries({ rum: config.rum, logger: config.logger, trace: config.trace })) {
    if (module) rate(module.sampleRate, `${name}.sampleRate`);
  }
  if (config.logger && Object.hasOwnProperty.call(config.logger, 'logCacheLimitCount'))
    integer(config.logger.logCacheLimitCount, 1000, 2147483647, 'logger.logCacheLimitCount');
  if (config.sdk.debug !== false) throw new Error('SDK debug logging must remain off for measurements');
  if (config.autoTrack?.network || config.autoTrack?.console || config.rum?.enableNativeUserResource || config.trace?.enableNativeAutoTrace)
    throw new Error('Manual stress requires automatic network/console/resource tracking off');
  const replay = config.replay;
  if (replay) {
    if (!config.rum) throw new Error('Replay requires RUM');
    rate(replay.sampleRate, 'replay.sampleRate'); rate(replay.sessionOnErrorSampleRate, 'replay.sessionOnErrorSampleRate');
    integer(replay.captureFps, 1, 5, 'captureFps'); integer(replay.maxImageDimension, 1, 2048, 'maxImageDimension');
    if (!replay.imagePolicy || !Object.hasOwnProperty.call(replayPresets, replay.imagePolicy.quality ?? '')) throw new Error('Explicit V2 image quality required');
    integer(replay.imagePolicy.maxFrameBytes, 1024, 1048576, 'maxFrameBytes');
    for (const key of Object.keys(replay)) {
      if (!['sampleRate', 'sessionOnErrorSampleRate', 'captureFps', 'maxImageDimension', 'imagePolicy', 'touchPrivacy'].includes(key))
        throw new Error(`Unsupported Replay field: ${key}`);
    }
  }
  return JSON.parse(JSON.stringify(p)) as PerfProfile;
}

export function setReplayQuality(p: PerfProfile, quality: Quality): void {
  if (!p.sdk_config.replay) throw new Error('Replay configuration missing');
  Object.assign(p.sdk_config.replay, JSON.parse(JSON.stringify(replayPresets[quality])));
}
