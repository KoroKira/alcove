import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FlashcardStudio from './FlashcardStudio';
import { SharingPolicy, type Tab } from '../hooks/usePadTabs';

// Tests focus on behavior visible to the user: sees the doc list, can select
// one, can extract cards, keep/discard them into the persisted queue
// (#119), sees the front/back of a card, can rate it, sees the next card.
// Everything network-shaped is mocked at the fetch layer, routed by URL:
// extract decks, the review queue/save/grade endpoints.

function tab(overrides: Partial<Tab> = {}): Tab {
  return {
    id: 'pad-doc-1',
    title: 'Ma note',
    ownerId: 'user-1',
    sharingPolicy: SharingPolicy.PRIVATE,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    padType: 'document',
    ...overrides,
  };
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

const noop = () => {};

const TODAY = Math.floor(Date.now() / 86_400_000);

function serverCard(q: string, a: string, id: string) {
  return {
    id, pad_id: 'pad-1', pad_title: 'Doc A', question: q, answer: a,
    source_excerpt: null, source_timestamp_seconds: null, origin: 'extract',
    due_day: TODAY, stability: 0, difficulty: 0, reps: 0, lapses: 0,
    state: 'new', last_review_day: 0,
  };
}

/** Fetch mock routing the review API like the real backend would. */
function mockApi(decks: unknown, total = 0, extra?: { highlights?: unknown; quizDraft?: unknown }) {
  const calls: { url: string; body?: unknown }[] = [];
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url: String(url), body });
    if (String(url).includes('/api/ai/quiz/extract')) return jsonResponse(decks);
    if (String(url).includes('/api/pad/highlights/search')) {
      return jsonResponse(extra?.highlights ?? { items: [], more: false });
    }
    if (String(url).includes('/api/review/quiz/generate')) {
      return jsonResponse(extra?.quizDraft ?? { questions: [], sources_used: 0 });
    }
    if (String(url).includes('/api/review/queue')) {
      return jsonResponse({ cards: [], total, due: 0, today: TODAY });
    }
    if (String(url).includes('/api/review/cards') && init?.method === 'POST'
        && !String(url).includes('/grade')) {
      const cards = (body.cards as { question: string; answer: string; format?: string; format_data?: unknown }[])
        .map((c, i) => ({
          ...serverCard(c.question, c.answer, `srv-${i}`),
          format: c.format ?? 'open', format_data: c.format_data ?? null,
        }));
      return jsonResponse({ cards, created: cards.length, existing: 0 });
    }
    if (String(url).includes('/grade')) {
      return jsonResponse({ card: { ...serverCard('Q', 'A', 'srv-0'), reps: 1, due_day: TODAY + 3 } });
    }
    return jsonResponse({});
  }) as unknown as typeof fetch;
  return calls;
}

/** Extract, then confirm the keep/discard step with everything kept. */
async function extractAndKeepAll(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByText('Doc A'));
  await user.click(screen.getByRole('button', { name: /flashcardStudio.extractQa/ }));
  const add = await screen.findByRole('button', { name: /flashcardStudio.addToQueue/ });
  await user.click(add);
}


beforeEach(() => vi.restoreAllMocks());
afterEach(() => vi.restoreAllMocks());

