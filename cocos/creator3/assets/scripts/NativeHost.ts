import { native, sys } from 'cc';

export function host<T = Record<string, unknown>>(action: string, payload: Record<string, unknown> = {}): T {
  if (!sys.isNative) throw new Error('Performance host requires native iOS or Android');
  const message = JSON.stringify({ action, ...payload });
  const raw = sys.os === sys.OS.IOS
    ? native.reflection.callStaticMethod('FTPerfHost', 'invoke:', message)
    : sys.os === sys.OS.ANDROID
      ? native.reflection.callStaticMethod('com/ft/perftest/FTPerfHost', 'invoke', '(Ljava/lang/String;)Ljava/lang/String;', message)
      : null;
  if (typeof raw !== 'string') throw new Error('Native performance bridge missing; run native integration after Creator build');
  const result = JSON.parse(raw) as { ok: boolean; error?: string; data: T };
  if (!result.ok) throw new Error(result.error ?? 'Native performance host operation failed');
  return result.data;
}

export class NativeRunStore {
  readonly cacheIsolation: string;
  readonly firstRunInHostStorage: boolean | null;
  constructor(readonly runID: string) {
    const created = host<{ cache_isolation?: string; first_run_in_host_storage?: boolean }>('create', { run_id: runID });
    this.cacheIsolation = created.cache_isolation ?? 'unverified';
    this.firstRunInHostStorage = typeof created.first_run_in_host_storage === 'boolean' ? created.first_run_in_host_storage : null;
  }
  write(file: string, value: unknown): void { host('write', { run_id: this.runID, file, value }); }
  append(file: string, value: unknown): void { host('append', { run_id: this.runID, file, value }); }
}
