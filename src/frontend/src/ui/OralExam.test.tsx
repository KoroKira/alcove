import { afterEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import FlashcardStudio from './FlashcardStudio';
import { localDictation } from '../lib/localDictation';

const card = { id: 'item', question: 'Capitale ?', answer: 'Paris', pad_id: 'doc',
  pad_title: 'France', source_excerpt: 'Paris est la capitale.', reps: 7 };

function start(cards = [card]) {
  const grades: unknown[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes('/grade')) grades.push(JSON.parse(String(init?.body)));
    return Response.json(url.includes('/grade') ? { card } : { cards, total: cards.length, due: cards.length });
  }));
  const source = vi.fn();
  render(<FlashcardStudio tabs={[]} onClose={vi.fn()} onSelectPad={source} />);
  fireEvent.click(screen.getByText('oral507.start'));
  return { grades, source };
}

afterEach(() => vi.unstubAllGlobals());

it('never starts legacy recognition, grades only on explicit validation and advances once', async () => {
  const legacy = vi.fn();
  vi.stubGlobal('SpeechRecognition', legacy);
  const { grades } = start();
  await screen.findByText('oral507.noMic');
  expect(legacy).not.toHaveBeenCalled();
  expect(screen.queryByText(card.answer)).toBeNull();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Lyon' } });
  fireEvent.click(screen.getByText('oral507.correct'));
  expect(screen.getByText(card.answer)).toBeTruthy();
  expect(screen.getByText(card.source_excerpt)).toBeTruthy();
  expect(grades).toEqual([]);
  const button = screen.getByText('flashcardStudio.ratingAgain');
  fireEvent.click(button);
  fireEvent.click(button);
  fireEvent.click(await screen.findByText('oral507.next'));
  expect(screen.getByText(/oral507.summary/)).toBeTruthy();
  expect(grades).toEqual([{ rating: 1, expected_reps: 7, today: expect.any(Number) }]);
});

it('dictates locally, allows edits, opens the cited pad and abandons without grading', async () => {
  const available = vi.fn(async () => 'available');
  const abort = vi.fn();
  class Device {
    static available = available;
    get processLocally() { return this.local; }
    set processLocally(value) { this.local = value; }
    local = false;
    abort = abort;
    onresult = vi.fn();
    onend = vi.fn();
    start() {
      expect(this.local).toBe(true);
      this.onresult({ results: [[{ transcript: 'Pari' }]] });
      this.onend();
    }
  }
  vi.stubGlobal('SpeechRecognition', Device);
  const { source, grades } = start();
  fireEvent.click(await screen.findByText('oral507.dictate'));
  expect(available).toHaveBeenCalledWith({ langs: ['fr-FR'], processLocally: true });
  fireEvent.change(screen.getByDisplayValue('Pari'), { target: { value: 'Paris' } });
  fireEvent.click(screen.getByText('oral507.correct'));
  expect(screen.getByDisplayValue('Paris')).toBeTruthy();
  fireEvent.click(screen.getByText(/oral507.source/));
  expect(source).toHaveBeenCalledWith('doc');
  fireEvent.click(screen.getByText('oral507.quit'));
  expect(abort).toHaveBeenCalled();
  expect(grades).toEqual([]);
});

it('rejects missing language packs and a flag that cannot be enabled', async () => {
  class Unavailable {
    static available = vi.fn(async () => 'downloadable');
    get processLocally() { return false; }
    set processLocally(_value: boolean) { /* ignored */ }
  }
  vi.stubGlobal('SpeechRecognition', Unavailable);
  expect(await localDictation('fr-FR')).toBeNull();
  Unavailable.available.mockResolvedValue('available');
  expect(await localDictation('fr-FR')).toBeNull();
});

it('returns from an empty session', async () => {
  start([]);
  await screen.findByText('oral507.empty');
  fireEvent.click(screen.getByText('oral507.back'));
  expect(screen.getByText('oral507.start')).toBeTruthy();
});

it('reads and replays with the local voice and keeps text entry after a microphone error', async () => {
  const local = { lang: 'fr-FR', localService: true };
  const synth = {
    getVoices: () => [{ lang: 'fr-FR', localService: false }, local],
    speak: vi.fn(), resume: vi.fn(), cancel: vi.fn(),
  };
  vi.stubGlobal('speechSynthesis', synth);
  vi.stubGlobal('SpeechSynthesisUtterance', class { constructor(public text: string) {} });
  vi.stubGlobal('SpeechRecognition', class {
    static available = async () => 'available';
    get processLocally() { return true; }
    set processLocally(_value: boolean) { /* local only */ }
    onerror = vi.fn();
    start() { this.onerror(); }
    abort() {}
  });
  const { grades } = start();
  fireEvent.click(await screen.findByText('oral507.replay'));
  expect(synth.speak).toHaveBeenCalledTimes(2);
  for (const [utterance] of synth.speak.mock.calls) {
    expect(utterance.voice).toBe(local);
    expect(utterance.text).toBe(card.question);
  }
  fireEvent.click(await screen.findByText('oral507.dictate'));
  expect(screen.getByRole('alert').textContent).toBe('oral507.micError');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Paris' } });
  fireEvent.click(screen.getByText('oral507.correct'));
  fireEvent.click(screen.getByText('oral507.quit'));
  expect(grades).toEqual([]);
});
