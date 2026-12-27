import { afterEach, describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MobilePadTitle from './MobilePadTitle';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }),
  Trans: ({ children }: { children?: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

describe('MobilePadTitle (issue #117)', () => {
  it('names the open pad with its type and opens the file drawer on tap', async () => {
    const onOpenFiles = vi.fn();
    render(<MobilePadTitle title="Réunion projet — compte rendu" padType="document" onOpenFiles={onOpenFiles} />);
    const bar = screen.getByRole('button', { name: /Réunion projet — compte rendu/ });
    expect(screen.getByText('Réunion projet — compte rendu')).toBeInTheDocument();
    expect(screen.getByText('dashboard.typeDocument')).toBeInTheDocument();
    await userEvent.setup().click(bar);
    expect(onOpenFiles).toHaveBeenCalledTimes(1);
  });

  it('omits the type label for an unknown pad type', () => {
    render(<MobilePadTitle title="Pad" padType="mystery" onOpenFiles={vi.fn()} />);
    expect(screen.getByText('Pad')).toBeInTheDocument();
    expect(screen.queryByText(/dashboard\.type/)).not.toBeInTheDocument();
  });
});

// Share from the open-pad bar (iPhone feedback): the real my-role path
// goes through fetch; the dialog itself is stubbed (covered elsewhere).
vi.mock('./ShareDialog', () => ({
  default: ({ target }: { target: { padId: string; padName: string } }) => (
    <div role="dialog" aria-label={`share:${target.padId}:${target.padName}`} />
  ),
}));

const roleResponse = (role: string | null) => new Response(
  JSON.stringify({ pad_id: 'x', role }),
  { status: 200, headers: { 'Content-Type': 'application/json' } },
);

describe('MobilePadTitle share button', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('owner: labelled Share button opens the share dialog for the open pad, no my-role call', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    render(<MobilePadTitle title="Notes" padType="document" onOpenFiles={vi.fn()} padId="pad-own" ownerId="u1" currentUserId="u1" />);
    const share = screen.getByRole('button', { name: 'contextMenu.share' });
    expect(share).toBeEnabled();
    await userEvent.setup().click(share);
    expect(screen.getByRole('dialog', { name: 'share:pad-own:Notes' })).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('admin via my-role: disabled while loading, then enabled', async () => {
    let resolve!: (r: Response) => void;
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(r => { resolve = r; })));
    render(<MobilePadTitle title="Notes" padType="kanban" onOpenFiles={vi.fn()} padId="pad-admin-m" ownerId="u-owner" currentUserId="u-admin" />);
    expect(screen.getByRole('button', { name: 'contextMenu.share' })).toBeDisabled();
    resolve(roleResponse('admin'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'contextMenu.share' })).toBeEnabled());
  });

  it('my-role error: button disabled with a visible, linked unavailable mention; never opens', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 500 })));
    render(<MobilePadTitle title="Notes" padType="document" onOpenFiles={vi.fn()} padId="pad-err-m" ownerId="u-owner" currentUserId="u2" />);
    const hint = await screen.findByText('contextMenu.shareUnavailable');
    const share = screen.getByRole('button', { name: 'contextMenu.share' });
    expect(share).toBeDisabled();
    expect(share).toHaveAccessibleDescription('contextMenu.shareUnavailable');
    expect(hint).toBeVisible();
    fireEvent.click(share);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it.each(['viewer', 'editor', 'commenter', null])('confirmed role %s: no Share button', async role => {
    vi.stubGlobal('fetch', vi.fn(async () => roleResponse(role)));
    render(<MobilePadTitle title="Notes" padType="document" onOpenFiles={vi.fn()} padId={`pad-${role}-m`} ownerId="u-owner" currentUserId="u3" />);
    await waitFor(() => expect(screen.queryByRole('button', { name: 'contextMenu.share' })).toBeNull());
    expect(screen.queryByText('contextMenu.shareUnavailable')).toBeNull();
  });
});
