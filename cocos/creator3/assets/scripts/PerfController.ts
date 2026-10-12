import { _decorator, Camera, Canvas, Color, Component, director, EditBox, EventTouch, Game, game, Graphics, JsonAsset, Label, Layers, Node, resources, sys, UITransform, Vec3, view, ResolutionPolicy } from 'cc';
import { PerfProfile, Quality, Scenario, setReplayQuality, validateProfile } from './PerfProfile';
import { PerfRun, RunStatus } from './PerfRun';
import { PerfScene } from './PerfScene';
import { host } from './NativeHost';

const { ccclass } = _decorator;
type SettingKey = 'duration_seconds' | 'warmup_seconds' | 'cooldown_seconds' | 'repetitions'
  | 'light_rate_per_second' | 'medium_rate_per_second' | 'sample_interval_ms' | 'log_sample_percent' | 'trace_sample_percent';
const settings: { key: SettingKey; label: string }[] = [
  { key: 'duration_seconds', label: 'Duration (s)' }, { key: 'warmup_seconds', label: 'Warmup (s)' },
  { key: 'cooldown_seconds', label: 'Cooldown (s)' }, { key: 'repetitions', label: 'Repetitions' },
  { key: 'light_rate_per_second', label: 'Light (sample/s)' }, { key: 'medium_rate_per_second', label: 'Medium (sample/s)' },
  { key: 'sample_interval_ms', label: 'Sample interval (ms)' },
  { key: 'log_sample_percent', label: 'Log sample (%)' }, { key: 'trace_sample_percent', label: 'Trace sample (%)' },
];
interface LaunchOptions {
  auto_run?: boolean;
  mode?: string;
  datakit_url?: string;
  dataway_url?: string;
  client_token?: string;
  rum_app_id?: string;
  http_url?: string;
  http_workload_id?: string;
  scenario?: Scenario;
  replay_enabled?: boolean;
  baseline_rate?: number;
  launch_id?: string;
}

@ccclass('PerfController')
export class PerfController extends Component {
  // Memory-only handoff: private launch inputs never become scene assets.
  private static pendingScene?: { profile: PerfProfile; options: LaunchOptions };
  private gameScene = false;
  private loadingScene = false;
  private profile?: PerfProfile;
  private status!: Label;
  private canvas!: Node;
  private camera!: Camera;
  private scene!: PerfScene;
  private runner!: PerfRun;
  private datakit!: EditBox;
  private datawayUrl = '';
  private clientToken = '';
  private rum!: EditBox;
  private http!: EditBox;
  private workloadID!: EditBox;
  private scenario: Scenario = 'baseline';
  private replayEnabled = true;
  private baselineRate = 20;
  private scenarioIndex = 0;
  private configLabels: Label[] = [];
  private mainPanel!: Node;
  private settingsPanel!: Node;
  private testPanel!: Node;
  private connectionPanel!: Node;
  private activeTab = 'test';
  private overview?: Label;
  private sceneLabel?: Label;
  private uiParent?: Node;
  private commonFields: Partial<Record<SettingKey, EditBox>> = {};
  private processUsed = false;
  private hostLaunchID?: string;
  private gamePhase = 'idle';
  private lastRecoveryPoll = 0;
  private detachedInputs: {node: Node; parent: Node}[] = [];

  private detachCaptureInputs(): void {
    for (const node of [this.settingsPanel, this.datakit.node, this.rum.node, this.http.node, this.workloadID.node]) {
      if (node.parent) { this.detachedInputs.push({node, parent: node.parent}); node.removeFromParent(); }
    }
  }
  private restoreCaptureInputs(): void {
    for (const {node, parent} of this.detachedInputs) parent.addChild(node);
    this.detachedInputs = [];
  }

