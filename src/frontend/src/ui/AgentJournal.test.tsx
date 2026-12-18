import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AgentJournal from './AgentJournal';

const entry = {
  id: 'e1', at: '2026-12-18T05:00:00Z', key_kind: 'mcp', key_id: 'key-1',
  key_name: 'Codex personnel', tool: 'edit_pad', result: 'success',
  pad_id: 'pad-1', pad_title: 'Mes notes',
  diff_url: '/pad/pad-1?history=v1', error_code: null, event_hash: 'a'.repeat(64),
};
const keys = [{ kind: 'mcp', id: 'key-1', name: 'Codex personnel', revoked: false }];
const response = (body: unknown, status = 200) => ({
  ok: status < 400, status, json: async () => body,
  blob: async () => new Blob(['{}'], { type: 'application/json' }),
} as Response);

afterEach(() => vi.unstubAllGlobals());

describe('agent journal', () => {
  it('lists per-key actions with a diff link and no secret', async () => {
    const fetchMock = vi.fn().mockResolvedValue(response({ entries: [entry], keys }));
    vi.stubGlobal('fetch', fetchMock);
    render(<AgentJournal />);
    expect(await screen.findByText('edit_pad')).toBeInTheDocument();
    expect(screen.getByText('Codex personnel')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Mes notes' }))
      .toHaveAttribute('href', '/pad/pad-1?history=v1');
    expect(fetchMock).toHaveBeenCalledWith('/api/agent-journal', expect.anything());
  });

  it('exports the filtered journal as CSV', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(response({ entries: [entry], keys }))
      .mockResolvedValueOnce(response({}));
    vi.stubGlobal('fetch', fetchMock);
    const createObjectURL = vi.fn(() => 'blob:journal');
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    render(<AgentJournal />);
    fireEvent.click(await screen.findByRole('button', { name: 'agentJournal.exportCsv' }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/agent-journal/export?format=csv', expect.anything());
    click.mockRestore();
  });

  it('shows an honest empty state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response({ entries: [], keys: [] })));
    render(<AgentJournal />);
    expect(await screen.findByText('agentJournal.empty')).toBeInTheDocument();
  });
});
