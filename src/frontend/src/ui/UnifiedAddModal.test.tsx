import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import UnifiedAddModal from './UnifiedAddModal';

function renderModal() {
  const onImportObsidian = vi.fn();
  const onCreateCanvas = vi.fn();
  const onShowTemplates = vi.fn();
  const onClose = vi.fn();
  render(
    <UnifiedAddModal
      onClose={onClose}
      onIngest={vi.fn()}
      onImportObsidian={onImportObsidian}
      onImportRecall={vi.fn()}
      onImportBookmarks={vi.fn()}
      onImportDocx={vi.fn()}
      onImportPdf={vi.fn()}
      onImportConfluence={vi.fn()}
      onShowBookmarklet={vi.fn()}
      onQuickCapture={vi.fn()}
      onCreateCanvas={onCreateCanvas}
      onShowTemplates={onShowTemplates}
      onCreateDocument={vi.fn()}
      onCreateKanban={vi.fn()}
      onCreateGantt={vi.fn()}
      onCreateLatex={vi.fn()}
      onCreateDatabase={vi.fn()}
      onCreateDaily={vi.fn()}
    />,
  );
  return { onImportObsidian, onCreateCanvas, onShowTemplates, onClose };
}

describe('UnifiedAddModal', () => {
  it('describes the current Obsidian Markdown and folder import accurately', () => {
    const { onImportObsidian, onClose } = renderModal();
    const importButton = screen.getByRole('button', { name: /add\.obsidian/ });

    expect(importButton).toHaveTextContent('add.obsidianHint');
    fireEvent.click(importButton);
    expect(onImportObsidian).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('leads with the blank drawing page: first tile, focused, templates secondary', () => {
    const { onCreateCanvas, onShowTemplates, onClose } = renderModal();
    const drawing = screen.getByRole('button', { name: /create\.blankDrawing/ });
    const tiles = screen.getAllByRole('button').filter(b => b.className.includes('unified-add__tile'));
    expect(tiles[0]).toBe(drawing);
    expect(drawing).toHaveFocus();
    // Templates are reachable but never imposed.
    expect(screen.getByRole('button', { name: /create\.fromTemplate/ })).toBeInTheDocument();
    fireEvent.click(drawing);
    expect(onCreateCanvas).toHaveBeenCalledOnce();
    expect(onShowTemplates).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("shows a scroll hint while tiles sit below the fold, hides it at the bottom (#117)", () => {
    renderModal();
    const sheet = document.querySelector(".unified-add") as HTMLElement;
    Object.defineProperties(sheet, {
      scrollHeight: { value: 1200, configurable: true },
      clientHeight: { value: 700, configurable: true },
      scrollTop: { value: 0, writable: true, configurable: true },
    });
    fireEvent.scroll(sheet);
    expect(document.querySelector(".unified-add__scroll-hint")).not.toBeNull();
    Object.defineProperty(sheet, "scrollTop", { value: 500, configurable: true });
    fireEvent.scroll(sheet);
    expect(document.querySelector(".unified-add__scroll-hint")).toBeNull();
  });
});
