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

describe('cmdNDirect preference (#347, direct by default)', () => {
  it('is on by default: no key, legacy opt-in and unknown values all mean direct', () => {
    const storage = fakeStorage();
    // Fresh device / never touched the setting: direct.
    expect(isCmdNDirectEnabled(storage)).toBe(true);
    // Legacy opt-in from before the default flip: still direct.
    storage.setItem(CMD_N_DIRECT_STORAGE, '1');
    expect(isCmdNDirectEnabled(storage)).toBe(true);
    // Unknown value: falls back to the default (direct).
    storage.setItem(CMD_N_DIRECT_STORAGE, 'yes');
    expect(isCmdNDirectEnabled(storage)).toBe(true);
  });

  it('explicit opt-out is persisted as 0 and survives a reload read', () => {
    const storage = fakeStorage();
    setCmdNDirectEnabled(false, storage);
    expect(storage.map.get(CMD_N_DIRECT_STORAGE)).toBe('0');
    expect(isCmdNDirectEnabled(storage)).toBe(false);
    // Re-enabling writes an explicit 1, disabling again restores 0.
    setCmdNDirectEnabled(true, storage);
    expect(storage.map.get(CMD_N_DIRECT_STORAGE)).toBe('1');
    expect(isCmdNDirectEnabled(storage)).toBe(true);
    setCmdNDirectEnabled(false, storage);
    expect(isCmdNDirectEnabled(storage)).toBe(false);
  });

  it('survives unavailable storage with the direct default', () => {
    expect(isCmdNDirectEnabled(null)).toBe(true);
    expect(() => setCmdNDirectEnabled(false, null)).not.toThrow();
  });
});

describe('runCmdN (#347)', () => {
  it('fresh device wiring: default preference creates directly, no dialog', () => {
    const storage = fakeStorage();
    const openTemplateDialog = vi.fn();
    const createBlankDocument = vi.fn();
    const result = runCmdN({
      direct: isCmdNDirectEnabled(storage),
      openTemplateDialog,
      recordDirectCreation: vi.fn(),
      createBlankDocument,
    });
    expect(result).toBe('direct');
    expect(openTemplateDialog).not.toHaveBeenCalled();
    expect(createBlankDocument).toHaveBeenCalledTimes(1);
  });

  it('opted-out wiring: stored 0 brings the dialog back', () => {
    const storage = fakeStorage();
    setCmdNDirectEnabled(false, storage);
    const openTemplateDialog = vi.fn();
    const createBlankDocument = vi.fn();
    const result = runCmdN({
      direct: isCmdNDirectEnabled(storage),
      openTemplateDialog,
      recordDirectCreation: vi.fn(),
      createBlankDocument,
    });
    expect(result).toBe('dialog');
    expect(openTemplateDialog).toHaveBeenCalledTimes(1);
    expect(createBlankDocument).not.toHaveBeenCalled();
  });

  it('opt-out (direct off): opens the template dialog, creates nothing', () => {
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

  it('direct on (default): creates directly, no dialog, funnel counted', () => {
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

  it('direct on but funnel off: creates directly, writes no aggregate', () => {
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
