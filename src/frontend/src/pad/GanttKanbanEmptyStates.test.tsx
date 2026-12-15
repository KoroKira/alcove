import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import GanttPad from './GanttPad';
import KanbanPad from './KanbanPad';

// Anti-slop lot D: matte violet Gantt palette + guided empty states.
// i18n is mocked globally (setup.ts) so assertions match on keys.

const LEGACY_PASTEL = ['#89b4fa', '#cba6f7', '#a6e3a1', '#f9e2af', '#fab387', '#f38ba8', '#89dceb'];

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
  it('gantt with no task offers add-task and add-milestone actions', () => {
    
    render(<GanttPad padId="gantt-empty" data={{ tasks: [] }} onDataChange={vi.fn()} />);
    expect(screen.getByText('gantt.emptyTitle')).toBeInTheDocument();
    expect(screen.getByText('gantt.emptyDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /gantt\.addMilestone/ }));
    // The milestone lands in state immediately (save/onDataChange is debounced).
    expect(screen.queryByText('gantt.emptyTitle')).not.toBeInTheDocument();
    expect(screen.getAllByText('gantt.defaultMilestoneName').length).toBeGreaterThan(0);
  });

  it('kanban board with no column offers to create the first one', () => {
    
    render(<KanbanPad padId="kanban-empty" data={{ columns: [] }} onDataChange={vi.fn()} />);
    expect(screen.getByText('kanban.emptyBoardTitle')).toBeInTheDocument();
    expect(screen.getByText('kanban.emptyBoardDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /kanban\.addColumn/ }));
    expect(screen.queryByText('kanban.emptyBoardTitle')).not.toBeInTheDocument();
    expect(screen.getByText('kanban.noCards')).toBeInTheDocument();
  });

  it('empty kanban column explains and offers to add a card', () => {
    
    render(
      <KanbanPad
        padId="kanban-col-empty"
        data={{ columns: [{ id: 'c1', title: 'Todo', cards: [] }] }}
        onDataChange={vi.fn()}
      />,
    );
    expect(screen.getByText('kanban.noCards')).toBeInTheDocument();
    expect(screen.getByText('kanban.emptyColumnDescription')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /kanban\.addCard/ }));
    expect(screen.queryByText('kanban.noCards')).not.toBeInTheDocument();
  });
});
