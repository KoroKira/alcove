import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AgentApprovals from './AgentApprovals';
import { ConfirmProvider, ToastProvider } from './primitives';

const proposal = {
  id: 'prop-1',
  source: 'mcp',
  credential_name: 'Agent clé',
  operation: 'edit_pad',
  status: 'pending',
  preview: { pad_name: 'Thermo', before: 'ancien texte', after: 'nouveau texte' },
  created_at: '2026-12-18T05:00:00Z',
  expires_at: '2026-12-25T05:00:00Z',
  decided_at: null,
  result: null,
  error: null,
};

const json = (body: unknown, status = 200) => new Response(
  JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

function setup(proposals: unknown[] = [proposal]) {
  const fetchMock = vi.fn().mockResolvedValueOnce(
    json({ proposals, pending_count: proposals.length }));
  vi.stubGlobal('fetch', fetchMock);
  render(
    <ToastProvider>
      <ConfirmProvider>
        <AgentApprovals />
      </ConfirmProvider>
    </ToastProvider>,
  );
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe('Agent approvals queue', () => {
  it('shows the pending proposal diff and approves it', async () => {
    const fetchMock = setup();
    expect(await screen.findByText('ancien texte')).toBeInTheDocument();
    expect(screen.getByText('nouveau texte')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/agent-approvals?status=pending',
      expect.objectContaining({ method: 'GET', credentials: 'include' }));

    fetchMock.mockResolvedValueOnce(json({
      proposal: { ...proposal, status: 'approved', result: { url: '/pad/x' } },
    }));
    fireEvent.click(screen.getByRole('button', { name: 'agentApprovals.approve' }));
    await waitFor(() => expect(screen.queryByText('nouveau texte')).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/agent-approvals/prop-1/approve',
      expect.objectContaining({ method: 'POST', credentials: 'include' }));
  });

  it('shows an honest empty state', async () => {
    setup([]);
    expect(await screen.findByText('agentApprovals.emptyTitle')).toBeInTheDocument();
  });
});
