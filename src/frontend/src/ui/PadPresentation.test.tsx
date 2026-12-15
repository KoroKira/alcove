import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PadPresentation, { buildDocumentSlides, buildKanbanSlides } from './PadPresentation';
import type { KanbanData } from '../pad/KanbanPad';

const fallback = (i: number) => `Slide ${i + 1}`;

describe('buildDocumentSlides', () => {
  it('splits on headings and --- rules, extracting speaker notes', () => {
    const slides = buildDocumentSlides(
      '# Intro\n\nBonjour.\n<!-- notes: sourire -->\n\n## Suite\n\nContenu.\n\n---\n\nFin sans titre.',
      fallback,
    );
    expect(slides.map(s => s.label)).toEqual(['Intro', 'Suite', 'Slide 3']);
    expect(slides[0]?.notes).toBe('sourire');
    expect(slides[0]?.markdown).not.toContain('notes:');
    expect(slides[2]?.markdown).toContain('Fin sans titre.');
  });

  it('does not split inside fenced code blocks', () => {
    const slides = buildDocumentSlides('# Code\n\n```md\n---\n## pas un titre\n```\n', fallback);
    expect(slides).toHaveLength(1);
  });

  it('returns no slides for an empty document', () => {
    expect(buildDocumentSlides('  \n\n', fallback)).toEqual([]);
  });
});

describe('buildKanbanSlides', () => {
  const data: KanbanData = {
    columns: [
      {
        id: 'todo',
        title: 'À faire',
        cards: [{ id: 'c1', title: 'Relire', desc: 'Point sensible', labels: ['urgent'] }],
      },
      { id: 'done', title: 'Terminé', cards: [] },
    ],
  };
  const labels = {
    overview: 'Vue d’ensemble',
    cardsCount: (n: number) => `${n} cartes`,
    untitledColumn: 'Sans titre',
    untitledCard: 'Sans titre',
  };

  it('builds an overview then one slide per column, desc as notes', () => {
    const slides = buildKanbanSlides(data, labels);
    expect(slides.map(s => s.label)).toEqual(['Vue d’ensemble', 'À faire', 'Terminé']);
    expect(slides[0]?.markdown).toContain('1 cartes');
    expect(slides[1]?.column?.cards[0]?.title).toBe('Relire');
    expect(slides[1]?.notes).toContain('Point sensible');
  });

  it('returns no slides for an empty board', () => {
    expect(buildKanbanSlides({ columns: [] }, labels)).toEqual([]);
  });
});

describe('PadPresentation', () => {
  const slides = buildDocumentSlides('# Un\n\nA.\n<!-- speaker: note un -->\n\n## Deux\n\nB.', fallback);

  it('navigates with arrows, Space, Home/End and exits on Escape', () => {
    const onClose = vi.fn();
    render(<PadPresentation title="Démo" slides={slides} onClose={onClose} />);
    expect(screen.getByRole('dialog')).toHaveFocus();
    expect(screen.getByText('presentation.counter:1:2:Un')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'ArrowRight' });
    expect(screen.getByText('presentation.counter:2:2:Deux')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: ' ' }); // already last: stays
    expect(screen.getByText('presentation.counter:2:2:Deux')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Home' });
    expect(screen.getByText('presentation.counter:1:2:Un')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'End' });
    fireEvent.keyDown(window, { key: 'ArrowLeft' });
    expect(screen.getByText('presentation.counter:1:2:Un')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('toggles speaker notes with N and the button (aria-pressed)', async () => {
    const user = userEvent.setup();
    render(<PadPresentation title="Démo" slides={slides} onClose={vi.fn()} />);
    expect(screen.queryByText('note un')).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'n' });
    expect(screen.getByText('note un')).toBeInTheDocument();

    const toggle = screen.getByRole('button', { name: 'presentation.toggleNotes' });
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    await user.click(toggle);
    expect(screen.queryByText('note un')).not.toBeInTheDocument();
  });

  it('renders kanban cards read-only and an empty state without slides', () => {
    const kanban = buildKanbanSlides(
      { columns: [{ id: 'a', title: 'Col', cards: [{ id: 'c', title: 'Carte', dueDate: '2026-12-20' }] }] },
      { overview: 'Aperçu', cardsCount: n => `${n}`, untitledColumn: 'x', untitledCard: 'y' },
    );
    const { unmount } = render(<PadPresentation title="Board" slides={kanban} onClose={vi.fn()} />);
    fireEvent.keyDown(window, { key: 'ArrowRight' });
    expect(screen.getByText('Carte')).toBeInTheDocument();
    expect(screen.getByText('2026-12-20')).toBeInTheDocument();
    unmount();

    render(<PadPresentation title="Vide" slides={[]} onClose={vi.fn()} />);
    expect(screen.getAllByText('presentation.empty').length).toBeGreaterThan(0);
  });

  it('sanitizes markdown HTML', () => {
    const evil = buildDocumentSlides('# X\n\n<script>alert(1)</script>\n\nTexte.', fallback);
    const { container } = render(<PadPresentation title="X" slides={evil} onClose={vi.fn()} />);
    expect(container.querySelector('script')).toBeNull();
    expect(screen.getByText('Texte.')).toBeInTheDocument();
  });
});
