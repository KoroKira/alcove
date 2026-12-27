import { afterEach, describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PadSidebar from './PadSidebar';
import { ConfirmProvider, ToastProvider } from './primitives';
import { SharingPolicy, type Tab } from '../hooks/usePadTabs';
import { fetchStats } from '../lib/reviewApi';

// The flashcards badge reads the server queue stats (fetchStats); keep it
// deterministic and offline in tests.
vi.mock('../lib/reviewApi', () => ({
  fetchStats: vi.fn(async () => ({
    total: 0, due: { today: 0, this_week: 0, next_week: 0 },
    answered: 0, correct: 0, streak: 0, activity: [],
  })),
  REVIEW_QUEUE_CHANGED_EVENT: 'alcove:review-queue-changed',
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }),
  Trans: ({ children }: { children?: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

// Smoke coverage: the sidebar is 700+ LOC of layout + interactions, and its
// primary jobs are (a) not crash when handed a plausible props shape, (b) list
// the user's pads, (c) route select/new/home clicks to the right handlers.
// These tests catch regressions in that surface without pinning the visual
// layout — hover-only actions are exercised in TabContextMenu tests instead.

function tab(overrides: Partial<Tab> = {}): Tab {
  return {
    id: 'pad-1',
    title: 'Ma note',
    ownerId: 'user-1',
    sharingPolicy: SharingPolicy.PRIVATE,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    padType: 'document',
    ...overrides,
  };
}

function baseProps(overrides: Partial<React.ComponentProps<typeof PadSidebar>> = {}) {
  return {
    tabs: [] as Tab[],
    selectedTabId: '',
    isAuthenticated: true,
    isCreatingPad: false,
    currentUserId: 'user-1',
    onSelectPad: vi.fn(),
    onNewNote: vi.fn(async () => null),
    onNewCanvas: vi.fn(async () => null),
    onDailyNote: vi.fn(),
    onGraph: vi.fn(),
    onTemplates: vi.fn(),
    onRename: vi.fn(),
    onDelete: vi.fn(),
    onLeaveSharedPad: vi.fn(),
    onUpdateSharingPolicy: vi.fn(),
    onUpdateTheme: vi.fn(),
    collapsed: false,
    onToggleCollapse: vi.fn(),
    ...overrides,
  };
}

describe('PadSidebar', () => {
  it('renders without crashing with an empty tab list', () => {
    render(<PadSidebar {...baseProps()} />);
    // Sidebar chrome present — the "new note" button always exists.
    // No specific tab entries rendered.
    expect(document.querySelector('.pad-sidebar')).toBeInTheDocument();
  });

  it('shows a labelled drawing button in the Files header (#344)', async () => {
    const onNewCanvas = vi.fn(async () => null);
    render(<PadSidebar {...baseProps({ onNewCanvas })} />);
    // Visible text, not icon-only: from an open document the drawing
    // entry point must read at a glance (5-second test).
    const btn = screen.getByRole('button', { name: 'sidebar.newCanvas' });
    expect(btn).toHaveTextContent('nav.drawShort');
    await userEvent.setup().click(btn);
    expect(onNewCanvas).toHaveBeenCalledTimes(1);
  });

  it('shows the server due count as the review badge, not a localStorage count', async () => {
    localStorage.setItem('alcove-quiz-fsrs', JSON.stringify({
      stale: { due: 0, stability: 1, difficulty: 5, reps: 1, lapses: 0, state: 'review', lastReview: 0 },
    }));
    vi.mocked(fetchStats).mockResolvedValueOnce({
      total: 4, due: { today: 4, this_week: 1, next_week: 0 },
      answered: 0, correct: 0, streak: 0, activity: [],
    });
    render(<PadSidebar {...baseProps({
      nav: {
        active: null,
        onHome: vi.fn(), onSearch: vi.fn(), onChat: vi.fn(), onGraph: vi.fn(),
        onReview: vi.fn(), onFavorites: vi.fn(), onAdd: vi.fn(), onTheme: vi.fn(),
      },
    })} />);
    // Server says 4 due; the stale local map would have said 1.
    expect(await screen.findByText('4')).toBeInTheDocument();
    expect(screen.queryByText('1')).not.toBeInTheDocument();
    localStorage.removeItem('alcove-quiz-fsrs');
  });

  it('renders each tab and calls onSelectPad on click', async () => {
    const onSelectPad = vi.fn();
    render(<PadSidebar {...baseProps({
      tabs: [
        tab({ id: 'pad-1', title: 'Note A' }),
        tab({ id: 'pad-2', title: 'Note B' }),
      ],
      onSelectPad,
    })} />);

    expect(screen.getByText('Note A')).toBeInTheDocument();
    expect(screen.getByText('Note B')).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByText('Note B'));
    expect(onSelectPad).toHaveBeenCalledWith('pad-2', expect.objectContaining({ id: 'pad-2' }));
  });

  it('lets keyboard users open a pad and its actions menu', async () => {
    const onSelectPad = vi.fn();
    render(<PadSidebar {...baseProps({
      tabs: [tab({ id: 'pad-1', title: 'Note A' }), tab({ id: 'pad-2', title: 'Note B' })],
      selectedTabId: 'pad-1',
      onSelectPad,
    })} />);
    const user = userEvent.setup();

    const row = screen.getByRole('button', { name: 'Note B' });
    expect(row).toHaveAttribute('tabindex', '0');
    expect(screen.getByRole('button', { name: 'Note A' })).toHaveAttribute('aria-current', 'true');
    expect(row).not.toHaveAttribute('aria-current');

    row.focus();
    await user.keyboard('{Enter}');
    expect(onSelectPad).toHaveBeenLastCalledWith('pad-2', expect.objectContaining({ id: 'pad-2' }));
    onSelectPad.mockClear();
    await user.keyboard(' ');
    expect(onSelectPad).toHaveBeenCalledWith('pad-2', expect.objectContaining({ id: 'pad-2' }));

    expect(document.querySelector('.context-menu')).toBeNull();
    fireEvent.keyDown(row, { key: 'ContextMenu' });
    expect(document.querySelector('.context-menu')).not.toBeNull();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    // Shift+F10 is the other standard way to open a context menu.
    fireEvent.keyDown(screen.getByRole('button', { name: 'Note A' }), { key: 'F10', shiftKey: true });
    expect(document.querySelector('.context-menu')).not.toBeNull();
  });

  it('marks the selected tab', () => {
    render(<PadSidebar {...baseProps({
      tabs: [
        tab({ id: 'pad-1', title: 'Note A' }),
        tab({ id: 'pad-2', title: 'Note B' }),
      ],
      selectedTabId: 'pad-2',
    })} />);

    // The active item carries an --active modifier class.
    const activeItem = document.querySelector('.pad-sidebar__item--active');
    expect(activeItem).not.toBeNull();
    expect(activeItem!.textContent).toContain('Note B');
  });

  it('respects the collapsed prop', () => {
    render(<PadSidebar {...baseProps({ collapsed: true })} />);
    // Collapsed sidebar hides text labels — a scratch pad title wouldn't render
    // as visible text. The sidebar itself is still in the DOM.
    const sidebar = document.querySelector('.pad-sidebar');
    expect(sidebar?.className).toMatch(/collapsed/);
  });

  it('labels folder creation controls and announces creation errors', async () => {
    const user = userEvent.setup();
    const onCreateFolder = vi.fn().mockRejectedValue(new Error('Dossier indisponible'));
    render(<PadSidebar {...baseProps({ onCreateFolder })} />);

    await user.click(screen.getByRole('button', { name: 'sidebar.newFolder' }));
    await user.type(screen.getByRole('textbox', { name: 'sidebar.folderName' }), 'Projets');
    await user.click(screen.getByRole('button', { name: 'sidebar.createFolderAction' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Dossier indisponible');
    await waitFor(() => expect(onCreateFolder).toHaveBeenCalledWith('Projets'));
  });

  it('groups scratch pads first', () => {
    render(<PadSidebar {...baseProps({
      tabs: [
        tab({ id: 'pad-1', title: 'Regular note' }),
        tab({ id: 'pad-2', title: 'Scratch', isScratch: true }),
      ],
    })} />);
    // Grab all rendered item titles in DOM order.
    const items = Array.from(document.querySelectorAll('.pad-sidebar__item'))
      .map(el => el.textContent?.trim())
      .filter(Boolean);
    const scratchIdx = items.findIndex(t => t?.includes('Scratch'));
    const regularIdx = items.findIndex(t => t?.includes('Regular note'));
    expect(scratchIdx).toBeGreaterThanOrEqual(0);
    expect(regularIdx).toBeGreaterThanOrEqual(0);
    expect(scratchIdx).toBeLessThan(regularIdx);
  });

  it('moves a multi-selection into a folder through the inline form', async () => {
    const onUpdateFolder = vi.fn();
    render(<PadSidebar {...baseProps({
      tabs: [tab({ id: 'pad-1', title: 'Note A' }), tab({ id: 'pad-2', title: 'Note B' })],
      onUpdateFolder,
    })} />);

    fireEvent.click(screen.getByText('Note A'), { ctrlKey: true });
    fireEvent.click(screen.getByText('Note B'), { ctrlKey: true });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkFolder' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'sidebar.folderDestination' }), {
      target: { value: 'Projects/Launch' },
    });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkApply' }));

    expect(onUpdateFolder).toHaveBeenNthCalledWith(1, { padId: 'pad-1', folder: 'Projects/Launch' });
    expect(onUpdateFolder).toHaveBeenNthCalledWith(2, { padId: 'pad-2', folder: 'Projects/Launch' });
    expect(screen.queryByRole('group', { name: 'sidebar.bulkFolder' })).not.toBeInTheDocument();
  });

  it('moves one pad from its context menu through the inline form', async () => {
    const onUpdateFolder = vi.fn();
    render(<PadSidebar {...baseProps({
      tabs: [tab({ id: 'pad-1', title: 'Note A' })],
      onUpdateFolder,
    })} />);

    fireEvent.contextMenu(screen.getByText('Note A'), { clientX: 40, clientY: 80 });
    await userEvent.setup().click(screen.getByRole('menuitem', { name: 'contextMenu.moveToFolder' }));
    fireEvent.change(screen.getByLabelText('sidebar.folderDestination'), {
      target: { value: 'Projects' },
    });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkApply' }));

    expect(onUpdateFolder).toHaveBeenCalledWith({ padId: 'pad-1', folder: 'Projects' });
  });

  it('adds comma-separated tags to every selected pad through the inline form', async () => {
    const onUpdateTags = vi.fn();
    render(<PadSidebar {...baseProps({
      tabs: [
        tab({ id: 'pad-1', title: 'Note A', tags: ['existing'] }),
        tab({ id: 'pad-2', title: 'Note B' }),
      ],
      onUpdateTags,
    })} />);

    fireEvent.click(screen.getByText('Note A'), { ctrlKey: true });
    fireEvent.click(screen.getByText('Note B'), { ctrlKey: true });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkTag' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'sidebar.bulkTagPrompt' }), {
      target: { value: 'daily, planning' },
    });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkApply' }));

    expect(onUpdateTags).toHaveBeenNthCalledWith(1, { padId: 'pad-1', tags: ['existing', 'daily', 'planning'] });
    expect(onUpdateTags).toHaveBeenNthCalledWith(2, { padId: 'pad-2', tags: ['daily', 'planning'] });
    expect(screen.queryByRole('group', { name: 'sidebar.bulkTag' })).not.toBeInTheDocument();
  });

  it('keeps the selection when a bulk editor is cancelled and can explicitly ungroup pads', async () => {
    const onUpdateFolder = vi.fn();
    render(<PadSidebar {...baseProps({
      tabs: [tab({ id: 'pad-1', title: 'Note A', folder: 'Projects' })],
      onUpdateFolder,
    })} />);

    fireEvent.click(screen.getByText('Note A'), { ctrlKey: true });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkFolder' }));
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkCancel' }));
    expect(document.querySelector('.pad-sidebar__item--multiselected')).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkFolder' }));
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.folderRemove' }));
    expect(onUpdateFolder).toHaveBeenCalledWith({ padId: 'pad-1', folder: null });
    expect(document.querySelector('.pad-sidebar__item--multiselected')).not.toBeInTheDocument();
  });

  it('confirms bulk delete through a Dialog, not window.confirm', async () => {
    const onDelete = vi.fn();
    const confirmSpy = vi.spyOn(window, 'confirm');
    render(<PadSidebar {...baseProps({
      tabs: [tab({ id: 'pad-1', title: 'Note A' })],
      onDelete,
    })} />);
    fireEvent.click(screen.getByText('Note A'), { ctrlKey: true });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkDelete' }));
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(onDelete).not.toHaveBeenCalled();
    const buttons = screen.getAllByRole('button', { name: 'sidebar.bulkDelete' });
    await userEvent.setup().click(buttons[buttons.length - 1]!);
    expect(onDelete).toHaveBeenCalledWith('pad-1');
  });
});

describe('PadSidebar global navigation (issue #23)', () => {
  function navProps() {
    return {
      active: 'home' as const,
      onHome: vi.fn(), onSearch: vi.fn(), onChat: vi.fn(), onGraph: vi.fn(),
      onReview: vi.fn(), onFavorites: vi.fn(), onTrash: vi.fn(),
      onAdd: vi.fn(), onTheme: vi.fn(),
    };
  }

  it('renders labelled destinations in the single column and routes clicks', async () => {
    const nav = navProps();
    render(<PadSidebar {...baseProps({ nav })} />);
    expect(screen.getByRole('navigation', { name: 'nav.main' })).toBeInTheDocument();
    const home = screen.getByRole('button', { name: /nav\.home/ });
    expect(home).toHaveAttribute('aria-current', 'page');
    await userEvent.click(screen.getByRole('button', { name: /nav\.graph/ }));
    expect(nav.onGraph).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: 'nav.add' }));
    expect(nav.onAdd).toHaveBeenCalledTimes(1);
    // No second rail column exists anymore.
    expect(document.querySelector('.app-rail')).toBeNull();
  });

  it('collapsed state is an icon rail keeping every destination', async () => {
    const nav = navProps();
    render(<PadSidebar {...baseProps({ nav, collapsed: true })} />);
    expect(document.querySelector('.pad-sidebar--collapsed')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /nav\.assistant/ }));
    expect(nav.onChat).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: /nav\.appearance/ }));
    expect(nav.onTheme).toHaveBeenCalledTimes(1);
  });
});