  onLoad(): void {
    this.gameScene = this.node.scene.name === 'Gameplay';
    view.setDesignResolutionSize(960, 1280, ResolutionPolicy.SHOW_ALL);
    this.canvas = new Node('Canvas'); this.node.scene.addChild(this.canvas); this.canvas.layer = Layers.Enum.UI_2D;
    this.canvas.addComponent(UITransform).setContentSize(960, 1280);
    const canvas = this.canvas.addComponent(Canvas);
    const cameraNode = new Node('PerformanceCamera'); this.canvas.addChild(cameraNode); cameraNode.setPosition(0, 0, 1000);
    this.camera = cameraNode.addComponent(Camera); this.camera.projection = Camera.ProjectionType.ORTHO;
    this.camera.orthoHeight = 640; this.camera.near = 1; this.camera.far = 2000;
    this.camera.clearFlags = Camera.ClearFlag.SOLID_COLOR;
    this.camera.visibility = Layers.Enum.UI_2D; this.camera.clearColor = new Color(242, 246, 252, 255); canvas.cameraComponent = this.camera;
    this.label(this.gameScene ? 'SPACE PATROL' : 'Cocos SDK Performance', 0, 585, 34);
    this.status = this.label('Loading profile…', 0, 525, 20);
    this.status.node.getComponent(UITransform)!.setContentSize(880, 75);
    this.runner = new PerfRun(message => { this.status.string = message; },
      (status, runID) => this.runCompleted(status, runID));
    this.mainPanel = new Node('Run controls'); this.canvas.addChild(this.mainPanel);
    this.mainPanel.layer = Layers.Enum.UI_2D; this.mainPanel.addComponent(UITransform).setContentSize(960, 1280);
    this.uiParent = this.mainPanel;
    this.scene = new PerfScene(this.mainPanel); this.scene.root.setPosition(0, this.gameScene ? 70 : -90); this.scene.root.layer = Layers.Enum.UI_2D;
    this.scene.onGameEvent = event => this.runner.gameEvent(event);
    this.runner.onGameStep = step => this.scene.applyGameStep(step);
    this.runner.onGamePhase = () => { this.gamePhase = this.runner.gameplayPhase; this.scene.resetGameplay(); };

    const touch = (event: EventTouch, fire: boolean) => {
      const at = event.getUILocation();
      const local = this.scene.root.getComponent(UITransform)!.convertToNodeSpaceAR(new Vec3(at.x, at.y, 0));
      this.scene.touch(local.y, fire);
    };
    this.scene.root.on(Node.EventType.TOUCH_MOVE, (e: EventTouch) => touch(e, false));
    this.scene.root.on(Node.EventType.TOUCH_END, (e: EventTouch) => touch(e, true));
    if (this.gameScene) {
      this.overview = this.label('Loading game configuration…', 0, 450, 20);
      this.label('Deterministic play during testing · touch input in idle preview', 0, -325, 18);
      this.label('8 projectile slots · 12 hit effects · collision and pool counters recorded', 0, -365, 18);
      this.label('One run per process · use the host runner for paired comparisons', 0, -515, 17);
      this.cycle('Start', -280, -415, () => { this.startSelected(); return 'Start'; }, false, 250);
      this.cycle('Stop', 0, -415, () => { this.stopAll(); return 'Stop'; }, true, 250);
      this.cycle('Settings', 280, -415, () => { this.returnToSettings(); return 'Settings'; }, false, 250);
      this.settingsPanel = new Node('Private launch inputs'); this.canvas.addChild(this.settingsPanel);
      this.settingsPanel.active = false; this.uiParent = this.settingsPanel;
      this.datakit = this.field('Datakit URL', -60, '');
      this.rum = this.field('RUM app ID', -140, ''); this.rum.inputFlag = EditBox.InputFlag.PASSWORD;
      this.http = this.field('Workload URL', -220, 'https://example.com/');
      this.workloadID = this.field('Fixture ID', -300, '');
    } else {
    this.cycle('Test settings', -225, 435, () => { this.showTab('test'); return 'Test settings'; }, false, 430);
    this.cycle('Connection', 225, 435, () => { this.showTab('connection'); return 'Connection'; }, false, 430);
    this.testPanel = this.panel('Test settings content'); this.uiParent = this.testPanel;
    this.card('Configuration card', 0, 255, 900, 310);
    this.card('Preview card', 0, -85, 900, 310);
    this.overview = this.label('Loading workload…', 0, 140, 16);
    this.overview.node.getComponent(UITransform)!.setContentSize(860, 30);
    this.label('SCENE PREVIEW', 0, 52, 16).node.getComponent(UITransform)!.setContentSize(880, 24);
    this.configLabels.push(this.cycle('Scenario: baseline', -225, 365, () => {
      if (!this.profile) return 'Loading…';
      this.scenarioIndex = (this.scenarioIndex + 1) % 4;
      this.scenario = (['baseline', 'sdk_light', 'baseline', 'sdk_medium'] as Scenario[])[this.scenarioIndex];
      this.baselineRate = this.scenarioIndex >= 2 ? this.profile.workload.medium_rate_per_second : this.profile.workload.light_rate_per_second;
      return this.scenarioLabel();
    }, false, 430, true));
    this.configLabels.push(this.cycle('Replay: on', 225, 365, () => { this.replayEnabled = !this.replayEnabled; return `Replay: ${this.replayEnabled ? 'on' : 'off'}`; }, false, 430, true));
    this.configLabels.push(this.cycle('Game FPS: 60', -225, 285, () => {
      if (!this.profile) return 'Loading…'; const values = [30,60,90,120];
      this.profile.engine.target_fps = values[(values.indexOf(this.profile.engine.target_fps)+1)%values.length];
      return `Game FPS: ${this.profile.engine.target_fps}`;
    }, false, 430, true));
    this.configLabels.push(this.cycle('Game quality: medium', 225, 285, () => {
      if (!this.profile) return 'Loading…'; this.profile.engine.quality = this.nextQuality(this.profile.engine.quality);
      return `Game quality: ${this.profile.engine.quality}`;
    }, false, 430, true));
    this.configLabels.push(this.cycle('Replay FPS: 1', -225, 205, () => {
      const replay = this.profile?.sdk_config.replay; if (!replay) return 'Replay unavailable';
      const values = [1,2,3,5]; replay.captureFps = values[(values.indexOf(replay.captureFps ?? 1)+1)%values.length];
      return `Replay FPS: ${replay.captureFps}`;
    }, false, 430, true));
    this.configLabels.push(this.cycle('Image quality: medium', 225, 205, () => {
      if (!this.profile) return 'Loading…'; const quality = this.nextQuality(this.profile.sdk_config.replay?.imagePolicy?.quality ?? 'medium');
      setReplayQuality(this.profile, quality); return `Image quality: ${quality}`;
    }, false, 430, true));
    this.sceneLabel = this.cycle('Scene: switch gameplay / moving / static', -145, -285, () => {
      if (!this.profile) return 'Loading…';
      if (this.profile.scenario_workload?.kind === 'gameplay_scripted_v1') throw new Error('Scripted gameplay uses the gameplay_2d scene; import a legacy profile for other scenes');
      const scenes: PerfProfile['engine']['scene'][] = ['gameplay_2d', 'moving_2d', 'static_ui', 'node_churn'];
      this.profile.engine.scene = scenes[(scenes.indexOf(this.profile.engine.scene)+1)%scenes.length];
      this.scene.apply(this.profile, this.camera); this.layoutPreview(); return `Scene: ${this.profile.engine.scene}`;
    }, false, 560, true);
    this.cycle('Open game', 320, -285, () => { this.openGame(); return 'Open game'; }, false, 280);
    this.buildConnection(); this.uiParent = this.mainPanel;
    this.cycle('Start', -280, -365, () => { this.startSelected(); return 'Start'; }, false, 250);
    this.cycle('Stop', 0, -365, () => { this.stopAll(); return 'Stop'; }, true, 250);
    this.cycle('History / path', 280, -365, () => {
      try { const result = host<{ root: string; runs: unknown[] }>('history'); this.status.string = `${result.runs.length} runs · ${result.root}`; }
      catch (error) { this.showError(error); } return 'History / path';
    }, false, 250);
    this.cycle('Import next case', -320, -445, () => { this.importCase(true); return 'Import next case'; }, false, 280);
    this.cycle('Common settings', 0, -445, () => { this.openSettings(); return 'Common settings'; }, false, 280);
    this.cycle('Export latest run', 320, -445, () => {
      const history = host<{ runs: { run_id: string }[] }>('history');
      if (!history.runs.length) throw new Error('No run available to export');
      const exported = host<{ path: string }>('export', { run_id: history.runs[0].run_id });
      this.status.string = `Exported · ${exported.path}`; return 'Export latest run';
    }, false, 280);
    this.label('One case per process · run full comparisons with host --mode compare', 0, -525, 17);
    this.label('Exploratory runs · physical performance acceptance tracked separately', 0, -565, 17);
    this.buildSettings();
    this.scene.root.removeFromParent(); this.mainPanel.addChild(this.scene.root);
    }
    this.uiParent = this.mainPanel;
    resources.load('perf-profile', JsonAsset, (error, asset) => {
      try {
        if (error) throw error;
        if (sys.isNative !== false) host('recover');
        const pending = PerfController.pendingScene; PerfController.pendingScene = undefined;
        if (pending) { this.applyProfile(pending.profile); this.applyLaunchOptions(pending.options); }
        else {
          const imported = sys.isNative !== false && this.importCase(false);
          if (!imported) {
            const bundled = validateProfile(asset.json);
            if (this.gameScene) bundled.engine.scene = 'gameplay_2d';
            this.applyProfile(bundled);
          }
          this.applyLaunchOptions();
        }
      } catch (problem) { this.showError(problem); }
    });
    game.on(Game.EVENT_HIDE, this.background, this);
  }
  private background(): void { this.stopAll('background'); }
  onDestroy(): void { game.off(Game.EVENT_HIDE, this.background, this); this.stopAll('scene_destroyed'); }
  update(dt: number): void {
    if (!this.runner?.running && performance.now()-this.lastRecoveryPoll >= 1000) {
      this.lastRecoveryPoll = performance.now();
      try { host('upload_recovery_poll'); } catch { /* Recovery errors remain in host evidence. */ }
    }
    const phase = this.runner?.gameplayPhase ?? 'idle';
    this.gamePhase = phase;
    if (this.scene) this.scene.inputLocked = this.runner.running && this.profile?.scenario_workload?.kind === 'gameplay_scripted_v1';
    const engine = this.scene?.update(dt, phase !== 'idle');
    // SDK telemetry and artifact I/O are outside the measured scene update.
    this.scene?.dispatchGameEvents(); this.runner?.update(dt, engine);
    // Replay sees the scene camera. Keep runtime connection fields outside its
    // captured content for every scenario, including matching SDK-off baselines.
    for (const field of [this.datakit, this.rum, this.http, this.workloadID]) {
      if (field) field.node.active = !this.runner.running;
    }
  }
  private nextQuality(quality: Quality): Quality { return quality === 'low' ? 'medium' : quality === 'medium' ? 'high' : 'low'; }
  private importCase(required: boolean): boolean {
    // A failed import must not leave a previously selected case runnable.
    this.profile = undefined;
    const result = host<{ available: boolean; profile?: unknown }>('load_case');
    if (!result.available) {
      if (required) throw new Error('Copy a profile to ft-perf/next-case.json before importing');
      return false;
    }
    this.applyProfile(result.profile); return true;
  }
  private applyProfile(value: unknown): void {
    const profile = validateProfile(value);
    if (this.gameScene && profile.engine.scene !== 'gameplay_2d') throw new Error('Gameplay scene requires gameplay_2d; load other workloads from Performance');
    const nativePlatform = sys.os === sys.OS.IOS ? 'ios' : sys.os === sys.OS.ANDROID ? 'android' : null;
    if (profile.execution?.native_platform && profile.execution.native_platform !== nativePlatform)
      throw new Error('Matrix case targets another native platform');
    this.scene.apply(profile, this.camera);
    this.profile = profile; this.layoutPreview();
    this.scenario = profile.execution?.scenario ?? 'baseline';
    this.baselineRate = profile.execution?.baseline_rate_per_second ?? profile.workload.light_rate_per_second;
    this.scenarioIndex = this.scenario === 'sdk_medium' ? 3 : this.scenario === 'sdk_light' ? 1 : this.baselineRate === profile.workload.medium_rate_per_second ? 2 : 0;
    this.replayEnabled = profile.execution?.replay_enabled ?? true;
    this.refreshConfigLabels();
    this.status.string = `Loaded ${profile.execution?.matrix_case_id ?? 'default profile'} · exploratory measurement`;
  }
  private scenarioLabel(): string {
    const rate = this.scenario === 'baseline' ? this.baselineRate : this.scenario === 'sdk_medium' ? this.profile?.workload.medium_rate_per_second : this.profile?.workload.light_rate_per_second;
    if (this.profile?.scenario_workload?.kind === 'gameplay_scripted_v1' && rate === 1) return `${this.scenario} · 30 steps/min`;
    return `${this.scenario} · ${rate}/s`;
  }
  private refreshConfigLabels(): void {
    if (!this.profile) return;
    const replay = this.profile.sdk_config.replay;
    if (this.sceneLabel) this.sceneLabel.string = `Scene: ${this.profile.engine.scene}`;
    if (this.overview) this.overview.string = this.gameScene
      ? `${this.scenarioLabel()} · Replay ${this.scenario !== 'baseline' && this.replayEnabled ? 'on' : 'off'} · ${this.profile.engine.target_fps} FPS`
      : `${this.profile.workload.duration_seconds}s measured · ${this.profile.workload.warmup_seconds}s warmup · ${this.profile.scenario_workload?.kind === 'gameplay_scripted_v1' ? '45s battle / 15s results · 4 KiB HTTP' : 'legacy uniform load'}`;
    const labels = [this.scenarioLabel(), this.scenario === 'baseline' ? 'Replay: off (baseline)' : `Replay: ${this.replayEnabled ? 'on' : 'off'}`,
      `Game FPS: ${this.profile.engine.target_fps}`, `Game quality: ${this.profile.engine.quality}`,
      `Replay FPS: ${replay?.captureFps ?? 'unavailable'}`, `Image quality: ${replay?.imagePolicy?.quality ?? 'unavailable'}`];
    this.configLabels.forEach((label, i) => { label.string = labels[i]; });
  }
  private showError(error: unknown): void { this.status.string = error instanceof Error ? error.message : String(error); }
  private applyLaunchOptions(supplied?: LaunchOptions): void {
    let options = supplied;
    if (!options) { try { options = host<LaunchOptions>('launch_options'); } catch (error) { this.showError(error); return; } }
    if (typeof options.datakit_url === 'string') this.datakit.string = options.datakit_url;
    if (typeof options.dataway_url === 'string') this.datawayUrl = options.dataway_url;
    if (typeof options.client_token === 'string') this.clientToken = options.client_token;
    if (typeof options.rum_app_id === 'string') this.rum.string = options.rum_app_id;
    if (typeof options.http_url === 'string') this.http.string = options.http_url;
    if (typeof options.http_workload_id === 'string') this.workloadID.string = options.http_workload_id;
    if (typeof options.launch_id === 'string' && /^[a-f0-9-]{36}$/.test(options.launch_id)) this.hostLaunchID = options.launch_id;
    if (options.mode !== undefined && options.mode !== 'single')
      throw new Error('One case per process; use the host --mode compare workflow for a full comparison');
    if (this.profile && options.scenario &&
        ['baseline', 'sdk_light', 'sdk_medium'].includes(options.scenario)) {
      this.scenario = options.scenario;
      this.replayEnabled = options.scenario === 'baseline' ? false : options.replay_enabled ?? this.replayEnabled;
      const defaultRate = options.scenario === 'sdk_medium' ? this.profile.workload.medium_rate_per_second : this.profile.workload.light_rate_per_second;
      this.baselineRate = Number.isInteger(options.baseline_rate) && Number(options.baseline_rate) >= 1 && Number(options.baseline_rate) <= 500
        ? Number(options.baseline_rate) : defaultRate;
      this.scenarioIndex = options.scenario === 'sdk_medium' ? 3 : options.scenario === 'sdk_light' ? 1 :
        this.baselineRate === this.profile.workload.medium_rate_per_second ? 2 : 0;
      // A staged host case owns its identity and pairing. PerfRun validates that
      // launch controls match instead of silently removing the execution plan.
      this.refreshConfigLabels();
    }
    if (options.auto_run) this.startSelected();
  }
  private startSelected(): void { this.startRun(); }
  private sceneOptions(autoRun: boolean): LaunchOptions {
    return { auto_run: autoRun, mode: 'single', scenario: this.scenario, replay_enabled: this.replayEnabled,
      baseline_rate: this.baselineRate, datakit_url: this.datakit.string, dataway_url: this.datawayUrl,
      client_token: this.clientToken, rum_app_id: this.rum.string, http_url: this.http.string,
      http_workload_id: this.workloadID.string, launch_id: this.hostLaunchID };
  }
  private loadScene(name: string, profile: PerfProfile, autoRun: boolean): void {
    if (this.loadingScene) return;
    if (this.processUsed || this.runner.running) throw new Error('Restart the process before changing scenes after a run');
    this.loadingScene = true;
    PerfController.pendingScene = { profile: validateProfile(profile), options: this.sceneOptions(autoRun) };
    const accepted = director.loadScene(name, error => {
      if (error) { PerfController.pendingScene = undefined; this.loadingScene = false; this.showError(error); }
    });
    if (!accepted) { PerfController.pendingScene = undefined; this.loadingScene = false; throw new Error(`Scene ${name} is not included in this build`); }
  }
  private openGame(): void {
    if (!this.profile) throw new Error('Load a valid profile before opening the game');
    const profile = validateProfile(this.profile);
    if (profile.engine.scene !== 'gameplay_2d') { profile.engine.scene = 'gameplay_2d'; delete profile.execution; }
    this.loadScene('Gameplay', profile, false);
  }
  private returnToSettings(): void {
    if (this.profile) this.loadScene('Performance', this.profile, false);
  }
  private runCompleted(status: RunStatus, runID?: string): void {
    this.restoreCaptureInputs(); this.layoutPreview();
    this.hostLaunchID = undefined;
    this.status.string = `${status} · ${runID ?? 'run'} · restart the process for another case`;
  }
  private stopAll(reason = 'manual'): void {
    this.runner?.stop('stopped', reason);
    this.hostLaunchID = undefined;
  }
  private startRun(): boolean {
    if (this.loadingScene) return false;
    if (!this.profile) { this.status.string = 'Load a valid profile before starting'; this.hostLaunchID = undefined; return false; }
    if (this.processUsed) { this.status.string = 'Restart the process for another case; use host --mode compare for paired runs'; this.hostLaunchID = undefined; return false; }
    try {
      if (this.profile.engine.scene === 'gameplay_2d' && !this.gameScene) {
        this.loadScene('Gameplay', this.profile, true); return true;
      }
      this.scene.root.setScale(1, 1, 1); this.scene.root.setPosition(0, this.gameScene ? 70 : 110); this.scene.root.active = true;
      if (this.testPanel) this.testPanel.active = false;
      if (this.connectionPanel) this.connectionPanel.active = false;
      this.scene.inputLocked = this.profile.scenario_workload?.kind === 'gameplay_scripted_v1';
      const effective = { ...this.scene.apply(this.profile, this.camera), loaded_scene: this.node.scene.name };
      for (const field of [this.datakit, this.rum, this.http, this.workloadID]) field.node.active = false;
      this.detachCaptureInputs();
      this.runner.start(this.profile, this.scenario, this.camera, effective, {
        datakitUrl: this.datakit.string, datawayUrl: this.datawayUrl, clientToken: this.clientToken,
        rumAppId: this.rum.string, httpUrl: this.http.string, httpWorkloadId: this.workloadID.string,
      }, this.scenario !== 'baseline' && this.replayEnabled, this.baselineRate, {
        baselineRunId: this.profile.execution?.baseline_run_id,
        replayControlRunId: this.profile.execution?.replay_control_run_id,
      }, this.hostLaunchID);
      this.processUsed = true;
      return true;
    } catch (error) { this.restoreCaptureInputs(); this.layoutPreview(); this.showError(error); this.hostLaunchID = undefined; return false; }
  }
  private panel(name: string): Node {
    const node = new Node(name); this.mainPanel.addChild(node); node.layer = Layers.Enum.UI_2D;
    node.addComponent(UITransform).setContentSize(960, 1280); return node;
  }
  private card(name: string, x: number, y: number, width: number, height: number, fill = new Color(255, 255, 255, 255)): Node {
    const node = new Node(name); (this.uiParent ?? this.canvas).addChild(node); node.layer = Layers.Enum.UI_2D;
    node.setPosition(x, y); node.addComponent(UITransform).setContentSize(width, height);
    const graphics = node.addComponent(Graphics); graphics.fillColor = fill;
    graphics.roundRect(-width/2, -height/2, width, height, 14); graphics.fill(); return node;
  }
  private showTab(tab: string): void {
    this.activeTab = tab; this.layoutPreview();
  }
  private layoutPreview(): void {
    if (this.gameScene) return;
    if (this.testPanel) this.testPanel.active = this.activeTab === 'test';
    if (this.connectionPanel) this.connectionPanel.active = this.activeTab === 'connection';
    this.scene.root.active = this.activeTab === 'test';
    this.scene.root.setScale(.36, .36, 1); this.scene.root.setPosition(0, -90);
  }
  private buildConnection(): void {
    this.connectionPanel = this.panel('Connection content'); this.uiParent = this.connectionPanel;
    this.card('Connection card', 0, 150, 900, 500);
    this.datakit = this.field('Datakit URL', 325, '');
    this.rum = this.field('RUM app ID', 225, ''); this.rum.inputFlag = EditBox.InputFlag.PASSWORD;
    this.http = this.field('Workload URL', 125, 'https://example.com/');
    this.workloadID = this.field('Fixture ID', 25, '');
    this.label('Private connection values stay in memory and outside Replay captures.', 0, -140, 18);
    this.label('Scripted gameplay requires a controlled 4 KiB ASCII response fixture.', 0, -185, 18);
    this.connectionPanel.active = false;
  }
  private buildSettings(): void {
    this.settingsPanel = new Node('Common settings panel'); this.canvas.addChild(this.settingsPanel);
    this.settingsPanel.layer = Layers.Enum.UI_2D; this.settingsPanel.addComponent(UITransform).setContentSize(960, 1280);
    this.uiParent = this.settingsPanel;
    this.card('Common settings card', 0, 60, 920, 860);
    settings.forEach((setting, index) => {
      this.commonFields[setting.key] = this.field(setting.label, 435-index*70, '');
    });
    this.label('One case runs here. Repetition and cooldown settings are exported.', 0, -265, 18);
    this.label('Cocos uses one engine thread; sampling is shown as integer percent.', 0, -310, 18);
    this.cycle('Apply settings', -220, -415, () => { this.applySettings(); return 'Apply settings'; }, false, 360);
    this.cycle('Cancel settings', 220, -415, () => { this.closeSettings(); return 'Cancel settings'; }, false, 360);
    this.settingsPanel.active = false;
  }
  private openSettings(): void {
    if (!this.profile) throw new Error('Load a valid profile before changing settings');
    for (const { key } of settings) {
      let value: number | undefined;
      if (key === 'sample_interval_ms') value = this.profile.measurement.sample_interval_ms;
      else if (key === 'log_sample_percent') value = this.profile.sdk_config.logger?.sampleRate;
      else if (key === 'trace_sample_percent') value = this.profile.sdk_config.trace?.sampleRate;
      else value = this.profile.workload[key];
      if (key.endsWith('_percent') && value !== undefined) value = Number((value*100).toFixed(8));
      this.commonFields[key]!.string = value === undefined ? 'disabled' : String(value);
      this.commonFields[key]!.enabled = value !== undefined && !(key === 'light_rate_per_second' && this.profile.scenario_workload?.kind === 'gameplay_scripted_v1');
    }
    this.mainPanel.active = false; this.settingsPanel.active = true;
    this.status.string = 'Common workload settings · values use the shared native contract';
  }
  private closeSettings(): void { this.settingsPanel.active = false; this.mainPanel.active = true; this.layoutPreview(); }
  private applySettings(): void {
    if (!this.profile) throw new Error('Load a valid profile before changing settings');
    const candidate = validateProfile(this.profile);
    for (const { key } of settings) {
      if (key === 'log_sample_percent' && !candidate.sdk_config.logger) continue;
      if (key === 'trace_sample_percent' && !candidate.sdk_config.trace) continue;
      const input = this.commonFields[key]!.string.trim();
      if (!/^\d+$/.test(input) || !Number.isSafeInteger(Number(input))) throw new Error(`${key} requires an integer`);
      const value = Number(input);
      if (key === 'sample_interval_ms') candidate.measurement.sample_interval_ms = value;
      else if (key === 'log_sample_percent' || key === 'trace_sample_percent') {
        if (value > 100) throw new Error(`${key} requires integer 0–100`);
        if (key === 'log_sample_percent') candidate.sdk_config.logger!.sampleRate = value/100;
        else candidate.sdk_config.trace!.sampleRate = value/100;
      } else candidate.workload[key] = value;
    }
    if (JSON.stringify(candidate) !== JSON.stringify(this.profile)) {
      delete candidate.execution;
      this.profile = validateProfile(candidate);
      this.baselineRate = this.scenarioIndex >= 2 ? candidate.workload.medium_rate_per_second : candidate.workload.light_rate_per_second;
      this.refreshConfigLabels();
      this.status.string = 'Manual configuration · matrix case identity cleared';
    } else this.status.string = 'Common settings unchanged';
    this.closeSettings();
  }
  private label(text: string, x: number, y: number, size = 22): Label {
    const node = new Node(text); (this.uiParent ?? this.canvas).addChild(node); node.layer = Layers.Enum.UI_2D; node.setPosition(x,y);
    node.addComponent(UITransform).setContentSize(880, 50);
    const label = node.addComponent(Label); label.string = text; label.fontSize = size; label.lineHeight = size+6;
    label.color = new Color(28, 44, 70); label.overflow = Label.Overflow.SHRINK;
    label.horizontalAlign = Label.HorizontalAlign.CENTER; label.verticalAlign = Label.VerticalAlign.CENTER;
    // Creator 2 Label can resize its node when attached; set final geometry last.
    node.getComponent(UITransform)!.setContentSize(880, 50);
    return label;
  }
  private cycle(text: string, x: number, y: number, action: () => string, whileRunning = false, width = 430, changesConfig = false): Label {
    this.card(`Button background ${text}`, x, y, width, 56, text === 'Start' ? new Color(31, 102, 223, 255) : new Color(228, 237, 250, 255));
    const label = this.label(text,x,y,22); label.node.getComponent(UITransform)!.setContentSize(width,56);
    label.color = text === 'Start' ? new Color(255,255,255) : new Color(30,88,185);
    label.node.on(Node.EventType.TOUCH_END, () => {
      if (this.runner.running && !whileRunning) return;
      try {
        label.string = action();
        if (changesConfig && this.profile) {
          delete this.profile.execution; this.refreshConfigLabels();
          this.status.string = 'Manual configuration · matrix case identity cleared';
        }
      } catch (error) { this.showError(error); }
    });
    return label;
  }
  private field(title: string, y: number, value: string): EditBox {
    this.card(`Input background ${title}`, 110, y, 590, 55, new Color(238, 243, 250, 255));
    const titleLabel = this.label(title,-315,y,20); titleLabel.node.getComponent(UITransform)!.setContentSize(230,55);
    const node = new Node(title); (this.uiParent ?? this.canvas).addChild(node); node.layer = Layers.Enum.UI_2D; node.setPosition(110,y);
    node.addComponent(UITransform).setContentSize(590,55);
    const labelNode = new Node('Text'); node.addChild(labelNode); labelNode.layer = Layers.Enum.UI_2D;
    labelNode.addComponent(UITransform).setContentSize(580,50);
    const label = labelNode.addComponent(Label); label.fontSize = 20; label.color = new Color(35,55,80);
    label.overflow = Label.Overflow.SHRINK; label.horizontalAlign = Label.HorizontalAlign.LEFT;
    label.verticalAlign = Label.VerticalAlign.CENTER;
    labelNode.getComponent(UITransform)!.setContentSize(560, 50);
    const edit = node.addComponent(EditBox); edit.textLabel = label; edit.string = value;
    edit.inputMode = EditBox.InputMode.SINGLE_LINE; edit.maxLength = 1024;
    // EditBox anchors custom text at the top left in both engine generations.
    labelNode.setPosition(-280, 25);
    return edit;
  }
}
