import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { pageTitle, useDocumentTitle } from './useDocumentTitle';

describe('pageTitle (RGAA 8.5)', () => {
  it('names the open view before the app name', () => {
    expect(pageTitle('Roadmap 2027')).toBe('Roadmap 2027 — Alcove');
  });

  it('falls back to the app name alone', () => {
    expect(pageTitle()).toBe('Alcove');
    expect(pageTitle(null)).toBe('Alcove');
    expect(pageTitle('   ')).toBe('Alcove');
  });
});

describe('useDocumentTitle', () => {
  it('keeps document.title in sync with the view', () => {
    const { rerender } = renderHook(
      ({ view }: { view?: string | undefined }) => useDocumentTitle(view),
      { initialProps: { view: 'Kanban produit' } as { view?: string | undefined } },
    );
    expect(document.title).toBe('Kanban produit — Alcove');
    rerender({ view: undefined });
    expect(document.title).toBe('Alcove');
  });
});
