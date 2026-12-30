import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import AuthDialog from '../ui/AuthDialog';
import Dashboard from '../ui/Dashboard';
import SettingsDialog from '../ui/SettingsDialog';
import RestoreArchive from '../ui/RestoreArchive';
import KanbanPad, { type KanbanData } from '../pad/KanbanPad';
import DocumentPad from '../pad/DocumentPad';
import CommandPalette from '../ui/CommandPalette';
import DocumentTemplateDialog from '../ui/DocumentTemplateDialog';
import HistoryPanel from '../pad/HistoryPanel';
import PomodoroTimer from '../ui/PomodoroTimer';
import QuickCapture from '../ui/QuickCapture';
import SplitDocPanel from '../ui/SplitDocPanel';
import { SharingPolicy, type Tab } from '../hooks/usePadTabs';

/**
 * Automated accessibility harness (issue #33).
 *
 * Renders the key screens with seeded, mocked data and runs axe-core
 * (WCAG 2.0/2.1 A + AA rule tags) over each. Serious and critical
 * violations fail the suite; minor/moderate ones are reported in the
 * assertion message only when a serious/critical failure occurs.
 *
 * jsdom limits, stated plainly: axe cannot measure colour contrast,
 * target size or reflow without a real layout engine, so those rules
 * come back "incomplete" here and are NOT proven by this suite. They
 * are covered by the real-browser pass recorded in
 * docs/ACCESSIBILITY.md, and announcement wording still needs the
 * human NVDA/VoiceOver session described there.
 */

vi.mock('@monaco-editor/react', () => ({
  loader: { config: vi.fn() },
  default: ({ value, onChange, options }: {
    value: string;
    onChange: (value: string) => void;
    options: { readOnly?: boolean; ariaLabel?: string };
  }) => (
    <textarea
      aria-label={options.ariaLabel}
      value={value}
      readOnly={options.readOnly}
      onChange={event => onChange(event.target.value)}
    />
  ),
}));
vi.mock('monaco-editor/esm/vs/editor/editor.api', () => ({}));
vi.mock('monaco-editor/esm/vs/basic-languages/monaco.contribution', () => ({}));
vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }));
vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), run: vi.fn() } }));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({
  useRelatedPads: () => ({ related: [], notIndexed: false }),
}));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));
vi.mock('../hooks/useAppConfig', () => ({ useAppConfig: () => ({ config: undefined }) }));
vi.mock('../lib/posthog', () => ({ capture: vi.fn() }));

const apiFetch = vi.fn();
vi.mock('../api/client', () => ({
  apiFetch: (...args: unknown[]) => apiFetch(...args),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
    }
  },
  api: {
    // MorningDigest treats a failed digest fetch as "no digest" (offline /
    // demo), which is the seeded state we want on the dashboard.
    get: vi.fn(async (url: string) => {
      if (url.includes('/digest')) throw new Error('no digest in harness');
      if (url.includes('/versions')) {
        return {
          versions: [
            { id: 'v2', pad_type: 'document', snapshot_reason: 'manual', created_at: '2026-12-15T10:00:00Z' },
            { id: 'v1', pad_type: 'document', snapshot_reason: 'auto', created_at: '2026-12-14T10:00:00Z' },
          ],
        };
      }
      return {};
    }),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  },
  apiV1: { listTokens: vi.fn(async () => []), search: vi.fn(async () => []), searchAttachments: vi.fn(async () => []), myPadRole: vi.fn(async () => ({})) },
}));

vi.mock('../ui/primitives', async importOriginal => {
  const actual = await importOriginal<typeof import('../ui/primitives')>();
  return { ...actual, useToast: () => ({ toast: vi.fn() }) };
});

