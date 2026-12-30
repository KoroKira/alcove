import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import Dashboard from './Dashboard';
import { announceBanner } from '../lib/padBanner';
import { clearPadLibraryCache } from '../lib/padLibrary';
import { SharingPolicy, type Tab } from '../hooks/usePadTabs';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { count?: number }) =>
      opts?.count !== undefined ? `${key}:${opts.count}` : key,
    i18n: { language: 'fr' },
  }),
  Trans: ({ children }: { children?: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

const apiFetch = vi.fn();
const apiSearch = vi.fn();
const aiSearch = vi.fn();
vi.mock('../lib/rag', () => ({ searchRag: (...args: unknown[]) => aiSearch(...args) }));
vi.mock('../api/client', () => ({
  apiFetch: (...args: unknown[]) => apiFetch(...args),
  apiV1: { search: (...args: unknown[]) => apiSearch(...args) },
}));

vi.mock('./primitives', async importOriginal => {
  const actual = await importOriginal<typeof import('./primitives')>();
  return { ...actual, useToast: () => ({ toast: vi.fn() }) };
});

function tab(overrides: Partial<Tab> = {}): Tab {
  return {
    id: 'pad-1',
    title: 'Ma note',
    ownerId: 'user-1',
    sharingPolicy: SharingPolicy.PRIVATE,
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-14T00:00:00Z',
    padType: 'document',
    ...overrides,
  };
}

const previewsPayload = {
  previews: { 'doc-1': 'Le vrai texte du document, en miniature.' },
  images: {},
  empty: ['kanban-empty'],
  summaries: {
    'kanban-1': {
      kind: 'kanban',
      total: 5,
      columns: [
        { title: 'À faire', count: 3, cards: ['Relire le plan', 'Tester le build'] },
        { title: 'En cours', count: 2, cards: ['Mini-previews'] },
      ],
    },
    'gantt-1': {
      kind: 'gantt',
      total: 2,
      tasks: [{ name: 'Design', start: '2026-12-01', end: '2026-12-05' }],
    },
  },
};


// Boot paginé (2026-12-20): the dashboard reads server pages +
// library-summary; this mock serves them from the rendered tabs,
// applying the same filters the SQL would.
let currentTabs: Tab[] = [];
let mockEmptyIds: string[] = [];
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
    const folders = new Map<string | null, number>();
    const tags = new Map<string, number>();
    currentTabs.forEach(t => {
      folders.set(t.folder ?? null, (folders.get(t.folder ?? null) ?? 0) + 1);
      (t.tags ?? []).forEach(tag => tags.set(tag, (tags.get(tag) ?? 0) + 1));
    });
    return {
      total: currentTabs.length,
      saved_count: currentTabs.filter(t => t.tags?.includes('read-later')).length,
      folders: [...folders].map(([folder, count]) => ({ folder, count })),
      folders_truncated: false,
      tags: [...tags].map(([tag, count]) => ({ tag, count })),
      tags_truncated: false,
    };
  }
  let rows = [...currentTabs];
  const ids = params.get('ids');
  if (ids) rows = rows.filter(t => ids.split(',').includes(t.id));
  const titleQuery = params.get('title_query');
  if (titleQuery) rows = rows.filter(t => t.title.toLowerCase().includes(titleQuery.toLowerCase()));
  const tag = params.get('tag');
  if (tag) rows = rows.filter(t => t.tags?.includes(tag));
  const status = params.get('status');
  if (status === 'saved') rows = rows.filter(t => t.tags?.includes('read-later'));
  if (status === 'empty') rows = rows.filter(t => mockEmptyIds.includes(t.id));
  if (status === 'ready') rows = rows.filter(t => !mockEmptyIds.includes(t.id));
  const folder = params.get('folder');
  if (folder === '__none') rows = rows.filter(t => !t.folder);
  else if (folder) rows = rows.filter(t => t.folder === folder);
  const padType = params.get('pad_type');
  if (padType) rows = rows.filter(t => t.padType === padType);
  const sort = params.get('sort') || 'updated';
  rows.sort((a, b) =>
    sort === 'name' ? a.title.localeCompare(b.title)
    : sort === 'created' ? b.createdAt.localeCompare(a.createdAt)
    : sort === 'type' ? String(a.padType).localeCompare(String(b.padType)) || b.updatedAt.localeCompare(a.updatedAt)
    : b.updatedAt.localeCompare(a.updatedAt));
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
function mockDashboardApi() {
  currentTabs = [];
  mockEmptyIds = previewsPayload.empty;
  clearPadLibraryCache();
  apiFetch.mockReset();
  apiFetch.mockImplementation((url: string) =>
    Promise.resolve({
      ok: true,
      json: async () => (url.includes('/previews') ? previewsPayload
        : url.includes('/pad/index') || url.includes('/library-summary') ? libraryPayload(url)
        : { counts: {} }),
    }),
  );
}

const onNewCanvas = vi.fn();
function renderDashboard(tabs: Tab[], bannerEditing = false) {
  currentTabs = tabs;
  clearPadLibraryCache();
  return render(
    <Dashboard bannerEditing={bannerEditing}
      tabs={tabs}
      selectedTabId=""
      onSelectPad={vi.fn()}
      onUnifiedAdd={vi.fn()}
      onNewCanvas={onNewCanvas}
      onClose={vi.fn()}
    />,
  );
}

describe('Dashboard card mini-previews (anti-slop)', () => {
  beforeEach(() => {
    mockDashboardApi();
    // These tests cover the text-excerpt rendering, which is now the
    // explicit user choice; the generated default is covered under
    // 'card banners' below.
    localStorage.setItem('alcove-card-fallback', 'text');
  });

  it('offers the blank drawing page as a header gesture, no template imposed', async () => {
    onNewCanvas.mockClear();
    renderDashboard([tab()]);
    const btn = await screen.findByRole('button', { name: /create\.blankDrawing/ });
    fireEvent.click(btn);
    expect(onNewCanvas).toHaveBeenCalledOnce();
  });

  it('shows real kanban content and its card count, not a decorative icon', async () => {
    renderDashboard([tab({ id: 'kanban-1', title: 'Roadmap', padType: 'kanban' })]);
    await waitFor(() => expect(screen.getAllByText(/Relire le plan/).length).toBeGreaterThan(0));
    expect(screen.getAllByText(/À faire/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/dashboard\.previewCards:5/).length).toBeGreaterThan(0);
  });

  it('shows gantt task names with dates', async () => {
    renderDashboard([tab({ id: 'gantt-1', title: 'Planning', padType: 'gantt' })]);
    await waitFor(() => expect(screen.getAllByText(/Design/).length).toBeGreaterThan(0));
    expect(screen.getAllByText(/2026-12-01 → 2026-12-05/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/dashboard\.previewTasks:2/).length).toBeGreaterThan(0);
  });

  it('shows the document text excerpt inside the card thumb', async () => {
    renderDashboard([tab({ id: 'doc-1', title: 'Note', padType: 'document' })]);
    await waitFor(() =>
      expect(screen.getAllByText('Le vrai texte du document, en miniature.').length).toBeGreaterThan(0),
    );
  });

  it('shows a sober provenance line on ingested cards', async () => {
    renderDashboard([tab({
      id: 'doc-1', title: 'Vidéo thermo', padType: 'document',
      sourceUrl: 'https://www.youtube.com/watch?v=abc',
      sourceType: 'youtube', sourceAuthor: 'Arte',
      sourceTransform: 'subtitles', ingestedAt: '2026-12-10T10:00:00Z',
    })]);
    await waitFor(() => expect(screen.getAllByText(/Arte/).length).toBeGreaterThan(0));
    expect(screen.getAllByText(/provenance\.types\.youtube/).length).toBeGreaterThan(0);
  });

  it('guides empty pads with a per-type hint', async () => {
    renderDashboard([tab({ id: 'kanban-empty', title: 'Vide', padType: 'kanban' })]);
    await waitFor(() => expect(screen.getByText('dashboard.emptyKanbanHint')).toBeTruthy());
  });
});

// Screen-reader journey (issue #33): one h1, labelled search, result count
// announced, and no interactive element nested inside the card button.
describe("Dashboard accessibility", () => {
  beforeEach(() => {
    mockDashboardApi();
  });

  it("exposes a labelled region, an h1 and a labelled search field", () => {
    renderDashboard([tab({ id: "doc-1", title: "Note", padType: "document" })]);
    expect(screen.getByRole("region")).toBeInTheDocument();
    expect(screen.queryByRole("main")).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Alcove");
    expect(screen.getByRole("textbox", { name: "search.placeholder" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("dashboard.resultsCount:1");
  });

  it("opens a pad from a named button and keeps tag filters as sibling buttons", async () => {
    renderDashboard([tab({ id: "doc-1", title: "Note", padType: "document", tags: ["recherche"] })]);
    // The pad appears in both "resume" and the library grid.
    const [open] = await screen.findAllByRole("button", { name: /dashboard\.openPad/ });
    const [tag] = screen.getAllByRole("button", { name: /dashboard\.filterByTag/ });
    expect(open?.contains(tag ?? null)).toBe(false);
    expect(tag).toHaveAttribute("aria-pressed", "false");
  });
});

describe('Dashboard workspace empty state (#62)', () => {
  beforeEach(() => {
    mockDashboardApi();
    localStorage.clear();
  });

  it('guides back to Tous when the selected workspace has no pads', async () => {
    const onShowAll = vi.fn();
    render(
      <Dashboard
        tabs={[]}
        workspaceFiltered
        onShowAllWorkspaces={onShowAll}
        selectedTabId=""
        onSelectPad={vi.fn()}
        onUnifiedAdd={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    expect(await screen.findByText('workspaces.emptyTitle')).toBeInTheDocument();
    expect(screen.getByText('workspaces.emptyDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'workspaces.showAll' }));
    expect(onShowAll).toHaveBeenCalledTimes(1);
  });

  it('keeps the plain no-results state when unscoped (Tous)', async () => {
    renderDashboard([]);
    expect(await screen.findByText('search.noResults')).toBeInTheDocument();
    expect(screen.queryByText('workspaces.emptyTitle')).toBeNull();
  });
});

// Full-text dashboard search (friction audit 2026-12-17): a word that
// only lives in a note body must surface the note, with its excerpt.
describe('Dashboard full-text search', () => {
  beforeEach(() => {
    localStorage.clear();
    mockDashboardApi();
    apiSearch.mockReset();
  });

  it('finds a note by a body-only word and shows the excerpt', async () => {
    apiSearch.mockResolvedValue([{
      pad_id: 'doc-1',
      pad_name: 'Courses',
      name_match: false,
      matches: [{ element_id: 'e1', text: 'x', excerpt: 'acheter du zanzibar frais' }],
    }]);
    renderDashboard([tab({ id: 'doc-1', title: 'Courses', padType: 'document' })]);
    fireEvent.change(screen.getByRole('textbox', { name: 'search.placeholder' }), {
      target: { value: 'zanzibar' },
    });
    expect(await screen.findByText('dashboard.contentMatch')).toBeInTheDocument();
    expect(screen.getByText('zanzibar')).toBeInTheDocument(); // <mark>ed excerpt word
    expect(apiSearch).toHaveBeenCalledWith(
      'zanzibar', 100, null, expect.objectContaining({ retries: 0 }),
    );
  });

  it('keeps title matches first and passes the workspace scope through', async () => {
    localStorage.setItem('alcove-workspace-scope', 'ws-42');
    apiSearch.mockResolvedValue([{
      pad_id: 'doc-2',
      pad_name: 'Autre note',
      name_match: false,
      matches: [{ element_id: 'e1', text: 'x', excerpt: 'le voyage commence' }],
    }]);
    renderDashboard([
      tab({ id: 'doc-2', title: 'Autre note', padType: 'document', updatedAt: '2026-12-16T00:00:00Z' }),
      tab({ id: 'doc-1', title: 'Voyage au Japon', padType: 'document', updatedAt: '2026-12-01T00:00:00Z' }),
    ]);
    fireEvent.change(screen.getByRole('textbox', { name: 'search.placeholder' }), {
      target: { value: 'voyage' },
    });
    await screen.findByText('dashboard.contentMatch');
    expect(apiSearch).toHaveBeenCalledWith(
      'voyage', 100, 'ws-42', expect.objectContaining({ retries: 0 }),
    );
    const titles = Array.from(document.querySelectorAll('.dashboard__card-title'))
      .map(el => el.textContent);
    expect(titles[0]).toContain('Voyage au Japon');
    expect(titles[1]).toContain('Autre note');
  });

  it('shows an honest empty state when nothing matches anywhere', async () => {
    apiSearch.mockResolvedValue([]);
    renderDashboard([tab({ id: 'doc-1', title: 'Courses', padType: 'document' })]);
    fireEvent.change(screen.getByRole('textbox', { name: 'search.placeholder' }), {
      target: { value: 'introuvable' },
    });
    expect(await screen.findByText('search.noResults')).toBeInTheDocument();
    await waitFor(() => expect(apiSearch).toHaveBeenCalled());
    expect(screen.queryByText('Courses')).toBeNull();
  });
});

describe('Dashboard first load (2026-12-18 reload regression)', () => {
  beforeEach(() => {
    mockDashboardApi();
  });

  it('shows skeletons while pads load, never "no results"', () => {
    const { container } = render(
      <Dashboard
        tabs={[]}
        isLoadingTabs
        selectedTabId=""
        onSelectPad={vi.fn()}
        onUnifiedAdd={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    expect(screen.queryByText('search.noResults')).toBeNull();
    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
  });

  it('renders a first page of cards instead of the whole library', async () => {
    const tabs = Array.from({ length: 200 }, (_, i) =>
      tab({ id: `pad-${i}`, title: `Note ${i}` }),
    );
    const { container } = renderDashboard(tabs);
    await waitFor(() =>
      expect(container.querySelectorAll('.dashboard__card').length).toBeGreaterThan(0),
    );
    // 150 library cards + up to 3 resume cards, not 200+.
    expect(container.querySelectorAll('.dashboard__card').length).toBeLessThanOrEqual(153);
    expect(screen.getByText('dashboard.showMore:50')).toBeInTheDocument();
  });
});

// Bounded previews (2026-12-19): excerpts are fetched only for the
// rendered cards, never the whole library; "show more" and filters
// fetch exactly the newly rendered ids; the global empty list rides
// along as bare ids on the first request.
describe('Dashboard bounded previews', () => {
  const previewUrls: string[] = [];

  function mockBoundedPreviews(emptyAll: string[] = []) {
    // Preview excerpts are asserted on screen: explicit text choice
    // (the default is now the generated banner).
    localStorage.setItem('alcove-card-fallback', 'text');
    previewUrls.length = 0;
    mockEmptyIds = emptyAll;
    apiFetch.mockReset();
    apiFetch.mockImplementation((url: string) => {
      if (!url.includes('/previews')) {
        return Promise.resolve({
          ok: true,
          json: async () => (url.includes('/pad/index') || url.includes('/library-summary')
            ? libraryPayload(url) : { counts: {} }),
        });
      }
      previewUrls.push(url);
      const params = new URLSearchParams(url.split('?')[1] || '');
      const ids = (params.get('ids') || '').split(',').filter(Boolean);
      const previews: Record<string, string> = {};
      const summaries: Record<string, unknown> = {};
      ids.forEach(id => {
        if (id === 'kanban-rare') {
          summaries[id] = {
            kind: 'kanban', total: 1,
            columns: [{ title: 'À faire', count: 1, cards: ['Carte rare'] }],
          };
        } else {
          previews[id] = `Extrait ${id}`;
        }
      });
      return Promise.resolve({
        ok: true,
        json: async () => ({
          previews,
          images: {},
          empty: ids.filter(id => emptyAll.includes(id)),
          summaries,
          ...(params.get('include_empty') === '1' ? { empty_all: emptyAll } : {}),
        }),
      });
    });
  }

  const requestedIds = (url: string) =>
    (new URLSearchParams(url.split('?')[1] || '').get('ids') || '')
      .split(',').filter(Boolean);

  it('requests only the first rendered page, then the rest on show more', async () => {
    mockBoundedPreviews();
    const tabs = Array.from({ length: 160 }, (_, i) => tab({
      id: `pad-${i}`,
      title: `Note ${i}`,
      updatedAt: new Date(Date.UTC(2026, 11, 14) - i * 60_000).toISOString(),
    }));
    renderDashboard(tabs);
    await waitFor(() => expect(screen.getAllByText('Extrait pad-0').length).toBeGreaterThan(0));
    expect(previewUrls).toHaveLength(1);
    expect(requestedIds(previewUrls[0]!)).toHaveLength(150);
    expect(requestedIds(previewUrls[0]!)).not.toContain('pad-159');
    expect(previewUrls[0]!).not.toContain('include_empty');

    fireEvent.click(screen.getByText('dashboard.showMore:10'));
    await waitFor(() => expect(screen.getAllByText('Extrait pad-159').length).toBeGreaterThan(0));
    expect(previewUrls).toHaveLength(2);
    expect(requestedIds(previewUrls[1]!)).toEqual(
      Array.from({ length: 10 }, (_, i) => `pad-${150 + i}`),
    );
    expect(previewUrls[1]!).not.toContain('include_empty');
  });

  it('fetches a card that only appears after filtering', async () => {
    mockBoundedPreviews();
    const tabs = [
      ...Array.from({ length: 155 }, (_, i) => tab({
        id: `pad-${i}`,
        title: `Note ${i}`,
        updatedAt: new Date(Date.UTC(2026, 11, 14) - i * 60_000).toISOString(),
      })),
      tab({
        id: 'kanban-rare', title: 'Rare', padType: 'kanban', tags: ['rare'],
        updatedAt: '2026-12-01T00:00:00Z',
      }),
    ];
    renderDashboard(tabs);
    await waitFor(() => expect(previewUrls.length).toBeGreaterThan(0));
    expect(requestedIds(previewUrls[0]!)).not.toContain('kanban-rare');

    fireEvent.click(screen.getByText('#rare'));
    await waitFor(() => expect(screen.getAllByText(/Carte rare/).length).toBeGreaterThan(0));
    const last = previewUrls[previewUrls.length - 1]!;
    expect(requestedIds(last)).toEqual(['kanban-rare']);
  });

  it('drives the empty status filter from the server page', async () => {
    mockBoundedPreviews(['empty-1']);
    renderDashboard([
      tab({ id: 'doc-1', title: 'Pleine', padType: 'document' }),
      tab({ id: 'empty-1', title: 'Vide', padType: 'document' }),
    ]);
    await waitFor(() => expect(screen.getAllByText('Extrait doc-1').length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole('button', {
      name: 'dashboard.filterStatusLabel: dashboard.filterStatusAll',
    }));
    fireEvent.click(screen.getByRole('option', { name: 'dashboard.filterStatusEmpty' }));
    await waitFor(() => expect(screen.queryByText('Pleine')).toBeNull());
    expect(screen.getAllByText('Vide').length).toBeGreaterThan(0);
    // The empty filter is a server page now; previews stay bounded
    // to rendered cards and never ask for the global empty list.
    expect(previewUrls.every(u => !u.includes('include_empty'))).toBe(true);
  });
});

describe('Dashboard active query', () => {
  beforeEach(() => {
    localStorage.clear();
    mockDashboardApi();
    apiSearch.mockReset().mockResolvedValue([]);
  });

  it('hides the old page while typing and restores it on clear', async () => {
    renderDashboard([tab({ title: 'Courses' })]);
    await screen.findAllByText('Courses');
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: 'reunion' } });
    expect(screen.queryAllByText('Courses')).toHaveLength(0);
    fireEvent.change(input, { target: { value: '' } });
    await screen.findAllByText('Courses');
  });

  it('does not present the entire page during AI debounce', async () => {
    localStorage.setItem('alcove-search-mode', 'ai');
    renderDashboard([tab({ title: 'Courses' })]);
    await screen.findAllByText('Courses');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'reunion' } });
    expect(screen.queryAllByText('Courses')).toHaveLength(0);
  });

  it('does not show an empty state alongside a body result', async () => {
    apiSearch.mockResolvedValue([{ pad_id: 'pad-1', matches: [{ excerpt: 'réunion' }] }]);
    renderDashboard([tab()]);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'reunion' } });
    await screen.findByText('dashboard.contentMatch');
    expect(screen.queryByText('search.noResults')).toBeNull();
  });

  it('ignores a late AI answer after another query succeeds', async () => {
    localStorage.setItem('alcove-search-mode', 'ai');
    let finish!: (value: unknown) => void;
    aiSearch.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce([{ pad_id: 'new' }]);
    renderDashboard([tab({ id: 'old', title: 'Courses' }), tab({ id: 'new', title: 'Projet' })]);
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: 'ancienne' } });
    await waitFor(() => expect(aiSearch).toHaveBeenCalledTimes(1));
    fireEvent.change(input, { target: { value: 'actuelle' } });
    await screen.findByText('Projet');
    await act(async () => finish([{ pad_id: 'old' }]));
    expect(screen.queryByText('Courses')).toBeNull();
    expect(screen.getByText('Projet')).toBeInTheDocument();
  });

  it('reports a failed text lookup without claiming zero results', async () => {
    apiSearch.mockRejectedValue(new Error('offline'));
    renderDashboard([tab()]);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'absent' } });
    await screen.findByText('command.searchUnavailable');
    expect(screen.queryByText('search.noResults')).toBeNull();
  });

  it('starts the preview at the body and keeps the literal title', async () => {
    localStorage.setItem('alcove-card-fallback', 'text');
    const saved = previewsPayload.previews['doc-1'];
    try {
      previewsPayload.previews['doc-1'] = '---\ntitle: "<script>"\ntags: [x]\n---\n\n## Corps utile';
      renderDashboard([tab({ id: 'doc-1', title: '<img onerror=x>' })]);
      await screen.findAllByText('Corps utile');
      expect(document.querySelector('.dashboard__card-title')?.textContent).toContain('<img onerror=x>');
      expect(document.querySelector('.dashboard__card-title img')).toBeNull();
    } finally { previewsPayload.previews['doc-1'] = saved; }
  });
});

