import { describe, expect, it, vi } from 'vitest';
import {
  CMD_N_DIRECT_STORAGE,
  isCmdNDirectEnabled,
  runCmdN,
  setCmdNDirectEnabled,
  type CmdNDirectStorage,
} from './cmdNDirect';
import {
  isCreationFunnelEnabled,
  readCreationFunnel,
  recordCreation,
  setCreationFunnelEnabled,
} from './creationFunnel';

function fakeStorage(): CmdNDirectStorage & { map: Map<string, string> } {
  const map = new Map<string, string>();
  return {
    map,
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { map.set(k, v); },
    removeItem: (k) => { map.delete(k); },
  };
}

describe('cmdNDirect preference (#347)', () => {
  it('is off by default and only an explicit opt-in turns it on', () => {
    const storage = fakeStorage();
    expect(isCmdNDirectEnabled(storage)).toBe(false);
    storage.setItem(CMD_N_DIRECT_STORAGE, 'yes');
    expect(isCmdNDirectEnabled(storage)).toBe(false);
    setCmdNDirectEnabled(true, storage);
    expect(isCmdNDirectEnabled(storage)).toBe(true);
    setCmdNDirectEnabled(false, storage);
    expect(isCmdNDirectEnabled(storage)).toBe(false);
    expect(storage.map.has(CMD_N_DIRECT_STORAGE)).toBe(false);
  });

  it('survives unavailable storage', () => {
    expect(isCmdNDirectEnabled(null)).toBe(false);
    expect(() => setCmdNDirectEnabled(true, null)).not.toThrow();
  });
});

describe('runCmdN (#347)', () => {
  it('default off: opens the template dialog, creates nothing', () => {
    const openTemplateDialog = vi.fn();
    const recordDirectCreation = vi.fn();
    const createBlankDocument = vi.fn();
    const result = runCmdN({
      direct: false, openTemplateDialog, recordDirectCreation, createBlankDocument,
    });
    expect(result).toBe('dialog');
    expect(openTemplateDialog).toHaveBeenCalledTimes(1);
    expect(recordDirectCreation).not.toHaveBeenCalled();
    expect(createBlankDocument).not.toHaveBeenCalled();
  });

  it('opt-in on: creates directly, no dialog, funnel counted', () => {
    const storage = fakeStorage();
    setCreationFunnelEnabled(true, storage);
    expect(isCreationFunnelEnabled(storage)).toBe(true);
    const openTemplateDialog = vi.fn();
    const createBlankDocument = vi.fn();
    const result = runCmdN({
      direct: true,
      openTemplateDialog,
      // Same wiring as App.tsx: existing funnel entry, local only.
      recordDirectCreation: () => recordCreation('keyboard', 'document', undefined, storage),
      createBlankDocument,
    });
    expect(result).toBe('direct');
    expect(openTemplateDialog).not.toHaveBeenCalled();
    expect(createBlankDocument).toHaveBeenCalledTimes(1);
    const agg = readCreationFunnel(storage);
    expect(agg?.entries.keyboard?.created.document).toBe(1);
  });

  it('opt-in on but funnel off: creates directly, writes no aggregate', () => {
    const storage = fakeStorage();
    const createBlankDocument = vi.fn();
    runCmdN({
      direct: true,
      openTemplateDialog: vi.fn(),
      recordDirectCreation: () => recordCreation('keyboard', 'document', undefined, storage),
      createBlankDocument,
    });
    expect(createBlankDocument).toHaveBeenCalledTimes(1);
    expect(readCreationFunnel(storage)).toBeNull();
  });
});