describe('FlashcardStudio', () => {
  it('requests only counts until the user starts reviewing', async () => {
    const calls = mockApi([], 1);
    render(<FlashcardStudio tabs={[]} onClose={noop} onSelectPad={noop} />);
    fireEvent.click(await screen.findByRole('button', { name: /flashcardStudio.reviewQueue/ }));
    await screen.findByText(/flashcardStudio.queueEmpty/);
    const queue = calls.filter(call => call.url.includes('/api/review/queue'));
    expect(queue).toHaveLength(2);
    expect(queue[0]?.url).toContain('counts_only=true');
    expect(queue[1]?.url).toContain('due_only=false');
    expect(queue[1]?.url).not.toContain('counts_only');
  });

  it('lists selectable document pads (and hides non-document pads)', () => {
    render(
      <FlashcardStudio
        tabs={[
          tab({ id: 'pad-1', title: 'Doc A' }),
          tab({ id: 'pad-2', title: 'Doc B' }),
          tab({ id: 'pad-3', title: 'A canvas', padType: 'canvas' }),
        ]}
        onClose={noop}
        onSelectPad={noop}
      />,
    );

    expect(screen.getByText('Doc A')).toBeInTheDocument();
    expect(screen.getByText('Doc B')).toBeInTheDocument();
    expect(screen.queryByText('A canvas')).not.toBeInTheDocument();
  });

  it('empty-state guides the user before any extraction', () => {
    render(<FlashcardStudio tabs={[]} onClose={noop} onSelectPad={noop} />);
    expect(screen.getByText(/flashcardStudio.noDocuments/)).toBeInTheDocument();
    // Both action buttons exist but stay disabled with no selection.
    expect(screen.getByRole('button', { name: /flashcardStudio.extractQa/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /flashcardStudio.generateAi/ })).toBeDisabled();
  });

  it('extract → keep/discard → shows first card front only, then reveals back on click', async () => {
    const calls = mockApi({
      decks: [{
        padId: 'pad-1', padName: 'Doc A', cards: [
          { q: 'Capitale de la France ?', a: 'Paris' },
          { q: '2 + 2 ?', a: '4' },
        ],
      }],
    });

    const user = userEvent.setup();
    render(
      <FlashcardStudio
        tabs={[tab({ id: 'pad-1', title: 'Doc A' })]}
        onClose={noop}
        onSelectPad={noop}
      />,
    );

    // Keep/discard step first: both cards listed, both kept by default.
    await user.click(screen.getByText('Doc A'));
    await user.click(screen.getByRole('button', { name: /flashcardStudio.extractQa/ }));
    expect(await screen.findByText(/flashcardStudio.keepTitle/)).toBeInTheDocument();
    expect(screen.getByText('Capitale de la France ?')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /flashcardStudio.addToQueue/ }));
    // The kept cards were saved to the persisted queue with provenance.
    const save = calls.find(c => c.url.includes('/api/review/cards'));
    expect(save).toBeTruthy();
    expect((save!.body as { cards: { pad_id: string }[] }).cards[0]!.pad_id).toBe('pad-1');

    // Card order is shuffled — assert on whichever question shows first.
    // Answer text is present in the DOM (back of the flip card) but the
    // "reveal" hint only appears while un-flipped.
    const firstQ = await waitFor(() => {
      const el =
        screen.queryByText(/Capitale de la France/) ||
        screen.queryByText(/2 \+ 2/);
      expect(el).not.toBeNull();
      return el!;
    });
    expect(screen.getByText(/flashcardStudio.clickReveal/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /flashcardStudio.ratingAgain/ })).not.toBeInTheDocument();

    // Reveal — Raté / Dur / Bien / Facile appear.
    await user.click(firstQ.closest('.fc-studio__card')!);
    await waitFor(() => expect(screen.getByRole('button', { name: /flashcardStudio.ratingAgain/ })).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /flashcardStudio.ratingHard/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /flashcardStudio.ratingGood/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /flashcardStudio.ratingEasy/ })).toBeInTheDocument();
  });

  it('lets keyboard users reveal the answer with Enter or Space', async () => {
    mockApi({
      decks: [{ padId: 'pad-1', padName: 'Doc A', cards: [{ q: 'Capitale de la France ?', a: 'Paris' }] }],
    });
    const user = userEvent.setup();
    render(<FlashcardStudio tabs={[tab({ id: 'pad-1', title: 'Doc A' })]} onClose={noop} onSelectPad={noop} />);
    await extractAndKeepAll(user);

    const card = await waitFor(() => {
      const el = document.querySelector<HTMLElement>('.fc-studio__card');
      expect(el).not.toBeNull();
      return el!;
    });
    expect(card).toHaveAttribute('role', 'button');
    expect(card).toHaveAttribute('tabindex', '0');
    expect(screen.queryByRole('button', { name: /flashcardStudio.ratingAgain/ })).not.toBeInTheDocument();

    card.focus();
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByRole('button', { name: /flashcardStudio.ratingAgain/ })).toBeInTheDocument());
  });

  it('answering "Bien" advances the queue and persists the grade server-side', async () => {
    const calls = mockApi({
      decks: [{
        padId: 'pad-1', padName: 'Doc A', cards: [
          { q: 'Q1', a: 'A1' },
          { q: 'Q2', a: 'A2' },
        ],
      }],
    });

    const user = userEvent.setup();
    render(
      <FlashcardStudio
        tabs={[tab({ id: 'pad-1', title: 'Doc A' })]}
        onClose={noop}
        onSelectPad={noop}
      />,
    );

    await extractAndKeepAll(user);

    // Server queue order is due-first; both are due today, keep order.
    const firstCard = await waitFor(() => {
      const q1 = screen.queryByText('Q1');
      const q2 = screen.queryByText('Q2');
      const found = q1 || q2;
      expect(found).not.toBeNull();
      return found!;
    });
    const firstText = firstCard.textContent;
    expect(screen.getByText(/1 \/ 2/)).toBeInTheDocument(); // progress "1 / 2"

    // Reveal + rate the current card as Good.
    await user.click(firstCard.closest('.fc-studio__card')!);
    await user.click(await screen.findByRole('button', { name: /flashcardStudio.ratingGood/ }));

    // Progress advanced to "2 / 2".
    await waitFor(() => expect(screen.getByText(/2 \/ 2/)).toBeInTheDocument());
    // The other card is now on screen (and it's a different question).
    const secondCard = firstText === 'Q1' ? 'Q2' : 'Q1';
    expect(screen.getByText(secondCard)).toBeInTheDocument();

    // The grade was posted to the persisted queue (rating 3 = Good).
    await waitFor(() => {
      const grade = calls.find(c => c.url.includes('/grade'));
      expect(grade).toBeTruthy();
      expect((grade!.body as { rating: number }).rating).toBe(3);
    });
  });

  it('keyboard loop: Space reveals, 1-4 grades, hints shown on buttons (#33)', async () => {
    const calls = mockApi({
      decks: [{
        padId: 'pad-1', padName: 'Doc A', cards: [
          { q: 'Q1', a: 'A1' },
          { q: 'Q2', a: 'A2' },
        ],
      }],
    });
    const user = userEvent.setup();
    render(<FlashcardStudio tabs={[tab({ id: 'pad-1', title: 'Doc A' })]} onClose={noop} onSelectPad={noop} />);
    await extractAndKeepAll(user);
    const card = await waitFor(() => {
      const el = document.querySelector<HTMLElement>('.fc-studio__card');
      expect(el).not.toBeNull();
      return el!;
    });
    // Focus lands on the card so the loop starts without a click.
    await waitFor(() => expect(document.activeElement).toBe(card));
    expect(card).toHaveAttribute('aria-keyshortcuts', 'Space Enter');

    // A digit before revealing must not grade anything.
    fireEvent.keyDown(window, { key: '3', code: 'Digit3' });
    expect(screen.queryByRole('button', { name: /flashcardStudio.ratingAgain/ })).not.toBeInTheDocument();
    expect(calls.some(c => c.url.includes('/grade'))).toBe(false);

    // Space reveals; every rating button shows its digit.
    await user.keyboard(' ');
    await waitFor(() => expect(screen.getByRole('button', { name: /flashcardStudio.ratingAgain/ })).toBeInTheDocument());
    for (const [name, digit] of [
      [/flashcardStudio.ratingAgain/, '1'],
      [/flashcardStudio.ratingHard/, '2'],
      [/flashcardStudio.ratingGood/, '3'],
      [/flashcardStudio.ratingEasy/, '4'],
    ] as const) {
      const btn = screen.getByRole('button', { name });
      expect(btn).toHaveAttribute('aria-keyshortcuts', digit);
      expect(btn.querySelector('kbd')?.textContent).toBe(digit);
    }

    // Typing guard: digits typed in the topic field do not grade.
    const topic = document.querySelector<HTMLInputElement>('.fc-studio__topic-input')!;
    topic.focus();
    fireEvent.keyDown(topic, { key: '3', code: 'Digit3' });
    expect(screen.getByText(/1 \/ 2/)).toBeInTheDocument();
    expect(calls.some(c => c.url.includes('/grade'))).toBe(false);

    // AZERTY physical Digit3 (unshifted key is a quote) grades Good.
    fireEvent.keyDown(window, { key: '"', code: 'Digit3' });
    await waitFor(() => expect(screen.getByText(/2 \/ 2/)).toBeInTheDocument());
    await waitFor(() => {
      const grade = calls.find(c => c.url.includes('/grade'));
      expect(grade).toBeTruthy();
      expect((grade!.body as { rating: number }).rating).toBe(3);
    });

    // Next card: focus is back on the card, Enter reveals, 1 grades Again
    // and the session ends.
    const card2 = document.querySelector<HTMLElement>('.fc-studio__card')!;
    await waitFor(() => expect(document.activeElement).toBe(card2));
    await user.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByRole('button', { name: /flashcardStudio.ratingAgain/ })).toBeInTheDocument());
    fireEvent.keyDown(window, { key: '1', code: 'Digit1' });
    await waitFor(() => expect(screen.getByText(/flashcardStudio.sessionDone/)).toBeInTheDocument());
    await waitFor(() => {
      const grades = calls.filter(c => c.url.includes('/grade'));
      expect(grades).toHaveLength(2);
      expect((grades[1]!.body as { rating: number }).rating).toBe(1);
    });
  });

  it('shows an error when the backend returns no Q/A pairs', async () => {
    mockApi({ decks: [] });

    const user = userEvent.setup();
    render(
      <FlashcardStudio
        tabs={[tab({ id: 'pad-1', title: 'Doc A' })]}
        onClose={noop}
        onSelectPad={noop}
      />,
    );

    await user.click(screen.getByText('Doc A'));
    await user.click(screen.getByRole('button', { name: /flashcardStudio.extractQa/ }));

    await waitFor(() => expect(screen.getByText(/flashcardStudio.noQaFound/)).toBeInTheDocument());
  });

  // Multi-format quiz generation (#496): source = a highlight, not a pad.
  // Validation gate: nothing reaches the queue until the kept draft is
  // explicitly saved; a card the user never confirms is simply never sent.
  it('generates a multi-format draft from a highlight and only saves what is kept', async () => {
    const calls = mockApi({ decks: [] }, 0, {
      highlights: {
        items: [{
          id: 'hl-1', pad_id: 'pad-1', title: 'Doc A',
          quote: "La thermodynamique étudie les transferts d'énergie.",
          comment: '', mine: true, prefix: '', suffix: '', start: 0, end: 10,
        }],
        more: false,
      },
      quizDraft: {
        questions: [{
          format: 'qcm',
          question: '(QCM) La ____ étudie les transferts.',
          answer: 'thermodynamique',
          pad_id: 'pad-1', pad_title: 'Doc A', highlight_id: 'hl-1',
          source_excerpt: "La thermodynamique étudie les transferts d'énergie.",
          format_data: { options: ['thermodynamique', 'biologie', 'chimie', 'physique'], correct_index: 0 },
        }],
        sources_used: 1,
      },
    });

    const user = userEvent.setup();
    render(<FlashcardStudio tabs={[]} onClose={noop} onSelectPad={noop} />);

    await user.click(screen.getByRole('button', { name: /flashcardStudio.quizSourceHighlights/ }));
    const highlightCheckbox = await screen.findByText(/thermodynamique/);
    await user.click(highlightCheckbox.closest('label')!.querySelector('input')!);

    await user.click(screen.getByRole('button', { name: /flashcardStudio.quizGenerate/ }));
    expect(await screen.findByText(/flashcardStudio.keepTitle/)).toBeInTheDocument();
    expect(screen.getByText('(QCM) La ____ étudie les transferts.')).toBeInTheDocument();
    expect(screen.getByText('thermodynamique', { selector: 'li' })).toBeInTheDocument();

    // Discard it instead of keeping it: no save call must follow.
    const keepCheckbox = screen.getByRole('checkbox', { name: '(QCM) La ____ étudie les transferts.' });
    await user.click(keepCheckbox); // uncheck
    await user.click(screen.getByRole('button', { name: /flashcardStudio.discardAll/ }));
    expect(calls.some(c => c.url.includes('/api/review/cards') && c.body)).toBe(false);
  });

  it('saves a kept multi-format draft with its format_data intact', async () => {
    const calls = mockApi({ decks: [] }, 0, {
      highlights: { items: [{
        id: 'hl-1', pad_id: 'pad-1', title: 'Doc A',
        quote: 'Un passage suffisamment long pour générer une question.',
        comment: '', mine: true, prefix: '', suffix: '', start: 0, end: 10,
      }], more: false },
      quizDraft: {
        questions: [{
          format: 'cloze', question: 'Un ____ suffisamment long.', answer: 'passage',
          pad_id: 'pad-1', pad_title: 'Doc A', highlight_id: 'hl-1',
          source_excerpt: 'Un passage suffisamment long pour générer une question.',
          format_data: { blank: 'passage' },
        }],
        sources_used: 1,
      },
    });

    const user = userEvent.setup();
    render(<FlashcardStudio tabs={[]} onClose={noop} onSelectPad={noop} />);
    await user.click(screen.getByRole('button', { name: /flashcardStudio.quizSourceHighlights/ }));
    const item = await screen.findByText(/passage suffisamment/);
    await user.click(item.closest('label')!.querySelector('input')!);
    await user.click(screen.getByRole('button', { name: /flashcardStudio.quizGenerate/ }));
    await screen.findByText(/flashcardStudio.keepTitle/);
    await user.click(screen.getByRole('button', { name: /flashcardStudio.addToQueue/ }));

    const save = await waitFor(() => {
      const found = calls.find(c => c.url.includes('/api/review/cards') && c.body
        && (c.body as { cards?: unknown[] }).cards);
      expect(found).toBeTruthy();
      return found!;
    });
    const saved = (save.body as { cards: { format?: string; format_data?: unknown; pad_id?: string }[] }).cards[0]!;
    expect(saved.format).toBe('cloze');
    expect(saved.format_data).toEqual({ blank: 'passage' });
    expect(saved.pad_id).toBe('pad-1');
  });
});
