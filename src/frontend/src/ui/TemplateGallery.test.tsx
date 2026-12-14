import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import TemplateGallery from './TemplateGallery';
import { CANVAS_TEMPLATES } from '../constants/templates';
import { DOCUMENT_TEMPLATES } from '../constants/documentTemplates';

describe('TemplateGallery', () => {
  it('shows canvas and document templates together', () => {
    render(<TemplateGallery />);
    for (const tpl of [...CANVAS_TEMPLATES, ...DOCUMENT_TEMPLATES]) {
      expect(screen.getByText(tpl.titleKey)).toBeInTheDocument();
    }
  });

  it('filters by category and search, and creates on click', () => {
    const onCanvas = vi.fn();
    render(<TemplateGallery onCreateCanvasTemplate={onCanvas} />);
    fireEvent.click(screen.getByRole('tab', { name: 'templates.galleryCanvas' }));
    expect(screen.queryByText(DOCUMENT_TEMPLATES[1]!.titleKey)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(CANVAS_TEMPLATES[1]!.titleKey));
    expect(onCanvas).toHaveBeenCalledWith(CANVAS_TEMPLATES[1]);
    fireEvent.change(screen.getByLabelText('templates.gallerySearch'), {
      target: { value: 'zzz-no-match' },
    });
    expect(screen.getByText('templates.galleryNoResults')).toBeInTheDocument();
  });
});
