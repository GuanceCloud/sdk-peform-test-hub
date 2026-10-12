import { Camera, Color, director, game, Graphics, Label, Node, UITransform, view } from 'cc';
import { GameEvent, GameSimulation } from './GameSimulation';
import { gameplayNodeLifecycle, PerfProfile, scenePresets } from './PerfProfile';
import type { GameStep } from './GameWorkload';

/** Deterministic procedural 2D workload. 3D-specific features fail explicitly. */
export class PerfScene {
  readonly root = new Node('PerformanceScene');
  private particles: Node[] = [];
  private player!: Node;
  private gameplay?: GameSimulation;
  private pendingGameEvents: GameEvent[] = [];
  dispatchGameEvents(): void {
    const events = this.pendingGameEvents; this.pendingGameEvents = [];
    for (const event of events) this.onGameEvent(event);
  }
  private gameEnabled = false;
  private scripted = false;
  inputLocked = false;
  private hud?: Label;
  onGameEvent: (event: GameEvent) => void = () => {};

  resetGameplay(): void {
    this.pendingGameEvents = [];
    this.removeSupplies(); this.lifecycleElapsed = 0; this.lastLifecycleCycle = -1;
    if (this.gameEnabled) this.gameplay = new GameSimulation(Math.ceil(this.particles.length/4), this.seed, e => this.pendingGameEvents.push(e), this.scripted);
  }
  applyGameStep(step: GameStep): boolean {
    if (!this.gameplay) return false;
    if (step.command === 'battle' || step.command === 'results') this.gameplay.transition(step.command, step.cycle + 1);
    else if (step.command) this.gameplay.command(step.command, step.y, 'script');
    this.dispatchGameEvents(); return true;
  }
  touch(y: number, fire: boolean): void {
    if (this.inputLocked) return;
    this.gameplay?.command('move', y/2, 'touch');
    if (fire) this.gameplay?.command('fire', y/2, 'touch');
  }
  private bolts: Node[] = [];
  private effects: Node[] = [];
  private supplies: Node[] = [];
  private lifecycleEnabled = false;
  private lifecycleElapsed = 0;
  private lastLifecycleCycle = -1;
  private elapsed = 0;
  private seed = 1;
  private moving = true;
  private churn = false;
  private nextChurn = 1;
  private cursor = 0;

  constructor(parent: Node) {
    parent.addChild(this.root); this.root.layer = parent.layer;
    this.root.addComponent(UITransform).setContentSize(880, 280);
  }

