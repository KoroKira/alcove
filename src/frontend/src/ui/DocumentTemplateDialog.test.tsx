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

  it('keeps Cmd+N focus on the blank document, not the drawing banner', () => {
    render(<DocumentTemplateDialog onBlankDrawing={vi.fn()} onSelect={vi.fn()} onClose={vi.fn()} />);
    expect(screen.getByRole('button', { name: /templates\.blank/ })).toHaveFocus();
  });
});
