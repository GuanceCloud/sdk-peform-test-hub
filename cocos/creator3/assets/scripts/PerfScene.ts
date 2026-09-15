import { Camera, Color, director, game, Graphics, Node, UITransform, view } from 'cc';
import { PerfProfile, scenePresets } from './PerfProfile';

/** Deterministic procedural 2D workload. 3D-specific features fail explicitly. */
export class PerfScene {
  readonly root = new Node('PerformanceScene');
  private particles: Node[] = [];
  private elapsed = 0;
  private seed = 1;
  private moving = true;

  constructor(parent: Node) {
    parent.addChild(this.root);
    this.root.addComponent(UITransform).setContentSize(960, 300);
  }

  apply(profile: PerfProfile, camera: Camera): Record<string, unknown> {
    if (profile.engine.scene === 'battle_3d') throw new Error('battle_3d requires the 3D scene adapter; do not label the 2D scene as 3D');
    game.frameRate = profile.engine.target_fps;
    const preset = scenePresets[profile.engine.quality];
    this.root.destroyAllChildren(); this.particles = []; this.elapsed = 0;
    this.seed = profile.engine.seed; this.moving = profile.engine.scene !== 'static_ui';
    for (let i = 0; i < preset.particles; i++) {
      const particle = new Node(`Particle${i}`); this.root.addChild(particle); particle.layer = this.root.layer;
      particle.addComponent(UITransform).setContentSize(12, 12);
      const graphics = particle.addComponent(Graphics);
      graphics.fillColor = new Color(40 + i % 100, 130, 220, 255); graphics.circle(0, 0, 4 + i % 4); graphics.fill();
      this.particles.push(particle);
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
      seed: profile.engine.seed, particle_count: this.particles.length,
      render_scale_requested: preset.renderScale, render_scale_effective: effectiveScale,
      shadows: { status: 'unsupported', reason: 'Procedural 2D workload has no shadow pass' },
      post_process: { status: 'unsupported', reason: 'No 2D postprocess adapter' },
      resolution_scale: effectiveScale === null ? { status: 'unsupported', reason: 'Pipeline lacks shadingScale' } : { status: 'applied' },
      design_resolution: { width: view.getDesignResolutionSize().width, height: view.getDesignResolutionSize().height },
    };
  }

  update(dt: number): void {
    this.elapsed += this.moving ? dt : 0;
    for (let i = 0; i < this.particles.length; i++) {
      const phase = (i * 37 + this.seed % 997) / 97;
      this.particles[i].setPosition(Math.sin(this.elapsed + phase) * 410, Math.cos(this.elapsed * .7 + phase * 2) * 110);
    }
  }
}