  apply(profile: PerfProfile, camera: Camera): Record<string, unknown> {
    if (profile.engine.scene === 'battle_3d') throw new Error('battle_3d requires the 3D scene adapter; do not label the 2D scene as 3D');
    game.frameRate = profile.engine.target_fps;
    const preset = scenePresets[profile.engine.quality];
    // Cocos destruction is deferred until frame end. Detach old children first
    // so same-frame preview/start does not duplicate the exported node count.
    for (const child of [...this.root.children]) { child.removeFromParent(); child.destroy(); }
    this.particles = []; this.bolts = []; this.effects = []; this.supplies = []; this.elapsed = 0;
    this.seed = profile.engine.seed; this.moving = profile.engine.scene !== 'static_ui';
    this.churn = profile.engine.scene === 'node_churn'; this.nextChurn = 1; this.cursor = 0;
    this.gameEnabled = profile.engine.scene === 'gameplay_2d'; this.gameplay = undefined; this.hud = undefined;
    this.scripted = profile.scenario_workload?.kind === 'gameplay_scripted_v1';
    this.lifecycleEnabled = this.scripted && this.gameEnabled && profile.engine.node_lifecycle === 'supply_wave_v1';
    const particles = this.gameEnabled ? Math.ceil(preset.particles * 1.25) : preset.particles;
    this.root.getComponent(UITransform)!.setContentSize(880, this.gameEnabled ? 700 : 280);
    this.createArena();
    for (let i = 0; i < particles; i++) {
      this.particles.push(this.createParticle(i));
    }

    if (this.gameEnabled) {
      for (let i = 0; i < 12; i++) {
        const effect = this.drawable(`Hit effect${i}`, 36, 36);
        const graphics = effect.addComponent(Graphics);
        graphics.strokeColor = new Color(255, 193, 87, 255); graphics.lineWidth = 3;
        graphics.circle(0, 0, 15); graphics.stroke(); effect.active = false; this.effects.push(effect);
      }
      const hud = this.drawable('Game status', 830, 40); hud.setPosition(0, 300);
      this.hud = hud.addComponent(Label); this.hud.fontSize = 17; this.hud.color = new Color(224, 241, 255, 255);
      this.hud.lineHeight = 24; this.hud.overflow = Label.Overflow.SHRINK;
      this.hud.horizontalAlign = Label.HorizontalAlign.CENTER; this.hud.verticalAlign = Label.VerticalAlign.CENTER;
      hud.getComponent(UITransform)!.setContentSize(830, 40);
      this.resetGameplay();
    }

    // Camera screenScale is only honored by appropriate render pipelines. Report
    // a missing pipeline adapter instead of pretending a requested scale applied.
    const pipeline = director.root?.pipeline;
    let effectiveScale: number | null = null;
    if (pipeline && 'shadingScale' in pipeline) {
      const scalable = pipeline as unknown as { shadingScale: number };
      scalable.shadingScale = preset.renderScale;
      effectiveScale = scalable.shadingScale;
    }
    camera.usePostProcess = false;
    this.update(0);
    return {
      target_fps: profile.engine.target_fps, configured_fps: Number(game.frameRate),
      actual_render_fps: null, quality: profile.engine.quality, scene: profile.engine.scene,
      scene_workload_revision: this.scripted ? (this.lifecycleEnabled ? 'space-patrol-scripted-lifecycle-v1' : 'space-patrol-scripted-v1') : this.gameEnabled ? 'space-patrol-gameplay-v3' : 'space-patrol-2d-v2',
      ...(this.lifecycleEnabled ? { node_lifecycle: { ...gameplayNodeLifecycle } } : {}),
      gameplay: this.gameEnabled ? { version: this.scripted ? 4 : 3, input: this.scripted ? 'fixed_business_script_touch_disabled_during_run' : 'automatic_and_touch_shared_commands', physics_step_seconds: 1/60,
        battle_seconds: this.scripted ? 45 : 12, results_seconds: this.scripted ? 15 : 3,
        move_interval_seconds: this.scripted ? null : .5, fire_interval_seconds: this.scripted ? null : .25,
        max_projectiles: 8, max_hit_effects: 12, hit_effect_seconds: .25, node_reuse: 'preallocated_fixed_slots',
        max_physics_seconds_per_update: .1333333333,
        network: 'configured_rate_HTTP_actual_game_state_query_fixed_response_fixture', telemetry: this.scripted ? 'versioned_script_inputs_with_separate_actual_collision_evidence' : 'actual_commands_collisions_rounds' } : null,
      visual_content: 'starfield_enemy_drones_player_ship_projectiles',
      arena_size: { width: 880, height: this.gameEnabled ? 700 : 280 },
      drawable_node_count: this.root.children.length,
      initialized_nodes: this.root.children.length, node_initialization_scope: 'scene_apply_before_run',
      active_node_scope: this.gameEnabled ? 'active_direct_scene_children' : 'direct_scene_children',
      pool_activity_scope: this.gameEnabled ? 'projectile_and_hit_effect_slots' : 'not_applicable',
      churn_nodes_per_second: this.churn ? Math.max(1, Math.floor(preset.particles/10)) : 0,
      seed: profile.engine.seed, particle_count: this.particles.length,
      render_scale_requested: preset.renderScale, render_scale_effective: effectiveScale,
      shadows: { status: 'unsupported', reason: 'Procedural 2D workload has no shadow pass' },
      post_process: { status: 'unsupported', reason: 'No 2D postprocess adapter' },
      resolution_scale: effectiveScale === null ? { status: 'unsupported', reason: 'Pipeline lacks shadingScale' } : { status: 'applied' },
      design_resolution: { width: view.getDesignResolutionSize().width, height: view.getDesignResolutionSize().height },
    };
  }