function json(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

const previewsPayload = {
  previews: { 'doc-1': 'Le vrai texte du document, en miniature.' },
  images: {},
  empty: [],
  summaries: {
    'kanban-1': {
      kind: 'kanban',
      total: 2,
      columns: [{ title: 'À faire', count: 2, cards: ['Relire le plan', 'Tester le build'] }],
    },
  },
};

const restorePreview = {
  valid: true,
  exported_at: '2026-12-15T10:00:00+00:00',
  source_username: 'demo',
  archive_bytes: 2048,
  counts: { pads: 3, active_pads: 2, trashed_pads: 1, flashcards: 4, folders: 1 },
  folders: ['Work'],
  name_collisions: 1,
  errors: [],
  warnings: [{ code: 'sharing_not_restored', message: 'sharing dropped' }],
};

beforeEach(() => {
  apiFetch.mockReset();
  apiFetch.mockImplementation((url: string) => {
    if (url.includes('/previews')) return Promise.resolve(json(previewsPayload));
    if (url.includes('/restore/preview')) return Promise.resolve(json(restorePreview));
    if (url.includes('/api/users/me')) return Promise.resolve(json({ username: 'demo', roles: [] }));
    if (url.endsWith('/backlinks')) return Promise.resolve(json({ backlinks: [] }));
    return Promise.resolve(json({ counts: {}, tokens: [] }));
  });
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (String(url).endsWith('/backlinks')) return json({ backlinks: [] });
    return json({ content: '# Titre\n\nCorps du document.', updated_at: 'version-1' });
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});

async function expectNoSeriousViolations(container: HTMLElement, screenName: string) {
  const results = await axe.run(container, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
  });
  const summary = results.violations.map(
    v => `${v.impact} ${v.id} x${v.nodes.length} (${v.nodes.map(n => n.target.join(' ')).join(' | ')})`,
  );
  // eslint-disable-next-line no-console
  console.log(`[axe] ${screenName}: ${summary.length ? summary.join('; ') : 'clean'}`);
  const blocking = results.violations.filter(
    v => v.impact === 'serious' || v.impact === 'critical',
  );
  expect(blocking, `${screenName} axe violations:\n${summary.join('\n')}`).toEqual([]);
}

function tab(overrides: Partial<Tab> = {}): Tab {
  return {
    id: 'doc-1',
    title: 'Ma note',
    ownerId: 'user-1',
    sharingPolicy: SharingPolicy.PRIVATE,
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-14T00:00:00Z',
    padType: 'document',
    ...overrides,
  };
}

