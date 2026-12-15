import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import QuizModal from './QuizModal';

// #120: quiz errors are pre-checked at the end and feed the FSRS queue.
const questions = [
  { q: 'Question ratée ?', a: 'Réponse A' },
  { q: 'Question réussie ?', a: 'Réponse B' },
];

beforeEach(() => vi.restoreAllMocks());
afterEach(() => vi.restoreAllMocks());

describe('QuizModal → review queue', () => {
  it('pre-checks errors only and posts kept results with pad provenance', async () => {
    const calls: { url: string; body?: unknown }[] = [];
    globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({
        url: String(url),
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      });
      return new Response(
        JSON.stringify({ cards: [], created: 1, existing: 0, graded: 1 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }) as unknown as typeof fetch;

    const user = userEvent.setup();
    render(
      <QuizModal
        questions={questions}
        onClose={() => {}}
        padId="pad-9"
        padTitle="Cours thermo"
      />,
    );

    // Q1 wrong, Q2 correct.
    await user.click(screen.getByRole('button', { name: /ai.quizReveal/ }));
    await user.click(screen.getByRole('button', { name: /ai.quizReview/ }));
    await user.click(screen.getByRole('button', { name: /ai.quizReveal/ }));
    await user.click(screen.getByRole('button', { name: /ai.quizCorrect/ }));

    const wrongBox = await screen.findByLabelText('Question ratée ?');
    const rightBox = screen.getByLabelText('Question réussie ?');
    expect(wrongBox).toBeChecked();
    expect(rightBox).not.toBeChecked();

    await user.click(screen.getByRole('button', { name: /ai.quizAddToQueue/ }));
    await waitFor(() => expect(screen.getByText(/ai.quizSavedToQueue/)).toBeInTheDocument());

    const post = calls.find(c => c.url.includes('/api/review/quiz-results'));
    expect(post).toBeTruthy();
    const body = post!.body as {
      pad_id: string; pad_title: string;
      results: { question: string; correct: boolean }[];
    };
    expect(body.pad_id).toBe('pad-9');
    expect(body.pad_title).toBe('Cours thermo');
    expect(body.results).toEqual([
      { question: 'Question ratée ?', answer: 'Réponse A', correct: false },
    ]);
  });
});
