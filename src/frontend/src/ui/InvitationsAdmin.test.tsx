import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import InvitationsAdmin from './InvitationsAdmin';

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async (url: string) => ({
    ok: true,
    json: async () => {
      if (url === '/api/users/me') return { roles: ['admin'] };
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
});