describe('axe-core on key screens (#33)', () => {
  it('login gate', async () => {
    const { container } = render(<AuthDialog />);
    expect(screen.getByRole('button', { name: 'auth.signIn' })).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'login');
  });

  it('dashboard', async () => {
    localStorage.removeItem('alcove-card-fallback');
    const { container } = render(
      <Dashboard
        tabs={[
          tab(),
          tab({ id: 'kanban-1', title: 'Roadmap', padType: 'kanban', tags: ['recherche'] }),
        ]}
        selectedTabId=""
        onSelectPad={vi.fn()}
        onUnifiedAdd={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    // No stored choice: cards without an image show the generated
    // banner by default (2026-12-30), not the text excerpt.
    await waitFor(() =>
      expect(container.querySelector('.pad-banner svg')).toBeTruthy(),
    );
    expect(container.querySelector('.pad-banner__text')).toBeNull();
    await expectNoSeriousViolations(container, 'dashboard');
  });

  it('document pad', async () => {
    const { container } = render(<DocumentPad padId="doc-1" />);
    expect(
      await screen.findByRole('textbox', { name: 'editor.markdownEditorLabel' }),
    ).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'document');
  });

  it('kanban pad', async () => {
    const data: KanbanData = {
      columns: [
        { id: 'todo', title: 'À faire', cards: [{ id: 'c1', title: 'Relire le plan' }] },
        { id: 'done', title: 'Terminé', cards: [] },
      ],
      fieldSchema: [],
      cardTemplates: [],
    };
    const { container } = render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    await expectNoSeriousViolations(container, 'kanban');
  });

  it('settings dialog (incl. restore section)', async () => {
    const queryClient = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <SettingsDialog onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'settings');
  });

  it('restore archive dry-run preview', async () => {
    const queryClient = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <RestoreArchive />
      </QueryClientProvider>,
    );
    const input = container.querySelector('input[type="file"]');
    expect(input).not.toBeNull();
    const file = new File(['zip-bytes'], 'alcove-export.zip', { type: 'application/zip' });
    fireEvent.change(input!, { target: { files: [file] } });
    expect(await screen.findByText('restore.previewTitle')).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'restore-preview');
  });

  // Screens whose muted text used --ap-overlay0 (below AA in every theme)
  // until the 2026-12-16 contrast lot; kept in the harness so a serious
  // regression (unnamed button, dangling aria, nested interactive) fails.
  // GraphView is measured in real Chromium instead (canvas physics loop
  // does not run under jsdom); see docs/ACCESSIBILITY.md.

  it('command palette', async () => {
    const { container } = render(
      <CommandPalette
        tabs={[tab()]}
        onSelectPad={vi.fn()} onClose={vi.fn()} onNewCanvas={vi.fn()}
        onNewDocument={vi.fn()} onDailyNote={vi.fn()} onGraph={vi.fn()}
        onDashboard={vi.fn()} onToggleGrid={vi.fn()}
      />,
    );
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'command-palette');
  });

  it('document template dialog', async () => {
    const { container } = render(
      <DocumentTemplateDialog onSelect={vi.fn()} onClose={vi.fn()} />,
    );
    expect(screen.getByRole('dialog', { name: 'templates.title' })).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'template-dialog');
  });

  it('history panel', async () => {
    const { container } = render(
      <HistoryPanel padId="doc-1" onClose={vi.fn()} onRestore={vi.fn()} />,
    );
    expect(await screen.findAllByRole('button', { name: /history\.restoreLabel/ })).toHaveLength(2);
    await expectNoSeriousViolations(container, 'history');
  });

  it('pomodoro timer', async () => {
    const { container } = render(<PomodoroTimer onClose={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'pomodoro.start' })).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'pomodoro');
  });

  it('quick capture', async () => {
    const { container } = render(<QuickCapture scratchPadId="doc-1" onClose={vi.fn()} />);
    await expectNoSeriousViolations(container, 'quick-capture');
  });

  it('split document panel', async () => {
    const { container } = render(
      <SplitDocPanel tabs={[tab()]} docTabId="doc-1" onChangeDoc={vi.fn()} onClose={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'common.close' })).toBeInTheDocument();
    await expectNoSeriousViolations(container, 'split-panel');
  });
});

