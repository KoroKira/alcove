import { describe, expect, it } from 'vitest';
import { cleanSnippet } from './plainText';

describe('cleanSnippet', () => {
  it('strips heading, bold and wiki-link syntax', () => {
    expect(cleanSnippet('## Jalon **alpha** prévu, voir [[Roadmap|la roadmap]]'))
      .toBe('Jalon alpha prévu, voir la roadmap');
  });

  it('keeps link labels and image alt text, drops URLs', () => {
    expect(cleanSnippet('Doc [ici](https://example.com/x) ![schéma](img.png)'))
      .toBe('Doc ici schéma');
  });

  it('flattens lists, checkboxes, quotes and code', () => {
    expect(cleanSnippet('> - [ ] relire `pad_search.py`\n- [x] fait\n1. ensuite'))
      .toBe('relire pad_search.py fait ensuite');
  });

  it('turns table rows into middot-separated text', () => {
    expect(cleanSnippet('| Nom | État |\n| --- | --- |\n| Alpha | prêt |'))
      .toBe('Nom · État · Alpha · prêt');
  });

  it('keeps #tags and snake_case identifiers intact', () => {
    expect(cleanSnippet('Note #recherche sur le champ updated_at du pad'))
      .toBe('Note #recherche sur le champ updated_at du pad');
  });

  it('collapses whitespace and drops HTML', () => {
    expect(cleanSnippet('a <b>gras</b>\n\n  b\t c')).toBe('a gras b c');
  });

  it('returns empty string for pure syntax', () => {
    expect(cleanSnippet('## \n---\n')).toBe('');
  });
});

it('drops only leading metadata before formatting an excerpt', () => {
  const fields = 'title: "<img>"\ntags: [<script>]\ncreatedAt: Thu Jul 10 2025';
  for (const header of [fields, `---\n${fields}\n---`]) {
    expect(cleanSnippet(header + '\n\n## Corps utile')).toBe('Corps utile');
  }
  expect(cleanSnippet('title: exemple')).toBe('title: exemple');
});
