/** Engine-thread admission with logical lanes; HTTP completion never gates pacing. */
export const SCHEDULER = 'cocos_js_logical_lanes_bounded_frame_admission_v2';
export const BUSINESS_SCHEDULER = 'cocos_js_reserved_business_admission_v3';
export const WORKLOAD_REVISION = 'cocos-async-scenes-v3';
export interface InputSchedule { size: number; late_tolerance_ms: number; offsetMillis(index: number): number;
  business?: { slots: number[]; reserved_slots: number; deadline_ms: number } }
export interface BusinessObservation { index: number; planned_offset_ms: number; observed_offset_ms: number;
  delay_ms: number; deadline_ms: number;
  outcome: 'admitted' | 'completed' | 'failed' | 'expired' | 'capacity_rejected' | 'phase_closed' }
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
  private businessCursor = 0;
  private businessSlots = new Set<number>();
  private businessInflight = 0;
  private businessAttempted = 0;
  private businessCompleted = 0;
  private businessFailed = 0;
  private businessExpired = 0;
  private businessRejected = 0;
  private businessClosed = 0;
  private businessLate = 0;
  private businessMaxDelay = 0;
  private resolve!: () => void;
  readonly done = new Promise<void>(resolve => { this.resolve = resolve; });
  constructor(private rate: number, private duration: number, private producers: number, private capacity: number,
              private sample: (index: number, lane: number) => Promise<boolean>, private plan?: InputSchedule,
              private observeBusiness?: (row: BusinessObservation) => void) {
    if (plan?.business) {
      if (capacity <= plan.business.reserved_slots) throw new Error('Business reservation requires pressure capacity');
      this.businessSlots = new Set(plan.business.slots);
    }
  }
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
    const business = this.plan?.business;
    // Independent cursor: expired pressure slots cannot delay a due business command.
    while (business && this.businessCursor < business.slots.length && admitted < 32 && performance.now() < end) {
      const slot = business.slots[this.businessCursor];
      const due = this.started + this.plan!.offsetMillis(slot);
      if (performance.now() < due) break;
      this.businessCursor++; admitted++;
      const delay = Math.max(0, performance.now() - due);
      this.businessMaxDelay = Math.max(this.businessMaxDelay, delay);
      if (delay > this.plan!.late_tolerance_ms) this.businessLate++;
      if (delay > business.deadline_ms) {
        this.expired++; this.businessExpired++; this.observation(slot, 'expired');
      } else if (this.inflight >= this.capacity) {
        this.rejected++; this.businessRejected++; this.observation(slot, 'capacity_rejected');
      } else this.admit(slot, true);
    }
    while (this.slots < target && performance.now() >= this.next && performance.now() < end && admitted < 32) {
      const slot = this.slots++;
      const late = !!this.plan && performance.now() - this.next > this.plan.late_tolerance_ms;
      admitted++; this.next = this.plan ? this.started + this.plan.offsetMillis(this.slots) : this.next + period;
      if (this.businessSlots.has(slot)) continue; // Its original input is handled exactly once above.
      if (late) { this.expired++; continue; }
      if (this.inflight >= this.capacity || (business &&
          this.inflight - this.businessInflight >= this.capacity - business.reserved_slots)) this.rejected++;
      else this.admit(slot, false);
    }
    if (!this.plan && admitted === 32 && this.next <= performance.now()) this.next = performance.now() + period;
    const nextBusiness = business && this.businessCursor < business.slots.length
      ? this.started + this.plan!.offsetMillis(business.slots[this.businessCursor]) : end;
    const wake = Math.min(this.slots >= target ? end : this.next, nextBusiness, end);
    this.timer = setTimeout(() => this.tick(), Math.max(0, wake-performance.now()));
  }
  private observation(slot: number, outcome: BusinessObservation['outcome']): void {
    const planned = this.plan!.offsetMillis(slot), observed = performance.now() - this.started;
    this.observeBusiness?.({ index: slot + 1, planned_offset_ms: planned, observed_offset_ms: observed,
      delay_ms: Math.max(0, observed - planned), deadline_ms: this.plan!.business!.deadline_ms, outcome });
  }
  private admit(slot: number, business: boolean): void {
    this.attempted++;
    const index = this.plan ? slot + 1 : this.attempted;
    this.inflight++; this.peak = Math.max(this.peak, this.inflight);
    if (business) { this.businessInflight++; this.businessAttempted++; this.observation(slot, 'admitted'); }
    let task: Promise<boolean>;
    try { task = this.sample(index, (index-1)%this.producers); }
    catch { task = Promise.resolve(false); }
    Promise.resolve(task).then(ok => this.settle(ok, slot, business), () => this.settle(false, slot, business));
  }
  private settle(ok: boolean, slot: number, business: boolean): void {
    this.inflight--; if (ok) this.completed++; else this.failed++;
    if (business) {
      this.businessInflight--;
      if (ok) this.businessCompleted++; else this.businessFailed++;
      this.observation(slot, ok ? 'completed' : 'failed');
    }
    this.converge();
  }
  close(): void {
    if (this.ended !== undefined) return;
    this.ended = performance.now(); if (this.timer !== undefined) clearTimeout(this.timer);
    const business = this.plan?.business;
    while (business && this.businessCursor < business.slots.length) {
      this.businessClosed++; this.observation(business.slots[this.businessCursor++], 'phase_closed');
    }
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
      ...(this.plan?.business ? { business_target_count: this.plan.business.slots.length,
        business_attempted_count: this.businessAttempted, business_completed_count: this.businessCompleted,
        business_failed_count: this.businessFailed, business_expired_count: this.businessExpired,
        business_backpressure_count: this.businessRejected, business_phase_closed_count: this.businessClosed,
        business_late_count: this.businessLate, business_delay_max_ms: this.businessMaxDelay,
        business_reserved_slots: this.plan.business.reserved_slots, business_deadline_ms: this.plan.business.deadline_ms,
        pressure_backpressure_count: this.rejected - this.businessRejected,
        pressure_expired_count: this.expired - this.businessExpired } : {}),
      sample_inflight_count: this.inflight, sample_inflight_peak: this.peak, max_inflight_samples: this.capacity,
      producer_count: this.producers, production_duration_ms: production, duration_ms: elapsed,
      inflight_tail_duration_ms: Math.max(0, elapsed-production),
      issued_rate_per_second: production > 0 ? this.attempted*1000/production : 0,
      completed_rate_per_second: elapsed > 0 ? this.completed*1000/elapsed : 0,
      actual_rate_per_second: elapsed > 0 ? this.attempted*1000/elapsed : 0 };
  }
}
