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
    id: 'm-lea', pad_id: 'pad-1', folder: null, user_id: 'u-lea',
    username: 'lea', email: 'lea@example.test', name: 'Léa',
    role: 'editor', source: 'pad', expires_at: null, created_at: null,
  },
  {
    id: 'm-max', pad_id: 'pad-1', folder: null, user_id: 'u-max',
    username: 'max', email: 'max@example.test', name: 'Max',
    role: 'viewer', source: 'pad', expires_at: null, created_at: null,
  },
  {
    id: 'm-zoe', pad_id: 'pad-1', folder: null, user_id: 'u-zoe',
    username: 'zoe', email: 'zoe@example.test', name: 'Zoé',
    role: 'viewer', source: 'pad', expires_at: null, created_at: null,
  },
];

const links = [1, 2].map(n => ({
  id: `link-${n}`, pad_id: 'pad-1', folder: null, role: 'viewer',
  expires_at: null, revoked_at: null, created_at: null,
}));

const json = (body: unknown, status = 200) => new Response(
  status === 204 ? null : JSON.stringify(body),
  { status, headers: { 'Content-Type': 'application/json' } },
);

async function openDialog(onClose = vi.fn()) {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json(members))
    .mockResolvedValueOnce(json(links));
  vi.stubGlobal('fetch', fetchMock);
  const { container } = render(
    <ConfirmProvider><ToastProvider>
      <ShareDialog
        open
        onClose={onClose}
        target={{ kind: 'pad', padId: 'pad-1', padName: 'Notes' }}
      />
    </ToastProvider></ConfirmProvider>,
  );
  await screen.findByText('Léa');
  const lists = Array.from(container.querySelectorAll<HTMLElement>('.share-dialog__list'));
  const memberRows = Array.from(lists[0]!.querySelectorAll<HTMLElement>('.share-dialog__row'));
  const linkRows = Array.from(lists[1]!.querySelectorAll<HTMLElement>('.share-dialog__row'));
  expect(memberRows).toHaveLength(4);
  expect(linkRows).toHaveLength(2);
  return { container, lists, memberRows, linkRows, fetchMock, onClose };
}

afterEach(() => vi.unstubAllGlobals());

describe('ShareDialog keyboard navigation (#33)', () => {
  it('arrows walk the people rows, Home/End jump to the ends, focus only', async () => {
    const { memberRows, fetchMock } = await openDialog();

    // No extra Tab stop: rows are arrow-reachable only.
    expect(memberRows.every(row => row.tabIndex === -1)).toBe(true);

    // Entry point a keyboard user already has: a row revoke button.
    const revokeBtn = screen.getByRole('button', { name: /share\.revokeFor:Léa/ });
    revokeBtn.focus();
    fireEvent.keyDown(revokeBtn, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(memberRows[2]);
    fireEvent.keyDown(memberRows[2]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(memberRows[3]);
    fireEvent.keyDown(memberRows[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(memberRows[2]);
    fireEvent.keyDown(memberRows[2]!, { key: 'Home' });
    expect(document.activeElement).toBe(memberRows[0]);
    fireEvent.keyDown(memberRows[0]!, { key: 'End' });
    expect(document.activeElement).toBe(memberRows.at(-1));

    // Navigation never revokes or changes a role.
    const mutations = fetchMock.mock.calls.filter(([, init]) => {
      const method = (init as RequestInit | undefined)?.method;
      return method && method !== 'GET';
    });
    expect(mutations).toHaveLength(0);
  });

  it('does not wrap around at either end, guest links walk their own list', async () => {
    const { memberRows, linkRows } = await openDialog();

    memberRows[0]!.focus();
    fireEvent.keyDown(memberRows[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(memberRows[0]);
    memberRows.at(-1)!.focus();
    fireEvent.keyDown(memberRows.at(-1)!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(memberRows.at(-1));

    linkRows[0]!.focus();
    fireEvent.keyDown(linkRows[0]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(linkRows[1]);
    fireEvent.keyDown(linkRows[1]!, { key: 'Home' });
    expect(document.activeElement).toBe(linkRows[0]);
  });

  it('arrows inside the role select stay with the select', async () => {
    const { memberRows } = await openDialog();

    const trigger = memberRows[1]!.querySelector<HTMLElement>('.ap-select__trigger')!;
    trigger.focus();
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    // The select opened its listbox; row navigation did not steal focus.
    expect(document.activeElement).not.toBe(memberRows[2]);
    expect(memberRows[1]!.querySelector('.ap-select__listbox')).not.toBeNull();
  });

  it('focus lands on the next row after revoking the focused member', async () => {
    const { lists, memberRows, fetchMock } = await openDialog();

    fetchMock
      .mockResolvedValueOnce(json(null, 204))
      .mockResolvedValueOnce(json(members.filter(m => m.id !== 'm-max')))
      .mockResolvedValueOnce(json(links));
    memberRows[2]!.focus();
    fireEvent.click(screen.getByRole('button', { name: /share\.revokeFor:Max/ }));
    fireEvent.click(await screen.findByRole(
      'button', { name: 'share.removeMemberConfirm' }));
    await waitFor(() => expect(screen.queryByText('Max')).toBeNull());

    const remaining = Array.from(lists[0]!.querySelectorAll<HTMLElement>('.share-dialog__row'));
    expect(remaining).toHaveLength(3);
    // The row that took the revoked row's place (formerly Zoé).
    await waitFor(() => expect(document.activeElement).toBe(remaining[2]));
    expect(remaining[2]).toHaveTextContent('Zoé');
  });

  it('Escape still closes the dialog', async () => {
    const onClose = vi.fn();
    const { memberRows } = await openDialog(onClose);

    memberRows[0]!.focus();
    fireEvent.keyDown(memberRows[0]!, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
