import { describe, expect, it } from 'vitest';
import {
  calloutPlaceholderEntries,
  mathPlaceholderEntries,
  restorePlaceholders,
} from './previewPlaceholders';

/** The pre-2026-12-20 restore: one full-string replace per item.
 *  Kept here as the reference the single pass must match. */
function legacyRestore(
  html: string,
  mathBlocks: string[],
  callouts: string[],
  mermaid: string[],
  flash: string[],
  habit: string[],
): string {
  mathBlocks.forEach((mh, id) => {
    html = html.replace(`MATH_BLOCK_${id}_END`, mh).replace(`MATH_INLINE_${id}_END`, mh);
  });
  callouts.forEach((block, id) => {
    html = html.replace(`<p>CALLOUT_BLOCK_${id}_END</p>`, block);
    html = html.replace(`CALLOUT_BLOCK_${id}_END`, block);
  });
  mermaid.forEach((diagram, id) => {
    html = html.replace(
      new RegExp(`<p>\\s*MERMAID_PLACEHOLDER_${id}\\s*</p>`),
      `<div class="mermaid-placeholder" data-diagram="${diagram}"></div>`,
    );
  });
  flash.forEach((deck, id) => {
    html = html.replace(
      new RegExp(`<p>\\s*FLASHDECK_${id}_END\\s*</p>`),
      `<div class="flashdeck" data-deck="${deck}"></div>`,
    );
  });
  habit.forEach((name, id) => {
    html = html.replace(
      new RegExp(`<p>\\s*HABIT_ITEM_${id}_END\\s*</p>`),
      `<div class="habit-item" data-habit="${name}"></div>`,
    );
  });
  return html;
}

function singlePass(
  html: string,
  mathBlocks: string[],
  callouts: string[],
  mermaid: string[],
  flash: string[],
  habit: string[],
): string {
  let out = restorePlaceholders(html, mathPlaceholderEntries(mathBlocks));
  const entries = calloutPlaceholderEntries(callouts);
  mermaid.forEach((diagram, id) =>
    entries.set(`MERMAID_PLACEHOLDER_${id}`, `<div class="mermaid-placeholder" data-diagram="${diagram}"></div>`));
  flash.forEach((deck, id) =>
    entries.set(`FLASHDECK_${id}_END`, `<div class="flashdeck" data-deck="${deck}"></div>`));
  habit.forEach((name, id) =>
    entries.set(`HABIT_ITEM_${id}_END`, `<div class="habit-item" data-habit="${name}"></div>`));
  out = restorePlaceholders(out, entries);
  return out;
}

describe('restorePlaceholders', () => {
  it('matches the legacy per-item restore on a mixed document', () => {
    const math = ['<div class="katex-block">E=mc2</div>', '<span class="katex-inline">x+1</span>'];
    const callouts = ['<div class="callout">note</div>', '<div class="callout">warn</div>'];
    const html = [
      '<h2>Title</h2>',
      '<p>MATH_BLOCK_0_END</p>',
      '<p>before MATH_INLINE_1_END after</p>',
      '<p>CALLOUT_BLOCK_0_END</p>',
      '<blockquote>CALLOUT_BLOCK_1_END</blockquote>',
      '<p>MERMAID_PLACEHOLDER_0</p>',
      '<p> FLASHDECK_0_END </p>',
      '<p>HABIT_ITEM_0_END</p>',
      '<p>plain text</p>',
    ].join('\n');
    const args: [string[], string[], string[], string[], string[]] =
      [math, callouts, ['graph TD'], ['deck0'], ['sport']];
    expect(singlePass(html, ...args)).toBe(legacyRestore(html, ...args));
  });

  it('restores many placeholders (the big-document case)', () => {
    const math = Array.from({ length: 300 }, (_, i) => `<span>formula ${i}</span>`);
    const callouts = Array.from({ length: 150 }, (_, i) => `<div>callout ${i}</div>`);
    const parts: string[] = [];
    for (let i = 0; i < 300; i++) parts.push(`<p>text MATH_INLINE_${i}_END</p>`);
    for (let i = 0; i < 150; i++) parts.push(`<p>CALLOUT_BLOCK_${i}_END</p>`);
    const html = parts.join('\n');
    const out = singlePass(html, math, callouts, [], [], []);
    expect(out).not.toMatch(/MATH_INLINE_\d+_END|CALLOUT_BLOCK_\d+_END/);
    expect(out).toContain('<span>formula 299</span>');
    expect(out).toContain('<div>callout 149</div>');
  });

  it('leaves unknown tokens and non-paragraph block placeholders untouched', () => {
    const html = '<p>MATH_BLOCK_9_END</p><div>MERMAID_PLACEHOLDER_0</div><p>FLASHDECK_3_END</p>';
    const entries = new Map([['MERMAID_PLACEHOLDER_0', '<div>diagram</div>']]);
    expect(restorePlaceholders(html, entries)).toBe(html);
  });

  it('never rescans inserted HTML', () => {
    const math = ['<span>MATH_INLINE_1_END</span>', '<span>real</span>'];
    const html = '<p>MATH_INLINE_0_END</p><p>MATH_INLINE_1_END</p>';
    const out = restorePlaceholders(html, mathPlaceholderEntries(math));
    expect(out).toBe('<p><span>MATH_INLINE_1_END</span></p><p><span>real</span></p>');
  });

  it('is a no-op with no entries', () => {
    expect(restorePlaceholders('<p>x</p>', new Map())).toBe('<p>x</p>');
  });
});
