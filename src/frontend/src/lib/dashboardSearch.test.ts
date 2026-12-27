import { describe, it, expect } from 'vitest';
import {
  contentHitsByPad,
  highlightParts,
  matchesTextQuery,
  titleMatchesQuery,
} from './dashboardSearch';
import type { ApiSearchResult } from '../api/client';

const result = (overrides: Partial<ApiSearchResult> = {}): ApiSearchResult => ({
  pad_id: 'pad-1',
  pad_name: 'Note',
  name_match: false,
  matches: [{ element_id: 'e1', text: 'le mot zanzibar est ici', excerpt: '…le mot **zanzibar** est ici…' }],
  ...overrides,
});

describe('contentHitsByPad', () => {
  it('indexes content matches with a cleaned excerpt and a count', () => {
    const hits = contentHitsByPad([
      result({
        matches: [
          { element_id: 'e1', text: 'x', excerpt: '## Titre\nle mot **zanzibar** ici' },
          { element_id: 'e2', text: 'y', excerpt: 'zanzibar encore' },
        ],
      }),
    ]);
    expect(hits.get('pad-1')).toEqual({
      excerpt: 'Titre le mot zanzibar ici',
      matchCount: 2,
    });
  });

  it('skips name-only hits (the local title filter already shows them)', () => {
    const hits = contentHitsByPad([result({ name_match: true, matches: [] })]);
    expect(hits.size).toBe(0);
  });

  it('falls back to the match text when the excerpt is empty', () => {
    const hits = contentHitsByPad([
      result({ matches: [{ element_id: 'e1', text: 'zanzibar brut', excerpt: '' }] }),
    ]);
    expect(hits.get('pad-1')?.excerpt).toBe('zanzibar brut');
  });
});

describe('matchesTextQuery', () => {
  const pad = { id: 'pad-1', title: 'Courses de la semaine' };

  it('matches on title, case-insensitively, without any content hits', () => {
    expect(matchesTextQuery(pad, 'COURSES', null)).toBe(true);
    expect(titleMatchesQuery(pad.title, 'semaine')).toBe(true);
  });

  it('matches a body-only word once the full-text hits land', () => {
    const hits = contentHitsByPad([result()]);
    expect(matchesTextQuery(pad, 'zanzibar', hits)).toBe(true);
  });

  it('does not match a body-only word while hits are still in flight', () => {
    expect(matchesTextQuery(pad, 'zanzibar', null)).toBe(false);
  });

  it('does not leak hits across pads', () => {
    const hits = contentHitsByPad([result({ pad_id: 'other-pad' })]);
    expect(matchesTextQuery(pad, 'zanzibar', hits)).toBe(false);
  });

  it('empty query matches everything', () => {
    expect(matchesTextQuery(pad, '  ', null)).toBe(true);
  });
});

describe('highlightParts', () => {
  it('marks every case-insensitive occurrence', () => {
    expect(highlightParts('Zanzibar et zanzibar', 'zanzibar')).toEqual([
      { text: 'Zanzibar', match: true },
      { text: ' et ', match: false },
      { text: 'zanzibar', match: true },
    ]);
  });

  it('treats query characters literally, never as regex', () => {
    expect(highlightParts('prix (HT) puis (HT)', '(HT)')).toEqual([
      { text: 'prix ', match: false },
      { text: '(HT)', match: true },
      { text: ' puis ', match: false },
      { text: '(HT)', match: true },
    ]);
  });

  it('returns the text untouched when there is no match or no query', () => {
    expect(highlightParts('rien ici', 'zanzibar')).toEqual([
      { text: 'rien ici', match: false },
    ]);
    expect(highlightParts('rien ici', ' ')).toEqual([
      { text: 'rien ici', match: false },
    ]);
  });
});

it('matches accents both ways without treating markup as a pattern', () => {
  expect(titleMatchesQuery('Reunión', 'réunion')).toBe(true);
  expect(titleMatchesQuery('Reunion', 'Réunion')).toBe(true);
  expect(titleMatchesQuery('Réunion', '<img>')).toBe(false);
});

it('highlights accented text without changing its spelling', () => {
  expect(highlightParts('Reunión', 'réunion')).toEqual([{ text: 'Reunión', match: true }]);
});
