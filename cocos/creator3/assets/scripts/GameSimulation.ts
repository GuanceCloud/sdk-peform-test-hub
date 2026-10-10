/** Bounded deterministic game logic shared by automated and touch input. */
export type GameEvent = { type: 'move' | 'fire' | 'hit' | 'round_start' | 'round_complete';
  source: 'automatic' | 'touch' | 'simulation' | 'script'; round: number; score: number; player_y?: number; stage?: string; time_ms: number };
export class GameSimulation {
  readonly enemies: { x: number; y: number }[];
  readonly bullets = Array.from({length: 8}, () => ({ x: 0, y: 0, active: false }));
  readonly effects = Array.from({length: 12}, () => ({ x: 0, y: 0, active: false, remaining: 0 }));
  private activity = { pool_acquire_count: 0, pool_release_count: 0, pool_miss_count: 0 };
  takeActivity(): Record<string, number> {
    const result = this.activity;
    this.activity = { pool_acquire_count: 0, pool_release_count: 0, pool_miss_count: 0 };
    return result;
  }
  playerY = 0; score = 0; round = 1; stage: 'battle' | 'results' = 'battle';
  private accumulator = 0;
  private elapsed = 0; private stageTime = 0; private nextMove = 0; private nextFire = 0;
  private manualUntil = 0; private started = false;
  constructor(count: number, private readonly seed: number, private readonly emit: (event: GameEvent) => void,
              private readonly scripted = false) {
    this.enemies = Array.from({length: count}, (_, i) => ({ x: 100 + (i * 61 + seed % 97) % 300, y: (i % 5 - 2) * 42 }));
  }
  private event(type: GameEvent['type'], source: GameEvent['source']): void {
    this.emit({type, source, round: this.round, score: this.score, player_y: this.playerY, stage: this.stage, time_ms: Math.round(this.elapsed * 1000)});
  }
  transition(stage: 'battle' | 'results', round: number): void {
    this.started = true; this.stage = stage; this.round = round; this.stageTime = 0;
    this.bullets.forEach(b => { if (b.active) this.activity.pool_release_count++; b.active = false; });
    if (stage === 'battle') this.enemies.forEach((e, i) => { e.x = 100 + (i * 61 + this.seed % 97) % 300; });
    this.event(stage === 'battle' ? 'round_start' : 'round_complete', 'script');
  }
  command(type: 'move' | 'fire', y: number, source: 'automatic' | 'touch' | 'script'): void {
    if (this.stage !== 'battle') return;
    if (source === 'touch') this.manualUntil = this.elapsed + 2;
    if (type === 'move') { this.playerY = Math.max(-105, Math.min(105, y)); this.event('move', source); }
    else {
      const bullet = this.bullets.find(b => !b.active);
      if (!bullet) { this.activity.pool_miss_count++; return; }
      this.activity.pool_acquire_count++;
      Object.assign(bullet, {x: -280, y: this.playerY, active: true}); this.event('fire', source);
    }
  }
  update(dt: number): void {
    if (!Number.isFinite(dt) || dt <= 0) return;
    // Bound physics work after backgrounding or stalls; no unbounded catch-up.
    this.accumulator += Math.min(dt, 8/60);
    for (let steps = 0; steps < 8 && this.accumulator + 1e-9 >= 1/60; steps++) {
      this.step(1/60); this.accumulator = Math.max(0, this.accumulator - 1/60);
    }
  }
  private step(dt: number): void {
    if (!this.started && !this.scripted) { this.started = true; this.event('round_start', 'simulation'); }
    this.elapsed += dt; this.stageTime += dt;
    for (const effect of this.effects) if (effect.active) {
      effect.remaining -= dt;
      if (effect.remaining <= 0) { effect.active = false; this.activity.pool_release_count++; }
    }
    if (this.stage === 'results') {
      if (!this.scripted && this.stageTime >= 3) {
        this.round++; this.stage = 'battle'; this.stageTime = 0;
        this.enemies.forEach((e, i) => { e.x = 100 + (i * 61 + this.seed % 97) % 300; });
        this.event('round_start', 'simulation');
      }
      return;
    }
    if (!this.scripted && this.stageTime >= 12) {
      this.stage = 'results'; this.stageTime = 0;
      this.bullets.forEach(b => { if (b.active) this.activity.pool_release_count++; b.active = false; });
      this.event('round_complete', 'simulation'); return;
    }
    if (!this.scripted && this.elapsed >= this.nextMove && this.elapsed >= this.manualUntil) {
      const target = this.enemies.reduce((a,b) => a.x < b.x ? a : b);
      this.command('move', target.y, 'automatic'); this.nextMove = this.elapsed + .5;
    }
    if (!this.scripted && this.elapsed >= this.nextFire && this.elapsed >= this.manualUntil) {
      this.command('fire', this.playerY, 'automatic'); this.nextFire = this.elapsed + .25;
    }
    for (const enemy of this.enemies) { enemy.x -= 26 * dt; if (enemy.x < -230) enemy.x = 410; }
    for (const bullet of this.bullets) {
      if (!bullet.active) continue;
      const previous = bullet.x; bullet.x += 500 * dt;
      const hit = this.enemies.find(e => e.x >= previous - 16 && e.x <= bullet.x + 16 && Math.abs(e.y - bullet.y) < 18);
      if (hit) {
        bullet.active = false; this.activity.pool_release_count++;
        const effect = this.effects.find(e => !e.active);
        if (effect) {
          Object.assign(effect, { x: hit.x, y: hit.y, active: true, remaining: .25 });
          this.activity.pool_acquire_count++;
        } else this.activity.pool_miss_count++;
        hit.x = 410; this.score += 100; this.event('hit', 'simulation');
      } else if (bullet.x > 425) { bullet.active = false; this.activity.pool_release_count++; }
    }
  }
}
