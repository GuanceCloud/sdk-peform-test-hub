package com.ft.perftest;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/** Parallel pacing independent of asynchronous completion, with bounded admission. */
final class LoadScheduler {
    static final String IDENTITY = "parallel_async_bounded_no_extra_wait_v1";
    interface Cancelled { boolean getAsBoolean(); }
    interface Completion { void done(boolean success); }
    interface Work { void start(int index, int producer, Completion completion) throws Exception; }
    interface Schedule { int size(); long offsetNanos(int index); }
    private final int limit;
    private int target, attempted, completed, failed, rejected, pending, peak;
    private long started, duration, productionDuration, finished;
    private boolean producing;
    private int late;
    private long maxDelay;

    LoadScheduler(int limit) { this.limit = Math.max(1, limit); }

    synchronized Map<String, Object> snapshot() {
        double elapsed = started == 0 ? 0 : ((finished == 0 ? System.nanoTime() : finished)-started)/1e9;
        double production = producing ? Math.min(duration/1e9, elapsed) : productionDuration/1e9;
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("scheduler", IDENTITY);
        row.put("sample_target_count", target); row.put("sample_attempted_count", attempted);
        row.put("sample_completed_count", completed); row.put("sample_failed_count", failed);
        row.put("sample_not_started_count", Math.max(0, target-attempted));
        row.put("sample_backpressure_count", rejected); row.put("sample_inflight_count", pending);
        row.put("sample_inflight_peak", peak); row.put("max_inflight_samples", limit);
        row.put("production_duration_ms", production*1000);
        row.put("issued_rate_per_second", production > 0 ? attempted/production : 0);
        row.put("completed_rate_per_second", elapsed > 0 ? completed/elapsed : 0);
        row.put("schedule_late_count", late); row.put("schedule_delay_max_ms", maxDelay / 1e6);
        return row;
    }

    /** A fixed plan. Missed deadlines are skipped, never replayed as a catch-up burst. */
    void runSchedule(double seconds, int threads, Schedule schedule, Cancelled cancelled,
                     Work work, Runnable tick) throws InterruptedException {
        if (seconds <= 0 || threads <= 0) throw new IllegalArgumentException("Invalid schedule");
        synchronized (this) {
            started = System.nanoTime(); duration = (long)(seconds * 1e9);
            producing = true; target = schedule.size();
        }
        ExecutorService producers = Executors.newFixedThreadPool(threads);
        CountDownLatch lanes = new CountDownLatch(threads);
        try {
            for (int lane = 0; lane < threads; lane++) {
                final int producer = lane;
                producers.submit(() -> {
                    try {
                        for (int slot = producer; slot < schedule.size(); slot += threads) {
                            long due = started + schedule.offsetNanos(slot);
                            while (!cancelled.getAsBoolean() && System.nanoTime() < due)
                                TimeUnit.NANOSECONDS.sleep(Math.max(1, Math.min(10_000_000, due - System.nanoTime())));
                            if (cancelled.getAsBoolean() || System.nanoTime() >= started + duration) break;
                            long delay = Math.max(0, System.nanoTime() - due);
                            long allowedDelay = slot + threads < schedule.size()
                                    ? Math.min(250_000_000L, schedule.offsetNanos(slot + threads) - schedule.offsetNanos(slot))
                                    : 250_000_000L;
                            synchronized (this) {
                                maxDelay = Math.max(maxDelay, delay);
                                if (delay >= allowedDelay) { late++; continue; }
                                if (pending >= limit) { rejected++; continue; }
                                attempted++; pending++; peak = Math.max(peak, pending);
                            }
                            AtomicBoolean settled = new AtomicBoolean();
                            Completion done = success -> {
                                if (!settled.compareAndSet(false, true)) return;
                                synchronized (this) {
                                    pending--; if (success) completed++; else failed++; notifyAll();
                                }
                            };
                            try { work.start(slot + 1, producer, done); }
                            catch (Throwable error) { done.done(false); }
                        }
                    } catch (InterruptedException error) { Thread.currentThread().interrupt(); }
                    finally { lanes.countDown(); }
                });
            }
            long lastTick = started;
            while (!lanes.await(20, TimeUnit.MILLISECONDS)) {
                if (System.nanoTime() - lastTick >= 1_000_000_000L) { tick.run(); lastTick = System.nanoTime(); }
            }
            while (!cancelled.getAsBoolean() && System.nanoTime() < started + duration) {
                TimeUnit.MILLISECONDS.sleep(20);
                if (System.nanoTime() - lastTick >= 1_000_000_000L) { tick.run(); lastTick = System.nanoTime(); }
            }
            synchronized (this) { productionDuration = Math.min(duration, System.nanoTime() - started); producing = false; }
            for (;;) {
                synchronized (this) { if (pending == 0) break; wait(1000); }
                tick.run();
            }
            synchronized (this) { finished = System.nanoTime(); }
        } finally {
            producers.shutdownNow();
            boolean interrupted = Thread.interrupted();
            for (;;) {
                try { lanes.await(); break; } catch (InterruptedException error) { interrupted = true; }
            }
            synchronized (this) {
                while (pending != 0) {
                    try { wait(); } catch (InterruptedException error) { interrupted = true; }
                }
                if (finished == 0) {
                    productionDuration = Math.min(duration, System.nanoTime() - started);
                    producing = false; finished = System.nanoTime();
                }
            }
            if (interrupted) Thread.currentThread().interrupt();
        }
    }

