import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import TemplateGallery, { type StarterTemplate } from './TemplateGallery';
import { api } from '../api/client';

vi.mock('../api/client', () => ({
  api: { get: vi.fn() },
}));

const STARTERS: StarterTemplate[] = [
  {
    id: 'project-kanban', category: 'project', pad_type: 'kanban',
    title: 'Kanban de projet', description: 'Quatre colonnes prêtes',
    tags: ['projet'], preview: ['Backlog (2)'], flashcard_count: 0,
  },
  {
    id: 'study-flashcards', category: 'study', pad_type: 'document',
    title: 'Révision par flashcards', description: '8 cartes FSRS',
    tags: ['études'], preview: ['Réviser efficacement'], flashcard_count: 8,
  },
];

beforeEach(() => {
  vi.mocked(api.get).mockResolvedValue({ templates: STARTERS });
});

/** jsdom has no layout: fake a 3-column grid so Up/Down geometry runs. */
function layoutGrid(cards: HTMLElement[]) {
  cards.forEach((el, i) => {
    const left = (i % 3) * 200;
    const top = Math.floor(i / 3) * 200;
    el.getBoundingClientRect = () => ({
      left, top, right: left + 180, bottom: top + 180,
      width: 180, height: 180, x: left, y: top,
      toJSON: () => ({}),
    }) as DOMRect;
  });
}

describe('TemplateGallery keyboard grid (#33)', () => {
  it('arrows walk the cards, Home/End jump to the ends, focus only', async () => {
    const onCanvas = vi.fn();
    const { container } = render(<TemplateGallery onCreateCanvasTemplate={onCanvas} />);
    await screen.findByText('Kanban de projet');
    const cards = Array.from(container.querySelectorAll<HTMLElement>('.tpl-gallery__card'));
    expect(cards.length).toBeGreaterThan(6);
    layoutGrid(cards);

    cards[0]!.focus();
    fireEvent.keyDown(cards[0]!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(cards[1]);
    fireEvent.keyDown(cards[1]!, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(cards[4]);
    fireEvent.keyDown(cards[4]!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(cards[3]);
    fireEvent.keyDown(cards[3]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(cards[0]);
    fireEvent.keyDown(cards[0]!, { key: 'End' });
    expect(document.activeElement).toBe(cards.at(-1));
    fireEvent.keyDown(cards.at(-1)!, { key: 'Home' });
    expect(document.activeElement).toBe(cards[0]);
    // Navigation never creates anything.
    expect(onCanvas).not.toHaveBeenCalled();
  });

  it('ArrowDown from search enters the grid, ArrowUp from first row returns', async () => {
    const { container } = render(<TemplateGallery />);
    await screen.findByText('Kanban de projet');
    const cards = Array.from(container.querySelectorAll<HTMLElement>('.tpl-gallery__card'));
    layoutGrid(cards);
    const search = screen.getByLabelText('templates.gallerySearch');

    search.focus();
    fireEvent.keyDown(search, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(cards[0]);
    fireEvent.keyDown(cards[0]!, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(search);
  });
});
