import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ShareDialog from './ShareDialog';
import { ConfirmProvider, ToastProvider } from './primitives';

const members = [
  {
    id: 'm-owner', pad_id: 'pad-1', folder: null, user_id: 'u-owner',
    username: 'guilhem', email: 'g@example.test', name: 'Guilhem',
    role: 'owner', source: 'pad', expires_at: null, created_at: null,
  },
  {
    id: 'm-editor', pad_id: 'pad-1', folder: null, user_id: 'u-editor',
    username: 'lea', email: 'lea@example.test', name: 'Léa',
    role: 'editor', source: 'pad', expires_at: null, created_at: null,
  },
  {
    id: 'm-inherited', pad_id: null, folder: 'Maker', user_id: 'u-viewer',
    username: 'max', email: 'max@example.test', name: 'Max',
    role: 'viewer', source: 'folder', expires_at: null, created_at: null,
  },
];

const json = (body: unknown, status = 200) => new Response(
  status === 204 ? null : JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

function setup() {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(members))
    .mockResolvedValueOnce(json([]));
  vi.stubGlobal('fetch', fetchMock);
  render(
    <ConfirmProvider><ToastProvider>
      <ShareDialog
        open
        onClose={() => {}}
        target={{ kind: 'pad', padId: 'pad-1', padName: 'Notes' }}
      />
    </ToastProvider></ConfirmProvider>,
  );
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe('ShareDialog (#63)', () => {
  it('lists direct and inherited members with roles', async () => {
    const fetchMock = setup();
    expect(await screen.findByText('Léa')).toBeInTheDocument();
    expect(screen.getByText('Max')).toBeInTheDocument();
    expect(screen.getByText('share.inherited')).toBeInTheDocument();
    expect(screen.getByText('share.role.owner')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/pads/pad-1/members',
      expect.objectContaining({ method: 'GET', credentials: 'include' }),
    );
    // Inherited grants are read-only here: no revoke button for Max.
    expect(screen.queryByRole('button', { name: /share\.revokeFor:Max/ })).toBeNull();
    expect(screen.getByRole('button', { name: /share\.revokeFor:Léa/ })).toBeInTheDocument();
  });

  it('adds a member by identity with the chosen role', async () => {
    const fetchMock = setup();
    await screen.findByText('Léa');
    fetchMock
      .mockResolvedValueOnce(json({ ...members[1], id: 'm-new', user_id: 'u-new' }))
      .mockResolvedValueOnce(json(members))
      .mockResolvedValueOnce(json([]));
    fireEvent.change(screen.getByLabelText('share.identityLabel'), {
      target: { value: 'nouvelle@example.test' },
    });
    fireEvent.click(screen.getByText(/share\.add/));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/v1/pads/pad-1/members/by-identity',
        expect.objectContaining({ method: 'POST' }),
      );
    });
    const body = JSON.parse(fetchMock.mock.calls.at(-3)?.[1]?.body as string);
    expect(body).toEqual({
      identity: 'nouvelle@example.test',
      role: 'viewer',
      expires_at: null,
    });
  });

  it('revokes a direct member', async () => {
    const fetchMock = setup();
    await screen.findByText('Léa');
    fetchMock
      .mockResolvedValueOnce(json(null, 204))
      .mockResolvedValueOnce(json(members.filter(m => m.id !== 'm-editor')))
      .mockResolvedValueOnce(json([]));
    fireEvent.click(screen.getByRole('button', { name: /share\.revokeFor:Léa/ }));
    // Effect announced before confirmation (collaboration lot 2).
    expect(await screen.findByText(/share\.removeMemberMessage:Léa/))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'share.removeMemberConfirm' }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/v1/pads/pad-1/members/u-editor',
        expect.objectContaining({ method: 'DELETE' }),
      );
    });
    await waitFor(() => expect(screen.queryByText('Léa')).toBeNull());
  });

  it('creates a guest link and shows the guest URL once', async () => {
    const fetchMock = setup();
    await screen.findByText('Léa');
    fetchMock
      .mockResolvedValueOnce(json({
        id: 'link-1', pad_id: 'pad-1', folder: null, role: 'viewer',
        expires_at: null, revoked_at: null, created_at: null,
        token: 'guest-token-123',
      }, 201))
      .mockResolvedValueOnce(json(members))
      .mockResolvedValueOnce(json([{
        id: 'link-1', pad_id: 'pad-1', folder: null, role: 'viewer',
        expires_at: null, revoked_at: null, created_at: null,
      }]));
    fireEvent.click(screen.getByText(/share\.createLink/));
    // The ready-to-send guest URL (token in the fragment), not the
    // bare token.
    expect(
      await screen.findByText(/\/guest#guest-token-123$/),
    ).toBeInTheDocument();
    expect(screen.getByText('share.tokenOnce')).toBeInTheDocument();
  });

  it('manages a folder as admin by naming the folder owner', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json(members.filter(m => m.source === 'folder')))
      .mockResolvedValueOnce(json([]));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <ConfirmProvider><ToastProvider>
        <ShareDialog
          open
          onClose={() => {}}
          target={{ kind: 'folder', folder: 'Maker', ownerId: 'u-owner' }}
        />
      </ToastProvider></ConfirmProvider>,
    );
    expect(await screen.findByText('Max')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/folders/Maker/members?owner_id=u-owner',
      expect.objectContaining({ method: 'GET' }),
    );
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/folders/Maker/share-links?owner_id=u-owner',
      expect.objectContaining({ method: 'GET' }),
    );
    // #434: in folder mode the folder grants ARE the direct grants:
    // no "inherited" badge, role select enabled, revoke available.
    expect(screen.queryByText('share.inherited')).toBeNull();
    expect(screen.getByLabelText(/share\.roleFor:Max/)).not.toBeDisabled();
    fetchMock
      .mockResolvedValueOnce(json(null, 204))
      .mockResolvedValueOnce(json([]))
      .mockResolvedValueOnce(json([]));
    fireEvent.click(screen.getByRole('button', { name: /share\.revokeFor:Max/ }));
    fireEvent.click(await screen.findByRole(
      'button', { name: 'share.removeMemberConfirm' }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/v1/folders/Maker/members/u-viewer?owner_id=u-owner',
        expect.objectContaining({ method: 'DELETE' }),
      );
    });
    await waitFor(() => expect(screen.queryByText('Max')).toBeNull());
  });
});
