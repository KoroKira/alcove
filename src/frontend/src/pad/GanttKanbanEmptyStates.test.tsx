import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import GanttPad from './GanttPad';
import KanbanPad from './KanbanPad';

// Anti-slop lot D: matte violet Gantt palette + guided empty states.
// i18n is mocked globally (setup.ts) so assertions match on keys.

const LEGACY_PASTEL = ['#89b4fa', '#cba6f7', '#a6e3a1', '#f9e2af', '#fab387', '#f38ba8', '#89dceb'];

// Clicking an empty-state action schedules the pad save behind a 600 ms
// debounce (SAVE_DEBOUNCE in GanttPad/KanbanPad) and the timer is not
// cleared on unmount. Unstubbed and unflushed, those PUTs fire ~600 ms
// later inside whichever suite shares the worker next (isolate: false) --
// that is how they landed in useWorkspace.test.tsx's 5.5 s polling window
// and failed CI with 4 fetch calls instead of 1. Stub fetch here and make
// every clicking test await its own debounced save before returning.
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ updated_at: '2026-12-15T00:00:00Z' }),
  });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

const expectDebouncedSave = (padId: string) =>
  waitFor(
    () =>
      expect(fetchMock).toHaveBeenCalledWith(
        `/api/pad/${padId}/data`,
        expect.objectContaining({ method: 'PUT' }),
      ),
    { timeout: 3_000 },
  );

describe('Gantt palette', () => {
  it('renders legacy pastel task colors in the violet/neutral token scale', () => {
    const tasks = LEGACY_PASTEL.map((color, i) => ({
      id: `t${i}`, name: `Task ${i}`,
      start: '2026-12-15', end: '2026-12-22', progress: 50, color,
    }));
    const { container } = render(
      <GanttPad padId="gantt-palette" data={{ tasks }} onDataChange={vi.fn()} />,
    );
    const html = container.innerHTML.toLowerCase();
    for (const pastel of LEGACY_PASTEL) {
      expect(html).not.toContain(pastel);
    }
    expect(html).toContain('var(--ap-accent)');
    expect(html).toContain('var(--ap-accent2)');
  });

  it('defaults uncolored tasks to token colors, never hex', () => {
    const tasks = [0, 1, 2].map(i => ({
      id: `t${i}`, name: `Task ${i}`,
      start: '2026-12-15', end: '2026-12-22', progress: 10,
    }));
    const { container } = render(
      <GanttPad padId="gantt-defaults" data={{ tasks }} onDataChange={vi.fn()} />,
    );
    expect(container.innerHTML).toContain('var(--ap-');
    expect(container.innerHTML.toLowerCase()).not.toMatch(/#[0-9a-f]{6}/);
  });
});

describe('guided empty states', () => {
  it('gantt with no task offers add-task and add-milestone actions', async () => {
    
    render(<GanttPad padId="gantt-empty" data={{ tasks: [] }} onDataChange={vi.fn()} />);
    expect(screen.getByText('gantt.emptyTitle')).toBeInTheDocument();
    expect(screen.getByText('gantt.emptyDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /gantt\.addMilestone/ }));
    // The milestone lands in state immediately (save/onDataChange is debounced).
    expect(screen.queryByText('gantt.emptyTitle')).not.toBeInTheDocument();
    expect(screen.getAllByText('gantt.defaultMilestoneName').length).toBeGreaterThan(0);
    await expectDebouncedSave('gantt-empty');
  });

  it('kanban board with no column offers to create the first one', async () => {
    
    render(<KanbanPad padId="kanban-empty" data={{ columns: [] }} onDataChange={vi.fn()} />);
    expect(screen.getByText('kanban.emptyBoardTitle')).toBeInTheDocument();
    expect(screen.getByText('kanban.emptyBoardDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /kanban\.addColumn/ }));
    expect(screen.queryByText('kanban.emptyBoardTitle')).not.toBeInTheDocument();
    expect(screen.getByText('kanban.noCards')).toBeInTheDocument();
    await expectDebouncedSave('kanban-empty');
  });

  it('empty kanban column explains and offers to add a card', async () => {
    
    render(
      <KanbanPad
        padId="kanban-col-empty"
        data={{ columns: [{ id: 'c1', title: 'Todo', cards: [] }] }}
        onDataChange={vi.fn()}
      />,
    );
    expect(screen.getByText('kanban.noCards')).toBeInTheDocument();
    expect(screen.getByText('kanban.emptyColumnDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^kanban\.addCardToColumn:/ }));
    // Creation is an inline composer now: nothing exists until a title
    // is validated with Enter.
    const title = screen.getByRole('textbox', { name: 'kanban.cardTitle' });
    fireEvent.change(title, { target: { value: 'Première carte' } });
    fireEvent.keyDown(title, { key: 'Enter' });
    expect(screen.queryByText('kanban.noCards')).not.toBeInTheDocument();
    await expectDebouncedSave('kanban-col-empty');
  });
});

describe('kanban palette + empty column density (anti-slop lot 5)', () => {
  it('renders legacy pastel card colors in the violet/neutral token scale', () => {
    const { container } = render(
      <KanbanPad
        padId="kanban-palette"
        data={{
          columns: [{
            id: 'c1', title: 'Todo',
            cards: LEGACY_PASTEL.map((color, i) => ({ id: `k${i}`, title: `Card ${i}`, color })),
          }],
        }}
        onDataChange={vi.fn()}
      />,
    );
    const html = container.innerHTML.toLowerCase();
    for (const pastel of LEGACY_PASTEL) {
      expect(html).not.toContain(pastel);
    }
    expect(html).toContain('var(--ap-accent)');
    expect(html).toContain('var(--ap-accent2)');
  });

  it('empty column shows one add action, not a duplicated add row', () => {
    render(
      <KanbanPad
        padId="kanban-col-single-add"
        data={{ columns: [{ id: 'c1', title: 'Todo', cards: [] }] }}
        onDataChange={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: /^kanban\.addCardToColumn:/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^kanban\.add$/ })).not.toBeInTheDocument();
  });
});

describe('gantt out-of-period empty state (anti-slop lot 5)', () => {
  const iso = (offsetDays: number) => {
    const d = new Date();
    d.setDate(d.getDate() + offsetDays);
    return d.toISOString().slice(0, 10);
  };

  it('explains a blank chart when tasks exist outside the window and jumps to them', () => {
    render(
      <GanttPad
        padId="gantt-period"
        data={{ tasks: [{ id: 't1', name: 'Old phase', start: iso(-200), end: iso(-180), progress: 100 }] }}
        onDataChange={vi.fn()}
      />,
    );
    expect(screen.getByText('gantt.emptyPeriodTitle')).toBeInTheDocument();
    expect(screen.getByText('gantt.emptyPeriodDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /gantt\.emptyPeriodAction/ }));
    expect(screen.queryByText('gantt.emptyPeriodTitle')).not.toBeInTheDocument();
  });

  it('shows no period message when a task overlaps the window', () => {
    render(
      <GanttPad
        padId="gantt-period-visible"
        data={{ tasks: [{ id: 't1', name: 'Current', start: iso(-2), end: iso(10), progress: 10 }] }}
        onDataChange={vi.fn()}
      />,
    );
    expect(screen.queryByText('gantt.emptyPeriodTitle')).not.toBeInTheDocument();
    expect(screen.queryByText('gantt.emptyTitle')).not.toBeInTheDocument();
  });
});
