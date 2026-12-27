import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import McpConnections from './McpConnections';

const key = { public_id: 'key-1', name: 'Codex personnel', scopes: ['read'], expires_at: '2027-01-01T00:00:00Z', revoked_at: null };
const response = (body: unknown, status = 200) => ({ ok: status < 400, json: async () => body } as Response);
function setup(keys: unknown[] = []) {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response({ endpoint: 'https://alcove.example/mcp', oauth: { enabled: true } }))
    .mockResolvedValueOnce(response({ keys }))
    .mockResolvedValueOnce(response({ workspaces: [
      { id: 'ws-1', name: 'Personnel', role: 'owner' },
      { id: 'ws-2', name: 'Équipe', role: 'editor' },
    ] }));
  vi.stubGlobal('fetch', fetchMock);
  render(<McpConnections />);
  return fetchMock;
}
afterEach(() => vi.unstubAllGlobals());

describe('MCP connections', () => {
  it('creates an expiring read-only key by default and shows its secret only once', async () => {
    const fetchMock = setup();
    fetchMock.mockResolvedValueOnce(response({ key, token: 'amk_test_secret' }, 201));
    fireEvent.change(await screen.findByLabelText('mcpConnections.nameLabel'), { target: { value: 'Codex personnel' } });
    fireEvent.click(screen.getByRole('button', { name: 'mcpConnections.createKey' }));
    const secret = await screen.findByLabelText('mcpConnections.tokenLabel');
    expect(secret).toHaveAttribute('type', 'password');
    expect(fetchMock).toHaveBeenLastCalledWith('/api/mcp/keys', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ name: 'Codex personnel', allow_write: false, expires_days: 90, require_approval: false, allow_delegation: false }),
    }));
    expect(screen.getByRole('button', { name: 'mcpConnections.createKey' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'mcpConnections.savedKey' }));
    expect(screen.queryByDisplayValue('amk_test_secret')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText('mcpConnections.nameLabel')).toHaveFocus());
  });

  it('tells the user exactly what the write permission allows', async () => {
    setup([{ ...key, scopes: ['read', 'write'] }]);
    expect(await screen.findByLabelText(/mcpConnections\.allowWrite/)).not.toBeChecked();
    expect(screen.getByText('mcpConnections.readIncluded')).toBeInTheDocument();
    expect(screen.getByText(/mcpConnections\.scopeWrite/)).toBeInTheDocument();
  });

  it('requires confirmation before revoking a connection', async () => {
    const fetchMock = setup([key]);
    fireEvent.click(await screen.findByRole('button', { name: 'mcpConnections.revoke:Codex personnel' }));
    expect(fetchMock).toHaveBeenCalledTimes(3);
    fetchMock.mockResolvedValueOnce(response({ revoked: true }));
    fireEvent.click(screen.getByRole('button', { name: 'mcpConnections.confirmRevoke:Codex personnel' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('mcpConnections.revokedMessage'));
    expect(fetchMock).toHaveBeenLastCalledWith('/api/mcp/keys/key-1/revoke', expect.objectContaining({ method: 'POST', credentials: 'include' }));
  });

  it('reports an unavailable connection service without pretending there are no keys', async () => {
    const fetchMock = vi.fn().mockResolvedValue(response({ detail: 'Reconnectez-vous à Alcove.' }, 401));
    vi.stubGlobal('fetch', fetchMock);
    render(<McpConnections />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Reconnectez-vous à Alcove.');
    expect(screen.queryByText('mcpConnections.noKeys')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'mcpConnections.createKey' })).not.toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(response({ endpoint: 'https://alcove.example/mcp' }))
      .mockResolvedValueOnce(response({ keys: [key] }))
      .mockResolvedValueOnce(response({ workspaces: [] }));
    fireEvent.click(screen.getByRole('button', { name: 'mcpConnections.reload' }));
    expect(await screen.findByRole('button', { name: 'mcpConnections.revoke:Codex personnel' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('focuses the safe cancellation action and supports Escape without revoking', async () => {
    const fetchMock = setup([key]);
    fireEvent.click(await screen.findByRole('button', { name: 'mcpConnections.revoke:Codex personnel' }));
    expect(screen.getByRole('button', { name: 'sidebar.bulkCancel' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('group', { name: 'mcpConnections.revoke:Codex personnel' }), { key: 'Escape' });
    await waitFor(() => expect(screen.getByRole('button', { name: 'mcpConnections.revoke:Codex personnel' })).toHaveFocus());
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it('binds a new key to the picked workspace and labels bound keys', async () => {
    const boundKey = { ...key, workspace_id: 'ws-2' };
    const fetchMock = setup([boundKey]);
    expect(await screen.findByText(/mcpConnections\.boundWorkspace/)).toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(response({ key: { ...boundKey, public_id: 'key-2' }, token: 'amk_bound_secret' }, 201));
    fireEvent.change(screen.getByLabelText('mcpConnections.nameLabel'), { target: { value: 'Agent équipe' } });
    fireEvent.click(screen.getByLabelText('mcpConnections.workspaceLabel'));
    fireEvent.click(screen.getByRole('option', { name: 'Équipe' }));
    fireEvent.click(screen.getByRole('button', { name: 'mcpConnections.createKey' }));
    await screen.findByLabelText('mcpConnections.tokenLabel');
    expect(fetchMock).toHaveBeenLastCalledWith('/api/mcp/keys', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ name: 'Agent équipe', allow_write: false, expires_days: 90, require_approval: false, allow_delegation: false, workspace_id: 'ws-2' }),
    }));
  });

});

it('copies the complete displayed endpoint including /mcp', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  setup();
  fireEvent.click(await screen.findByText('contextMenu.copyUrl'));
  expect(writeText).toHaveBeenCalledWith('https://alcove.example/mcp');
});

it('renders a wrapping, labelled URL and copies it on a phone', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  setup();
  const url = await screen.findByLabelText('mcpConnections.endpointLabel');
  expect(url.tagName).toBe('OUTPUT');
  expect(url.textContent).toBe('https://alcove.example/mcp');
  fireEvent.click(screen.getByText('contextMenu.copyUrl'));
  expect(writeText).toHaveBeenCalledWith(url.textContent);
});
