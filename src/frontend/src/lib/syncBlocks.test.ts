import { describe, expect, it } from 'vitest';
import { findSyncBlockRefs, syncBlockIdFromName, syncBlockSyntax } from './syncBlocks';

const A = '11111111-1111-4111-8111-111111111111';
const B = '22222222-2222-4222-8222-222222222222';

describe('syncBlocks syntax', () => {
  it('finds distinct refs, ignores legacy transclusion and code', () => {
    const content = [
      '![[Mon Pad]]',
      syncBlockSyntax(A),
      `encore ${syncBlockSyntax(A)} et ${syncBlockSyntax(B)}`,
      '```',
      syncBlockSyntax(B),
      '```',
      `\`${syncBlockSyntax(A)}\``,
    ].join('\n');
    expect(findSyncBlockRefs(content)).toEqual([A, B]);
  });

  it('parses the inside of an embed only for sync references', () => {
    expect(syncBlockIdFromName(`sync:${A}`)).toBe(A);
    expect(syncBlockIdFromName('Mon Pad')).toBeNull();
    expect(syncBlockIdFromName('sync:not-a-uuid')).toBeNull();
  });
});