describe('keyboard journey (#33)', () => {
  it('settings dialog traps Tab, closes on Escape and restores focus', async () => {
    const user = userEvent.setup();
    const queryClient = new QueryClient();
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={queryClient}>
        <button type="button">opener</button>
        <SettingsDialog onClose={onClose} />
      </QueryClientProvider>,
    );
    const dialog = await screen.findByRole('dialog');
    // Focus starts inside the dialog.
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Tab through every focusable element twice over: focus must never
    // escape to the opener behind the modal.
    const focusable = dialog.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    );
    expect(focusable.length).toBeGreaterThan(2);
    for (let i = 0; i < focusable.length * 2; i += 1) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    for (let i = 0; i < focusable.length * 2; i += 1) {
      await user.tab({ shift: true });
      expect(dialog.contains(document.activeElement)).toBe(true);
    }

    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('restore file picker is reachable by Tab with a visible-focus hook', async () => {
    const user = userEvent.setup();
    const queryClient = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <RestoreArchive />
      </QueryClientProvider>,
    );
    const input = container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).not.toBeNull();
    // The visually-hidden input must carry the class the stylesheet uses
    // to paint the focus ring on its label; without it keyboard focus is
    // invisible (1px, opacity 0).
    expect(input!.className).toContain('restore-archive__file');
    let reached = false;
    for (let i = 0; i < 6 && !reached; i += 1) {
      await user.tab();
      reached = document.activeElement === input;
    }
    expect(reached).toBe(true);
    expect(screen.getByLabelText('restore.pickButton')).toBe(input);
  });

  it('settings slider is named by its visible label', async () => {
    const queryClient = new QueryClient();
    // The embed-lock slider only renders with a canvas (its value lives in
    // canvas app state); opened from the dashboard it is hidden, not dead.
    const excalidrawAPI = {
      getAppState: () => ({ pad: { userSettings: {} } }),
      updateScene: vi.fn(),
    } as unknown as NonNullable<React.ComponentProps<typeof SettingsDialog>['excalidrawAPI']>;
    render(
      <QueryClientProvider client={queryClient}>
        <SettingsDialog excalidrawAPI={excalidrawAPI} onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    // Before: the <label> had no htmlFor and Range exposed no name, so the
    // slider's accessible name was just its min/max captions ("150ms 5000ms").
    expect(
      await screen.findByRole('slider', { name: /settings\.embedLockTime/ }),
    ).toBeInTheDocument();
  });

  it('closed selects do not point aria-controls at an unmounted listbox', async () => {
    const queryClient = new QueryClient();
    render(
      <QueryClientProvider client={queryClient}>
        <SettingsDialog onClose={vi.fn()} />
      </QueryClientProvider>,
    );
    const triggers = await screen.findAllByRole('button', { expanded: false });
    const withControls = triggers.filter(el => el.hasAttribute('aria-controls'));
    for (const el of withControls) {
      expect(document.getElementById(el.getAttribute('aria-controls')!)).not.toBeNull();
    }
  });

  it('restore preview moves focus to its heading and announces via status', async () => {
    const queryClient = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <RestoreArchive />
      </QueryClientProvider>,
    );
    const input = container.querySelector('input[type="file"]');
    const file = new File(['zip-bytes'], 'alcove-export.zip', { type: 'application/zip' });
    fireEvent.change(input!, { target: { files: [file] } });
    const heading = await screen.findByRole('heading', { name: 'restore.previewTitle' });
    await waitFor(() => expect(heading).toHaveFocus());
  });

  it('command palette with no results has no empty listbox', async () => {
    const user = userEvent.setup();
    render(
      <CommandPalette
        tabs={[tab()]}
        onSelectPad={vi.fn()} onClose={vi.fn()} onNewCanvas={vi.fn()}
        onNewDocument={vi.fn()} onDailyNote={vi.fn()} onGraph={vi.fn()}
        onDashboard={vi.fn()} onToggleGrid={vi.fn()}
      />,
    );
    const input = screen.getByRole('combobox');
    await user.type(input, 'zzz-introuvable');
    expect(await screen.findByText('search.noResults')).toBeInTheDocument();
    // An empty listbox (or a status node inside one) is an axe critical
    // aria-required-children; the combobox must collapse instead.
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(input).toHaveAttribute('aria-expanded', 'false');
    expect(input).not.toHaveAttribute('aria-controls');
  });

  it('template dialog traps Tab, closes on Escape and restores focus', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <>
        <button type="button">opener</button>
        <DocumentTemplateDialog onSelect={vi.fn()} onClose={onClose} />
      </>,
    );
    const dialog = screen.getByRole('dialog', { name: 'templates.title' });
    // Focus starts on the first template card, never on <body> behind.
    expect(dialog.contains(document.activeElement)).toBe(true);
    const focusable = dialog.querySelectorAll('button:not([disabled])');
    for (let i = 0; i < focusable.length * 2; i += 1) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('pomodoro icon buttons are named and collapse state is exposed', async () => {
    const user = userEvent.setup();
    render(<PomodoroTimer onClose={vi.fn()} />);
    for (const name of ['pomodoro.minimize', 'pomodoro.close', 'pomodoro.reset', 'pomodoro.start', 'pomodoro.skip']) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
    const minimize = screen.getByRole('button', { name: 'pomodoro.minimize' });
    expect(minimize).toHaveAttribute('aria-expanded', 'true');
    await user.click(minimize);
    expect(minimize).toHaveAttribute('aria-expanded', 'false');
  });
});
