import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createChunkCoalescer } from './streamCoalesce';

describe('createChunkCoalescer', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('batches chunks inside the window into one flush', () => {
    const flush = vi.fn();
    const coalescer = createChunkCoalescer(flush, 50);
    coalescer.push('Bon');
    coalescer.push('jour');
    coalescer.push(' !');
    expect(flush).not.toHaveBeenCalled();
    vi.advanceTimersByTime(50);
    expect(flush).toHaveBeenCalledTimes(1);
    expect(flush).toHaveBeenCalledWith('Bonjour !');
  });

  it('flushNow delivers the tail immediately and only once', () => {
    const flush = vi.fn();
    const coalescer = createChunkCoalescer(flush, 50);
    coalescer.push('fin');
    coalescer.flushNow();
    coalescer.flushNow();
    vi.advanceTimersByTime(100);
    expect(flush).toHaveBeenCalledTimes(1);
    expect(flush).toHaveBeenCalledWith('fin');
  });

  it('starts a fresh window after each flush', () => {
    const flush = vi.fn();
    const coalescer = createChunkCoalescer(flush, 50);
    coalescer.push('a');
    vi.advanceTimersByTime(50);
    coalescer.push('b');
    vi.advanceTimersByTime(49);
    expect(flush).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1);
    expect(flush).toHaveBeenCalledTimes(2);
    expect(flush).toHaveBeenLastCalledWith('b');
  });
});
