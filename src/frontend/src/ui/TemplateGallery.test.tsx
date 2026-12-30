import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import TemplateGallery, { type StarterTemplate } from './TemplateGallery';
import { CANVAS_TEMPLATES } from '../constants/templates';
import { DOCUMENT_TEMPLATES } from '../constants/documentTemplates';
import { api } from '../api/client';

vi.mock('../api/client', () => ({
  api: { get: vi.fn() },
}));

const STARTERS: StarterTemplate[] = [
  {
    id: 'project-kanban',
    category: 'project',
    pad_type: 'kanban',
    title: 'Kanban de projet',
    description: 'Quatre colonnes prêtes',
    tags: ['projet'],
    preview: ['Backlog (2)', '– Cadrer le périmètre'],
    flashcard_count: 0,
  },
  {
    id: 'study-flashcards',
    category: 'study',
    pad_type: 'document',
    title: 'Révision par flashcards',
    description: '8 cartes FSRS',
    tags: ['études'],
    preview: ['Réviser efficacement'],
    flashcard_count: 8,
  },
];

beforeEach(() => {
  vi.mocked(api.get).mockResolvedValue({ templates: STARTERS });
});

describe('TemplateGallery', () => {
  it('shows starter, canvas and document templates together', async () => {
    render(<TemplateGallery />);
    expect(await screen.findByText('Kanban de projet')).toBeInTheDocument();
    expect(screen.getAllByText('templates.galleryStarter').length).toBeGreaterThan(0);
    // Real-content preview lines, not a decorative tile.
    expect(screen.getByText('Backlog (2)')).toBeInTheDocument();
    for (const tpl of [...CANVAS_TEMPLATES, ...DOCUMENT_TEMPLATES]) {
      expect(screen.getByText(tpl.titleKey)).toBeInTheDocument();
    }
  });

  it('filters by category and search, and creates on click', async () => {
    const onCanvas = vi.fn();
    render(<TemplateGallery onCreateCanvasTemplate={onCanvas} />);
    await screen.findByText('Kanban de projet');
    fireEvent.click(screen.getByRole('tab', { name: 'templates.galleryCanvas' }));
    expect(screen.queryByText(DOCUMENT_TEMPLATES[1]!.titleKey)).not.toBeInTheDocument();
    expect(screen.queryByText('Kanban de projet')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(CANVAS_TEMPLATES[1]!.titleKey));
    expect(onCanvas).toHaveBeenCalledWith(CANVAS_TEMPLATES[1]);
    fireEvent.change(screen.getByLabelText('templates.gallerySearch'), {
      target: { value: 'zzz-no-match' },
    });
    expect(screen.getByText('templates.galleryNoResults')).toBeInTheDocument();
  });

  it('searches starters by title/tag and clones in one click', async () => {
    const onClone = vi.fn().mockResolvedValue(undefined);
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    await screen.findByText('Kanban de projet');
    fireEvent.change(screen.getByLabelText('templates.gallerySearch'), {
      target: { value: 'flashcards' },
    });
    expect(screen.queryByText('Kanban de projet')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Révision par flashcards'));
    await waitFor(() => expect(onClone).toHaveBeenCalledWith(STARTERS[1]));
  });

  it('shows an inline error when cloning fails', async () => {
    const onClone = vi.fn().mockRejectedValue(new Error('boom'));
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    fireEvent.click(await screen.findByText('Kanban de projet'));
    expect(await screen.findByText('templates.cloneError')).toBeInTheDocument();
  });

  it('asks for previews in the browser timezone (#469)', async () => {
    render(<TemplateGallery />);
    await screen.findByText('Kanban de projet');
    const url = vi.mocked(api.get).mock.calls[0]?.[0] as string;
    expect(url).toContain('/api/templates?locale=');
    // jsdom reports a real IANA name; the gallery must forward it so
    // preview {{heure}} matches the clone's local time.
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (tz) expect(url).toContain(`timezone=${encodeURIComponent(tz)}`);
  });

  it('shows an inline error when starters cannot load', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('offline'));
    render(<TemplateGallery />);
    expect(
      await screen.findByText('templates.galleryStarterError'),
    ).toBeInTheDocument();
  });
});

