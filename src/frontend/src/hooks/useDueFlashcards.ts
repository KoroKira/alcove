import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchStats, REVIEW_QUEUE_CHANGED_EVENT } from '../lib/reviewApi';

/**
 * Flashcards due today, for the sidebar / mobile-nav badge.
 *
 * Server count only (GET /api/review/stats via fetchStats — the same
 * source ReviewDashboard reads). The badge used to count the legacy
 * localStorage FSRS map (lib/reviewActivity getDueCounts), which the
 * server-side queue no longer writes to: cards created or graded on
 * another device, or after the migration, never showed up, and cards
 * already reviewed server-side kept inflating the badge.
 *
 * Refresh is deliberately quiet: on mount / sign-in, when the tab
 * regains focus or visibility, every 5 minutes while mounted, and
 * (debounced, so a grading session coalesces into one call) whenever
 * reviewApi mutates the queue. Any failure or malformed payload hides
 * the badge (0) rather than showing a stale or invented number.
 */
const REFRESH_INTERVAL_MS = 5 * 60_000;
const QUEUE_CHANGED_DEBOUNCE_MS = 800;

export function useDueFlashcards(enabled: boolean): number {
  const [due, setDue] = useState(0);
  const generationRef = useRef(0);

  const refresh = useCallback(() => {
    const generation = ++generationRef.current;
    fetchStats()
      .then(stats => {
        if (generationRef.current !== generation) return;
        const today = stats?.due?.today;
        setDue(typeof today === 'number' && Number.isFinite(today) && today > 0 ? Math.floor(today) : 0);
      })
      .catch(() => {
        if (generationRef.current === generation) setDue(0);
      });
  }, []);

  useEffect(() => {
    if (!enabled) {
      generationRef.current++;
      setDue(0);
      return;
    }
    refresh();
    const interval = setInterval(refresh, REFRESH_INTERVAL_MS);
    const onFocus = () => refresh();
    const onVisibility = () => {
      if (document.visibilityState === 'visible') refresh();
    };
    let debounce: ReturnType<typeof setTimeout> | undefined;
    const onQueueChanged = () => {
      clearTimeout(debounce);
      debounce = setTimeout(refresh, QUEUE_CHANGED_DEBOUNCE_MS);
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener(REVIEW_QUEUE_CHANGED_EVENT, onQueueChanged);
    return () => {
      generationRef.current++;
      clearInterval(interval);
      clearTimeout(debounce);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener(REVIEW_QUEUE_CHANGED_EVENT, onQueueChanged);
    };
  }, [enabled, refresh]);

  return due;
}
