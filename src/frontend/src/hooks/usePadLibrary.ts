import { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchLibrarySummary,
  fetchPadPage,
  LIBRARY_CHANGED_EVENT,
  type LibrarySummary,
  type PadPageParams,
} from '../lib/padLibrary';
import type { Tab } from './usePadTabs';

/**
 * Accumulating cursor page for one library surface.
 *
 * First page loads on mount / parameter change / library-changed
 * broadcast (a pad mutation anywhere); ``loadMore`` appends the
 * next cursor page. ``items`` is null until the first page lands
 * or fails, so callers can fall back to the shell's known tabs
 * while loading/offline instead of flashing an empty library.
 * Pages are shared through the padLibrary cache, so the shell,
 * sidebar and dashboard do not refetch the same first page.
 */
export function usePadLibraryPage(
  params: PadPageParams,
  enabled = true,
): {
  items: Tab[] | null;
  total: number | undefined;
  hasMore: boolean;
  isLoading: boolean;
  isLoadingMore: boolean;
  loadMore: () => void;
  reload: () => void;
} {
  const paramsKey = JSON.stringify(params);
  const [items, setItems] = useState<Tab[] | null>(null);
  const [total, setTotal] = useState<number | undefined>(undefined);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [isLoading, setIsLoading] = useState(enabled);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const requestRef = useRef(0);

  const reload = useCallback(() => setEpoch(e => e + 1), []);

  useEffect(() => {
    const onChanged = () => reload();
    window.addEventListener(LIBRARY_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, onChanged);
  }, [reload]);

  useEffect(() => {
    if (!enabled) {
      setIsLoading(false);
      return;
    }
    const requestId = ++requestRef.current;
    setIsLoading(true);
    const parsed = JSON.parse(paramsKey) as PadPageParams;
    fetchPadPage({ ...parsed, cursor: null })
      .then(page => {
        if (requestId !== requestRef.current) return;
        setItems(page.items);
        setTotal(page.total);
        setNextCursor(page.nextCursor);
        setHasMore(page.hasMore);
      })
      .catch(() => {
        if (requestId !== requestRef.current) return;
        // Offline / server error: keep whatever is shown (the
        // caller falls back to known tabs when items is null).
        setItems(prev => prev ?? null);
        setHasMore(false);
      })
      .finally(() => {
        if (requestId === requestRef.current) setIsLoading(false);
      });
  }, [paramsKey, enabled, epoch]);

  const loadMore = useCallback(() => {
    if (!nextCursor || isLoadingMore) return;
    const requestId = requestRef.current;
    const parsed = JSON.parse(paramsKey) as PadPageParams;
    setIsLoadingMore(true);
    fetchPadPage({ ...parsed, cursor: nextCursor, withTotal: false })
      .then(page => {
        if (requestId !== requestRef.current) return;
        setItems(prev => {
          const seen = new Set((prev ?? []).map(tab => tab.id));
          return [...(prev ?? []), ...page.items.filter(tab => !seen.has(tab.id))];
        });
        setNextCursor(page.nextCursor);
        setHasMore(page.hasMore);
      })
      .catch(() => {
        if (requestId === requestRef.current) setHasMore(false);
      })
      .finally(() => setIsLoadingMore(false));
  }, [nextCursor, isLoadingMore, paramsKey]);

  return { items, total, hasMore, isLoading, isLoadingMore, loadMore, reload };
}

/** Library counters (total/folders/tags), shared and mutation-aware. */
export function useLibrarySummary(
  workspaceId: string | null,
  enabled = true,
): LibrarySummary | null {
  const [summary, setSummary] = useState<LibrarySummary | null>(null);
  const [epoch, setEpoch] = useState(0);

  useEffect(() => {
    const onChanged = () => setEpoch(e => e + 1);
    window.addEventListener(LIBRARY_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, onChanged);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    fetchLibrarySummary(workspaceId)
      .then(next => { if (!cancelled) setSummary(next); })
      .catch(() => { /* counters fall back to the loaded page */ });
    return () => { cancelled = true; };
  }, [workspaceId, enabled, epoch]);

  return summary;
}