  private drawable(name: string, width: number, height: number): Node {
    const node = new Node(name); node.layer = this.root.layer; this.root.addChild(node);
    node.addComponent(UITransform).setContentSize(width, height);
    return node;
  }

  private createArena(): void {
    const height = this.gameEnabled ? 700 : 280, half = height/2;
    const arena = this.drawable('Space arena', 880, height);
    const sky = arena.addComponent(Graphics);
    sky.fillColor = new Color(13, 24, 48, 255); sky.rect(-440, -half, 880, height); sky.fill();
    sky.strokeColor = new Color(35, 61, 89, 255); sky.lineWidth = 1;
    for (let x = -400; x <= 400; x += 80) { sky.moveTo(x, -half+10); sky.lineTo(x, half-10); }
    for (let y = -half+40; y <= half-40; y += 50) { sky.moveTo(-430, y); sky.lineTo(430, y); }
    sky.stroke();
    sky.fillColor = new Color(37, 74, 111, 255); sky.circle(290, 40, 65); sky.fill();
    sky.fillColor = new Color(57, 109, 139, 255); sky.circle(275, 55, 37); sky.fill();
    this.player = this.drawable('Player ship', 60, 40);
    const ship = this.player.addComponent(Graphics);
    ship.fillColor = new Color(68, 221, 234, 255);
    ship.moveTo(28, 0); ship.lineTo(-22, 20); ship.lineTo(-12, 0); ship.lineTo(-22, -20); ship.close(); ship.fill();
    ship.fillColor = new Color(255, 179, 71, 255);
    ship.moveTo(-16, 9); ship.lineTo(-38, 0); ship.lineTo(-16, -9); ship.close(); ship.fill();
    for (let i = 0; i < (this.gameEnabled ? 8 : 6); i++) {
      const bolt = this.drawable(`Projectile${i}`, 22, 5);
      const graphics = bolt.addComponent(Graphics);
      graphics.fillColor = new Color(145, 247, 181, 255); graphics.rect(-11, -2, 22, 4); graphics.fill();
      this.bolts.push(bolt);
    }
  }

  private createParticle(i: number): Node {
    const particle = this.drawable(i % 4 === 0 ? `Enemy${i}` : `Star${i}`, 26, 22);
    const graphics = particle.addComponent(Graphics);
    if (i % 4 === 0) {
      graphics.fillColor = new Color(246, 106, 114, 255);
      graphics.moveTo(-14, 0); graphics.lineTo(0, 11); graphics.lineTo(14, 0); graphics.lineTo(0, -11); graphics.close(); graphics.fill();
      graphics.fillColor = new Color(255, 224, 153, 255); graphics.circle(-3, 0, 3); graphics.fill();
    } else {
      graphics.fillColor = new Color(130 + i % 100, 185, 225, 255);
      graphics.circle(0, 0, 1 + i % 3); graphics.fill();
    }
    return particle;
  }

  private removeSupplies(): number {
    const count = this.supplies.length;
    for (const node of this.supplies) { node.removeFromParent(); node.destroy(); }
    this.supplies = [];
    return count;
  }

