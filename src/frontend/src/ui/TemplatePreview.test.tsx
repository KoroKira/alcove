import { afterEach, describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { CanvasTemplatePreview, MarkdownTemplatePreview } from './TemplatePreview';
import { CANVAS_TEMPLATES } from '../constants/templates';
import { DOCUMENT_TEMPLATES } from '../constants/documentTemplates';
import i18n, { loadLanguage, normalizeLang } from '../i18n';

const initialLanguage = normalizeLang(i18n.language) ?? 'fr';

afterEach(async () => {
  await loadLanguage(initialLanguage);
  await i18n.changeLanguage(initialLanguage);
});

describe('TemplatePreview (anti-slop lot 7)', () => {
  it('canvas preview renders real element labels, no emoji', () => {
    const meeting = CANVAS_TEMPLATES.find(t => t.id === 'meeting')!;
    const { container } = render(<CanvasTemplatePreview elements={meeting.elements} />);
    expect(container.textContent).toContain(i18n.t('templates.canvas_participants'));
    expect(container.textContent).toContain(i18n.t('templates.canvas_agenda'));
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
    const headings = daily.content()
      .split('\n')
      .filter(line => line.startsWith('## '))
      .map(line => line.slice(3));
    expect(headings.length).toBeGreaterThan(0);
    for (const heading of headings.slice(0, 2)) {
      expect(container.textContent).toContain(heading);
    }
  });

  it('built-in templates carry no decorative emoji/icon field', () => {
    for (const tpl of CANVAS_TEMPLATES) expect(tpl).not.toHaveProperty('emoji');
    for (const tpl of DOCUMENT_TEMPLATES) expect(tpl).not.toHaveProperty('icon');
  });
});

describe('template localization', () => {
  it('document bodies resolve from the locale bundle with the date filled in', () => {
    for (const tpl of DOCUMENT_TEMPLATES) {
      if (tpl.id === 'blank') {
        expect(tpl.content()).toBe('');
        continue;
      }
      const content = tpl.content();
      expect(content).not.toContain('templates.');
      expect(content).not.toContain('{{date}}');
      expect(content.startsWith('# ')).toBe(true);
    }
  });

  it('canvas labels and document bodies follow a language switch to Spanish', async () => {
    await loadLanguage('es');
    await i18n.changeLanguage('es');

    const meeting = CANVAS_TEMPLATES.find(t => t.id === 'meeting')!;
    const labels = (meeting.elements as { text?: string }[]).map(e => e.text);
    expect(labels).toContain('Participantes');
    expect(labels).toContain('Orden del día');
    expect(labels).not.toContain('Ordre du jour');
    expect(meeting.name).toBe('Reunión');

    const kanban = CANVAS_TEMPLATES.find(t => t.id === 'kanban')!;
    const kanbanLabels = (kanban.elements as { text?: string }[]).map(e => e.text);
    expect(kanbanLabels).toContain('Por hacer');
    expect(kanbanLabels).toContain('En curso');
    expect(kanbanLabels).toContain('Terminado');

    const daily = DOCUMENT_TEMPLATES.find(t => t.id === 'daily')!;
    expect(daily.content()).toContain('## Ayer');
    expect(daily.content()).toContain('## Hoy');
    const meetingDoc = DOCUMENT_TEMPLATES.find(t => t.id === 'meeting')!;
    expect(meetingDoc.content()).toContain('# Reunión — ');
    expect(meetingDoc.content()).not.toContain('{{date}}');
  });
});
