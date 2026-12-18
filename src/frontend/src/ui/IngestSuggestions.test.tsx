import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import IngestSuggestions, { type IngestSelection } from './IngestSuggestions';
import { generateFlashcards } from '../lib/aiPrompts';

const backend = {
  folder: { folder: 'Spatial', is_new: false, support: 2 },
  tags: [{ tag: 'thermique', reason: 'mentioned' }],
  neighbours: [
    { pad_id: '1', title: 'Caloducs', folder: 'Spatial', similarity: 0.91, basis: 'semantic' },
    { pad_id: '2', title: 'Mèches', folder: 'Spatial', similarity: 0.88, basis: 'semantic' },
  ],
  basis: 'semantic',
};

vi.mock('../api/client', () => ({
  apiFetch: vi.fn(async () => new Response(JSON.stringify(backend), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })),
}));
vi.mock('../lib/aiPrompts', () => ({
  suggestTags: vi.fn(async () => ['capillaire']),
  generateFlashcards: vi.fn(async () => 'Q: Question un ?\nA: Réponse un.\n\nQ: Question deux ?\nA: Réponse deux.'),
}));
vi.mock('../hooks/useOllama', () => ({
  resolveAvailableChatModel: vi.fn(async () => 'llama3.2'),
}));

describe('IngestSuggestions', () => {
  it('proposes folder/tags/questions and only reports the validated selection', async () => {
    const selections: IngestSelection[] = [];
    render(
      <IngestSuggestions
        title="Imbibition capillaire"
        markdown="La thermique des caloducs."
        lang="fr"
        onChange={(s) => selections.push(s)}
      />,
    );

    // Questions arrive with keep/discard; folder needs its own accept.
    expect(await screen.findByText('Question un ?')).toBeInTheDocument();
    expect(screen.getByText('Question deux ?')).toBeInTheDocument();
    await waitFor(() => {
      const last = selections[selections.length - 1]!;
      expect(last.cards).toHaveLength(2);
      expect(last.tags).toEqual(expect.arrayContaining(['thermique', 'capillaire']));
      expect(last.folder).toBeNull();
    });

    // #255: AI-proposed tags carry the provenance mark (model known)
    // right in the tags block, not only under the generated cards.
    const tagsMark = document.querySelector('.ingest-suggest__tags .ai-output-mark');
    expect(tagsMark).toBeTruthy();
    expect(tagsMark!.textContent).toContain('ai.generatedOutput');
    expect(tagsMark!.textContent).toContain('llama3.2');

    // Discard one card, drop one tag chip, accept the folder.
    fireEvent.click(screen.getAllByRole('button', { name: 'addFromLink.suggestDiscard' })[0]!);
    fireEvent.click(screen.getByRole('button', { name: /capillaire/ }));
    fireEvent.click(screen.getByRole('button', { name: 'addFromLink.suggestFolderAccept' }));

    await waitFor(() => {
      const last = selections[selections.length - 1]!;
      expect(last.cards).toEqual([{ question: 'Question deux ?', answer: 'Réponse deux.' }]);
      expect(last.tags).toEqual(['thermique']);
      expect(last.folder).toBe('Spatial');
    });
  });

  it('marks AI tags even when no flashcard was generated (#255)', async () => {
    vi.mocked(generateFlashcards).mockResolvedValueOnce('');
    render(
      <IngestSuggestions
        title="Tags seuls"
        markdown="La thermique des caloducs."
        lang="fr"
        onChange={vi.fn()}
      />,
    );
    const chip = await screen.findByRole('button', { name: /capillaire/ });
    expect(chip).toBeInTheDocument();
    await waitFor(() => {
      const mark = document.querySelector('.ingest-suggest__tags .ai-output-mark');
      expect(mark).toBeTruthy();
      expect(mark!.textContent).toContain('ai.generatedOutput');
      expect(mark!.textContent).toContain('llama3.2');
    });
    // No generated card, so no second mark under the cards label.
    expect(document.querySelector('.ingest-suggest__cards .ai-output-mark')).toBeNull();
  });
});