  private updateSupplies(dt: number, phaseActive: boolean): { created: number; destroyed: number } {
    if (!this.lifecycleEnabled || !phaseActive) return { created: 0, destroyed: this.removeSupplies() };
    if (Number.isFinite(dt) && dt > 0) this.lifecycleElapsed += dt;
    const preset = gameplayNodeLifecycle;
    const cycle = Math.floor(this.lifecycleElapsed / preset.cycle_seconds);
    const within = this.lifecycleElapsed - cycle * preset.cycle_seconds;
    let created = 0, destroyed = 0;
    if (this.supplies.length && (cycle !== this.lastLifecycleCycle || within >= preset.remove_destroy_seconds))
      destroyed = this.removeSupplies();
    // One wave in the current live window only. Stalls never replay expired waves.
    if (within >= preset.spawn_seconds && within < preset.remove_destroy_seconds && cycle !== this.lastLifecycleCycle) {
      this.lastLifecycleCycle = cycle;
      for (let i = 0; i < preset.nodes_per_cycle; i++) {
        const node = this.drawable(`Supply crate ${cycle + 1}.${i + 1}`, 30, 30);
        const graphics = node.addComponent(Graphics);
        graphics.fillColor = new Color(255, 193, 87, 255); graphics.rect(-15, -15, 30, 30); graphics.fill();
        graphics.strokeColor = new Color(13, 24, 48, 255); graphics.lineWidth = 3;
        graphics.moveTo(-8, 0); graphics.lineTo(8, 0); graphics.moveTo(0, -8); graphics.lineTo(0, 8); graphics.stroke();
        this.supplies.push(node); created++;
      }
    }
    for (let i = 0; i < this.supplies.length; i++)
      this.supplies[i].setPosition(-180 + i * 120, 250 - (within - preset.spawn_seconds) * 30);
    return { created, destroyed };
  }

  update(dt: number, phaseActive = false): Record<string, number> {
    const started = performance.now();
    let mutations = 0;
    this.elapsed += this.moving ? dt : 0;
    this.gameplay?.update(dt);
    const lifecycle = this.updateSupplies(dt, phaseActive);
    if (this.churn && this.elapsed >= this.nextChurn) {
      // Bound churn per frame after stalls; never replay an unbounded backlog.
      mutations = Math.max(1, Math.floor(this.particles.length/10));
      for (let n = 0; n < mutations; n++) {
        const i = this.cursor++ % this.particles.length;
        this.particles[i].removeFromParent(); this.particles[i].destroy();
        this.particles[i] = this.createParticle(i);
      }
      this.nextChurn = this.elapsed + 1;
    }
    for (let i = 0; i < this.particles.length; i++) {
      const phase = (i * 37 + this.seed % 997) / 97;
      const x = 420 - ((i * 97 + this.seed % 997 + this.elapsed * (45 + i % 5 * 12)) % 840);
      const enemy = this.gameplay && i % 4 === 0 ? this.gameplay.enemies[i/4] : undefined;
      this.particles[i].setPosition(enemy ? enemy.x : x, enemy ? enemy.y*2 : Math.sin(phase + this.elapsed * .35) * (this.gameEnabled ? 250 : 112));
    }
    if (this.player) this.player.setPosition(-310, this.gameplay ? this.gameplay.playerY*2 : Math.sin(this.elapsed * 1.6) * 82);
    for (let i = 0; i < this.bolts.length; i++) {
      if (this.gameplay) {
        const bullet = this.gameplay.bullets[i]; this.bolts[i].active = bullet.active;
        this.bolts[i].setPosition(bullet.x, bullet.y*2); continue;
      }
      this.bolts[i].setPosition(-270 + ((this.elapsed * 240 + i * 110) % 660), Math.sin(this.elapsed * 1.6 - i * .3) * 82);
    }
    for (let i = 0; i < this.effects.length; i++) {
      const effect = this.gameplay!.effects[i]; this.effects[i].active = effect.active;
      if (effect.active) this.effects[i].setPosition(effect.x, effect.y*2);
    }
    if (this.hud && this.gameplay) this.hud.string = `SPACE PATROL  /  ${this.gameplay.stage.toUpperCase()}  /  ROUND ${this.gameplay.round}  /  SCORE ${this.gameplay.score}`;
    const activity = this.gameplay?.takeActivity();
    return { update_ms: performance.now()-started,
      active_nodes: this.gameEnabled ? this.root.children.filter(node => node.active).length : this.root.children.length,
      scene_child_nodes: this.root.children.length, ...(activity ?? {}),
      created_nodes: mutations + lifecycle.created, destroyed_nodes: mutations + lifecycle.destroyed,
      transform_updates: this.particles.length + this.bolts.length + (this.player ? 1 : 0) + this.effects.filter(node => node.active).length + this.supplies.length };
  }
}
