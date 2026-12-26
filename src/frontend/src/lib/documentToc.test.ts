import { marked } from 'marked';
import { describe, expect, it } from 'vitest';
import { addHeadingIds, extractToc } from './documentToc';

describe('extractToc', () => {
  it('prend H1-H3, ignore H4 et les blocs de code', () => {
    const md = ['# Titre', '## Section', '### Sous-section', '#### Trop profond',
      '```', '# Pas un titre', '```', '~~~', '## Non plus', '~~~', '## Après'].join('\n');
    expect(extractToc(md).map(i => [i.level, i.text])).toEqual([
      [1, 'Titre'], [2, 'Section'], [3, 'Sous-section'], [2, 'Après'],
    ]);
  });
  it('déduplique les titres identiques et normalise les accents', () => {
    const items = extractToc('# Café\n## Café\n## Café\n## Déjà vu !');
    expect(items.map(i => i.slug)).toEqual(['cafe', 'cafe-2', 'cafe-3', 'deja-vu']);
  });
  it('nettoie liens et emphase', () => {
    expect(extractToc('## **Gras** et [lien](https://x.fr) `code`')[0])
      .toMatchObject({ text: 'Gras et lien code', slug: 'gras-et-lien-code' });
  });
  it('document sans titre = sommaire vide', () => {
    expect(extractToc('juste du texte')).toEqual([]);
  });
});

describe('addHeadingIds', () => {
  it('aligne les ids rendus sur les slugs du sommaire, doublons compris', () => {
    const html = '<h1>Café</h1><p>x</p><h2>Café</h2><h4>Ignoré</h4>';
    expect(addHeadingIds(html)).toBe(
      '<h1 id="toc-cafe">Café</h1><p>x</p><h2 id="toc-cafe-2">Café</h2><h4>Ignoré</h4>');
  });
});

describe('sommaire ↔ titres rendus (clic du sommaire)', () => {
  // marked échappe & < > " ' dans le HTML : les ids rendus doivent
  // retomber sur les mêmes slugs que le sommaire, sinon le clic sur
  // « L'équipe » ne trouve aucun #toc-… et ne fait rien.
  const renderedIds = (md: string) =>
    [...addHeadingIds(marked.parse(md, { async: false }) as string)
      .matchAll(/id="toc-([^"]+)"/g)].map(m => m[1]);

  it("apostrophes, esperluettes, guillemets et chevrons", () => {
    const md = "# L'équipe\n\n## R&D \"interne\"\n\n## Coût < 5 €\n\n## L'équipe";
    const slugs = extractToc(md).map(i => i.slug);
    expect(slugs).toEqual(['lequipe', 'rd-interne', 'cout-5', 'lequipe-2']);
    expect(renderedIds(md)).toEqual(slugs);
  });

  it('wikilink avec alias : le sommaire montre le libellé affiché', () => {
    const md = '## Voir [[Projets/Note|mon alias]]';
    const [item] = extractToc(md);
    expect(item).toMatchObject({ text: 'Voir mon alias', slug: 'voir-mon-alias' });
    // Rendu DocumentPad : le wikilink devient <a …>libellé</a> avant marked.
    const html = addHeadingIds('<h2>Voir <a class="wikilink">mon alias</a></h2>');
    expect(html).toContain('id="toc-voir-mon-alias"');
  });
});
