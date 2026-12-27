/**
 * Single-pass placeholder restore for the document preview
 * (big-document opening lot, 2026-12-20).
 *
 * renderContent extracts math, callouts, mermaid diagrams, flashcard
 * decks and habit items into placeholder tokens before marked runs,
 * then swaps the real HTML back in afterwards. The old restore did
 * one full-string `replace` per item (two for math and callouts):
 * O(items x html). Measured on a dummy instance, that was the bulk
 * of the preview's own-code cost when opening a large document
 * (102 ms of a 245 Kio note, 351 ms of a 512 Kio note, before any
 * layout). One global regex pass with a lookup map restores every
 * placeholder in O(html) instead.
 *
 * The match shapes preserve the old semantics exactly:
 * - callouts restore both as `<p>CALLOUT_BLOCK_n_END</p>` (marked
 *   wrapped the token in a paragraph) and as the bare token;
 * - mermaid/flashcard/habit placeholders restore only in the
 *   `<p>TOKEN</p>` form, or `<li>TOKEN</li>` (a mermaid fence opened
 *   on a list marker line, kept in its list item), anything else is
 *   left untouched: never a token glued to text inside a paragraph;
 * - math tokens restore bare, keeping whatever paragraph wrapper
 *   marked put around them;
 * - wikilink tokens (DOCLINK) restore bare, inline in their text, and
 *   embedded transclusions (DOCEMBED) replace their own paragraph, or
 *   restore bare when marked kept them inside a list item or text
 *   (lib/documentLinks).
 * A token with no entry is left as-is. Inserted HTML is never
 * rescanned, so a formula or callout body that happens to contain
 * placeholder-shaped text cannot be rewritten by a later item.
 */
const PLACEHOLDER_RE =
  /<p>(CALLOUT_BLOCK_\d+_END)<\/p>|<p>\s*(MERMAID_PLACEHOLDER_\d+|FLASHDECK_\d+_END|HABIT_ITEM_\d+_END|DOCEMBED_\d+_END)\s*<\/p>|<li>\s*(MERMAID_PLACEHOLDER_\d+|FLASHDECK_\d+_END|HABIT_ITEM_\d+_END)\s*<\/li>|(MATH_BLOCK_\d+_END|MATH_INLINE_\d+_END|CALLOUT_BLOCK_\d+_END|DOCLINK_\d+_END|DOCEMBED_\d+_END)/g;

export function restorePlaceholders(
  html: string,
  entries: ReadonlyMap<string, string>,
): string {
  if (entries.size === 0) return html;
  return html.replace(
    PLACEHOLDER_RE,
    (match, calloutParagraph: string | undefined, blockParagraph: string | undefined, blockItem: string | undefined, bare: string | undefined) => {
      if (blockItem !== undefined) {
        const block = entries.get(blockItem);
        return block === undefined ? match : `<li>${block}</li>`;
      }
      const token = calloutParagraph ?? blockParagraph ?? bare;
      if (token === undefined) return match;
      return entries.get(token) ?? match;
    },
  );
}

/** Entries for the math blocks extracted by renderContent/renderInner.
 *  Block and inline tokens share the id space, so both spellings map
 *  to the same rendered formula (as the old double replace did). */
export function mathPlaceholderEntries(mathBlocks: string[]): Map<string, string> {
  const entries = new Map<string, string>();
  mathBlocks.forEach((mh, id) => {
    entries.set(`MATH_BLOCK_${id}_END`, mh);
    entries.set(`MATH_INLINE_${id}_END`, mh);
  });
  return entries;
}

export function calloutPlaceholderEntries(callouts: string[]): Map<string, string> {
  const entries = new Map<string, string>();
  callouts.forEach((block, id) => {
    entries.set(`CALLOUT_BLOCK_${id}_END`, block);
  });
  return entries;
}
