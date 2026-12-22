import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AgentApprovals from './AgentApprovals';
import { ConfirmProvider, ToastProvider } from './primitives';

const proposals = [1, 2, 3, 4].map(n => ({
  id: `prop-${n}`,
  source: 'api_token',
  credential_name: `Agent ${n}`,
  operation: 'edit_pad',
  status: 'pending',
  preview: { pad_name: `Pad ${n}`, before: `ancien ${n}`, after: `nouveau ${n}` },
  created_at: '2026-12-18T05:00:00Z',
  expires_at: '2026-12-25T05:00:00Z',
  decided_at: null,
  result: null,
  error: null,
}));

const json = (body: unknown, status = 200) => new Response(
  JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

async function setup() {
  const fetchMock = vi.fn().mockResolvedValueOnce(
    json({ proposals, pending_count: proposals.length }));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(
    <ToastProvider>
      <ConfirmProvider>
        <AgentApprovals />
      </ConfirmProvider>
    </ToastProvider>,
  );
  await screen.findByText('nouveau 1');
  const rows = Array.from(container.querySelectorAll<HTMLElement>('.agent-approvals__item'));
  expect(rows).toHaveLength(4);
  return { container, rows, fetchMock };
}

afterEach(() => vi.unstubAllGlobals());

describe('AgentApprovals keyboard navigation (#33)', () => {
  it('arrows walk the proposal rows, Home/End jump to the ends, focus only', async () => {
    const { rows, fetchMock } = await setup();
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    const approveBtn = screen.getAllByRole('button', { name: 'agentApprovals.approve' })[1]!;
    approveBtn.focus();
    fireEvent.keyDown(approveBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[3]);
    fireEvent.keyDown(rows[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);
    fireEvent.keyDown(rows[0]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));

    const mutations = fetchMock.mock.calls.filter(([, init]) => {
      const method = (init as RequestInit | undefined)?.method;
      return method && method !== 'GET';
    });
    expect(mutations).toHaveLength(0);
  });

  it('does not wrap around at either end', async () => {
    const { rows } = await setup();
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[0]);
    rows.at(-1)!.focus();
    fireEvent.keyDown(rows.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows.at(-1));
  });

  it('focus lands on the next row after approving a proposal', async () => {
    const { rows, fetchMock } = await setup();
    fetchMock.mockResolvedValueOnce(json({
      proposal: { ...proposals[1], status: 'approved', result: { url: '/pad/x' } },
    }));
    rows[1]!.focus();
    fireEvent.click(screen.getAllByRole('button', { name: 'agentApprovals.approve' })[1]!);
    await waitFor(() => expect(screen.queryByText('nouveau 2')).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(rows[2]));
  });

  it('focus lands on the previous row after rejecting the last proposal', async () => {
    const { rows, fetchMock } = await setup();
    fetchMock.mockResolvedValueOnce(json({
      proposal: { ...proposals[3], status: 'rejected' },
    }));
    rows.at(-1)!.focus();
    fireEvent.click(screen.getAllByRole('button', { name: 'agentApprovals.reject' })[3]!);
    // Confirm dialog button shares the label; it is the last one rendered.
    const confirmBtns = await screen.findAllByRole('button', { name: 'agentApprovals.reject' });
    fireEvent.click(confirmBtns.at(-1)!);
    await waitFor(() => expect(screen.queryByText('nouveau 4')).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(rows[2]));
  });

  it('cancelling the reject confirmation returns focus to the reject button', async () => {
    const { rows } = await setup();
    const rejectBtn = screen.getAllByRole('button', { name: 'agentApprovals.reject' })[1]!;
    rows[1]!.focus();
    rejectBtn.focus();
    fireEvent.click(rejectBtn);
    fireEvent.click(await screen.findByRole('button', { name: 'common.cancel' }));
    await waitFor(() => expect(document.activeElement).toBe(rejectBtn));
    expect(screen.getByText('nouveau 2')).toBeInTheDocument();
  });
});
