import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import InvitationsAdmin from './InvitationsAdmin';

const state = vi.hoisted(() => ({
  requests: [] as { id: string; email: string; message: string; status: string }[],
  invites: [] as { id: string; email: string; status: string }[],
}));

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async (url: string, init?: RequestInit) => ({
    ok: true,
    json: async () => {
      if (url === '/api/users/me?slim=1') return { roles: ['admin'] };
      if (url === '/api/invitations/admin/requests') return state.requests;
      if (url === '/api/invitations/admin') return state.invites;
      const approve = url.match(/\/requests\/(.+)\/approve$/);
      if (approve && init?.method === 'POST') {
        const req = state.requests.find(r => r.id === approve[1]);
        state.requests = state.requests.filter(r => r.id !== approve[1]);
        if (req) state.invites = [{ id: `inv-${req.id}`, email: req.email, status: 'pending' }, ...state.invites];
        return { id: approve[1], status: 'approved', invite_url: 'https://example.com/invite?token=x' };
      }
      const reject = url.match(/\/requests\/(.+)\/reject$/);
      if (reject && init?.method === 'POST') {
        state.requests = state.requests.filter(r => r.id !== reject[1]);
        return { id: reject[1], status: 'rejected' };
      }
      return {};
    },
  })),
}));

async function setup() {
  state.requests = [1, 2, 3, 4].map(n => ({
    id: `r${n}`, email: `demande${n}@example.fr`, message: `Salut ${n}`, status: 'pending',
  }));
  state.invites = [1, 2, 3].map(n => ({
    id: `i${n}`, email: `invite${n}@example.fr`, status: 'pending',
  }));
  const { container } = render(<InvitationsAdmin />);
  await screen.findByText('demande1@example.fr');
  const rows = Array.from(container.querySelectorAll<HTMLElement>('.invitations-admin__request'));
  const invites = Array.from(container.querySelectorAll<HTMLElement>('.invitations-admin__invite'));
  expect(rows).toHaveLength(4);
  expect(invites).toHaveLength(3);
  return { container, rows, invites };
}

beforeEach(() => { state.requests = []; state.invites = []; });

describe('InvitationsAdmin keyboard navigation (#33)', () => {
  it('arrows walk the request rows, Home/End jump to the ends, focus only', async () => {
    const { rows } = await setup();
    expect(rows.every(row => row.tabIndex === -1)).toBe(true);

    const approveBtn = screen.getAllByRole('button', { name: 'invitations.approve' })[1]!;
    approveBtn.focus();
    fireEvent.keyDown(approveBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(rows[2]);
    fireEvent.keyDown(rows[2]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[1]);
    fireEvent.keyDown(rows[1]!, { key: 'End' });
    expect(document.activeElement).toBe(rows.at(-1));
    fireEvent.keyDown(rows.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(rows[0]);
    expect(state.requests).toHaveLength(4);
  });

  it('arrows walk the invite rows separately, no wrap-around', async () => {
    const { rows, invites } = await setup();
    expect(invites.every(row => row.tabIndex === -1)).toBe(true);
    invites[0]!.focus();
    fireEvent.keyDown(invites[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(invites[0]);
    fireEvent.keyDown(invites[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(invites[1]);
    fireEvent.keyDown(invites[1]!, { key: 'End' });
    expect(document.activeElement).toBe(invites.at(-1));
    fireEvent.keyDown(invites.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(invites.at(-1));
    rows[0]!.focus();
    fireEvent.keyDown(rows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(rows[0]);
  });

  it('focus lands on the next request after approving one', async () => {
    const { rows } = await setup();
    rows[1]!.focus();
    fireEvent.click(screen.getAllByRole('button', { name: 'invitations.approve' })[1]!);
    // The approved email reappears in the invites list; the request
    // row is gone and focus must land on the next request row.
    await waitFor(() => expect(state.requests).toHaveLength(3));
    await waitFor(() => expect(document.activeElement).toBe(rows[2]));
  });

  it('focus lands on the previous request after rejecting the last one', async () => {
    const { rows } = await setup();
    rows.at(-1)!.focus();
    fireEvent.click(screen.getAllByRole('button', { name: 'invitations.reject' })[3]!);
    await waitFor(() => expect(screen.queryByText('demande4@example.fr')).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(rows[2]));
  });

  it('arrows in the email field stay with the field', async () => {
    const { rows } = await setup();
    const email = screen.getByLabelText('invitations.emailLabel');
    email.focus();
    fireEvent.keyDown(email, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(email);
    expect(rows.includes(document.activeElement as HTMLElement)).toBe(false);
  });
});
