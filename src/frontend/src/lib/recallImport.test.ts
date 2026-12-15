import { describe, expect, it, vi } from 'vitest';
import {
  importRecallCards,
  importRecallExport,
  normalizeSourceUrl,
  parseRecallCard,
} from './recallImport';

/**
 * Fixture synthétique réaliste de l'export Markdown Recall : aucune donnée
 * privée. Recall ne documente pas le schéma interne des fichiers, donc la
 * fixture couvre les variantes plausibles (frontmatter, métadonnées en
 * tête, note nue, wikilinks) plus les cas de déduplication.
 */
const VIDEO_CARD = `---
title: "Comprendre les embeddings en 12 minutes"
source_url: https://www.youtube.com/watch?v=abc123XYZ&utm_source=newsletter
created_at: 2026-03-04T10:20:30Z
tags: [ia/embeddings, "#rag"]
---
# Comprendre les embeddings en 12 minutes

## Résumé
Les embeddings projettent le texte dans un espace vectoriel.
Voir aussi [[Recherche hybride]] et [[RAG local.md|le RAG local]].
`;

const ARTICLE_CARD = `# Le prix du silicium

Source: https://example.com/articles/silicium?fbclid=xyz
Created: 2026-05-01
Tags: #industrie #semi-conducteurs

Analyse du marché, chiffres à l'appui.
`;

const BARE_NOTE = `Idée de projet : scanner de briques

Notes personnelles sans source ni tag, prises à la volée.
`;

const DUPLICATE_VIDEO = `---
title: "Comprendre les embeddings en 12 minutes (copie)"
source: https://youtu.be/abc123XYZ?si=partage
tags: [ia]
---
# Copie

Même vidéo, autre résumé.
`;

const EMPTY_CARD = `---
title: "Carte vide"
---
`;

describe('parseRecallCard', () => {
  it('maps frontmatter title, source, date, nested tags and wikilinks', async () => {
    const card = await parseRecallCard('export/Embeddings.md', VIDEO_CARD);
    expect(card.title).toBe('Comprendre les embeddings en 12 minutes');
    expect(card.sourceUrl).toContain('youtube.com/watch?v=abc123XYZ');
    expect(card.date).toBe('2026-03-04');
    expect(card.type).toBe('video');
    expect(card.tags).toEqual(['ia/embeddings', 'rag']);
    expect(card.untriaged).toBe(false);
    expect(card.folder).toBe('Recall/export');
    expect(card.content).toContain('[[Recherche hybride]]');
    expect(card.content).toContain('[[RAG local|le RAG local]]');
    expect(card.content).toContain('Provenance Recall');
    expect(card.content).toContain('**Type** : video');
  });

  it('reads inline Source/Created/Tags metadata and strips those lines', async () => {
    const card = await parseRecallCard('Silicium.md', ARTICLE_CARD);
    expect(card.title).toBe('Le prix du silicium');
    expect(card.sourceUrl).toBe('https://example.com/articles/silicium?fbclid=xyz');
    expect(card.date).toBe('2026-05-01');
    expect(card.type).toBe('article');
    expect(card.tags).toEqual(['industrie', 'semi-conducteurs']);
    expect(card.content).not.toContain('Tags: #industrie');
    expect(card.content).toContain('Analyse du marché');
  });

  it('flags a bare note as untriaged and falls back to the filename', async () => {
    const card = await parseRecallCard('Idée scanner.md', BARE_NOTE);
    expect(card.title).toBe('Idée scanner');
    expect(card.type).toBe('note');
    expect(card.sourceUrl).toBeUndefined();
    expect(card.untriaged).toBe(true);
  });

  it('truncates long titles to 100 chars and keeps the full title in provenance', async () => {
    const long = 'Un titre de vidéo extrêmement long '.repeat(5).trim();
    const card = await parseRecallCard('long.md', `---\ntitle: "${long}"\n---\nCorps.`);
    expect(card.title.length).toBeLessThanOrEqual(100);
    expect(card.fullTitle).toBe(long);
    expect(card.content).toContain(`**Titre complet** : ${long}`);
  });

  it('preserves unknown frontmatter properties in the provenance block', async () => {
    const card = await parseRecallCard('x.md', '---\ntitle: X\nrecall_id: card-42\n---\nCorps.');
    expect(card.content).toContain('**recall_id** : card-42');
  });
});

describe('normalizeSourceUrl', () => {
  it('equates youtu.be and youtube watch URLs and drops tracking params', () => {
    expect(normalizeSourceUrl('https://youtu.be/abc123XYZ?si=x'))
      .toBe(normalizeSourceUrl('https://www.youtube.com/watch?v=abc123XYZ&utm_source=n'));
    expect(normalizeSourceUrl('https://Example.com/a/?utm_medium=m&b=1'))
      .toBe('https://example.com/a?b=1');
  });
});

