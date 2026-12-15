/**
 * Shared parsing for every zero-friction capture entry point.
 *
 * The bookmarklet, the PWA share target (Web Share Target API) and manual
 * links all land on `/capture` with some subset of `url` / `text` / `title`
 * query parameters — but senders disagree on where the link goes: Android
 * share sheets frequently put it inside `text` and leave `url` empty, and
 * the legacy bookmarklet used `?add=<url>`. Normalising here keeps the page
 * (and its tests) free of sender quirks. The backend applies the same
 * promotion again, so API clients get identical behaviour.
 */

export interface CaptureDraft {
  url: string;
  text: string;
  title: string;
}

const URL_RE = /https?:\/\/[^\s<>"']+/;

export function extractUrl(text: string): string {
  const match = URL_RE.exec(text || '');
  return match ? match[0].replace(/[).,;\]]+$/, '') : '';
}

export function parseCaptureParams(params: URLSearchParams): CaptureDraft {
  let url = (params.get('url') || params.get('add') || '').trim();
  const text = (params.get('text') || '').trim();
  const title = (params.get('title') || '').trim();
  if (!url && text) url = extractUrl(text);
  // A non-http(s) "url" (javascript:, data:, intent:) is never captured as
  // a link; keep it as plain text instead of dropping the share entirely.
  if (url && !/^https?:\/\//i.test(url)) {
    return { url: '', text: text || url, title };
  }
  return { url, text, title };
}

/**
 * Bookmarklet href: opens `/capture` pre-filled with the current page URL,
 * its title, and the current text selection when there is one. Selection
 * is capped so the URL stays well under browser limits; longer captures
 * belong to the extension (POST body, no URL length ceiling).
 */
export function buildBookmarkletHref(origin: string): string {
  const js =
    `javascript:(function(){var s=String(window.getSelection()||'').slice(0,4000);` +
    `var u='${origin}/capture?url='+encodeURIComponent(location.href)` +
    `+'&title='+encodeURIComponent(document.title)` +
    `+(s?'&text='+encodeURIComponent(s):'');` +
    `window.open(u,'_blank');})();`;
  return js;
}
