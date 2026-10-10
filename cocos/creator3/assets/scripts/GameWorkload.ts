/** Versioned business input plan. Independent of SDK enablement and render FPS. */
export const GAME_WORKLOAD = 'cocos-gameplay-scripted-v1';
export type GameStep = { offset_ms: number; cycle: number; name: string;
  command?: 'move' | 'fire' | 'battle' | 'results'; y: number;
  log: boolean; action: boolean; error: boolean; view: boolean };
export type GameBudgetKey = 'steps' | 'logs' | 'actions' | 'errors' | 'views' | 'http' | 'moves' | 'fires' | 'rounds';
export const GAME_BUDGET_KEYS: GameBudgetKey[] = ['steps', 'logs', 'actions', 'errors', 'views', 'http', 'moves', 'fires', 'rounds'];
const offsets = [...Array.from({length: 23}, (_, i) => i * 2000), ...Array.from({length: 7}, (_, i) => 45000 + i * 2000)];
const business = new Set([0, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23]);
export const GAME_LOG_MESSAGE = 'Cocos patrol state '.padEnd(256, 'x');
export class GameWorkload {
  readonly size: number;
  readonly late_tolerance_ms = 250;
  constructor(readonly duration_ms: number, readonly tier: 'light' | 'medium', readonly rate: number) {
    this.size = tier === 'light' ? duration_ms / 60000 * 30 : duration_ms / 1000 * rate;
  }
  offsetMillis(index: number): number {
    return this.tier === 'light' ? Math.floor(index / 30) * 60000 + offsets[index % 30] : index * 1000 / this.rate;
  }
  step(index: number): GameStep {
    const offset_ms = this.offsetMillis(index), cycle = Math.floor(offset_ms / 60000);
    const within = offset_ms - cycle * 60000;
    const position = this.tier === 'light' ? index % 30 : offsets.findIndex(ms => Math.round(ms * this.rate / 1000) === index - cycle * 60 * this.rate);
    const isBusiness = business.has(position);
    let command: GameStep['command'];
    if (position === 0) command = 'battle';
    else if (position === 23) command = 'results';
    else if (isBusiness) command = position % 4 === 1 ? 'move' : 'fire';
    const error = this.tier === 'medium' && (index + 1) % 100 === 0 && !isBusiness;
    return { offset_ms, cycle, name: command ? `patrol.${command}` : within < 45000 ? 'patrol.state_sync' : 'patrol.results_sync',
      command, y: ((Math.floor(position / 4) + cycle) % 5 - 2) * 42,
      log: this.tier === 'medium' || position < 23,
      action: this.tier === 'medium' ? !error : isBusiness, error, view: command === 'battle' || command === 'results' };
  }
  budgets(): Record<GameBudgetKey, number> {
    const cycles = this.duration_ms / 60000;
    // Every business slot is either even-numbered or divisible by five. Its
    // one-based index cannot be a multiple of 100, so none replaces an Action.
    // Derive totals without scanning up to 900,000 slots on the engine thread.
    const errors = this.tier === 'medium' ? Math.floor(this.size / 100) : 0;
    return { steps: this.size, logs: this.tier === 'light' ? 23 * cycles : this.size,
      actions: this.tier === 'light' ? 13 * cycles : this.size - errors,
      errors, views: 2 * cycles, http: this.size, moves: 6 * cycles, fires: 5 * cycles, rounds: 2 * cycles };
  }
}
