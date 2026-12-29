import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { ListenQueue } from './listenQueue';
import { getTTSState, stopTTS } from './tts';

vi.mock('../api/client', () => ({ api: { post: vi.fn() } }));
const post = vi.mocked(api.post);
const id = (n: number) => '12345678-1234-1234-1234-' + String(n).padStart(12, '0');
const first = id(1), second = id(2), third = id(3);
const posts = Object.fromEntries(Array.from({ length: 51 }, (_, n) =>
  [id(n + 1), { title: 'Private title', summary: true }]));
const local = { lang: 'fr-FR', localService: true };
const remote = { lang: 'fr-FR', localService: false };
const synth = {
  speak: vi.fn(), pause: vi.fn(), resume: vi.fn(), cancel: vi.fn(),
  getVoices: vi.fn(() => [remote, local]),
};
const last = () => synth.speak.mock.calls.at(-1)![0];
let queue: ListenQueue;
let disconnect: () => void;

beforeEach(async () => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.stubGlobal('SpeechSynthesisUtterance', class { constructor(public text: string) {} });
  vi.stubGlobal('speechSynthesis', synth);
  queue = new ListenQueue('owner', vi.fn());
  disconnect = queue.connect();
  post.mockResolvedValueOnce(posts);
  await queue.open(first);
});

afterEach(() => {
  disconnect();
  stopTTS();
  vi.unstubAllGlobals();
});

it('bounds, orders and deduplicates references without storing titles or sharing accounts', () => {
  queue.add(first, 'document');
  for (let n = 1; n <= 51; n++) queue.add(id(n), 'document');
  expect(queue.cursor.items).toHaveLength(50);
  expect(queue.message).toBe('full');
  queue.move(0, 1);
  expect(queue.cursor.items[0]).toBe(second + ':document');
  expect(queue.cursor.current).toBe(first + ':document');
  queue.remove(first + ':document');
  expect(queue.cursor.items).toHaveLength(49);
  expect(localStorage.getItem('alcove.listen.owner')).not.toContain('Private title');
  expect(new ListenQueue('stranger', vi.fn()).cursor.items).toEqual([]);
});

it('resumes a chunk after reload, ignores stale events, skips revoked access and chains a summary', async () => {
  queue.add(first, 'document');
  queue.add(second, 'document');
  queue.add(third, 'summary');
  const doc = { [first]: { text: 'a'.repeat(180) + '. Suite.' } };
  post.mockResolvedValueOnce(doc);
  await queue.toggle('fr');
  expect(last().voice).toBe(local);
  last().onend();
  const paused = last();
  queue.toggle('fr');
  expect(getTTSState()).toBe('paused');
  queue.toggle('fr');
  expect(getTTSState()).toBe('playing');
  queue.speed(1.5);
  paused.onend();
  expect(queue.cursor.offset).toBe(1);
  queue.toggle('fr');
  disconnect();
  queue = new ListenQueue('owner', vi.fn());
  disconnect = queue.connect();
  post.mockResolvedValueOnce(posts).mockResolvedValueOnce(doc).mockResolvedValueOnce({})
    .mockResolvedValueOnce({ [third]: { text: 'Résumé.' } });
  await queue.open(first);
  await queue.toggle('fr');
  expect(last().text).toBe(paused.text);
  last().onend();
  await vi.waitFor(() => expect(last().text).toBe('Résumé.'));
  expect(last().rate).toBe(1.5);
  expect(queue.cursor.items).not.toContain(second + ':document');
  last().onend();
  expect(queue.active).toBe(false);
  expect(queue.cursor.offset).toBe(0);
  expect(post).toHaveBeenCalledTimes(6);
  expect(post.mock.calls.every(([url]) => url === '/api/pad/listen')).toBe(true);
  expect(synth.speak.mock.calls.every(([u]) => u.voice.localService && u.text.length <= 180)).toBe(true);
});

it('refuses remote-only voices and discards a late response after stop', async () => {
  queue.add(first, 'document');
  post.mockResolvedValue({ [first]: { text: 'Secret' } });
  synth.getVoices.mockReturnValueOnce([remote]);
  await queue.toggle('fr');
  expect(queue.message).toBe('voice');
  const pending = queue.toggle('fr');
  queue.stop();
  await pending;
  expect(synth.speak).not.toHaveBeenCalled();
});
