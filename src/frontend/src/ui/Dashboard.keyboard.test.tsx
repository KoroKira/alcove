import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import Dashboard from './Dashboard';
import { clearPadLibraryCache } from '../lib/padLibrary';
import { SharingPolicy, type Tab } from '../hooks/usePadTabs';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { count?: number; title?: string; tag?: string }) =>
      opts?.count !== undefined ? `${key}:${opts.count}`
        : opts?.title ? `${key}:${opts.title}`
        : opts?.tag ? `${key}:${opts.tag}` : key,
    i18n: { language: 'fr' },
  }),
  Trans: ({ children }: { children?: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

const apiFetch = vi.fn();
const apiSearch = vi.fn();
vi.mock('../api/client', () => ({
  apiFetch: (...args: unknown[]) => apiFetch(...args),
  apiV1: { search: (...args: unknown[]) => apiSearch(...args) },
}));

vi.mock('./primitives', async importOriginal => {
  const actual = await importOriginal<typeof import('./primitives')>();
  return { ...actual, useToast: () => ({ toast: vi.fn() }) };
});

// Same server-page mock shape as Dashboard.test.tsx: sort, filters,
// title search and keyset pagination evaluated over the rendered tabs.
let currentTabs: Tab[] = [];
function summaryOf(t: Tab) {
  return {
    id: t.id, display_name: t.title, owner_id: t.ownerId,
    sharing_policy: t.sharingPolicy, pad_type: t.padType,
    created_at: t.createdAt, updated_at: t.updatedAt,
    folder: t.folder ?? null, tags: t.tags ?? [],
    is_scratch: t.isScratch ?? false, theme: t.theme ?? null,
    source_url: t.sourceUrl ?? null, source_type: t.sourceType ?? null,
    source_author: t.sourceAuthor ?? null,
    source_transform: t.sourceTransform ?? null,
    ingested_at: t.ingestedAt ?? null,
  };
}
function libraryPayload(url: string) {
  const params = new URLSearchParams(url.split('?')[1] || '');
  if (url.includes('/library-summary')) {
    const tags = new Map<string, number>();
    currentTabs.forEach(t => (t.tags ?? []).forEach(tag =>
      tags.set(tag, (tags.get(tag) ?? 0) + 1)));
    return {
      total: currentTabs.length, saved_count: 0,
      folders: [], folders_truncated: false,
      tags: [...tags].map(([tag, count]) => ({ tag, count })),
      tags_truncated: false,
    };
  }
  let rows = [...currentTabs];
  const ids = params.get('ids');
  if (ids) rows = rows.filter(t => ids.split(',').includes(t.id));
  const titleQuery = params.get('title_query');
  if (titleQuery) rows = rows.filter(t =>
    t.title.toLowerCase().includes(titleQuery.toLowerCase()));
  const tag = params.get('tag');
  if (tag) rows = rows.filter(t => t.tags?.includes(tag));
  rows.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  const limit = Number(params.get('limit') || 100);
  const offset = Number(params.get('cursor') || 0);
  const page = rows.slice(offset, offset + limit);
  return {
    items: page.map(summaryOf),
    next_cursor: offset + limit < rows.length ? String(offset + limit) : null,
    has_more: offset + limit < rows.length,
    ...(params.get('with_total') === '1' ? { total: rows.length } : {}),
  };
}

function tab(n: number, overrides: Partial<Tab> = {}): Tab {
  return {
    id: `pad-${n}`,
    title: `Note ${n}`,
    ownerId: 'user-1',
    sharingPolicy: SharingPolicy.PRIVATE,
    createdAt: '2026-12-01T00:00:00Z',
    // Descending within one day: DOM order pad-1..pad-N, one section.
    updatedAt: `2026-12-22T${String(23 - (n % 24)).padStart(2, '0')}:00:00Z`,
    padType: 'document',
    ...overrides,
  };
}

const onSelectPad = vi.fn();
const onClose = vi.fn();
function renderDashboard(tabs: Tab[], selectedTabId = '') {
  currentTabs = tabs;
  clearPadLibraryCache();
  return render(
    <>
      <button type="button" data-focus-return="home">Accueil</button>
      <Dashboard
        tabs={tabs}
        selectedTabId={selectedTabId}
        onSelectPad={onSelectPad}
        onUnifiedAdd={vi.fn()}
        onClose={onClose}
      />
    </>,
  );
}

const cards = (container: HTMLElement) =>
  Array.from(container.querySelectorAll<HTMLElement>('.dashboard__card-open'));

/** Real-layout stand-in: resume row (3 cols) above main rows (4 cols). */
function mockGeometry(container: HTMLElement, resumeCount: number) {
  cards(container).forEach((card, i) => {
    const inResume = i < resumeCount;
    const j = inResume ? i : i - resumeCount;
    const cols = inResume ? 3 : 4;
    const left = (j % cols) * 100;
    const top = inResume ? 0 : 200 + Math.floor(j / cols) * 100;
    card.getBoundingClientRect = () => ({
      left, top, width: 90, height: 90,
      right: left + 90, bottom: top + 90, x: left, y: top,
      toJSON: () => ({}),
    }) as DOMRect;
  });
}

beforeEach(() => {
  localStorage.clear();
  onSelectPad.mockClear();
  onClose.mockClear();
  clearPadLibraryCache();
  apiSearch.mockReset();
  apiSearch.mockResolvedValue([]);
  apiFetch.mockReset();
  apiFetch.mockImplementation((url: string) =>
    Promise.resolve({
      ok: true,
      json: async () => (url.includes('/previews')
        ? { previews: {}, images: {}, empty: [], summaries: {} }
        : url.includes('/pad/index') || url.includes('/library-summary')
          ? libraryPayload(url)
          : { counts: {} }),
    }),
  );
});

describe('Dashboard card grid keyboard navigation (#33)', () => {
  it('one Tab stop, arrows walk resume then sections, focus only, no wrap', async () => {
    const tabs = Array.from({ length: 8 }, (_, i) => tab(i + 1));
    const { container } = renderDashboard(tabs);
    await waitFor(() => expect(cards(container)).toHaveLength(11)); // 3 resume + 8
    mockGeometry(container, 3);
    const all = cards(container);
    expect(all.filter(c => c.tabIndex === 0)).toEqual([all[0]]);

    all[0]!.focus();
    fireEvent.keyDown(all[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(all[1]);
    // Down from resume col 2 lands on the closest main-row column.
    fireEvent.keyDown(all[1]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(all[4]); // main Note 2, same column centre
    fireEvent.keyDown(all[4]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(all[8]);
    fireEvent.keyDown(all[8]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(all[4]);
    fireEvent.keyDown(all[4]!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(all[3]);
    fireEvent.keyDown(all[3]!, { key: 'End' });
    expect(document.activeElement).toBe(all.at(-1));
    fireEvent.keyDown(all.at(-1)!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(all.at(-1));
    fireEvent.keyDown(all.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(all.at(-1));
    fireEvent.keyDown(all.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(all[0]);
    fireEvent.keyDown(all[0]!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(all[0]);
    fireEvent.keyDown(all[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(all[0]);
    // Focus only: arrows never open a pad, roving stop followed focus.
    expect(onSelectPad).not.toHaveBeenCalled();
    expect(cards(container).filter(c => c.tabIndex === 0)).toEqual([all[0]]);
  });

  it('the selected pad card is the initial Tab stop', async () => {
    const tabs = Array.from({ length: 8 }, (_, i) => tab(i + 1));
    const { container } = renderDashboard(tabs, 'pad-5');
    await waitFor(() => expect(cards(container)).toHaveLength(11));
    const tabbable = cards(container).filter(c => c.tabIndex === 0);
    expect(tabbable).toHaveLength(1);
    expect(tabbable[0]!.getAttribute('aria-label')).toContain('Note 5');
    expect(tabbable[0]!.closest('.dashboard__grid--resume')).toBeNull();
  });

  it('tag actions join the Tab order only on the roving card; arrows work from a tag', async () => {
    const tabs = Array.from({ length: 6 }, (_, i) =>
      tab(i + 1, i === 1 || i === 4 ? { tags: ['preuve'] } : {}));
    const { container } = renderDashboard(tabs);
    await waitFor(() => expect(cards(container)).toHaveLength(9));
    const tagButtons = Array.from(
      container.querySelectorAll<HTMLElement>('.dashboard__card-tag'));
    expect(tagButtons.length).toBeGreaterThan(1);
    // Roving card is resume Note 1 (untagged): no tag is tabbable yet.
    expect(tagButtons.every(b => b.tabIndex === -1)).toBe(true);

    const all = cards(container);
    all[1]!.focus(); // resume Note 2, tagged
    await waitFor(() => expect(
      Array.from(container.querySelectorAll<HTMLElement>('.dashboard__card-tag'))
        .filter(b => b.tabIndex === 0)).toHaveLength(1));
    const rovingTags = Array.from(
      container.querySelectorAll<HTMLElement>('.dashboard__card-tag'))
      .filter(b => b.tabIndex === 0);
    expect(rovingTags).toHaveLength(1);
    expect(rovingTags[0]!.closest('.dashboard__card'))
      .toBe(all[1]!.closest('.dashboard__card'));

    rovingTags[0]!.focus();
    fireEvent.keyDown(rovingTags[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(all[2]);
  });

  it('full-page search grid: arrows walk the filtered cards, typing keeps focus', async () => {
    const tabs = Array.from({ length: 8 }, (_, i) =>
      tab(i + 1, { title: i < 3 ? `Alpha ${i + 1}` : `Beta ${i + 1}` }));
    const { container } = renderDashboard(tabs);
    await waitFor(() => expect(cards(container)).toHaveLength(11));
    const search = screen.getByRole('textbox', { name: 'search.placeholder' });
    search.focus();
    fireEvent.change(search, { target: { value: 'Alpha' } });
    await waitFor(() => expect(cards(container)).toHaveLength(3));
    // Narrowing while typing never steals focus from the search field.
    expect(document.activeElement).toBe(search);
    expect(cards(container).filter(c => c.tabIndex === 0)).toHaveLength(1);

    const all = cards(container);
    all[0]!.focus();
    fireEvent.keyDown(all[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(all[1]);
    fireEvent.keyDown(all[1]!, { key: 'End' });
    expect(document.activeElement).toBe(all[2]);
    fireEvent.keyDown(all[2]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(all[2]);
    expect(onSelectPad).not.toHaveBeenCalled();
  });

  it('focus survives the focused card leaving the grid (tag filter from resume)', async () => {
    const tabs = Array.from({ length: 6 }, (_, i) =>
      tab(i + 1, i === 1 ? { tags: ['preuve'] } : {}));
    const { container } = renderDashboard(tabs);
    await waitFor(() => expect(cards(container)).toHaveLength(9));
    const resumeTag = container.querySelector<HTMLElement>(
      '.dashboard__grid--resume .dashboard__card-tag')!;
    resumeTag.focus();
    fireEvent.click(resumeTag); // filter by #preuve: resume row unmounts
    await waitFor(() => expect(cards(container)).toHaveLength(1));
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toBe(cards(container)[0]);
    expect(cards(container)[0]!.getAttribute('aria-label')).toContain('Note 2');
  });

  it('Escape closes and returns focus to Accueil, never body', async () => {
    const tabs = Array.from({ length: 4 }, (_, i) => tab(i + 1));
    const { container } = renderDashboard(tabs);
    await waitFor(() => expect(cards(container).length).toBeGreaterThan(0));
    cards(container)[0]!.focus();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
    expect(document.activeElement)
      .toBe(screen.getByRole('button', { name: 'Accueil' }));
  });

  it('pagination: End stops at the last rendered card, show-more extends the walk', async () => {
    const tabs = Array.from({ length: 155 }, (_, i) => tab(i + 1));
    const { container } = renderDashboard(tabs);
    await waitFor(() => expect(cards(container)).toHaveLength(153)); // 3 resume + 150
    const all = cards(container);
    all[3]!.focus();
    fireEvent.keyDown(all[3]!, { key: 'End' });
    expect(document.activeElement).toBe(all.at(-1));
    fireEvent.keyDown(all.at(-1)!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(all.at(-1)); // unrendered page unreachable

    fireEvent.click(screen.getByRole('button', { name: /dashboard\.showMore/ }));
    await waitFor(() => expect(cards(container)).toHaveLength(158));
    const grown = cards(container);
    grown[152]!.focus();
    fireEvent.keyDown(grown[152]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(grown[153]);
  });
});
