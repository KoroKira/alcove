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
});