describe('importRecallCards', () => {
  it('creates pads with provenance tags in one request and reports duplicates/skips', async () => {
    const cards = await Promise.all([
      parseRecallCard('Embeddings.md', VIDEO_CARD),
      parseRecallCard('Silicium.md', ARTICLE_CARD),
      parseRecallCard('Idée scanner.md', BARE_NOTE),
      parseRecallCard('Copie.md', DUPLICATE_VIDEO),
      parseRecallCard('Vide.md', EMPTY_CARD),
    ]);
    let nextId = 0;
    const request = vi.fn().mockImplementation(async () => ({
      ok: true, status: 200, json: async () => ({ id: `pad-${++nextId}` }),
    })) as unknown as typeof fetch;

    const report = await importRecallCards(cards, {
      existing: [{ display_name: 'Le prix du silicium', source_url: 'https://example.com/articles/silicium', tags: [] }],
      request,
    });

    expect(report).toMatchObject({ total: 5, created: 2, duplicates: 2, skipped: 1, errors: 0, untriaged: 1 });
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    expect(calls).toHaveLength(2);
    const bodies = calls.map(call => JSON.parse((call[1] as RequestInit).body as string));
    const video = bodies.find(b => b.display_name.includes('embeddings'));
    expect(video).toMatchObject({ folder: 'Recall', tags: ['recall/import', 'ia/embeddings', 'rag'] });
    expect(video.source_url).toContain('youtube.com');
    const note = bodies.find(b => b.display_name === 'Idée scanner');
    expect(note.tags).toEqual(['recall/import', 'recall/non-trié']);
    expect(note.source_url).toBeUndefined();
    // Clés d'idempotence déterministes et distinctes.
    const keys = calls.map(call => new Headers((call[1] as RequestInit).headers).get('Idempotency-Key'));
    expect(keys[0]).toMatch(/^recall-import-[0-9a-f]{64}$/);
    expect(keys[0]).not.toBe(keys[1]);
    const duplicate = report.results.find(r => r.status === 'duplicate' && r.sourcePath === 'Copie.md');
    expect(duplicate?.reason).toContain('même URL');
  });

  it('deduplicates identical content and already-imported titles without URL', async () => {
    const cards = await Promise.all([
      parseRecallCard('Idée scanner.md', BARE_NOTE),
      parseRecallCard('b.md', BARE_NOTE),
      parseRecallCard('Idée scanner.md', 'Autre contenu, même titre.'),
    ]);
    const request = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ id: 'pad-1' }),
    }) as unknown as typeof fetch;
    const report = await importRecallCards(cards, {
      existing: [{ display_name: 'Idée scanner', source_url: null, tags: ['recall/import'] }],
      request,
    });
    // 1re : titre déjà importé ; b.md : contenu identique ; 3e : titre déjà importé.
    expect(report).toMatchObject({ created: 0, duplicates: 3, errors: 0 });
    expect(request).not.toHaveBeenCalled();
  });

  it('keeps going after a server error and counts it', async () => {
    const cards = await Promise.all([
      parseRecallCard('Embeddings.md', VIDEO_CARD),
      parseRecallCard('Silicium.md', ARTICLE_CARD),
    ]);
    const request = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 503, json: async () => ({ detail: 'Storage unavailable' }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ id: 'pad-ok' }) }) as unknown as typeof fetch;
    const report = await importRecallCards(cards, { request });
    expect(report).toMatchObject({ created: 1, errors: 1 });
    expect(report.results.find(r => r.status === 'error')?.reason).toBe('Storage unavailable');
  });
});

describe('importRecallExport', () => {
  it('expands a Recall zip, strips the root folder and fetches existing pads', async () => {
    const JSZip = (await import('jszip')).default;
    const zip = new JSZip();
    zip.file('recall-export/Embeddings.md', VIDEO_CARD);
    zip.file('recall-export/Silicium.md', ARTICLE_CARD);
    zip.file('recall-export/__MACOSX/._Embeddings.md', 'junk');
    zip.file('recall-export/cover.png', 'binary');
    const blob = await zip.generateAsync({ type: 'blob' });

    const request = vi.fn().mockImplementation(async (url: string) => {
      if (url === '/api/v1/pads') return { ok: true, status: 200, json: async () => [] };
      return { ok: true, status: 200, json: async () => ({ id: `pad-${Math.random()}` }) };
    }) as unknown as typeof fetch;

    const report = await importRecallExport([new File([blob], 'recall-export.zip')], { request });
    expect(report).toMatchObject({ total: 2, created: 2, duplicates: 0, errors: 0 });
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    const bodies = calls.filter(c => c[0] === '/api/pad/new')
      .map(c => JSON.parse((c[1] as RequestInit).body as string));
    expect(bodies.every(b => b.folder === 'Recall')).toBe(true);
  });
});
