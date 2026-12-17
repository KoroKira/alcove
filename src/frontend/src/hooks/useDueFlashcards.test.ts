import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, waitFor, act } from '@testing-library/react';

vi.mock('../lib/reviewApi', () => ({
  fetchStats: vi.fn(),
  REVIEW_QUEUE_CHANGED_EVENT: 'alcove:review-queue-changed',
}));

import { fetchStats, REVIEW_QUEUE_CHANGED_EVENT, type ReviewStats } from '../lib/reviewApi';
import { useDueFlashcards } from './useDueFlashcards';

const fetchStatsMock = vi.mocked(fetchStats);

function stats(dueToday: number): ReviewStats {
  return {
    total: dueToday,
    due: { today: dueToday, this_week: 0, next_week: 0 },
    answered: 0,
    correct: 0,
    streak: 0,
    activity: [],
  };
}

beforeEach(() => vi.clearAllMocks());
afterEach(() => vi.useRealTimers());

describe('useDueFlashcards', () => {
  it('reads the server due count on mount (same source as ReviewDashboard)', async () => {
    fetchStatsMock.mockResolvedValue(stats(7));
    const { result } = renderHook(() => useDueFlashcards(true));
    expect(result.current).toBe(0);
    await waitFor(() => expect(result.current).toBe(7));
    expect(fetchStatsMock).toHaveBeenCalledTimes(1);
  });

  it('does not call the API while disabled (signed out)', async () => {
    fetchStatsMock.mockResolvedValue(stats(7));
    const { result, rerender } = renderHook(({ enabled }) => useDueFlashcards(enabled), {
      initialProps: { enabled: false },
    });
    expect(result.current).toBe(0);
    expect(fetchStatsMock).not.toHaveBeenCalled();
    rerender({ enabled: true });
    await waitFor(() => expect(result.current).toBe(7));
    expect(fetchStatsMock).toHaveBeenCalledTimes(1);
  });

  it('hides the badge instead of lying when the API fails', async () => {
    fetchStatsMock.mockResolvedValueOnce(stats(5)).mockRejectedValueOnce(new Error('offline'));
    const { result } = renderHook(() => useDueFlashcards(true));
    await waitFor(() => expect(result.current).toBe(5));
    act(() => { window.dispatchEvent(new Event('focus')); });
    await waitFor(() => expect(result.current).toBe(0));
  });

  it('hides the badge on a malformed payload', async () => {
    fetchStatsMock.mockResolvedValue({ due: { today: 'many' } } as unknown as ReviewStats);
    const { result } = renderHook(() => useDueFlashcards(true));
    await waitFor(() => expect(fetchStatsMock).toHaveBeenCalledTimes(1));
    expect(result.current).toBe(0);
  });

  it('refreshes (debounced) after a review session mutates the queue', async () => {
    vi.useFakeTimers();
    fetchStatsMock.mockResolvedValueOnce(stats(9)).mockResolvedValueOnce(stats(2));
    const { result } = renderHook(() => useDueFlashcards(true));
    await act(async () => { await Promise.resolve(); });
    expect(result.current).toBe(9);
    // Grading several cards fires the event repeatedly: one refresh.
    act(() => {
      window.dispatchEvent(new Event(REVIEW_QUEUE_CHANGED_EVENT));
      window.dispatchEvent(new Event(REVIEW_QUEUE_CHANGED_EVENT));
      window.dispatchEvent(new Event(REVIEW_QUEUE_CHANGED_EVENT));
    });
    expect(fetchStatsMock).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(800); await Promise.resolve(); });
    expect(fetchStatsMock).toHaveBeenCalledTimes(2);
    expect(result.current).toBe(2);
  });

  it('refreshes on the 5-minute interval, not in a loop', async () => {
    vi.useFakeTimers();
    fetchStatsMock.mockResolvedValue(stats(3));
    renderHook(() => useDueFlashcards(true));
    await act(async () => { await Promise.resolve(); });
    expect(fetchStatsMock).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(5 * 60_000); await Promise.resolve(); });
    expect(fetchStatsMock).toHaveBeenCalledTimes(2);
  });
});
