import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  WORKSPACE_CHANGED_EVENT,
  WORKSPACE_SCOPE_KEY,
  filterByWorkspaceIds,
  getWorkspaceScope,
  setWorkspaceScope,
  withWorkspaceScope,
} from './workspaceScope';

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe('workspaceScope (#62 UI)', () => {
  it('defaults to Tous (null) and persists a selection locally', () => {
    expect(getWorkspaceScope()).toBeNull();
    setWorkspaceScope('ws-2');
    expect(localStorage.getItem(WORKSPACE_SCOPE_KEY)).toBe('ws-2');
    expect(getWorkspaceScope()).toBe('ws-2');
    setWorkspaceScope(null);
    expect(localStorage.getItem(WORKSPACE_SCOPE_KEY)).toBeNull();
    expect(getWorkspaceScope()).toBeNull();
  });

  it('treats a stored "all" as Tous', () => {
    localStorage.setItem(WORKSPACE_SCOPE_KEY, 'all');
    expect(getWorkspaceScope()).toBeNull();
  });

  it('broadcasts the change for the lists/search surfaces', () => {
    const seen: Array<string | null> = [];
    const handler = (e: Event) =>
      seen.push((e as CustomEvent<{ id: string | null }>).detail.id);
    window.addEventListener(WORKSPACE_CHANGED_EVENT, handler);
    setWorkspaceScope('ws-9');
    setWorkspaceScope(null);
    window.removeEventListener(WORKSPACE_CHANGED_EVENT, handler);
    expect(seen).toEqual(['ws-9', null]);
  });

  it('leaves paths byte-identical when unscoped, appends when scoped', () => {
    expect(withWorkspaceScope('/api/pad/previews', null)).toBe('/api/pad/previews');
    expect(withWorkspaceScope('/api/pad/search?q=x', null)).toBe('/api/pad/search?q=x');
    expect(withWorkspaceScope('/api/pad/previews', 'ws-2'))
      .toBe('/api/pad/previews?workspace_id=ws-2');
    expect(withWorkspaceScope('/api/v1/search?q=x&limit=50', 'ws 2'))
      .toBe('/api/v1/search?q=x&limit=50&workspace_id=ws%202');
  });

  it('filters by scoped ids, and never empties while unscoped/loading', () => {
    const tabs = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
    expect(filterByWorkspaceIds(tabs, null)).toBe(tabs);
    expect(filterByWorkspaceIds(tabs, new Set(['b']))).toEqual([{ id: 'b' }]);
    expect(filterByWorkspaceIds(tabs, new Set())).toEqual([]);
  });
});
