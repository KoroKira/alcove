import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import TabContextMenu from './TabContextMenu';
import { ToastProvider } from './primitives';

function setup(props: Record<string, unknown> = {}) {
  const menu = (props: Record<string, unknown>) => (
    <ToastProvider>
      <TabContextMenu
        x={10}
        y={100}
        padId="pad-1"
        padName="Notes"
        currentUserId="u-admin"
        tabOwnerId="u-owner"
        onRename={() => {}}
        onDelete={() => {}}
        onLeaveSharedPad={() => {}}
        onUpdateSharingPolicy={() => {}}
        onUpdateTheme={() => {}}
        onClose={() => {}}
        {...props}
      />
    </ToastProvider>
  );
  const { rerender } = render(menu(props));
  return (next: Record<string, unknown>) => rerender(menu(next));
}

afterEach(() => vi.unstubAllGlobals());

describe('TabContextMenu share entry (#63)', () => {
  it('shows Share to a non-owner admin (canShare prop)', () => {
    setup({ canShare: true });
    expect(screen.getByText('contextMenu.share')).toBeInTheDocument();
    // Owner-only entries stay hidden for an admin.
    expect(screen.queryByText('contextMenu.rename')).toBeNull();
    expect(screen.getByText('contextMenu.leave')).toBeInTheDocument();
  });

  it('hides Share from a non-admin member', () => {
    setup({ canShare: false });
    expect(screen.queryByText('contextMenu.share')).toBeNull();
  });

  it('resolves the admin role through my-role when no prop is given', async () => {
    const fetchMock = vi.fn(async () => new Response(
      JSON.stringify({ pad_id: 'pad-1', role: 'admin' }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ));
    vi.stubGlobal('fetch', fetchMock);
    setup();
    expect(await screen.findByText('contextMenu.share')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/pads/pad-1/my-role',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('fails closed when my-role says viewer', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(
      JSON.stringify({ pad_id: 'pad-1', role: 'viewer' }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    )));
    setup({ padId: 'pad-viewer' });
    // Leave entry renders immediately; share must never appear.
    expect(await screen.findByText('contextMenu.leave')).toBeInTheDocument();
    expect(screen.queryByText('contextMenu.share')).toBeNull();
  });
});

describe('TabContextMenu create in folder (#346)', () => {
  it('offers drawing/document in the pad folder instead of the root gesture', () => {
    const onNewDrawing = vi.fn();
    const onNewDrawingInFolder = vi.fn();
    const onNewDocumentInFolder = vi.fn();
    setup({
      currentFolder: 'Maker',
      onNewDrawing,
      onNewDrawingInFolder,
      onNewDocumentInFolder,
    });
    expect(screen.queryByText('create.blankDrawing')).toBeNull();
    fireEvent.click(screen.getByText(/contextMenu\.newDrawingInFolder/));
    expect(onNewDrawingInFolder).toHaveBeenCalledTimes(1);
    expect(onNewDrawing).not.toHaveBeenCalled();
  });

  it('keeps the root blank drawing entry for unfiled pads', () => {
    setup({ onNewDrawing: vi.fn() });
    expect(screen.getByText('create.blankDrawing')).toBeInTheDocument();
    expect(screen.queryByText(/contextMenu\.newDrawingInFolder/)).toBeNull();
  });
});

describe('TabContextMenu share entry when my-role fails (#453)', () => {
  it('drops an open dialog when the next pad has no confirmed share right', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 500 })));
    const changePad = setup({ padId: 'owned', tabOwnerId: 'u-admin' });
    fireEvent.click(screen.getByText('contextMenu.share'));
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    changePad({ padId: 'unverified' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText('contextMenu.share')).toBeNull();
    expect(await screen.findByText('contextMenu.shareUnavailable')).toBeVisible();
    const item = screen.getByRole('menuitem', { name: /contextMenu\.share/ });
    expect(item).toBeDisabled();
    fireEvent.click(item);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('shows a disabled Share entry with an unavailable mention, never opening the dialog', async () => {
    const onClose = vi.fn();
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 500 })));
    setup({ padId: 'pad-error', onClose });
    const item = await screen.findByRole('menuitem', { name: /contextMenu\.share.*contextMenu\.shareUnavailable/ });
    expect(item).toBeDisabled();
    expect(item).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByText('contextMenu.shareUnavailable')).toBeInTheDocument();
    // Policy toggle stays hidden: only the explanation is shown.
    expect(screen.queryByText('contextMenu.setPublic')).toBeNull();
    fireEvent.click(item);
    fireEvent.click(screen.getByTestId('sharePadUnavailable'));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('keeps the entry absent while my-role is loading', async () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(() => {})));
    setup({ padId: 'pad-loading' });
    expect(await screen.findByText('contextMenu.leave')).toBeInTheDocument();
    expect(screen.queryByText('contextMenu.share')).toBeNull();
    expect(screen.queryByText('contextMenu.shareUnavailable')).toBeNull();
  });

  it('keeps Share absent (no unavailable mention) for a confirmed viewer', async () => {
    const json = vi.fn(async () => ({ pad_id: 'pad-viewer-2', role: 'viewer' }));
    vi.stubGlobal('fetch', vi.fn(async () => {
      const response = new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
      response.json = json;
      return response;
    }));
    setup({ padId: 'pad-viewer-2' });
    // The answer has really been read before asserting the absence.
    await waitFor(() => expect(json).toHaveBeenCalled());
    await new Promise(r => setTimeout(r, 0));
    expect(screen.queryByText('contextMenu.share')).toBeNull();
    expect(screen.queryByText('contextMenu.shareUnavailable')).toBeNull();
  });
});

it('resolves banner editing independently of ownership on menu open', async () => {
  const onClose = vi.fn();
  const fetch = vi.fn(async (_url: string) => Response.json({ banners: { 'pad-1': { kind: 'auto', can_edit: true } } }));
  vi.stubGlobal('fetch', fetch);
  setup({ bannerEditing: true, canShare: false, onClose });
  fireEvent.click(await screen.findByTestId('banner'));
  expect(fetch.mock.calls[0]?.[0]).toContain('/api/pad/previews?ids=pad-1');
  expect(screen.getAllByRole('menuitemradio')).toHaveLength(16);
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  expect(onClose).toHaveBeenCalledOnce();
});
