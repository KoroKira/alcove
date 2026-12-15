/**
 * Coalescing throttle for realtime scene broadcasts (issue #55).
 *
 * Why: a drag on a large pad fires Excalidraw onChange at pointer rate
 * (up to ~60/s). Every broadcast costs the sender a diff scan, each peer a
 * reconcile + scene update, and the backend worker a full-pad JSON
 * read/rewrite (measured ~20 ms of CPU per message at 5k elements,
 * ~42 ms at 10k — docs/CANVAS_PERFORMANCE.md). Unthrottled, one drag
 * second at 5k elements asks the worker for >1.5 s of CPU and the Redis
 * stream backlog grows faster than it drains.
 *
 * The interval therefore scales with pad size: small pads keep a snappy
 * 50 ms (20 updates/s), huge pads trade peer frame rate for a worker that
 * keeps up. Pointer positions are NOT throttled by this (separate 30 ms
 * path), so collaborators still see the cursor move smoothly, and the
 * trailing call always carries the final state — flush() on pointer-up
 * makes the drop land immediately.
 */
export function sceneBroadcastIntervalMs(elementCount: number): number {
  if (!Number.isFinite(elementCount) || elementCount <= 0) return 50;
  return Math.max(50, Math.min(250, Math.round(elementCount / 50)));
}

/**
 * Leading + trailing throttle: the first request in a window runs
 * immediately, later requests in the same window replace the pending
 * callback (latest state wins) and run once when the window closes.
 * The window is anchored at the last run, not extended by new requests,
 * so a continuous drag still broadcasts every interval.
 */
export class TrailingThrottle {
  private lastRunAt = Number.NEGATIVE_INFINITY;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private pending: (() => void) | null = null;

  request(intervalMs: number, fn: () => void): void {
    const now = Date.now();
    const elapsed = now - this.lastRunAt;
    if (this.timer === null && elapsed >= intervalMs) {
      this.lastRunAt = now;
      fn();
      return;
    }
    this.pending = fn;
    if (this.timer === null) {
      const wait = Math.max(0, intervalMs - elapsed);
      this.timer = setTimeout(() => {
        this.timer = null;
        this.flush();
      }, wait);
    }
  }

  /** Run the pending callback now, if any (pointer-up, pad switch). */
  flush(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    const fn = this.pending;
    this.pending = null;
    if (fn) {
      this.lastRunAt = Date.now();
      fn();
    }
  }

  /** Drop the pending callback without running it (unmount after flush). */
  cancel(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.pending = null;
  }

  get hasPending(): boolean {
    return this.pending !== null;
  }
}
