import { useEffect } from 'react';

/**
 * RGAA 8.5 / WCAG 2.4.2: every view needs a pertinent page title.
 * Alcove is a SPA whose <title> used to stay the static index.html
 * value whatever pad was open, so screen-reader users and anyone
 * juggling tabs could not tell views apart. The hook keeps
 * document.title in sync with the current view: "<view> — Alcove",
 * plain "Alcove" when no specific view name is known.
 */
export function pageTitle(viewName?: string | null): string {
  const name = viewName?.trim();
  return name ? `${name} — Alcove` : 'Alcove';
}

export function useDocumentTitle(viewName?: string | null): void {
  useEffect(() => {
    document.title = pageTitle(viewName);
  }, [viewName]);
}
