import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { CanvasTemplatePreview, MarkdownTemplatePreview } from './TemplatePreview';
import { CANVAS_TEMPLATES } from '../constants/templates';
import { DOCUMENT_TEMPLATES } from '../constants/documentTemplates';

describe('TemplatePreview (anti-slop lot 7)', () => {
  it('canvas preview renders real element labels, no emoji', () => {
    const meeting = CANVAS_TEMPLATES.find(t => t.id === 'meeting')!;
    const { container } = render(<CanvasTemplatePreview elements={meeting.elements} />);
    expect(container.textContent).toContain('Participants');
    expect(container.textContent).toContain('Ordre du jour');
    expect(container.textContent).not.toMatch(/[\u{1F000}-\u{1FAFF}]/u);
    expect(container.querySelectorAll('rect').length).toBeGreaterThan(2);
  });

  it('blank canvas preview is the dashed arch, not an emoji tile', () => {
    const { container } = render(<CanvasTemplatePreview elements={[]} />);
    expect(container.querySelector('.tpl-preview__arch')).not.toBeNull();
    expect(container.textContent).toBe('');
  });

  it('markdown preview shows the first real lines', () => {
    const daily = DOCUMENT_TEMPLATES.find(t => t.id === 'daily')!;
    const { container } = render(<MarkdownTemplatePreview content={daily.content()} />);
    expect(container.textContent).toContain('Hier');
    expect(container.textContent).toContain("Aujourd'hui");
  });

  it('built-in templates carry no decorative emoji/icon field', () => {
    for (const tpl of CANVAS_TEMPLATES) expect(tpl).not.toHaveProperty('emoji');
    for (const tpl of DOCUMENT_TEMPLATES) expect(tpl).not.toHaveProperty('icon');
  });
});