    void run(double seconds, int rate, int threads, Cancelled cancelled, Work work, Runnable tick) throws InterruptedException {
        if (seconds <= 0 || rate <= 0 || threads <= 0) throw new IllegalArgumentException("Invalid load");
        synchronized (this) {
            started = System.nanoTime(); duration = (long)(seconds*1e9); producing = true;
            target = (int)Math.ceil(seconds*rate);
        }
        final long deadline = started+duration, step = Math.max(1, Math.round(1e9*threads/rate));
        ExecutorService producers = Executors.newFixedThreadPool(threads);
        CountDownLatch lanes = new CountDownLatch(threads);
        try {
            for (int lane=0; lane<threads; lane++) {
                final int producer = lane;
                producers.submit(() -> {
                    try {
                        long next = started+Math.round(1e9*producer/rate);
                        while (!cancelled.getAsBoolean() && System.nanoTime()<deadline && next<deadline) {
                            long now = System.nanoTime();
                            if (now<next) { TimeUnit.NANOSECONDS.sleep(Math.min(10_000_000, next-now)); continue; }
                            int index = 0;
                            synchronized (this) {
                                if (pending>=limit) rejected++;
                                else { index=++attempted; pending++; peak=Math.max(peak,pending); }
                            }
                            if (index>0) {
                                AtomicBoolean settled = new AtomicBoolean();
                                Completion done = success -> {
                                    if (!settled.compareAndSet(false,true)) return;
                                    synchronized (this) {
                                        pending--; if (success) completed++; else failed++;
                                        notifyAll();
                                    }
                                };
                                try { work.start(index,producer,done); }
                                catch (Throwable exception) { done.done(false); }
                            }
                            next = Math.max(next+step, System.nanoTime());
                        }
                    } catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
                    finally { lanes.countDown(); }
                });
            }
            long lastTick = started;
            while (!lanes.await(20,TimeUnit.MILLISECONDS)) {
                if (System.nanoTime()-lastTick>=1_000_000_000L) { tick.run(); lastTick=System.nanoTime(); }
            }
            while (!cancelled.getAsBoolean() && System.nanoTime()<deadline)
                TimeUnit.NANOSECONDS.sleep(Math.max(1, Math.min(10_000_000,deadline-System.nanoTime())));
            synchronized (this) { productionDuration=Math.min(duration,System.nanoTime()-started); producing=false; }
            for (;;) {
                synchronized (this) { if (pending==0) break; wait(1000); }
                tick.run();
            }
            synchronized (this) { finished=System.nanoTime(); }
        } finally {
            producers.shutdownNow();
            // Never reset SDK state while callbacks are still running, even on interruption.
            boolean interrupted = Thread.interrupted();
            for (;;) {
                try { lanes.await(); break; }
                catch (InterruptedException again) { interrupted = true; }
            }
            synchronized (this) {
                while (pending != 0) {
                    try { wait(); } catch (InterruptedException again) { interrupted = true; }
                }
                if (finished == 0) {
                    productionDuration = Math.min(duration, System.nanoTime()-started);
                    producing = false; finished = System.nanoTime();
                }
            }
            if (interrupted) Thread.currentThread().interrupt();
        }
    }
}
