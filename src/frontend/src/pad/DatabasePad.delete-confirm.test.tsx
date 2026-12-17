import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import DatabasePad, { type DatabaseData } from './DatabasePad';
import { ConfirmProvider } from '../ui/primitives';

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async () => ({ ok: true, json: async () => ({}) })),
}));

// Accessible names rely on the global setup mock's interpolating t()
// (`key:value:...`), like KanbanPad.test.tsx.

const data: DatabaseData = {
  columns: [
    { id: 'c-nom', name: 'Nom' },
    { id: 'c-statut', name: 'Statut' },
    { id: 'c-notes', name: 'Notes' },
  ],
  rows: [
    { id: 'r1', cells: { 'c-nom': 'Support capteur', 'c-statut': 'En cours', 'c-notes': 'PLA-CF' } },
    { id: 'r2', cells: { 'c-nom': 'Boîtier Pi', 'c-statut': 'Terminé', 'c-notes': 'PETG noir' } },
    { id: 'r3', cells: { 'c-nom': 'Prototype grille', 'c-statut': 'À lancer', 'c-notes': '' } },
  ],
};

function renderPad(padId: string, onDataChange = vi.fn(), padData: DatabaseData = data) {
  render(
    <ConfirmProvider>
      <DatabasePad padId={padId} data={padData} onDataChange={onDataChange} />
    </ConfirmProvider>,
  );
  return onDataChange;
}

describe('DatabasePad delete confirmation', () => {
  it('asks before deleting a column, naming it and counting its non-empty values; cancel changes nothing', async () => {
    const user = userEvent.setup();
    const onDataChange = renderPad('db-cancel-column');

    await user.click(screen.getAllByRole('button', { name: 'database.deleteColumn' })[2]!);

    const dialog = screen.getByRole('dialog', { name: 'database.deleteColumnTitle:Notes' });
    // Two of the three Notes cells are filled.
    expect(within(dialog).getByText('database.deleteColumnMessage:2')).toBeInTheDocument();
    expect(onDataChange).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole('button', { name: 'common.cancel' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByDisplayValue('Notes')).toBeInTheDocument();
    expect(screen.getByDisplayValue('PLA-CF')).toBeInTheDocument();
    expect(onDataChange).not.toHaveBeenCalled();
  });

  it('deletes the column only after confirmation, then offers an undo that restores its values', async () => {
    const user = userEvent.setup();
    const onDataChange = renderPad('db-confirm-column');

    await user.click(screen.getAllByRole('button', { name: 'database.deleteColumn' })[2]!);
    const dialog = screen.getByRole('dialog', { name: 'database.deleteColumnTitle:Notes' });
    await user.click(within(dialog).getByRole('button', { name: 'database.deleteColumn' }));

    expect(screen.queryByDisplayValue('Notes')).not.toBeInTheDocument();
    const afterDelete = onDataChange.mock.calls.at(-1)![0] as DatabaseData;
    expect(afterDelete.columns.map(c => c.name)).toEqual(['Nom', 'Statut']);
    expect(afterDelete.rows[0]!.cells).not.toHaveProperty('c-notes');

    expect(screen.getByText('database.columnDeleted:Notes')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'database.undoDelete' }));

    expect(screen.getByDisplayValue('Notes')).toBeInTheDocument();
    expect(screen.getByDisplayValue('PLA-CF')).toBeInTheDocument();
    const afterUndo = onDataChange.mock.calls.at(-1)![0] as DatabaseData;
    expect(afterUndo.columns.map(c => c.name)).toEqual(['Nom', 'Statut', 'Notes']);
    expect(afterUndo.rows[0]!.cells['c-notes']).toBe('PLA-CF');
  });

  it('asks before deleting a row, identifying it by its first cell; cancel changes nothing', async () => {
    const user = userEvent.setup();
    const onDataChange = renderPad('db-cancel-row');

    await user.click(screen.getAllByRole('button', { name: 'database.deleteRow' })[0]!);

    const dialog = screen.getByRole('dialog', { name: 'database.deleteRowTitle:Support capteur' });
    // All three cells of the row are filled.
    expect(within(dialog).getByText('database.deleteRowMessage:3')).toBeInTheDocument();
    expect(onDataChange).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole('button', { name: 'common.cancel' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByDisplayValue('Support capteur')).toBeInTheDocument();
    expect(onDataChange).not.toHaveBeenCalled();
  });

  it('deletes the row only after confirmation, then offers an undo that restores it', async () => {
    const user = userEvent.setup();
    const onDataChange = renderPad('db-confirm-row');

    await user.click(screen.getAllByRole('button', { name: 'database.deleteRow' })[0]!);
    const dialog = screen.getByRole('dialog', { name: 'database.deleteRowTitle:Support capteur' });
    await user.click(within(dialog).getByRole('button', { name: 'database.deleteRow' }));

    expect(screen.queryByDisplayValue('Support capteur')).not.toBeInTheDocument();
    const afterDelete = onDataChange.mock.calls.at(-1)![0] as DatabaseData;
    expect(afterDelete.rows.map(r => r.id)).toEqual(['r2', 'r3']);

    expect(screen.getByText('database.rowDeleted:Support capteur')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'database.undoDelete' }));

    expect(screen.getByDisplayValue('Support capteur')).toBeInTheDocument();
    const afterUndo = onDataChange.mock.calls.at(-1)![0] as DatabaseData;
    expect(afterUndo.rows.map(r => r.id)).toEqual(['r1', 'r2', 'r3']);
  });

  it('says so when the column is empty instead of counting values', async () => {
    const user = userEvent.setup();
    const emptyColumnData: DatabaseData = {
      columns: [
        { id: 'c-nom', name: 'Nom' },
        { id: 'c-vide', name: 'Vide' },
      ],
      rows: [{ id: 'r1', cells: { 'c-nom': 'Support capteur', 'c-vide': '' } }],
    };
    renderPad('db-empty-column', vi.fn(), emptyColumnData);

    await user.click(screen.getAllByRole('button', { name: 'database.deleteColumn' })[1]!);

    const dialog = screen.getByRole('dialog', { name: 'database.deleteColumnTitle:Vide' });
    expect(within(dialog).getByText('database.deleteColumnMessageEmpty')).toBeInTheDocument();
  });
});
