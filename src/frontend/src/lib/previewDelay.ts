/**
 * How long the document preview waits after the last keystroke before
 * re-rendering, by document size (fluidity lot 2026-12-20).
 *
 * Rendering the preview is O(document): marked + DOMPurify + KaTeX +
 * a full innerHTML swap and layout. Measured on a dummy instance,
 * doing it on every keystroke cost ~100 ms per character on a 47 KB
 * note (112 characters took 17 s to type) and 0.6-2 s per character
 * on a 239 KB note, while a 2.3 KB note was fluid. Small notes keep
 * the live preview; larger ones render once the typist pauses, so
 * the editor itself never waits on the preview. Autosave has its own
 * debounce and always reads the live content, never this delay.
 */
export function previewDelayMs(contentLength: number): number {
  if (contentLength < 16_384) return 0;
  if (contentLength < 65_536) return 120;
  return 250;
}
