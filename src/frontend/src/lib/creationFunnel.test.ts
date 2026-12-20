import { describe, expect, it } from 'vitest';
import {
  CREATION_FUNNEL_DATA_STORAGE,
  CREATION_FUNNEL_OPTIN_STORAGE,
  MAX_DURATION_MS,
  abandonCreationFlow,
  beginCreationFlow,
  cancelCreationFlow,
  clearCreationFunnel,
  completeCreationFlow,
  isCreationFunnelEnabled,
  readCreationFunnel,
  recordAbandon,
  recordCreation,
  setCreationFunnelEnabled,
  type FunnelStorage,
} from './creationFunnel';

function fakeStorage() {
  const map = new Map<string, string>();
  const writes: string[] = [];
  const storage: FunnelStorage = {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { writes.push(k); map.set(k, v); },
    removeItem: (k) => { writes.push(`-${k}`); map.delete(k); },
  };
  return { storage, map, writes };
}

const NOW = Date.UTC(2026, 11, 20, 21, 30);

describe('creationFunnel (opt-in local, #344)', () => {
  it('is disabled by default and records nothing while off (zero writes)', () => {
    const { storage, map, writes } = fakeStorage();
    expect(isCreationFunnelEnabled(storage)).toBe(false);
    recordCreation('dashboard', 'drawing', undefined, storage, NOW);
    recordAbandon('add-modal', storage, NOW);
    beginCreationFlow('command-palette', NOW);
    completeCreationFlow('document', 'command-palette', storage, NOW + 1000);
    beginCreationFlow('template-dialog', NOW);
    abandonCreationFlow(storage, NOW + 1000);
    expect(writes).toEqual([]);
    expect(map.size).toBe(0);
    expect(readCreationFunnel(storage)).toBeNull();
  });

  it('aggregates creations by entry and type, abandons and bounded durations', () => {
    const { storage } = fakeStorage();
    setCreationFunnelEnabled(true, storage);
    expect(isCreationFunnelEnabled(storage)).toBe(true);
    recordCreation('dashboard', 'drawing', undefined, storage, NOW);
    recordCreation('dashboard', 'drawing', undefined, storage, NOW);
    recordCreation('mobile', 'drawing', undefined, storage, NOW);
    beginCreationFlow('add-modal', NOW);
    completeCreationFlow('kanban', 'add-modal', storage, NOW + 4200);
    beginCreationFlow('command-palette', NOW);
    abandonCreationFlow(storage, NOW + 900);
    const agg = readCreationFunnel(storage);
    expect(agg?.sinceDay).toBe('2026-12-20');
    expect(agg?.entries.dashboard?.created).toEqual({ drawing: 2 });
    expect(agg?.entries.mobile?.created).toEqual({ drawing: 1 });
    expect(agg?.entries['add-modal']?.created).toEqual({ kanban: 1 });
    expect(agg?.entries['add-modal']?.durationMsTotal).toBe(4200);
    expect(agg?.entries['add-modal']?.durationCount).toBe(1);
    expect(agg?.entries['command-palette']?.abandoned).toBe(1);
    // Agrégats seulement : aucune clé hors listes fermées, pas de journal.
    const raw = JSON.parse(storage.getItem(CREATION_FUNNEL_DATA_STORAGE) ?? '{}');
    expect(Object.keys(raw).sort()).toEqual(['entries', 'sinceDay', 'v']);
  });

  it('caps durations and ignores invalid values and unknown entries/types', () => {
    const { storage, writes } = fakeStorage();
    setCreationFunnelEnabled(true, storage);
    recordCreation('keyboard', 'drawing', MAX_DURATION_MS * 10, storage, NOW);
    recordCreation('keyboard', 'document', -5, storage, NOW);
    recordCreation('keyboard', 'gantt', Number.NaN, storage, NOW);
    const before = writes.length;
    // Valeurs hors listes fermées (défense en profondeur) : zéro écriture.
    recordCreation('evil' as never, 'drawing', undefined, storage, NOW);
    recordCreation('dashboard', 'evil' as never, undefined, storage, NOW);
    recordAbandon('evil' as never, storage, NOW);
    expect(writes.length).toBe(before);
    const row = readCreationFunnel(storage)?.entries.keyboard;
    expect(row?.durationMsTotal).toBe(MAX_DURATION_MS);
    expect(row?.durationCount).toBe(1);
    expect(row?.created).toEqual({ drawing: 1, document: 1, gantt: 1 });
  });

  it('complete without a pending flow falls back to the given entry, no duration', () => {
    const { storage } = fakeStorage();
    setCreationFunnelEnabled(true, storage);
    cancelCreationFlow();
    completeCreationFlow('document', 'add-modal', storage, NOW);
    const row = readCreationFunnel(storage)?.entries['add-modal'];
    expect(row?.created).toEqual({ document: 1 });
    expect(row?.durationCount).toBe(0);
  });

  it('turning opt-in off stops recording; clearing erases the aggregate', () => {
    const { storage, map } = fakeStorage();
    setCreationFunnelEnabled(true, storage);
    recordCreation('sidebar', 'drawing', undefined, storage, NOW);
    setCreationFunnelEnabled(false, storage);
    expect(map.has(CREATION_FUNNEL_OPTIN_STORAGE)).toBe(false);
    recordCreation('sidebar', 'drawing', undefined, storage, NOW);
    expect(readCreationFunnel(storage)?.entries.sidebar?.created).toEqual({ drawing: 1 });
    clearCreationFunnel(storage);
    expect(map.has(CREATION_FUNNEL_DATA_STORAGE)).toBe(false);
    expect(readCreationFunnel(storage)).toBeNull();
  });

  it('sanitizes a corrupted or hostile stored aggregate on read', () => {
    const { storage } = fakeStorage();
    storage.setItem(CREATION_FUNNEL_DATA_STORAGE, JSON.stringify({
      v: 1,
      sinceDay: '2026-12-20',
      entries: {
        dashboard: {
          created: { drawing: 3, evil: 99, document: -2 },
          abandoned: 1.9,
          durationMsTotal: 10 ** 12,
          durationCount: 2,
        },
        evil: { created: { drawing: 5 }, abandoned: 5, durationMsTotal: 5, durationCount: 5 },
      },
    }));
    const agg = readCreationFunnel(storage);
    expect(agg?.entries.dashboard?.created).toEqual({ drawing: 3 });
    expect(agg?.entries.dashboard?.abandoned).toBe(1);
    expect(agg?.entries.dashboard?.durationMsTotal).toBe(2 * MAX_DURATION_MS);
    expect(agg?.entries).not.toHaveProperty('evil');
    storage.setItem(CREATION_FUNNEL_DATA_STORAGE, 'not json');
    expect(readCreationFunnel(storage)).toBeNull();
  });
});