describe('PadSidebar tags and discreet language access (anti-slop)', () => {
  it('shows a pad count on each tag chip and marks the active filter pressed', async () => {
    const user = userEvent.setup();
    render(<PadSidebar {...baseProps({
      tabs: [
        tab({ id: 'pad-1', title: 'Note A', tags: ['recherche', 'admin'] }),
        tab({ id: 'pad-2', title: 'Note B', tags: ['recherche'] }),
      ],
    })} />);
    const chip = screen.getByRole('button', { name: /#recherche\s*2/ });
    expect(chip).toHaveAttribute('aria-pressed', 'false');
    await user.click(chip);
    expect(chip).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /#admin\s*1/ })).toBeInTheDocument();
  });

  it('keeps flags out of the sidebar and offers language from the tools menu', async () => {
    const user = userEvent.setup();
    render(<PadSidebar {...baseProps()} />);
    expect(document.querySelector('.pad-sidebar__lang-flag')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Français' })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'sidebar.tools' }));
    const language = screen.getByRole('menuitem', { name: /settings\.language.*FR/ });
    expect(language).toHaveAttribute('aria-expanded', 'false');
    await user.click(language);

    expect(screen.getByRole('menuitemradio', { name: /Français.*FR/ }))
      .toHaveAttribute('aria-checked', 'true');
    const chinese = screen.getByRole('menuitemradio', { name: /中文.*ZH/ });
    expect(chinese).toHaveAttribute('aria-checked', 'false');
    await user.click(chinese);
    expect(localStorage.getItem('pad-ws-lang')).toBe('zh-CN');
  });
});

// Screen-reader journey (issue #33): labelled complementary landmark,
// files heading, and a filter field with a real label (not placeholder-only).
describe("PadSidebar accessibility", () => {
  it("labels the complementary landmark, the files heading and the filter", () => {
    render(<PadSidebar {...baseProps()} />);
    expect(screen.getByRole("complementary", { name: "sidebar.files" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: /SIDEBAR\.FILES/i })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "sidebar.filter" })).toBeInTheDocument();
  });
});

describe('PadSidebar account / settings / export discoverability', () => {
  function navWithAccount() {
    return {
      active: null,
      onHome: vi.fn(), onSearch: vi.fn(), onChat: vi.fn(), onGraph: vi.fn(),
      onReview: vi.fn(), onFavorites: vi.fn(), onTrash: vi.fn(),
      onAccount: vi.fn(), onSettings: vi.fn(), onExportZip: vi.fn(),
      onAdd: vi.fn(), onTheme: vi.fn(),
    };
  }

  it('shows labelled account/settings at the foot of the expanded column', async () => {
    const nav = navWithAccount();
    render(<PadSidebar {...baseProps({ nav })} />);
    await userEvent.click(screen.getByRole('button', { name: 'mainMenu.account' }));
    expect(nav.onAccount).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: 'mainMenu.settings' }));
    expect(nav.onSettings).toHaveBeenCalledTimes(1);
  });

  it('offers the full ZIP export in the tools menu', async () => {
    const nav = navWithAccount();
    render(<PadSidebar {...baseProps({ nav })} />);
    await userEvent.click(screen.getByRole('button', { name: 'sidebar.tools' }));
    await userEvent.click(screen.getByRole('menuitem', { name: /mainMenu\.exportAllZip/ }));
    expect(nav.onExportZip).toHaveBeenCalledTimes(1);
  });

  it('keeps account/settings in the collapsed icon rail', async () => {
    const nav = navWithAccount();
    render(<PadSidebar {...baseProps({ nav, collapsed: true })} />);
    await userEvent.click(screen.getByRole('button', { name: 'mainMenu.account' }));
    expect(nav.onAccount).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: 'mainMenu.settings' }));
    expect(nav.onSettings).toHaveBeenCalledTimes(1);
  });

  it('hides them when App wires no handler (signed out / demo)', async () => {
    const nav = {
      active: null,
      onHome: vi.fn(), onSearch: vi.fn(), onChat: vi.fn(), onGraph: vi.fn(),
      onReview: vi.fn(), onFavorites: vi.fn(), onAdd: vi.fn(), onTheme: vi.fn(),
    };
    render(<PadSidebar {...baseProps({ nav })} />);
    expect(screen.queryByRole('button', { name: 'mainMenu.account' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'mainMenu.settings' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'sidebar.tools' }));
    expect(screen.queryByRole('menuitem', { name: /mainMenu\.exportAllZip/ })).not.toBeInTheDocument();
  });
});

