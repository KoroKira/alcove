import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ApiTokens from './ApiTokens';
import { ConfirmProvider, ToastProvider } from './primitives';

const token = {
  id: 'token-1',
  name: 'CLI portable',
  token_prefix: 'abcd1234',
  scopes: ['pads:read', 'search:read'],
  created_at: '2026-12-01T10:00:00Z',
  expires_at: '2099-01-01T00:00:00Z',
  revoked_at: null,
  last_used_at: '2026-12-10T10:00:00Z',
};

const json = (body: unknown, status = 200) => new Response(
  status === 204 ? null : JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

function setup(tokens: unknown[] = []) {
  const fetchMock = vi.fn().mockResolvedValueOnce(json(tokens));
  vi.stubGlobal('fetch', fetchMock);
  render(
    <ToastProvider>
      <ConfirmProvider>
        <ApiTokens />
      </ConfirmProvider>
    </ToastProvider>,
  );
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe('API tokens settings', () => {
  it('lists tokens with scopes and usage dates', async () => {
    const fetchMock = setup([token]);
    expect(await screen.findByText('CLI portable')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/tokens', expect.objectContaining({
      method: 'GET', credentials: 'include',
    }));
    expect(screen.getAllByText('apiTokens.scopePadsRead')).toHaveLength(2); // form checkbox + token badge
    expect(screen.getAllByText('apiTokens.scopeSearchRead')).toHaveLength(2);
    expect(screen.getByText(/apiTokens\.createdOn/)).toBeInTheDocument();
    expect(screen.getByText(/apiTokens\.lastUsedOn/)).toBeInTheDocument();
    expect(screen.getByText('apiTokens.active')).toBeInTheDocument();
  });

  it('creates a scoped token and shows the secret once in a dialog with copy', async () => {
    const fetchMock = setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    fetchMock.mockResolvedValueOnce(json({ ...token, id: 'token-2', name: 'Nouveau', token: 'fake-test-token' }, 201));

    fireEvent.change(await screen.findByLabelText('apiTokens.nameLabel'), { target: { value: 'Nouveau' } });
    fireEvent.click(screen.getByLabelText(/apiTokens\.scopePadsWrite/));
    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.create' }));

    const secret = await screen.findByLabelText('apiTokens.secretLabel');
    expect(secret).toHaveAttribute('type', 'password');
    expect(secret).toHaveValue('fake-test-token');
    expect(fetchMock).toHaveBeenLastCalledWith('/api/v1/tokens', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ name: 'Nouveau', scopes: ['pads:read', 'pads:write'], expires_in_days: 90, require_approval: false, allow_delegation: false }),
    }));

    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.copySecret' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('fake-test-token'));

    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.savedSecret' }));
    await waitFor(() => expect(screen.queryByDisplayValue('fake-test-token')).not.toBeInTheDocument());
    expect(await screen.findByText('Nouveau')).toBeInTheDocument();
  });

  it('refuses to create a token without any scope', async () => {
    const fetchMock = setup();
    fireEvent.change(await screen.findByLabelText('apiTokens.nameLabel'), { target: { value: 'Sans scope' } });
    fireEvent.click(screen.getByLabelText(/apiTokens\.scopePadsRead/));
    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.create' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('apiTokens.scopesRequired');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('requires confirmation before revoking a token', async () => {
    const fetchMock = setup([token]);
    fireEvent.click(await screen.findByRole('button', { name: 'apiTokens.revoke:CLI portable' }));
    expect(await screen.findByText('apiTokens.revokeTitle:CLI portable')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockResolvedValueOnce(json(null, 204));
    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.revokeConfirm' }));
    await waitFor(() => expect(screen.getByText('apiTokens.revoked')).toBeInTheDocument());
    expect(fetchMock).toHaveBeenLastCalledWith('/api/v1/tokens/token-1', expect.objectContaining({
      method: 'DELETE', credentials: 'include',
    }));
  });

  it('reports a load failure and retries instead of showing an empty list', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({ detail: { code: 'unauthenticated', message: 'Reconnecte-toi.' } }, 401))
      .mockResolvedValueOnce(json([token]));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <ToastProvider>
        <ConfirmProvider>
          <ApiTokens />
        </ConfirmProvider>
      </ToastProvider>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Reconnecte-toi.');
    expect(screen.queryByText('apiTokens.emptyTitle')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'apiTokens.reload' }));
    expect(await screen.findByText('CLI portable')).toBeInTheDocument();
  });
});
