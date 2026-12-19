import { describe, expect, it } from 'vitest';
import { previewDelayMs } from './previewDelay';

describe('previewDelayMs', () => {
  it('keeps small notes live', () => {
    expect(previewDelayMs(0)).toBe(0);
    expect(previewDelayMs(2_316)).toBe(0);
    expect(previewDelayMs(16_383)).toBe(0);
  });

  it('debounces medium and large notes', () => {
    expect(previewDelayMs(16_384)).toBe(120);
    expect(previewDelayMs(46_928)).toBe(120);
    expect(previewDelayMs(65_536)).toBe(250);
    expect(previewDelayMs(239_127)).toBe(250);
  });
});