describe('PadSidebar honest bulk delete', () => {
  async function selectTwoAndConfirm(onDeleteBulk: (ids: string[]) => Promise<{ deletedIds: string[]; failures: { padId: string; reason: string }[] }>) {
    render(
      <ToastProvider>
        <PadSidebar {...baseProps({
          tabs: [tab({ id: 'pad-1', title: 'Note A' }), tab({ id: 'pad-2', title: 'Note B' })],
          onDeleteBulk,
        })} />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText('Note A'), { ctrlKey: true });
    fireEvent.click(screen.getByText('Note B'), { ctrlKey: true });
    await userEvent.setup().click(screen.getByRole('button', { name: 'sidebar.bulkDelete' }));
    const buttons = screen.getAllByRole('button', { name: 'sidebar.bulkDelete' });
    await userEvent.setup().click(buttons[buttons.length - 1]!);
  }

  it('claims no success before the deletions resolve, then reports a partial failure and keeps the failed pad selected', async () => {
    let resolveBulk!: (v: { deletedIds: string[]; failures: { padId: string; reason: string }[] }) => void;
    const onDeleteBulk = vi.fn(() => new Promise<{ deletedIds: string[]; failures: { padId: string; reason: string }[] }>(res => { resolveBulk = res; }));
    await selectTwoAndConfirm(onDeleteBulk);

    expect(onDeleteBulk).toHaveBeenCalledWith(['pad-1', 'pad-2']);
    // Nothing announced while the server has not answered yet.
    expect(document.querySelector('.ap-toast')).toBeNull();

    resolveBulk({ deletedIds: ['pad-1'], failures: [{ padId: 'pad-2', reason: 'Pad verrouillé' }] });
    await waitFor(() => expect(screen.getByText(/sidebar\.bulkDeletePartial/)).toBeInTheDocument());
    expect(screen.queryByText(/sidebar\.bulkDeleted/)).not.toBeInTheDocument();
    // The failed pad stays multi-selected so it can be retried.
    await waitFor(() => expect(document.querySelectorAll('.pad-sidebar__item--multiselected')).toHaveLength(1));
  });

  it('announces success only after every deletion succeeded', async () => {
    const onDeleteBulk = vi.fn(async (ids: string[]) => ({ deletedIds: ids, failures: [] }));
    await selectTwoAndConfirm(onDeleteBulk);
    await waitFor(() => expect(screen.getByText(/sidebar\.bulkDeleted/)).toBeInTheDocument());
    expect(document.querySelector('.pad-sidebar__item--multiselected')).not.toBeInTheDocument();
  });

  it('announces total failure as an error, never as success', async () => {
    const onDeleteBulk = vi.fn(async (ids: string[]) => ({
      deletedIds: [],
      failures: ids.map(padId => ({ padId, reason: 'HTTP 500' })),
    }));
    await selectTwoAndConfirm(onDeleteBulk);
    await waitFor(() => expect(screen.getByText(/sidebar\.bulkDeleteFailed/)).toBeInTheDocument());
    expect(screen.queryByText(/sidebar\.bulkDeleted/)).not.toBeInTheDocument();
    await waitFor(() => expect(document.querySelectorAll('.pad-sidebar__item--multiselected')).toHaveLength(2));
  });
});