describe('card banners', () => {
  beforeEach(() => {
    mockDashboardApi();
    localStorage.removeItem('alcove-card-fallback');
  });

  it('shows the generated banner by default without controls for legacy previews', async () => {
    // No stored choice: generated violet banner, not the text excerpt
    // (Guilhem's verdict, 2026-12-30).
    localStorage.removeItem('alcove-card-fallback');
    const { container } = renderDashboard([tab({ id: 'doc-1' })], true);
    await waitFor(() => expect(container.querySelector('.pad-banner svg')).toBeTruthy());
    expect(container.querySelector('.pad-banner__text')).toBeNull();
    expect(screen.queryByLabelText(/^banner\.edit/)).toBeNull();
  });

  it('keeps the text excerpt when that choice was stored explicitly', async () => {
    localStorage.setItem('alcove-card-fallback', 'text');
    try {
      const { container } = renderDashboard([tab({ id: 'doc-1' })], true);
      await screen.findAllByText(/Le vrai texte/);
      expect(container.querySelector('.pad-banner__text')?.textContent).toMatch(/Le vrai texte/);
      expect(container.querySelector('.pad-banner svg')).toBeNull();
    } finally { localStorage.removeItem('alcove-card-fallback'); }
  });

  it('reflects sidebar changes while hiding read-only and demo controls', async () => {
    localStorage.removeItem('alcove-card-fallback');
    const { container, rerender } = renderDashboard([tab({ id: 'doc-1' })], true);
    await waitFor(() => expect(container.querySelector('.pad-banner svg')).toBeTruthy());
    const banner = { kind: 'custom' as const, can_edit: false, url: '/new.jpg' };
    act(() => announceBanner('doc-1', banner));
    expect(container.querySelector('.pad-banner img')).toHaveAttribute('src', '/new.jpg');
    expect(screen.queryByLabelText(/^banner\.edit/)).toBeNull();
    rerender(<Dashboard tabs={currentTabs} selectedTabId="" onSelectPad={vi.fn()} onUnifiedAdd={vi.fn()}
      onClose={vi.fn()} bannerEditing={false} />);
    act(() => announceBanner('doc-1', { ...banner, can_edit: true }));
    expect(screen.queryByLabelText(/^banner\.edit/)).toBeNull();
  });

  it('edits locally, falls back on image error and keeps focus on Escape', async () => {
    const banner = { kind: 'custom', can_edit: true, url: '/cover.jpg' };
    const original = apiFetch.getMockImplementation()!;
    apiFetch.mockImplementation((url: string) => {
      if (url.includes('/previews')) return Response.json({ banners: { 'pad-1': banner } });
      if (url.endsWith('/banner')) return Response.json({ kind: 'generated', motif: 'arcs', can_edit: true });
      return original(url);
    });
    localStorage.removeItem('alcove-card-fallback');
    const { container } = renderDashboard([tab()], true);
    const trigger = (await screen.findAllByLabelText('banner.edit — Ma note'))[0]!;
    fireEvent.error(container.querySelector('.pad-banner img')!);
    expect(container.querySelector('.pad-banner svg')).toBeTruthy();
    expect(container.querySelector('.pad-banner__text')).toBeNull();
    trigger.focus();
    fireEvent.click(trigger);
    fireEvent.click(screen.getByLabelText('banner.motifs.arcs'));
    await waitFor(() => expect(screen.getByLabelText('banner.motifs.arcs')).toHaveAttribute('aria-checked', 'true'));
    expect(apiFetch).toHaveBeenCalledWith('/api/pad/pad-1/banner', expect.objectContaining({
      method: 'PATCH', body: JSON.stringify({ mode: 'generated', motif: 'arcs' }),
    }));
    await waitFor(() => expect(container.querySelector('.dashboard__card .pad-banner svg')).toBeTruthy());
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole('menu')).toBeNull();
  });
});
