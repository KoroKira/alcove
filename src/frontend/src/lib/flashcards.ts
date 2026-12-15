/** Parse the Q:/A: pairs generateFlashcards emits into structured cards,
 * so ingest can push suggested questions into the FSRS review queue
 * (POST /api/review/cards) instead of only pasting them as markdown. */
export interface SuggestedCard { question: string; answer: string }

export function parseFlashcards(raw: string): SuggestedCard[] {
  const cards: SuggestedCard[] = [];
  let question: string | null = null;
  for (const line of raw.split('\n')) {
    const trimmed = line.trim();
    if (/^Q\s*:/i.test(trimmed)) {
      question = trimmed.replace(/^Q\s*:\s*/i, '').trim();
    } else if (/^A\s*:/i.test(trimmed) && question) {
      const answer = trimmed.replace(/^A\s*:\s*/i, '').trim();
      if (answer) cards.push({ question, answer });
      question = null;
    }
  }
  return cards;
}
