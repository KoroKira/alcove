import { afterEach, describe, expect, it, vi } from 'vitest';
import { startPolling } from './poller';

describe('startPolling', () => {
  afterEach(() => vi.useRealTimers());

  it("s'arrête quand on appelle stop", () => {
    vi.useFakeTimers();
    const fn = vi.fn();
    const stop = startPolling(fn, 1000);
    vi.advanceTimersByTime(1000);
    stop();
    vi.advanceTimersByTime(5000);
    expect(fn).toHaveBeenCalledTimes(1);
  });
});
