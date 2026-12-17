import { afterEach, describe, expect, it, vi } from 'vitest';
import { normalizeCloneColors, replaceUnsupportedColorFunctions } from './thumbnailSnapshot';

// Chrome serializes color-mix() computed values as color(srgb …), which
// html2canvas 1.4.1 cannot parse ("unsupported color function \"color\"") —
// every kanban/gantt/database snapshot on a color-mix accent failed.
describe('replaceUnsupportedColorFunctions', () => {
  it('converts color(srgb … / a) to rgba()', () => {
    // --ap-accent #534ab7 at 20% over transparent, as Chrome serializes it.
    expect(replaceUnsupportedColorFunctions('color(srgb 0.32549 0.290196 0.717647 / 0.2)'))
      .toBe('rgba(83, 74, 183, 0.2)');
  });

  it('defaults alpha to 1 and handles percentage channels', () => {
    expect(replaceUnsupportedColorFunctions('color(srgb 100% 0% 50%)'))
      .toBe('rgba(255, 0, 128, 1)');
    expect(replaceUnsupportedColorFunctions('color(srgb 0 0 0 / 50%)'))
      .toBe('rgba(0, 0, 0, 0.5)');
  });

  it('clamps out-of-gamut display-p3 channels', () => {
    expect(replaceUnsupportedColorFunctions('color(display-p3 1.1 -0.05 0.5 / 1)'))
      .toBe('rgba(255, 0, 128, 1)');
  });

  it('rewrites colors embedded in compound values like box-shadow', () => {
    expect(replaceUnsupportedColorFunctions('color(srgb 0.32549 0.290196 0.717647 / 0.12) 0px 1px 2px 0px'))
      .toBe('rgba(83, 74, 183, 0.12) 0px 1px 2px 0px');
  });

  it('leaves legacy colors untouched', () => {
    expect(replaceUnsupportedColorFunctions('rgba(83, 74, 183, 0.2)')).toBe('rgba(83, 74, 183, 0.2)');
    expect(replaceUnsupportedColorFunctions('rgb(83, 74, 183)')).toBe('rgb(83, 74, 183)');
  });
});

describe('normalizeCloneColors', () => {
  afterEach(() => vi.restoreAllMocks());

  it('inlines rgba() over color() computed values in the clone', () => {
    document.body.innerHTML = '<div id="card">x</div>';
    const card = document.getElementById('card') as HTMLElement;
    const computed: Record<string, string> = {
      'border-top-color': 'color(srgb 0.32549 0.290196 0.717647 / 0.2)',
      'background-color': 'rgb(255, 255, 255)',
    };
    vi.spyOn(window, 'getComputedStyle').mockReturnValue({
      getPropertyValue: (prop: string) => computed[prop] ?? '',
    } as CSSStyleDeclaration);

    normalizeCloneColors(document);

    expect(card.style.getPropertyValue('border-top-color')).toBe('rgba(83, 74, 183, 0.2)');
    expect(card.style.getPropertyPriority('border-top-color')).toBe('important');
    // Legacy values are not rewritten inline.
    expect(card.style.getPropertyValue('background-color')).toBe('');
  });
});