describe('PadSidebar folder rename/delete', () => {
  function renderSidebar(overrides: Partial<React.ComponentProps<typeof PadSidebar>> = {}) {
    return render(
      <ToastProvider>
        <ConfirmProvider>
          <PadSidebar {...baseProps(overrides)} />
        </ConfirmProvider>
      </ToastProvider>,
    );
  }

  it('offers the next explicit folder page', () => {
    const loadMoreFolders = vi.fn();
    renderSidebar({ folders: ['A'], folderPage: { foldersTotal: 3, foldersCursor: 'abc',
      foldersLoading: false, foldersFailed: false, loadMoreFolders } });
    fireEvent.click(screen.getByText('dashboard.showMore'));
    expect(loadMoreFolders).toHaveBeenCalledOnce();
  });

  it('renames an own folder inline', async () => {
    const onRenameFolder = vi.fn(async () => ({}));
    renderSidebar({
      tabs: [tab({ folder: 'Maker' })],
      folders: ['Maker'],
      onRenameFolder,
      onDeleteFolder: vi.fn(async () => ({ pads_moved_to_root: 1 })),
    });
    fireEvent.click(screen.getByRole('button', { name: 'sidebar.renameFolder' }));
    const input = screen.getByLabelText('sidebar.folderName');
    fireEvent.change(input, { target: { value: 'Atelier' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(onRenameFolder).toHaveBeenCalledWith('Maker', 'Atelier'));
  });

  it('deletes an own folder only after confirmation', async () => {
    const onDeleteFolder = vi.fn(async () => ({ pads_moved_to_root: 1 }));
    renderSidebar({
      tabs: [tab({ folder: 'Maker' })],
      folders: ['Maker'],
      onRenameFolder: vi.fn(async () => ({})),
      onDeleteFolder,
    });
    fireEvent.click(screen.getByRole('button', { name: 'sidebar.deleteFolderNamed' }));
    fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
    expect(onDeleteFolder).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'sidebar.deleteFolderNamed' }));
    fireEvent.click(await screen.findByRole('button', { name: 'sidebar.deleteFolder' }));
    await waitFor(() => expect(onDeleteFolder).toHaveBeenCalledWith('Maker'));
  });

  it('offers no rename/delete for a folder that only holds shared pads', () => {
    renderSidebar({
      tabs: [tab({ folder: 'Partagé', ownerId: 'user-2' })],
      folders: [],
      onRenameFolder: vi.fn(async () => ({})),
      onDeleteFolder: vi.fn(async () => ({ pads_moved_to_root: 0 })),
    });
    expect(screen.queryByRole('button', { name: 'sidebar.renameFolder' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'sidebar.deleteFolderNamed' })).toBeNull();
    // Sharing management stays available for that folder.
    expect(screen.getByRole('button', { name: 'sidebar.shareFolder' })).toBeInTheDocument();
  });

  it('carries a text label in the folder share button (shown on phones by CSS)', () => {
    renderSidebar({ tabs: [tab({ folder: 'Maker' })], folders: ['Maker'] });
    const share = screen.getByRole('button', { name: 'sidebar.shareFolder' });
    // Accessible name unchanged; the visible label is the share word.
    const label = share.querySelector('.pad-sidebar__folder-share-label');
    expect(label).toHaveTextContent('workspaces.settings.shareShort');
    expect(share).toHaveClass('pad-sidebar__folder-share');
  });
});

