/** Engine-thread admission with logical lanes; HTTP completion never gates pacing. */
export const SCHEDULER = 'cocos_js_logical_lanes_bounded_frame_admission_v2';
export const WORKLOAD_REVISION = 'cocos-async-scenes-v3';
export interface InputSchedule { size: number; late_tolerance_ms: number; offsetMillis(index: number): number }
export class DurationHistogram {
  private buckets = new Map<number, number>();
  private count = 0;
  private sum = 0;
  private max = 0;
  add(ms: number): void {
    const ns = Math.max(0, ms * 1e6);
    const bin = ns > 1 ? Math.ceil(Math.log(ns) / Math.log(1.05)) : 0;
    this.buckets.set(bin, (this.buckets.get(bin) ?? 0) + 1);
    this.count++; this.sum += ns; this.max = Math.max(this.max, ns);
  }
  private quantile(q: number): number | null {
    let count = 0;
    for (const bin of [...this.buckets.keys()].sort((a, b) => a-b)) {
      count += this.buckets.get(bin)!;
      if (count >= Math.ceil(this.count*q)) return Math.min(this.max, Math.pow(1.05, bin));
    }
    return null;
  }
  fields(prefix: string, scope: string): Record<string, unknown> {
    return Object.fromEntries(Object.entries({ count: this.count, avg_ns: this.count ? this.sum/this.count : null,
      p95_ns: this.quantile(.95), p99_ns: this.quantile(.99), scope,
      quantile_method: 'log_histogram_upper_edge', relative_error_bound: .05, absolute_error_floor_ns: 1,
    }).map(([key, value]) => [`${prefix}_${key}`, value]));
  }
}
export class LoadScheduler {
  private timer?: ReturnType<typeof setTimeout>;
  private started = 0;
  private ended?: number;
  private settled?: number;
  private next = 0;
  private slots = 0;
  private attempted = 0;
  private completed = 0;
  private failed = 0;
  private rejected = 0;
  private expired = 0;
  private inflight = 0;
  private peak = 0;
  private resolve!: () => void;
  readonly done = new Promise<void>(resolve => { this.resolve = resolve; });
  constructor(private rate: number, private duration: number, private producers: number, private capacity: number,
              private sample: (index: number, lane: number) => Promise<boolean>, private plan?: InputSchedule) {}
  start(beforeFirst?: () => void): void { this.started = performance.now(); this.next = this.started; beforeFirst?.(); this.tick(); }
  private tick(): void {
    if (this.ended !== undefined) return;
    const now = performance.now(), end = this.started + this.duration;
    if (now >= end) { this.close(); return; }
    const target = this.plan?.size ?? Math.ceil(this.duration * this.rate / 1000), period = 1000 / this.rate;
    // Native Creator timers run on frame ticks. Admit all currently due slots,
    // bounded to 32 per turn, instead of accidentally limiting the load to FPS.
    // A long stall never authorizes an unbounded catch-up burst.
    let admitted = 0;
    while (this.slots < target && performance.now() >= this.next && performance.now() < end && admitted < 32) {
      const slot = this.slots++;
      const late = !!this.plan && performance.now() - this.next > this.plan.late_tolerance_ms;
      admitted++; this.next = this.plan ? this.started + this.plan.offsetMillis(this.slots) : this.next + period;
      if (late) { this.expired++; continue; }
      if (this.inflight >= this.capacity) this.rejected++;
      else {
        this.attempted++;
        const index = this.plan ? slot + 1 : this.attempted;
        this.inflight++; this.peak = Math.max(this.peak, this.inflight);
        let task: Promise<boolean>;
        try { task = this.sample(index, (index-1)%this.producers); }
        catch { task = Promise.resolve(false); }
        Promise.resolve(task).then(ok => this.settle(ok), () => this.settle(false));
      }
    }
    if (!this.plan && admitted === 32 && this.next <= performance.now()) this.next = performance.now() + period;
    const wake = this.slots >= target ? end : Math.min(this.next, end);
    this.timer = setTimeout(() => this.tick(), Math.max(0, wake-performance.now()));
  }
  private settle(ok: boolean): void {
    this.inflight--; if (ok) this.completed++; else this.failed++;
    this.converge();
  }
  close(): void {
    if (this.ended !== undefined) return;
    this.ended = performance.now(); if (this.timer !== undefined) clearTimeout(this.timer);
    this.converge();
  }
  private converge(): void {
    if (this.ended !== undefined && !this.inflight && this.settled === undefined) {
      this.settled = performance.now(); this.resolve();
    }
  }
  snapshot(): Record<string, number> {
    const production = (this.ended ?? performance.now())-this.started;
    const elapsed = (this.settled ?? performance.now())-this.started;
    const target = this.plan?.size ?? Math.ceil(this.duration*this.rate/1000);
    return { sample_target_count: target, sample_attempted_count: this.attempted,
      sample_completed_count: this.completed, sample_failed_count: this.failed,
      sample_not_started_count: target-this.attempted, sample_backpressure_count: this.rejected,
      ...(this.plan ? { sample_expired_count: this.expired } : {}),
      sample_inflight_count: this.inflight, sample_inflight_peak: this.peak, max_inflight_samples: this.capacity,
      producer_count: this.producers, production_duration_ms: production, duration_ms: elapsed,
      inflight_tail_duration_ms: Math.max(0, elapsed-production),
      issued_rate_per_second: production > 0 ? this.attempted*1000/production : 0,
      completed_rate_per_second: elapsed > 0 ? this.completed*1000/elapsed : 0,
      actual_rate_per_second: elapsed > 0 ? this.attempted*1000/elapsed : 0 };
  }
}
