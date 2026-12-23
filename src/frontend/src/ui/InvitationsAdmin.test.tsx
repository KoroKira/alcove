import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import InvitationsAdmin from './InvitationsAdmin';
import { apiFetch } from '../api/client';

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async (url: string) => ({
    ok: true,
    json: async () => {
      if (url === '/api/users/me?slim=1') return { roles: ['admin'] };
      if (url === '/api/invitations/admin/requests') {
        return [{ id: 'r1', email: 'ami@example.fr', message: 'Salut', status: 'pending' }];
      }
      return [{ id: 'i1', email: 'autre@example.fr', status: 'pending' }];
    },
  })),
}));

describe('InvitationsAdmin', () => {
  it('renders localised, labelled invite controls for admins', async () => {
    render(<InvitationsAdmin />);
    expect(await screen.findByRole('heading', { name: 'invitations.title' })).toBeInTheDocument();
    expect(screen.getByLabelText('invitations.emailLabel')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'invitations.create' })).toBeInTheDocument();
    expect(await screen.findByText('ami@example.fr')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'invitations.approve' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'invitations.reject' })).toBeInTheDocument();
  });

  it('reads roles through the bounded slim form, never the whole library', async () => {
    vi.mocked(apiFetch).mockClear();
    render(<InvitationsAdmin />);
    expect(await screen.findByRole('heading', { name: 'invitations.title' })).toBeInTheDocument();
    const urls = vi.mocked(apiFetch).mock.calls.map(([url]) => url);
    expect(urls).toContain('/api/users/me?slim=1');
    expect(urls).not.toContain('/api/users/me');
  });
});
