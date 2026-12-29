import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { buildBookmarkletHref, extractUrl, parseCaptureParams } from './capture';

const parse = (qs: string) => parseCaptureParams(new URLSearchParams(qs));

describe('parseCaptureParams', () => {
  it('reads the share-target params as-is', () => {
    expect(parse('url=https%3A%2F%2Fexample.com%2Fa&title=Hi&text=Note')).toEqual({
      url: 'https://example.com/a',
      text: 'Note',
      title: 'Hi',
    });
  });

  it('promotes a link embedded in shared text (Android share sheet)', () => {
    const draft = parse('text=' + encodeURIComponent('Regarde ça https://example.com/x).'));
    expect(draft.url).toBe('https://example.com/x');
    expect(draft.text).toContain('Regarde ça');
  });

  it('still honours the legacy bookmarklet ?add= param', () => {
    expect(parse('add=https%3A%2F%2Fexample.com%2Fold').url).toBe('https://example.com/old');
  });

  it('never treats a non-http scheme as a capturable link', () => {
    const draft = parse('url=' + encodeURIComponent('javascript:alert(1)'));
    expect(draft.url).toBe('');
    expect(draft.text).toBe('javascript:alert(1)');
  });

  it('returns an empty draft for a bare /capture visit', () => {
    expect(parse('')).toEqual({ url: '', text: '', title: '' });
  });
});

describe('extractUrl', () => {
  it('strips trailing punctuation', () => {
    expect(extractUrl('(voir https://example.com/a, merci)')).toBe('https://example.com/a');
    expect(extractUrl('aucun lien')).toBe('');
  });
});

describe('buildBookmarkletHref', () => {
  it('targets /capture with url, title and selection', () => {
    const href = buildBookmarkletHref('https://app-alcove.codicam.fr');
    expect(href.startsWith('javascript:')).toBe(true);
    expect(href).toContain('https://app-alcove.codicam.fr/capture?url=');
    expect(href).toContain('getSelection');
    expect(href).toContain('document.title');
  });
});

it('registers the GET share preview in the PWA manifest', () => {
  const config = readFileSync('vite.config.mts', 'utf8');
  expect(config).toMatch(/share_target:\s*\{\s*action: '\/capture\/share',\s*method: 'GET',\s*enctype: 'application\/x-www-form-urlencoded',\s*params: \{ title: 'title', text: 'text', url: 'url' \}/);
});