describe('TemplateGallery variables (#469)', () => {
  const STARTER_WITH_VARS: StarterTemplate = {
    id: 'compte-rendu',
    category: 'productivity',
    pad_type: 'document',
    title: 'Compte rendu de réunion',
    description: 'Sujet, participants et lieu',
    tags: ['réunion'],
    preview: ['# {{titre}}'],
    flashcard_count: 0,
    variables: [
      { name: 'sujet', label: 'Sujet', required: true, default: '', placeholder: 'Point hebdo' },
      { name: 'lieu', label: 'Lieu', required: false, default: 'Visioconférence', placeholder: '' },
    ],
  };

  beforeEach(() => {
    vi.mocked(api.get).mockResolvedValue({ templates: [STARTER_WITH_VARS] });
  });

  it('opens an inline form instead of cloning immediately', async () => {
    const onClone = vi.fn().mockResolvedValue(undefined);
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    fireEvent.click(await screen.findByText('Compte rendu de réunion'));
    expect(onClone).not.toHaveBeenCalled();
    expect(screen.getByLabelText('templates.cloneTitleLabel')).toBeInTheDocument();
    expect(screen.getByLabelText('Sujet *')).toBeInTheDocument();
    const lieu = screen.getByLabelText('Lieu') as HTMLInputElement;
    expect(lieu.value).toBe('Visioconférence'); // default pre-filled
  });

  it('submits title and variables together', async () => {
    const onClone = vi.fn().mockResolvedValue(undefined);
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    fireEvent.click(await screen.findByText('Compte rendu de réunion'));
    fireEvent.change(screen.getByLabelText('templates.cloneTitleLabel'), {
      target: { value: 'Sync produit' },
    });
    fireEvent.change(screen.getByLabelText('Sujet *'), {
      target: { value: 'Roadmap Q1' },
    });
    fireEvent.click(screen.getByText('templates.cloneSubmit'));
    await waitFor(() => expect(onClone).toHaveBeenCalledWith(STARTER_WITH_VARS, {
      title: 'Sync produit',
      variables: { sujet: 'Roadmap Q1', lieu: 'Visioconférence' },
    }));
  });

  it('blocks submission with an inline error when a required field is empty', async () => {
    const onClone = vi.fn().mockResolvedValue(undefined);
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    fireEvent.click(await screen.findByText('Compte rendu de réunion'));
    fireEvent.click(screen.getByText('templates.cloneSubmit'));
    expect(await screen.findByText('templates.cloneRequiredError')).toBeInTheDocument();
    expect(onClone).not.toHaveBeenCalled();
  });

  it('cancel closes the form without cloning', async () => {
    const onClone = vi.fn().mockResolvedValue(undefined);
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    fireEvent.click(await screen.findByText('Compte rendu de réunion'));
    fireEvent.click(screen.getByText('templates.cloneCancel'));
    expect(screen.queryByLabelText('templates.cloneTitleLabel')).not.toBeInTheDocument();
    expect(onClone).not.toHaveBeenCalled();
  });

  it('still clones a starter without variables in one click', async () => {
    vi.mocked(api.get).mockResolvedValue({
      templates: [{ ...STARTER_WITH_VARS, id: 'no-vars', variables: undefined }],
    });
    const onClone = vi.fn().mockResolvedValue(undefined);
    render(<TemplateGallery onCloneStarterTemplate={onClone} />);
    fireEvent.click(await screen.findByText('Compte rendu de réunion'));
    await waitFor(() => expect(onClone).toHaveBeenCalledWith(
      { ...STARTER_WITH_VARS, id: 'no-vars', variables: undefined },
    ));
    expect(screen.queryByLabelText('templates.cloneTitleLabel')).not.toBeInTheDocument();
  });
});
