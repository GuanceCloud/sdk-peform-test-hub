import { _decorator, Camera, Canvas, Color, Component, EditBox, Game, game, JsonAsset, Label, Layers, Node, resources, sys, UITransform, view, ResolutionPolicy } from 'cc';
import { PerfProfile, Quality, Scenario, setReplayQuality, validateProfile } from './PerfProfile';
import { PerfRun } from './PerfRun';
import { PerfScene } from './PerfScene';
import { host } from './NativeHost';

const { ccclass } = _decorator;
@ccclass('PerfController')
export class PerfController extends Component {
  private profile?: PerfProfile;
  private status!: Label;
  private canvas!: Node;
  private camera!: Camera;
  private scene!: PerfScene;
  private runner!: PerfRun;
  private datakit!: EditBox;
  private rum!: EditBox;
  private http!: EditBox;
  private workloadID!: EditBox;
  private scenario: Scenario = 'baseline';
  private replayEnabled = true;
  private baselineRate = 20;
  private scenarioIndex = 0;
  private configLabels: Label[] = [];

  onLoad(): void {
    view.setDesignResolutionSize(960, 1280, ResolutionPolicy.SHOW_ALL);
    this.canvas = new Node('Canvas'); this.node.scene.addChild(this.canvas); this.canvas.layer = Layers.Enum.UI_2D;
    this.canvas.addComponent(UITransform).setContentSize(960, 1280);
    const canvas = this.canvas.addComponent(Canvas);
    const cameraNode = new Node('PerformanceCamera'); this.canvas.addChild(cameraNode); cameraNode.setPosition(0, 0, 1000);
    this.camera = cameraNode.addComponent(Camera); this.camera.projection = Camera.ProjectionType.ORTHO;
    this.camera.orthoHeight = 640; this.camera.near = 1; this.camera.far = 2000;
    this.camera.visibility = Layers.Enum.UI_2D; this.camera.clearColor = new Color(242, 246, 252, 255); canvas.cameraComponent = this.camera;
    this.label('Cocos SDK Performance', 0, 585, 34);
    this.status = this.label('Loading profile…', 0, 525, 20);
    this.status.node.getComponent(UITransform)!.setContentSize(880, 75);
    this.runner = new PerfRun(message => { this.status.string = message; });
    this.scene = new PerfScene(this.canvas); this.scene.root.setPosition(0, 140); this.scene.root.layer = Layers.Enum.UI_2D;
    this.configLabels.push(this.cycle('Scenario: baseline', -240, 435, () => {
      if (!this.profile) return 'Loading…';
      this.scenarioIndex = (this.scenarioIndex + 1) % 4;
      this.scenario = (['baseline', 'sdk_light', 'baseline', 'sdk_medium'] as Scenario[])[this.scenarioIndex];
      this.baselineRate = this.scenarioIndex >= 2 ? this.profile.workload.medium_rate_per_second : this.profile.workload.light_rate_per_second;
      return this.scenarioLabel();
    }, false, 430, true));
    this.configLabels.push(this.cycle('Replay: on', 240, 435, () => { this.replayEnabled = !this.replayEnabled; return `Replay: ${this.replayEnabled ? 'on' : 'off'}`; }, false, 430, true));
    this.configLabels.push(this.cycle('Game FPS: 60', -240, 365, () => {
      if (!this.profile) return 'Loading…'; const values = [30,60,90,120];
      this.profile.engine.target_fps = values[(values.indexOf(this.profile.engine.target_fps)+1)%values.length];
      return `Game FPS: ${this.profile.engine.target_fps}`;
    }, false, 430, true));
    this.configLabels.push(this.cycle('Game quality: medium', 240, 365, () => {
      if (!this.profile) return 'Loading…'; this.profile.engine.quality = this.nextQuality(this.profile.engine.quality);
      return `Game quality: ${this.profile.engine.quality}`;
    }, false, 430, true));
    this.configLabels.push(this.cycle('Replay FPS: 1', -240, 295, () => {
      const replay = this.profile?.sdk_config.replay; if (!replay) return 'Replay unavailable';
      const values = [1,2,3,5]; replay.captureFps = values[(values.indexOf(replay.captureFps ?? 1)+1)%values.length];
      return `Replay FPS: ${replay.captureFps}`;
    }, false, 430, true));
    this.configLabels.push(this.cycle('Image quality: medium', 240, 295, () => {
      if (!this.profile) return 'Loading…'; const quality = this.nextQuality(this.profile.sdk_config.replay?.imagePolicy?.quality ?? 'medium');
      setReplayQuality(this.profile, quality); return `Image quality: ${quality}`;
    }, false, 430, true));
    this.datakit = this.field('Datakit URL', -60, '');
    this.rum = this.field('RUM app ID', -140, ''); this.rum.inputFlag = EditBox.InputFlag.PASSWORD;
    this.http = this.field('Workload URL', -220, 'https://example.com/');
    this.workloadID = this.field('Fixture ID', -300, '');
    this.cycle('Start', -280, -415, () => { this.startRun(); return 'Start'; }, false, 250);
    this.cycle('Stop', 0, -415, () => { this.runner.stop(); return 'Stop'; }, true, 250);
    this.cycle('History / path', 280, -415, () => {
      try { const result = host<{ root: string; runs: unknown[] }>('history'); this.status.string = `${result.runs.length} runs · ${result.root}`; }
      catch (error) { this.showError(error); } return 'History / path';
    }, false, 250);
    this.cycle('Import next case', -240, -485, () => { this.importCase(true); return 'Import next case'; });
    this.cycle('Export latest run', 240, -485, () => {
      const history = host<{ runs: { run_id: string }[] }>('history');
      if (!history.runs.length) throw new Error('No run available to export');
      const exported = host<{ path: string }>('export', { run_id: history.runs[0].run_id });
      this.status.string = `Exported · ${exported.path}`; return 'Export latest run';
    });
    this.label('Native iOS/Android only · iOS acceptance gate required before testing', 0, -560, 18);
    resources.load('perf-profile', JsonAsset, (error, asset) => {
      try {
        if (error) throw error;
        host('recover');
        if (!this.importCase(false)) this.applyProfile(asset.json);
      } catch (problem) { this.showError(problem); }
    });
    game.on(Game.EVENT_HIDE, this.background, this);
  }
  private background(): void { this.runner.stop(); }
  onDestroy(): void { game.off(Game.EVENT_HIDE, this.background, this); this.runner?.stop(); }
  update(dt: number): void {
    this.scene?.update(dt); this.runner?.update(dt);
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
    const nativePlatform = sys.os === sys.OS.IOS ? 'ios' : sys.os === sys.OS.ANDROID ? 'android' : null;
    if (profile.execution?.native_platform && profile.execution.native_platform !== nativePlatform)
      throw new Error('Matrix case targets another native platform');
    this.scene.apply(profile, this.camera);
    this.profile = profile;
    this.scenario = profile.execution?.scenario ?? 'baseline';
    this.baselineRate = profile.execution?.baseline_rate_per_second ?? profile.workload.light_rate_per_second;
    this.scenarioIndex = this.scenario === 'sdk_medium' ? 3 : this.scenario === 'sdk_light' ? 1 : this.baselineRate === profile.workload.medium_rate_per_second ? 2 : 0;
    this.replayEnabled = profile.execution?.replay_enabled ?? true;
    this.refreshConfigLabels();
    this.status.string = `Loaded ${profile.execution?.matrix_case_id ?? 'default profile'} · iOS acceptance gate required`;
  }
  private scenarioLabel(): string {
    const rate = this.scenario === 'baseline' ? this.baselineRate : this.scenario === 'sdk_medium' ? this.profile?.workload.medium_rate_per_second : this.profile?.workload.light_rate_per_second;
    return `${this.scenario} · ${rate}/s`;
  }
  private refreshConfigLabels(): void {
    if (!this.profile) return;
    const replay = this.profile.sdk_config.replay;
    const labels = [this.scenarioLabel(), this.scenario === 'baseline' ? 'Replay: off (baseline)' : `Replay: ${this.replayEnabled ? 'on' : 'off'}`,
      `Game FPS: ${this.profile.engine.target_fps}`, `Game quality: ${this.profile.engine.quality}`,
      `Replay FPS: ${replay?.captureFps ?? 'unavailable'}`, `Image quality: ${replay?.imagePolicy?.quality ?? 'unavailable'}`];
    this.configLabels.forEach((label, i) => { label.string = labels[i]; });
  }
  private showError(error: unknown): void { this.status.string = error instanceof Error ? error.message : String(error); }
  private startRun(): void {
    if (!this.profile) { this.status.string = 'Load a valid profile before starting'; return; }
    try {
      const effective = this.scene.apply(this.profile, this.camera);
      for (const field of [this.datakit, this.rum, this.http, this.workloadID]) field.node.active = false;
      this.runner.start(this.profile, this.scenario, this.camera, effective, {
        datakitUrl: this.datakit.string, rumAppId: this.rum.string, httpUrl: this.http.string, httpWorkloadId: this.workloadID.string,
      }, this.scenario !== 'baseline' && this.replayEnabled, this.baselineRate);
    } catch (error) { this.showError(error); }
  }
  private label(text: string, x: number, y: number, size = 22): Label {
    const node = new Node(text); this.canvas.addChild(node); node.layer = Layers.Enum.UI_2D; node.setPosition(x,y);
    node.addComponent(UITransform).setContentSize(880, 50);
    const label = node.addComponent(Label); label.string = text; label.fontSize = size; label.lineHeight = size+6;
    label.color = new Color(28, 44, 70); label.overflow = Label.Overflow.SHRINK;
    return label;
  }
  private cycle(text: string, x: number, y: number, action: () => string, whileRunning = false, width = 430, changesConfig = false): Label {
    const label = this.label(text,x,y,24); label.node.getComponent(UITransform)!.setContentSize(width,56);
    label.color = new Color(30,88,185);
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
    const titleLabel = this.label(title,-315,y,20); titleLabel.node.getComponent(UITransform)!.setContentSize(230,55);
    const node = new Node(title); this.canvas.addChild(node); node.layer = Layers.Enum.UI_2D; node.setPosition(110,y);
    node.addComponent(UITransform).setContentSize(590,55);
    const labelNode = new Node('Text'); node.addChild(labelNode); labelNode.layer = Layers.Enum.UI_2D;
    labelNode.addComponent(UITransform).setContentSize(580,50);
    const label = labelNode.addComponent(Label); label.fontSize = 20; label.color = new Color(35,55,80);
    const edit = node.addComponent(EditBox); edit.textLabel = label; edit.string = value;
    edit.inputMode = EditBox.InputMode.SINGLE_LINE; edit.maxLength = 1024;
    return edit;
  }
}
