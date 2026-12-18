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

// Reorder within a column (issue #117, follow-up of the touch move
// menu): up/down actions swap neighbours in the cards array, the same
// order the drag-and-drop move persists.
describe('KanbanPad touch reorder', () => {
  const board: KanbanData = {
    columns: [
      {
        id: 'todo', title: 'À faire',
        cards: [
          { id: 'c1', title: 'Première' },
          { id: 'c2', title: 'Deuxième' },
          { id: 'c3', title: 'Troisième' },
        ],
      },
      { id: 'done', title: 'Terminé', cards: [] },
    ],
    fieldSchema: [],
    cardTemplates: [],
  };
  const orderIn = (title: string, count: number) =>
    within(screen.getByRole('region', { name: `kanban.columnLabel:${title}:${count}` }))
      .getAllByRole('button', { name: /^kanban\.editCard:/ })
      .map(b => b.getAttribute('aria-label'));

  it('moves a card up within its column, announces its rank and persists the new order', async () => {
    const user = userEvent.setup();
    const onDataChange = vi.fn();
    render(<KanbanPad padId="p1" data={board} onDataChange={onDataChange} />);
    await user.click(screen.getByRole('button', { name: 'kanban.moveCard:Deuxième' }));
    await user.click(screen.getByRole('button', { name: 'kanban.moveUp' }));
    expect(orderIn('À faire', 3)).toEqual([
      'kanban.editCard:Deuxième', 'kanban.editCard:Première', 'kanban.editCard:Troisième',
    ]);
    expect(screen.getByRole('status')).toHaveTextContent('kanban.cardReordered:Deuxième:1:3:À faire');
    // Menu stays open for repeated taps; now at the top, "up" is disabled
    // and focus falls back to the move button instead of <body>.
    expect(screen.getByRole('button', { name: 'kanban.moveUp' })).toBeDisabled();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'kanban.moveCard:Deuxième' })).toHaveFocus());
    // Persisted through the same save path as drag-and-drop.
    await waitFor(() => expect(onDataChange).toHaveBeenCalled(), { timeout: 3000 });
    const saved = onDataChange.mock.calls.at(-1)![0] as KanbanData;
    expect(saved.columns[0]!.cards.map(c => c.id)).toEqual(['c2', 'c1', 'c3']);
    expect(saved.columns[1]!.cards).toEqual([]);
  });

  it('moves a card down from the keyboard and disables down at the bottom', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={board} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.moveCard:Première' }));
    expect(screen.getByRole('button', { name: 'kanban.moveUp' })).toBeDisabled();
    screen.getByRole('button', { name: 'kanban.moveDown' }).focus();
    await user.keyboard('{Enter}');
    expect(orderIn('À faire', 3)).toEqual([
      'kanban.editCard:Deuxième', 'kanban.editCard:Première', 'kanban.editCard:Troisième',
    ]);
    expect(screen.getByRole('status')).toHaveTextContent('kanban.cardReordered:Première:2:3:À faire');
    expect(screen.getByRole('button', { name: 'kanban.moveDown' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'kanban.moveDown' }));
    expect(orderIn('À faire', 3).at(-1)).toBe('kanban.editCard:Première');
    expect(screen.getByRole('button', { name: 'kanban.moveDown' })).toBeDisabled();
  });

  it('offers reorder on a single-column board, but no menu for a lone card', async () => {
    const user = userEvent.setup();
    const single: KanbanData = {
      columns: [{ id: 'only', title: 'Unique', cards: board.columns[0]!.cards }],
      fieldSchema: [], cardTemplates: [],
    };
    const { unmount } = render(<KanbanPad padId="p1" data={single} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.moveCard:Troisième' }));
    expect(screen.getByRole('button', { name: 'kanban.moveUp' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /^kanban\.moveToColumn:/ })).not.toBeInTheDocument();
    unmount();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    // data: one card in "À faire" plus an empty column -> column move only.
    await user.click(screen.getByRole('button', { name: 'kanban.moveCard:Relire le plan' }));
    expect(screen.queryByRole('button', { name: 'kanban.moveUp' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'kanban.moveToColumn:Terminé' })).toBeInTheDocument();
  });
});

// Card creation (launch audit 2026-12-17): "Ajouter une carte" opened the
// editor prefilled with "Nouvelle carte" unselected, so typing prefixed
// the title and Enter added a line instead of validating.
describe('KanbanPad card creation', () => {
  it('selects the prefilled title so typing replaces it, and Enter validates', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.addCard' }));
    const title = screen.getByRole('textbox', { name: 'kanban.cardTitle' }) as HTMLTextAreaElement;
    expect(title).toHaveFocus();
    expect(title.value).toBe('kanban.newCard');
    expect(title.selectionStart).toBe(0);
    expect(title.selectionEnd).toBe(title.value.length);

    await user.keyboard('Préparer la démo');
    expect(title.value).toBe('Préparer la démo');
    await user.keyboard('{Enter}');

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'kanban.editCard:Préparer la démo' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /kanban\.newCard/ })).not.toBeInTheDocument();
  });

  it('keeps Shift+Enter as a newline in the title', async () => {
    const user = userEvent.setup();
    render(<KanbanPad padId="p1" data={data} onDataChange={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'kanban.editCard:Relire le plan' }));
    const title = screen.getByRole('textbox', { name: 'kanban.cardTitle' }) as HTMLTextAreaElement;
    // Existing cards are not select-all on open: no accidental overwrite.
    expect(title.selectionStart).toBe(title.selectionEnd);
    await user.keyboard('{End}{Shift>}{Enter}{/Shift}suite');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(title.value).toBe('Relire le plan\nsuite');
  });
});

// Card preview: priority was colour alone (border strip), the description
// and labels never showed on the board, and a desc-only card rendered an
// empty meta row. The board now shows the real content.
describe('KanbanPad card preview', () => {
  const rich: KanbanData = {
    columns: [{
      id: 'todo', title: 'À faire', cards: [
        { id: 'c1', title: 'Revue', priority: 'urgent', desc: '  Vérifier   les tolérances\ndu support. ', labels: ['Thales', ' '] },
        { id: 'c2', title: 'Simple', desc: 'Description seule' },
        { id: 'c3', title: 'Nue' },
      ],
    }],
    fieldSchema: [], cardTemplates: [],
  };

  it('shows priority as text, description preview and labels on the card', () => {
    const { container } = render(<KanbanPad padId="p1" data={rich} onDataChange={vi.fn()} />);
    expect(screen.getByText('kanban.priorityUrgent')).toBeInTheDocument();
    expect(screen.getByText('Vérifier les tolérances du support.')).toBeInTheDocument();
    expect(screen.getByText('Thales')).toBeInTheDocument();
    expect(container.querySelectorAll('.kanban__card-priority')).toHaveLength(1);
    expect(container.querySelectorAll('.kanban__card-label')).toHaveLength(1);
  });

  it('renders no empty meta row and no chip for a bare or desc-only card', () => {
    const { container } = render(<KanbanPad padId="p1" data={rich} onDataChange={vi.fn()} />);
    expect(screen.getByText('Description seule')).toBeInTheDocument();
    const metas = [...container.querySelectorAll('.kanban__card-meta')];
    expect(metas).toHaveLength(1);
    expect(metas.every(m => m.textContent?.trim())).toBe(true);
  });
});
