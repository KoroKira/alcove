import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import DocumentTemplateDialog from './DocumentTemplateDialog';

describe('DocumentTemplateDialog', () => {
  it('offers a blank drawing page escape hatch above the templates', () => {
    const onBlankDrawing = vi.fn();
    const onSelect = vi.fn();
    render(<DocumentTemplateDialog onBlankDrawing={onBlankDrawing} onSelect={onSelect} onClose={vi.fn()} />);
    const drawing = screen.getByRole('button', { name: /create\.blankDrawing/ });
    fireEvent.click(drawing);
    expect(onBlankDrawing).toHaveBeenCalledOnce();
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('closes on Escape and keeps the view behind from seeing it', () => {
    const onClose = vi.fn();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    try {
      render(<DocumentTemplateDialog onBlankDrawing={vi.fn()} onSelect={vi.fn()} onClose={onClose} />);
      fireEvent.keyDown(document.activeElement ?? document, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledOnce();
      // Topmost surface wins: the dashboard behind must not also close.
      expect(behind).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener('keydown', behind);
    }
  });

  it('still closes on Escape after the parent re-renders with a new onClose', () => {
    // Regression: onClose was an effect dependency, so a parent
    // re-render mid-Escape-dispatch removed the listener before its
    // turn and the dialog stayed open over a closed dashboard.
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = render(
      <DocumentTemplateDialog onBlankDrawing={vi.fn()} onSelect={vi.fn()} onClose={first} />,
    );
    rerender(<DocumentTemplateDialog onBlankDrawing={vi.fn()} onSelect={vi.fn()} onClose={second} />);
    fireEvent.keyDown(document.activeElement ?? document, { key: 'Escape' });
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledOnce();
  });

  it('keeps Cmd+N focus on the blank document, not the drawing banner', () => {
    render(<DocumentTemplateDialog onBlankDrawing={vi.fn()} onSelect={vi.fn()} onClose={vi.fn()} />);
    expect(screen.getByRole('button', { name: /templates\.blank/ })).toHaveFocus();
  });
});
