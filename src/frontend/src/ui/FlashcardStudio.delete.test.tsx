import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FlashcardStudio from './FlashcardStudio';
import { ConfirmProvider, ToastProvider } from './primitives';

// Deleting a flashcard (audit friction 2026-12-17): the backend DELETE
// /api/review/cards/{id} existed with no UI. The studio now asks first,
// deletes server-side, and offers a 12 s undo that re-saves the card
// with its FSRS state. A failed DELETE keeps the card and says so.

const TODAY = Math.floor(Date.now() / 86_400_000);
const noop = () => {};

function serverCard(q: string, a: string, id: string) {
  return {
    id, pad_id: 'pad-1', pad_title: 'Doc A', question: q, answer: a,
    source_excerpt: null, source_timestamp_seconds: null, origin: 'extract',
    due_day: TODAY, stability: 2.5, difficulty: 5, reps: 3, lapses: 1,
    state: 'review', last_review_day: TODAY - 2,
  };
}

function mockApi(deleteStatus = 200) {
  const calls: { url: string; method: string; body?: unknown }[] = [];
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url: String(url), method: init?.method ?? 'GET', body });
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), {
      status, headers: { 'Content-Type': 'application/json' },
    });
    if (String(url).includes('/api/review/queue')) {
      return json({
        cards: [serverCard('Capitale ?', 'Paris', 'srv-1'), serverCard('2 + 2 ?', '4', 'srv-2')],
        total: 2, due: 2, today: TODAY,
      });
    }
    if (String(url).includes('/api/review/cards/') && init?.method === 'DELETE') {
      return json(deleteStatus === 200 ? { deleted: true } : { detail: 'boom' }, deleteStatus);
    }
    if (String(url).endsWith('/api/review/cards') && init?.method === 'POST') {
      return json({ cards: [serverCard('Capitale ?', 'Paris', 'srv-9')], created: 1, existing: 0 });
    }
    return json({});
  }) as unknown as typeof fetch;
  return calls;
}

async function openQueueSession(user: ReturnType<typeof userEvent.setup>) {
  render(
    <ToastProvider>
      <ConfirmProvider>
        <FlashcardStudio tabs={[]} onClose={noop} onSelectPad={noop} />
      </ConfirmProvider>
    </ToastProvider>,
  );
  await user.click(await screen.findByRole('button', { name: /flashcardStudio.reviewQueue/ }));
  expect(await screen.findByText('Capitale ?')).toBeInTheDocument();
}

afterEach(() => vi.restoreAllMocks());

describe('FlashcardStudio card deletion', () => {
  it('asks before deleting, naming the card; cancel deletes nothing', async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    await openQueueSession(user);

    await user.click(screen.getByRole('button', { name: /flashcardStudio.deleteCard/ }));
    const dialog = screen.getByRole('dialog', { name: 'flashcardStudio.deleteCardTitle' });
    expect(within(dialog).getByText('flashcardStudio.deleteCardMessage:Capitale ?')).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'common.cancel' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText('Capitale ?')).toBeInTheDocument();
    expect(calls.some(c => c.method === 'DELETE')).toBe(false);
  });

  it('deletes server-side after confirmation, moves to the next card, undo restores it with FSRS state', async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    await openQueueSession(user);

    await user.click(screen.getByRole('button', { name: /flashcardStudio.deleteCard/ }));
    const dialog = screen.getByRole('dialog', { name: 'flashcardStudio.deleteCardTitle' });
    await user.click(within(dialog).getByRole('button', { name: 'flashcardStudio.deleteCard' }));

    expect(await screen.findByText('2 + 2 ?')).toBeInTheDocument();
    expect(screen.queryByText('Capitale ?')).not.toBeInTheDocument();
    expect(calls).toContainEqual(expect.objectContaining({
      url: '/api/review/cards/srv-1', method: 'DELETE',
    }));

    await user.click(screen.getByRole('button', { name: 'flashcardStudio.undoDelete' }));

    expect(await screen.findByText('Capitale ?')).toBeInTheDocument();
    const restore = calls.find(c => c.method === 'POST' && c.url.endsWith('/api/review/cards'));
    expect(restore?.body).toMatchObject({
      cards: [{
        question: 'Capitale ?', answer: 'Paris',
        fsrs: { stability: 2.5, difficulty: 5, reps: 3, lapses: 1, state: 'review' },
      }],
    });
  });

  it('keeps the card and shows an error when the DELETE fails', async () => {
    mockApi(500);
    const user = userEvent.setup();
    await openQueueSession(user);

    await user.click(screen.getByRole('button', { name: /flashcardStudio.deleteCard/ }));
    const dialog = screen.getByRole('dialog', { name: 'flashcardStudio.deleteCardTitle' });
    await user.click(within(dialog).getByRole('button', { name: 'flashcardStudio.deleteCard' }));

    expect(await screen.findByText('flashcardStudio.cardDeleteFailed')).toBeInTheDocument();
    expect(screen.getByText('Capitale ?')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'flashcardStudio.undoDelete' })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: /flashcardStudio.deleteCard/ })).not.toBeDisabled());
  });
});
