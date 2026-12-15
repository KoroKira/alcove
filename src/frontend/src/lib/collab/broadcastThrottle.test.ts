/**
 * Issue #55: scene broadcasts are coalesced at a rate the backend worker
 * can absorb on multi-thousand-element pads, without ever dropping the
 * final state of a drag.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sceneBroadcastIntervalMs, TrailingThrottle } from "./broadcastThrottle";

describe("sceneBroadcastIntervalMs", () => {
  it("keeps small pads snappy and scales with element count", () => {
    expect(sceneBroadcastIntervalMs(0)).toBe(50);
    expect(sceneBroadcastIntervalMs(100)).toBe(50);
    expect(sceneBroadcastIntervalMs(1_000)).toBe(50);
    expect(sceneBroadcastIntervalMs(5_000)).toBe(100);
    expect(sceneBroadcastIntervalMs(10_000)).toBe(200);
    expect(sceneBroadcastIntervalMs(50_000)).toBe(250);
  });

  it("falls back to the floor on nonsense input", () => {
    expect(sceneBroadcastIntervalMs(Number.NaN)).toBe(50);
    expect(sceneBroadcastIntervalMs(-5)).toBe(50);
  });
});

describe("TrailingThrottle", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("runs the first request immediately (leading edge)", () => {
    const throttle = new TrailingThrottle();
    const fn = vi.fn();
    throttle.request(100, fn);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(throttle.hasPending).toBe(false);
  });

  it("coalesces a 60/s drag burst into one trailing call with the latest state", () => {
    const throttle = new TrailingThrottle();
    const seen: number[] = [];
    // 60 requests over one second, interval 100 ms (5k-element pad).
    for (let frame = 0; frame < 60; frame++) {
      throttle.request(100, () => seen.push(frame));
      vi.advanceTimersByTime(1000 / 60);
    }
    vi.advanceTimersByTime(200);
    // Leading call + ~10 windowed calls, never 60; final frame delivered.
    expect(seen.length).toBeLessThanOrEqual(12);
    expect(seen[0]).toBe(0);
    expect(seen[seen.length - 1]).toBe(59);
  });

  it("flush delivers the pending state immediately (pointer-up)", () => {
    const throttle = new TrailingThrottle();
    const fn = vi.fn();
    throttle.request(100, () => {});
    throttle.request(100, fn);
    expect(fn).not.toHaveBeenCalled();
    throttle.flush();
    expect(fn).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(500);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("cancel drops the pending call", () => {
    const throttle = new TrailingThrottle();
    const fn = vi.fn();
    throttle.request(100, () => {});
    throttle.request(100, fn);
    throttle.cancel();
    vi.advanceTimersByTime(500);
    expect(fn).not.toHaveBeenCalled();
  });
});
