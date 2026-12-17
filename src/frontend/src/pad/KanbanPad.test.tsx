import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import KanbanPad, { type KanbanData } from './KanbanPad';

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async () => ({ ok: true, json: async () => ({}) })),
}));

// Accessible names rely on the global setup mock's interpolating t()
// (`key:value:...`); a per-file mock here would not apply when another
// suite imported KanbanPad first under `isolate: false`.

const data: KanbanData = {
  columns: [
    { id: 'todo', title: 'À faire', cards: [{ id: 'c1', title: 'Relire le plan' }] },
    { id: 'done', title: 'Terminé', cards: [] },
  ],
  fieldSchema: [],
  cardTemplates: [],
};

// Screen-reader journey (issue #33): columns are labelled regions,
// renaming is keyboard-operable, and a card move is announced.
describe('KanbanPad accessibility', () => {
  it('labels each column as a region with its card count', () => {
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    expect(screen.getByRole('region', { name: 'kanban.columnLabel:À faire:1' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'kanban.columnLabel:Terminé:0' })).toBeInTheDocument();
  });

  it('renames a column from a real button (not double-click only)', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.renameColumn:À faire' }));
    expect(screen.getByRole('textbox', { name: 'kanban.columnName:À faire' })).toHaveFocus();
  });

  it('returns focus to the card button when the card dialog closes (Escape)', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    const cardButton = screen.getByRole('button', { name: 'kanban.editCard:Relire le plan' });
    await user.click(cardButton);
    expect(screen.getByRole('textbox', { name: 'kanban.cardTitle' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(cardButton).toHaveFocus();
  });

  it('keeps focus on the card after a keyboard column move and close', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    const cardButton = screen.getByRole('button', { name: 'kanban.editCard:Relire le plan' });
    await user.click(cardButton);
    await user.selectOptions(screen.getByLabelText('kanban.column'), 'done');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // The move re-creates the card button in the target column: re-query it.
    expect(screen.getByRole('button', { name: 'kanban.editCard:Relire le plan' })).toHaveFocus();
  });

  it('announces a card move made from the card dialog', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.editCard:Relire le plan' }));
    const select = screen.getByLabelText('kanban.column');
    await user.selectOptions(select, 'done');
    expect(screen.getByRole('status')).toHaveTextContent('kanban.cardMoved:Relire le plan:Terminé');
  });
});

// Touch move (issue #117): HTML5 drag-and-drop never fires from a finger,
// so each card carries a "move to…" menu (shown on coarse pointers /
// narrow viewports via CSS; jsdom has no media queries, so the DOM
// contract is what is asserted here). Desktop drag must keep working.
describe('KanbanPad touch move menu', () => {
  it('moves a card to another column from the card menu and announces it', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.moveCard:Relire le plan' }));
    // Current column is not offered as a target.
    expect(screen.queryByRole('button', { name: 'kanban.moveToColumn:À faire' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'kanban.moveToColumn:Terminé' }));
    const done = screen.getByRole('region', { name: 'kanban.columnLabel:Terminé:1' });
    expect(within(done).getByRole('button', { name: 'kanban.editCard:Relire le plan' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('kanban.cardMoved:Relire le plan:Terminé');
    // Focus follows the moved card instead of dropping to <body>.
    await waitFor(() => expect(within(done).getByRole('button', { name: 'kanban.editCard:Relire le plan' })).toHaveFocus());
  });

  it('closes the move menu with Escape and returns focus to its button', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    const moveButton = screen.getByRole('button', { name: 'kanban.moveCard:Relire le plan' });
    await user.click(moveButton);
    expect(moveButton).toHaveAttribute('aria-expanded', 'true');
    screen.getByRole('button', { name: 'kanban.moveToColumn:Terminé' }).focus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('button', { name: 'kanban.moveToColumn:Terminé' })).not.toBeInTheDocument();
    expect(moveButton).toHaveFocus();
  });

  it('keeps desktop HTML5 drag-and-drop working (non-regression)', () => {
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    const card = screen.getByRole('group', { name: 'kanban.cardLabel:Relire le plan' });
    expect(card).toHaveAttribute('draggable', 'true');
    fireEvent.dragStart(card);
    fireEvent.drop(screen.getByRole('region', { name: 'kanban.columnLabel:Terminé:0' }));
    const done = screen.getByRole('region', { name: 'kanban.columnLabel:Terminé:1' });
    expect(within(done).getByRole('button', { name: 'kanban.editCard:Relire le plan' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('kanban.cardMoved:Relire le plan:Terminé');
  });
});
