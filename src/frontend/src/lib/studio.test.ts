import { expect, it } from 'vitest';
import fr from '../i18n/locales/fr.json';
import { passages, studio } from './studio';

const source = {
  title: 'Jardin témoin <img src=x>', id: '00000000-0000-4000-8000-000000000503',
  content: Array.from({ length: 8 }, (_, i) =>
    '## Parcelle ' + i + '\n' + Array.from({ length: 25 }, (_, j) =>
      '- Jour ' + j + ' : la parcelle ' + i + ' a reçu ' + (i+j) + ' litres d’eau de pluie.').join('\n')).join('\n'),
  truncated: false,
};
const date = '2026-12-29T12:00:00.000Z';
const make = () => studio(source, fr.studio, date);

it('quotes the actual numbered lines in every artifact and escapes HTML', () => {
  const result = make();
  expect(result.segments).toHaveLength(8);
  expect(result.speech.length).toBeLessThanOrEqual(2400);
  for (const deck of [true, false]) {
    const doc = new DOMParser().parseFromString(result.html(deck), 'text/html');
    expect(doc.querySelector('img,link,iframe,script[src]')).toBeNull();
    expect(doc.querySelectorAll('section')).toHaveLength(deck ? 9 : 0);
    expect(doc.querySelectorAll('footer')).toHaveLength(deck ? 9 : 1);
    doc.querySelectorAll('footer').forEach(f => expect(f.textContent).toBe(result.origin));
    const cards = doc.querySelectorAll('article');
    expect(cards).toHaveLength(8);
    result.segments.forEach((s, i) => {
      expect(source.content.split('\n')[s.line - 1]).toBe(s.quote);
      expect(source.content).toContain(s.heading);
      expect(cards[i]!.textContent).toContain(s.citation);
      expect(cards[i]!.textContent).toContain(s.quote);
      expect(result.script).toContain(s.citation + ']\n« ' + s.quote + ' »');
      expect(result.speech).toContain(s.quote);
    });
  }
});
it('drops cut lines, fenced code and oversized lines, preserves a numeric fact', () => {
  const content = ['~~~','code','~~~','a'.repeat(261),'Point','12 % en juin','fin'].join('\n');
  expect(passages({ ...source, content, truncated: true }).map(p => p.quote)).toEqual(['Point', '12 % en juin']);
});
it('measures extraction and serialization independently for each format', () => {
  console.log('dummy chars / bytes', source.content.length, new TextEncoder().encode(source.content).length);
  for (const format of ['script','info','slides']) {
    const times = [];
    let file = '';
    for (let i = 0; i < 101; i++) {
      const start = performance.now();
      const result = make();
      file = format === 'script' ? result.script : result.html(format === 'slides');
      times.push(performance.now() - start);
    }
    console.log(format, 'median ms', times.sort((a,b) => a-b)[50], 'bytes', new TextEncoder().encode(file).length);
    expect(file).toContain(source.id);
  }
});

it('navigates the standalone file with arrows without external resources', () => {
  const doc = new DOMParser().parseFromString(make().html(true), 'text/html');
  const location = { hash: '' };
  // Execute only the static deck handler, with the parsed dummy document.
  new Function('document', 'location', doc.querySelector('script')!.textContent!)(doc, location);
  doc.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
  expect(location.hash).toBe('s1');
  expect(doc.getElementById(location.hash)).toBeTruthy();
});
