import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import DatabasePad, { type DatabaseData } from './DatabasePad';
import { ConfirmProvider } from '../ui/primitives';

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async () => ({ ok: true, json: async () => ({}) })),
}));

const data: DatabaseData = {
  columns: [
    { id: 'c-nom', name: 'Nom' },
    { id: 'c-statut', name: 'Statut' },
  ],
  rows: [
    { id: 'r1', cells: { 'c-nom': 'Alpha', 'c-statut': 'En cours' } },
    { id: 'r2', cells: { 'c-nom': 'Beta', 'c-statut': 'Termine' } },
    { id: 'r3', cells: { 'c-nom': 'Gamma', 'c-statut': 'A lancer' } },
  ],
};

function renderPad() {
  const onDataChange = vi.fn();
  render(
    <ConfirmProvider>
      <DatabasePad padId="db-keyboard" data={data} onDataChange={onDataChange} />
    </ConfirmProvider>,
  );
  return onDataChange;
}

const cell = (value: string) => screen.getByDisplayValue(value) as HTMLInputElement;

describe('DatabasePad keyboard grid navigation (#33)', () => {
  it('ArrowDown/ArrowUp and Enter move between rows in the same column', async () => {
    const user = userEvent.setup();
    renderPad();
    cell('Alpha').focus();
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(cell('Beta'));
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(cell('Gamma'));
    await user.keyboard('{ArrowUp}');
    expect(document.activeElement).toBe(cell('Beta'));
    await user.keyboard('{Enter}');
    expect(document.activeElement).toBe(cell('Gamma'));
    // Enter on the last row stays put (no surprise row creation).
    await user.keyboard('{Enter}');
    expect(document.activeElement).toBe(cell('Gamma'));
    await user.keyboard('{Shift>}{Enter}{/Shift}');
    expect(document.activeElement).toBe(cell('Beta'));
  });

  it('ArrowUp from the first row reaches the column header, ArrowDown returns', async () => {
    const user = userEvent.setup();
    renderPad();
    cell('Alpha').focus();
    await user.keyboard('{ArrowUp}');
    expect(document.activeElement).toBe(cell('Nom'));
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(cell('Alpha'));
  });

  it('ArrowRight/Left only leave the cell at the text edge (cursor editing preserved)', async () => {
    const user = userEvent.setup();
    renderPad();
    const alpha = cell('Alpha');
    alpha.focus();
    alpha.setSelectionRange(2, 2);
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(alpha);
    expect(alpha.selectionStart).toBe(3);
    alpha.setSelectionRange(5, 5);
    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(cell('En cours'));
    expect((document.activeElement as HTMLInputElement).selectionStart).toBe(0);
    await user.keyboard('{ArrowLeft}');
    expect(document.activeElement).toBe(alpha);
    expect(alpha.selectionStart).toBe(5);
  });

  it('Escape cancels the edit in progress, second Escape blurs', async () => {
    const user = userEvent.setup();
    const onDataChange = renderPad();
    const alpha = cell('Alpha');
    await user.click(alpha);
    await user.keyboard('{End}X');
    expect(cell('AlphaX')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(cell('Alpha')).toBeInTheDocument();
    expect(document.activeElement).toBe(cell('Alpha'));
    const last = onDataChange.mock.calls.at(-1)![0] as DatabaseData;
    expect(last.rows[0]!.cells['c-nom']).toBe('Alpha');
    await user.keyboard('{Escape}');
    expect(document.activeElement).not.toBe(cell('Alpha'));
  });

  it('Ctrl+Home / Ctrl+End jump to first / last cell', async () => {
    const user = userEvent.setup();
    renderPad();
    cell('Beta').focus();
    await user.keyboard('{Control>}{End}{/Control}');
    expect(document.activeElement).toBe(cell('A lancer'));
    await user.keyboard('{Control>}{Home}{/Control}');
    expect(document.activeElement).toBe(cell('Alpha'));
  });
});
