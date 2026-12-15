import { describe, it, expect } from 'vitest';
import { cleanForSpeech, chunkForSpeech } from './tts';
import { parseFlashcards } from './flashcards';

describe('cleanForSpeech', () => {
  it('strips markdown, timestamps, wikilinks and URLs', () => {
    const out = cleanForSpeech('# Titre\n[04:32] Voir [[Mon Pad|le pad]] et https://x.fr/a **gras**');
    expect(out).toContain('Titre');
    expect(out).toContain('le pad');
    expect(out).not.toContain('04:32');
    expect(out).not.toContain('https://');
    expect(out).not.toContain('*');
  });
});

describe('chunkForSpeech', () => {
  it('keeps every chunk under the browser-safe length', () => {
    const text = Array.from({ length: 30 }, (_, i) => `Phrase numero ${i} avec un peu de contenu dedans.`).join(' ');
    const chunks = chunkForSpeech(text);
    expect(chunks.length).toBeGreaterThan(3);
    expect(Math.max(...chunks.map(c => c.length))).toBeLessThanOrEqual(180);
    expect(chunks.join(' ')).toContain('Phrase numero 29');
  });

  it('hard-splits a single overlong sentence', () => {
    const chunks = chunkForSpeech('mot '.repeat(200).trim() + '.');
    expect(chunks.length).toBeGreaterThan(1);
    expect(Math.max(...chunks.map(c => c.length))).toBeLessThanOrEqual(180);
  });

  it('returns nothing for empty/markup-only text', () => {
    expect(chunkForSpeech('')).toEqual([]);
    expect(chunkForSpeech('[00:01] https://x.fr')).toEqual([]);
  });
});

describe('parseFlashcards', () => {
  it('parses Q/A pairs and ignores preamble', () => {
    const cards = parseFlashcards('Voici :\nQ: Quest-ce quun caloduc ?\nA: Un tube a chaleur.\n\nQ: Deuxieme ?\nA: Oui.');
    expect(cards).toHaveLength(2);
    expect(cards[0]).toEqual({ question: 'Quest-ce quun caloduc ?', answer: 'Un tube a chaleur.' });
  });
  it('drops a question without answer', () => {
    expect(parseFlashcards('Q: Orpheline ?')).toEqual([]);
  });
});
