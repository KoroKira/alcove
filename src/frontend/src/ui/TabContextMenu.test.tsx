import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import TabContextMenu from './TabContextMenu';
import { ToastProvider } from './primitives';

function setup(props: Record<string, unknown> = {}) {
  render(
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
    </ToastProvider>,
  );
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