describe('PadSidebar create in folder (#346)', () => {
  function renderSidebar(overrides: Partial<React.ComponentProps<typeof PadSidebar>> = {}) {
    return render(
      <ToastProvider>
        <ConfirmProvider>
          <PadSidebar {...baseProps(overrides)} />
        </ConfirmProvider>
      </ToastProvider>,
    );
  }

  afterEach(() => localStorage.removeItem('alcove-workspace-scope'));

  it('creates a drawing page and a document in the folder home workspace', async () => {
    const onNewCanvasInFolder = vi.fn(async () => null);
    const onNewDocumentInFolder = vi.fn(async () => null);
    renderSidebar({
      tabs: [tab({ folder: 'Maker', workspaceId: 'ws-home' })],
      folders: ['Maker'],
      onNewCanvasInFolder,
      onNewDocumentInFolder,
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'sidebar.createInFolder' }));
    await user.click(screen.getByRole('menuitem', { name: /sidebar\.newDrawingHere/ }));
    expect(onNewCanvasInFolder).toHaveBeenCalledWith('Maker', 'ws-home');

    await user.click(screen.getByRole('button', { name: 'sidebar.createInFolder' }));
    await user.click(screen.getByRole('menuitem', { name: /sidebar\.newDocumentHere/ }));
    expect(onNewDocumentInFolder).toHaveBeenCalledWith('Maker', 'ws-home');
  });

  it('opens the same menu on folder right-click', async () => {
    const onNewCanvasInFolder = vi.fn(async () => null);
    renderSidebar({
      tabs: [tab({ folder: 'Maker', workspaceId: 'ws-home' })],
      folders: ['Maker'],
      onNewCanvasInFolder,
      onNewDocumentInFolder: vi.fn(async () => null),
    });
    fireEvent.contextMenu(document.querySelector('.pad-sidebar__folder-header') as Element);
    expect(screen.getByRole('menuitem', { name: /sidebar\.newDrawingHere/ })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /sidebar\.newDocumentHere/ })).toBeInTheDocument();
  });

  it('uses the active workspace filter as the folder home', async () => {
    localStorage.setItem('alcove-workspace-scope', 'ws-filter');
    const onNewCanvasInFolder = vi.fn(async () => null);
    renderSidebar({
      tabs: [tab({ folder: 'Maker', workspaceId: 'ws-other' })],
      folders: ['Maker'],
      onNewCanvasInFolder,
      onNewDocumentInFolder: vi.fn(async () => null),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'sidebar.createInFolder' }));
    await user.click(screen.getByRole('menuitem', { name: /sidebar\.newDrawingHere/ }));
    expect(onNewCanvasInFolder).toHaveBeenCalledWith('Maker', 'ws-filter');
  });

  it('refuses explicitly when the folder spans several workspaces in Tous', async () => {
    const onNewCanvasInFolder = vi.fn(async () => null);
    renderSidebar({
      tabs: [
        tab({ id: 'pad-1', folder: 'Maker', workspaceId: 'ws-1' }),
        tab({ id: 'pad-2', title: 'Autre', folder: 'Maker', workspaceId: 'ws-2' }),
      ],
      folders: ['Maker'],
      onNewCanvasInFolder,
      onNewDocumentInFolder: vi.fn(async () => null),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'sidebar.createInFolder' }));
    await user.click(screen.getByRole('menuitem', { name: /sidebar\.newDrawingHere/ }));
    expect(onNewCanvasInFolder).not.toHaveBeenCalled();
    expect(await screen.findByText(/sidebar\.folderMultiWorkspace/)).toBeInTheDocument();
  });

  it('offers no creation in a folder that only holds shared pads', () => {
    renderSidebar({
      tabs: [tab({ folder: 'Partagé', ownerId: 'user-2', workspaceId: 'ws-2' })],
      folders: [],
      onNewCanvasInFolder: vi.fn(async () => null),
      onNewDocumentInFolder: vi.fn(async () => null),
    });
    expect(screen.queryByRole('button', { name: 'sidebar.createInFolder' })).toBeNull();
  });
});
