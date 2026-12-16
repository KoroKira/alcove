import { describe, expect, it, vi } from 'vitest';
import { importObsidianFiles } from './obsidianImport';

function note(name: string, path: string, content: string): File {
  return {
    name,
    webkitRelativePath: path,
    text: vi.fn().mockResolvedValue(content),
  } as unknown as File;
}

describe('Obsidian import', () => {
  it('creates a populated document in its vault folder in one request', async () => {
    const request = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ id: 'pad-123' }),
    }) as unknown as typeof fetch;
    const progress = vi.fn();
    const files = [
      note('Overview.MD', 'My vault/Projects/Launch/Overview.MD', '# Launch'),
      note('photo.png', 'My vault/Projects/Launch/photo.png', 'binary'),
      note('settings.md', 'My vault/.obsidian/settings.md', 'private config'),
      note('deleted.md', 'My vault/.trash/deleted.md', 'deleted note'),
    ];

    const results = await importObsidianFiles(files, progress, request);

    expect(results).toHaveLength(1);
    expect(results[0]).toMatchObject({ name: 'Overview', sourceKey: 'My vault/Projects/Launch/Overview.MD', id: 'pad-123' });
    expect(results[0]!.idempotencyKey).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith('/api/pad/new', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({
        pad_type: 'document',
        display_name: 'Overview',
        content: '# Launch',
        folder: 'Projects/Launch',
      }),
    }));
    expect(progress).toHaveBeenCalledWith(1);
  });

  it('reports server failures and keeps processing subsequent notes', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 503,
        json: async () => ({ detail: 'Storage temporarily unavailable' }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ id: 'pad-456' }),
      }) as unknown as typeof fetch;

    const results = await importObsidianFiles([
      note('First.md', 'Vault/First.md', 'one'),
      note('Second.md', 'Vault/Second.md', 'two'),
    ], undefined, request);

    expect(results).toHaveLength(2);
    expect(results[0]).toMatchObject({ name: 'First', sourceKey: 'Vault/First.md', error: 'Storage temporarily unavailable' });
    expect(results[1]).toMatchObject({ name: 'Second', sourceKey: 'Vault/Second.md', id: 'pad-456' });
    expect(request).toHaveBeenCalledTimes(2);
  });

  it('marks a malformed successful response as an error instead of success', async () => {
    const request = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({}),
    }) as unknown as typeof fetch;

    const results = await importObsidianFiles([note('Note.md', 'Vault/Note.md', 'text')], undefined, request);

    expect(results).toHaveLength(1);
    expect(results[0]).toMatchObject({ name: 'Note', sourceKey: 'Vault/Note.md', error: 'Réponse serveur invalide : identifiant du pad absent' });
  });

  it('reuses the same idempotency key when retrying a failed note', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 503,
        json: async () => ({ detail: 'Storage temporarily unavailable' }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ id: 'pad-retried' }),
      }) as unknown as typeof fetch;
    const keys = new WeakMap<File, string>();
    const files = [note('Note.md', 'Vault/Note.md', 'same content')];

    const first = await importObsidianFiles(files, undefined, request, keys);
    const retry = await importObsidianFiles(files, undefined, request, keys);

    expect(first[0]).toMatchObject({ error: 'Storage temporarily unavailable' });
    expect(retry[0]).toMatchObject({ id: 'pad-retried' });
    const idempotencyHeader = (call: unknown[]) => {
      const init = call[1] as RequestInit;
      return new Headers(init.headers).get('Idempotency-Key');
    };
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    expect(idempotencyHeader(calls[0]!)).toBeTruthy();
    expect(idempotencyHeader(calls[1]!)).toBe(idempotencyHeader(calls[0]!));
  });
});

describe('frontmatter and wikilinks', () => {
  it('parses title, inline/block tags, aliases and preserves properties', async () => {
    const { parseMarkdownFrontmatter, transformImportedMarkdown } = await import('./obsidianImport');
    const parsed = parseMarkdownFrontmatter('---\ntitle: "Mon titre"\ntags: [projet, "#alcove"]\naliases:\n  - MT\nstatus: actif\n---\n# Corps\n');
    expect(parsed.title).toBe('Mon titre');
    expect(parsed.tags).toEqual(['projet', 'alcove']);
    expect(parsed.aliases).toEqual(['MT']);
    expect(parsed.properties).toEqual({ status: 'actif' });
    const transformed = transformImportedMarkdown('---\ntitle: T\naliases: [A]\n---\nVoir [[Autre.md#Section|lien]] et ![[img/photo.png]]');
    expect(transformed.content).toContain('[[Autre#Section|lien]]');
    expect(transformed.content).toContain('![photo.png](img/photo.png)');
    expect(transformed.content).toContain('Propriétés importées');
    expect(transformed.content).not.toContain('title: T');
  });

  it('maps frontmatter title and tags onto the created pad in one request', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ id: 'pad-1' }) }) as unknown as typeof fetch;
    const results = await importObsidianFiles(
      [note('fichier.md', 'Vault/fichier.md', '---\ntitle: Beau titre\ntags:\n  - x\n---\nCorps')],
      undefined, request,
    );
    expect(results[0]).toMatchObject({ name: 'Beau titre', id: 'pad-1', tags: ['x'] });
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    expect(calls).toHaveLength(1);
    expect(JSON.parse((calls[0]![1] as RequestInit).body as string)).toMatchObject({ display_name: 'Beau titre', content: 'Corps', tags: ['x'] });
  });
});

describe('vault zip', () => {
  it('expands notes, strips the common root and skips .obsidian', async () => {
    const JSZip = (await import('jszip')).default;
    const { expandVaultZip } = await import('./obsidianImport');
    const zip = new JSZip();
    zip.file('MyVault/Projects/Note.md', '# Note');
    zip.file('MyVault/Racine.md', '# Racine');
    zip.file('MyVault/.obsidian/config.md', 'secret');
    zip.file('MyVault/photo.png', 'binary');
    const blob = await zip.generateAsync({ type: 'blob' });
    const files = await expandVaultZip(new File([blob], 'vault.zip'));
    expect(files).toHaveLength(3);
    const paths = files.map(f => (f as File & { webkitRelativePath?: string }).webkitRelativePath).sort();
    expect(paths).toEqual(['vault/Projects/Note.md', 'vault/Racine.md', 'vault/photo.png']);
    expect(await files[0]!.text()).toContain('#');
  });
});

describe('Notion export import (lot 2)', () => {
  const ID = '1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d';
  const ID2 = '9f8e7d6c5b4a39281706f5e4d3c2b1a0';

  it('strips Notion ids from names and folders, preserves the id, rewrites relative links', async () => {
    const request = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ id: 'pad-n' }) }) as unknown as typeof fetch;
    const content = `# Ma page\n\nVoir [Sous-page](Ma%20page%20${ID}/Sous-page%20${ID2}.md) et [site](https://example.com) et [ancre](#section).`;
    const results = await importObsidianFiles(
      [note(`Ma page ${ID}.md`, `Export/Projet ${ID2}/Ma page ${ID}.md`, content)],
      undefined, request,
    );
    expect(results[0]).toMatchObject({ name: 'Ma page', id: 'pad-n', kind: 'document' });
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    const body = JSON.parse((calls[0]![1] as RequestInit).body as string);
    expect(body.display_name).toBe('Ma page');
    expect(body.folder).toBe('Projet');
    expect(body.content).toContain('[[Sous-page]]');
    expect(body.content).toContain('[site](https://example.com)');
    expect(body.content).toContain('[ancre](#section)');
    expect(body.content).toContain(`notion-id** : ${ID}`);
  });

  it('imports a Notion CSV database atomically and skips the duplicate view CSV', async () => {
    const request = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ id: 'pad-db' }) }) as unknown as typeof fetch;
    const csv = '\uFEFFNom,Statut,Note\n"Tâche, une",En cours,"dit ""oui"""\nDeux,Terminé,\n';
    const results = await importObsidianFiles([
      note(`Tâches ${ID}.csv`, `Export/Tâches ${ID}.csv`, 'Nom,Statut\nVue partielle,En cours\n'),
      note(`Tâches ${ID}_all.csv`, `Export/Tâches ${ID}_all.csv`, csv),
    ], undefined, request);
    expect(results).toHaveLength(2);
    expect(results[0]).toMatchObject({ name: 'Tâches', skipped: true });
    expect(results[1]).toMatchObject({ name: 'Tâches', id: 'pad-db', kind: 'database', rows: 2 });
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    expect(calls).toHaveLength(1);
    const body = JSON.parse((calls[0]![1] as RequestInit).body as string);
    expect(body.pad_type).toBe('database');
    expect(body.display_name).toBe('Tâches');
    expect(body.data.columns.map((c: { name: string }) => c.name)).toEqual(['Nom', 'Statut', 'Note']);
    expect(body.data.rows[0].cells).toEqual({ c1: 'Tâche, une', c2: 'En cours', c3: 'dit "oui"' });
    expect(body.data.rows[1].cells).toEqual({ c1: 'Deux', c2: 'Terminé', c3: '' });
  });

  it('parses semicolon CSV, duplicate/empty headers and ragged rows without losing cells', async () => {
    const { csvToDatabaseData, parseCsv } = await import('./obsidianImport');
    expect(parseCsv('a;b\n"1;2";3\n')).toEqual([['a', 'b'], ['1;2', '3']]);
    const data = csvToDatabaseData('Nom,Nom,\nUn,Deux,Trois,Quatre\nCinq\n');
    expect(data.columns.map(c => c.name)).toEqual(['Nom', 'Nom (2)', 'Colonne 3', 'Colonne 4']);
    expect(data.rows[0]!.cells).toEqual({ c1: 'Un', c2: 'Deux', c3: 'Trois', c4: 'Quatre' });
    expect(data.rows[1]!.cells).toEqual({ c1: 'Cinq', c2: '', c3: '', c4: '' });
    expect(() => csvToDatabaseData('')).toThrow('vide');
  });

  it('dry-run plan counts notes, databases, folders, duplicates and Notion ids', async () => {
    const { planVaultImport } = await import('./obsidianImport');
    const plan = planVaultImport([
      note(`Page ${ID}.md`, `Export/Dossier ${ID2}/Page ${ID}.md`, '# Page'),
      note('Libre.md', 'Export/Libre.md', '# Libre'),
      note(`Base ${ID}.csv`, `Export/Base ${ID}.csv`, 'A\n1\n'),
      note(`Base ${ID}_all.csv`, `Export/Base ${ID}_all.csv`, 'A\n1\n2\n'),
      note('photo.png', 'Export/photo.png', 'binary'),
      note('config.md', 'Export/.obsidian/config.md', 'secret'),
    ]);
    expect(plan).toEqual({
      notes: 2, htmlPages: 0, databases: 1, folders: 1, skippedDuplicates: 1, notionIds: 2,
      attachments: 1, attachmentBytes: 0, oversizedAttachments: 0, total: 4,
    });
  });

  it('re-importing unchanged content reuses the deterministic idempotency key', async () => {
    const request = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ id: 'pad-same' }) }) as unknown as typeof fetch;
    const first = await importObsidianFiles([note('Note.md', 'Vault/Note.md', 'même contenu')], undefined, request);
    const second = await importObsidianFiles([note('Note.md', 'Vault/Note.md', 'même contenu')], undefined, request);
    const changed = await importObsidianFiles([note('Note.md', 'Vault/Note.md', 'contenu édité')], undefined, request);
    expect(first[0]!.idempotencyKey).toMatch(/^vault-import-[0-9a-f]{48}$/);
    expect(second[0]!.idempotencyKey).toBe(first[0]!.idempotencyKey);
    expect(changed[0]!.idempotencyKey).not.toBe(first[0]!.idempotencyKey);
  });

  it('expands CSV databases from a Notion zip export', async () => {
    const JSZip = (await import('jszip')).default;
    const { expandVaultZip } = await import('./obsidianImport');
    const zip = new JSZip();
    zip.file(`Export/Page ${ID}.md`, '# Page');
    zip.file(`Export/Base ${ID}_all.csv`, 'Nom\nUn\n');
    zip.file('Export/image.png', 'binary');
    const blob = await zip.generateAsync({ type: 'blob' });
    const files = await expandVaultZip(new File([blob], 'notion.zip'));
    expect(files.map(f => f.name).sort()).toEqual([`Base ${ID}_all.csv`, `Page ${ID}.md`, 'image.png']);
  });
});

describe('attachments import (#35)', () => {
  const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]);
  const PDF = new TextEncoder().encode('%PDF-1.4 fake');

  function binary(name: string, path: string, bytes: Uint8Array, size = bytes.length): File {
    return {
      name,
      size,
      webkitRelativePath: path,
      arrayBuffer: vi.fn().mockResolvedValue(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength)),
      text: vi.fn().mockResolvedValue(''),
    } as unknown as File;
  }

  const okRequest = () => vi.fn().mockResolvedValue({
    ok: true, status: 200, json: async () => ({ id: 'pad-att' }),
  }) as unknown as typeof fetch;

  const bodyOf = (request: typeof fetch) => {
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    return JSON.parse((calls[0]![1] as RequestInit).body as string);
  };

  it('embeds a referenced image and PDF, keeps broken/unsupported links with warnings, dedupes repeats', async () => {
    const request = okRequest();
    const content = [
      '# Note',
      '![schéma](img/schema.png)',
      'Encore ![schéma](img/schema.png)',
      'Voir [[docs/rapport.pdf|le rapport]]',
      'Cassé ![absent](img/absent.png)',
      'Autre [doc](docs/notes.docx)',
      'Externe ![x](https://example.com/x.png)',
    ].join('\n');
    const results = await importObsidianFiles([
      note('Note.md', 'Vault/Projet/Note.md', content),
      binary('schema.png', 'Vault/Projet/img/schema.png', PNG),
      binary('rapport.pdf', 'Vault/Projet/docs/rapport.pdf', PDF),
      binary('notes.docx', 'Vault/Projet/docs/notes.docx', PDF),
    ], undefined, request);

    expect(results[0]).toMatchObject({ id: 'pad-att', attachments: 2 });
    expect(results[0]!.warning).toContain('introuvable : absent.png');
    expect(results[0]!.warning).toContain('non prise en charge : notes.docx');
    const body = bodyOf(request);
    const pngUri = `data:image/png;base64,${btoa(String.fromCharCode(...PNG))}`;
    expect(body.content.split(pngUri)).toHaveLength(3); // embedded twice, same URI
    expect(body.content).toContain('[le rapport](data:application/pdf;base64,');
    expect(body.content).toContain('![absent](img/absent.png)');
    expect(body.content).toContain('[doc](docs/notes.docx)');
    expect(body.content).toContain('![x](https://example.com/x.png)');
  });

  it('resolves Obsidian embeds by unique basename and reports ambiguous basenames', async () => {
    const request = okRequest();
    const results = await importObsidianFiles([
      note('Note.md', 'Vault/Note.md', '![[unique.png]] et ![[double.png]]'),
      binary('unique.png', 'Vault/assets/unique.png', PNG),
      binary('double.png', 'Vault/a/double.png', PNG),
      binary('double.png', 'Vault/b/double.png', PNG),
    ], undefined, request);
    expect(results[0]).toMatchObject({ attachments: 1 });
    expect(results[0]!.warning).toContain('ambiguë');
    const body = bodyOf(request);
    expect(body.content).toContain('![unique.png](data:image/png;base64,');
    expect(body.content).toContain('![double.png](double.png)');
  });

  it('keeps oversized attachments as links and reports them, never truncates', async () => {
    const request = okRequest();
    const results = await importObsidianFiles([
      note('Note.md', 'Vault/Note.md', '![gros](gros.png)'),
      binary('gros.png', 'Vault/gros.png', PNG, 5_000_000),
    ], undefined, request);
    expect(results[0]!.attachments).toBeUndefined();
    expect(results[0]!.warning).toContain('trop volumineuse : gros.png');
    expect(bodyOf(request).content).toContain('![gros](gros.png)');
  });

  it('attachment bytes join the idempotency key: same image replays, changed image differs', async () => {
    const request = okRequest();
    const mk = (bytes: Uint8Array) => [
      note('Note.md', 'Vault/Note.md', '![i](i.png)'),
      binary('i.png', 'Vault/i.png', bytes),
    ];
    const first = await importObsidianFiles(mk(PNG), undefined, request);
    const again = await importObsidianFiles(mk(PNG), undefined, request);
    const changed = await importObsidianFiles(mk(new Uint8Array([9, 9, 9])), undefined, request);
    expect(again[0]!.idempotencyKey).toBe(first[0]!.idempotencyKey);
    expect(changed[0]!.idempotencyKey).not.toBe(first[0]!.idempotencyKey);
  });

  it('dry-run plan counts attachments, bytes and oversized files', async () => {
    const { planVaultImport, MAX_ATTACHMENT_BYTES } = await import('./obsidianImport');
    const plan = planVaultImport([
      note('Note.md', 'Vault/Note.md', '# N'),
      binary('a.png', 'Vault/a.png', PNG),
      binary('b.pdf', 'Vault/b.pdf', PDF, MAX_ATTACHMENT_BYTES + 1),
      binary('c.docx', 'Vault/c.docx', PDF),
    ]);
    expect(plan.attachments).toBe(2);
    expect(plan.attachmentBytes).toBe(PNG.length + MAX_ATTACHMENT_BYTES + 1);
    expect(plan.oversizedAttachments).toBe(1);
  });

  it('imports attachments from a synthetic Notion/Obsidian zip fixture end to end', async () => {
    const JSZip = (await import('jszip')).default;
    const { expandVaultZip, planVaultImport } = await import('./obsidianImport');
    const zip = new JSZip();
    zip.file('Export/Page.md', '# Page\n\n![img](Page/img.png)\n\n[doc](Page/doc.pdf)\n\n![cassé](Page/absent.png)');
    zip.file('Export/Page/img.png', PNG);
    zip.file('Export/Page/doc.pdf', PDF);
    const blob = await zip.generateAsync({ type: 'blob' });
    const files = await expandVaultZip(new File([blob], 'export.zip'));
    expect(planVaultImport(files)).toMatchObject({ notes: 1, attachments: 2, oversizedAttachments: 0 });

    const request = okRequest();
    const results = await importObsidianFiles(files, undefined, request);
    expect(results[0]).toMatchObject({ id: 'pad-att', attachments: 2 });
    expect(results[0]!.warning).toContain('introuvable : absent.png');
    const body = bodyOf(request);
    expect(body.content).toContain('![img](data:image/png;base64,');
    expect(body.content).toContain('[doc](data:application/pdf;base64,');
  });
});

describe('Notion HTML export import (#35)', () => {
  const ID = '1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d';
  const ID2 = '9f8e7d6c5b4a39281706f5e4d3c2b1a0';
  const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]);

  const okRequest = () => vi.fn().mockResolvedValue({
    ok: true, status: 200, json: async () => ({ id: 'pad-html' }),
  }) as unknown as typeof fetch;
  const bodyOf = (request: typeof fetch) => {
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    return JSON.parse((calls[0]![1] as RequestInit).body as string);
  };
  function binary(name: string, path: string, bytes: Uint8Array): File {
    return {
      name, size: bytes.length, webkitRelativePath: path,
      arrayBuffer: vi.fn().mockResolvedValue(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength)),
      text: vi.fn().mockResolvedValue(''),
    } as unknown as File;
  }

  const page = `<!DOCTYPE html><html><head><title>Ma page</title>
    <style>body{color:red}</style></head><body>
    <article class="page sans"><header>
      <h1 class="page-title">Ma page</h1>
      <p class="page-description">Description courte</p>
      <table class="properties"><tbody>
        <tr><th>Statut</th><td>En cours</td></tr>
        <tr><th>Lien</th><td><a href="https://example.com">site</a></td></tr>
      </tbody></table>
    </header><div class="page-body">
      <h1>Section</h1><h2>Sous-section</h2>
      <p>Texte <strong>gras</strong>, <em>italique</em>, <code>code</code>,
         <a href="https://example.com/x">externe</a> et
         <a href="Ma%20page%20${ID}/Sous-page%20${ID2}.html">Sous-page</a>.</p>
      <ul><li>Un</li><li>Deux<ul><li>Imbriqué</li></ul></li></ul>
      <ol><li>Premier</li><li>Second</li></ol>
      <ul class="to-do-list"><li><input type="checkbox" checked/>Fait</li>
      <li><input type="checkbox"/>À faire</li></ul>
      <blockquote>Citation</blockquote>
      <pre><code class="language-ts">const x = 1;</code></pre>
      <hr/>
      <figure class="image"><a href="Ma%20page%20${ID}/schema.png"><img src="Ma%20page%20${ID}/schema.png" alt="schéma"/></a>
      <figcaption>Légende</figcaption></figure>
      <table><thead><tr><th>Nom</th><th>Valeur</th></tr></thead>
      <tbody><tr><td>a|b</td><td>1</td></tr></tbody></table>
      <details><summary>Toggle</summary><p>Contenu caché</p></details>
    </div></article></body></html>`;

  it('converts a Notion HTML page: title, headings, lists, links, table, properties, embedded image', async () => {
    const request = okRequest();
    const results = await importObsidianFiles([
      note(`Ma page ${ID}.html`, `Export/Ma page ${ID}.html`, page),
      binary('schema.png', `Export/Ma page ${ID}/schema.png`, PNG),
    ], undefined, request);
    expect(results[0]).toMatchObject({ name: 'Ma page', id: 'pad-html', kind: 'document', attachments: 1 });
    const body = bodyOf(request);
    expect(body.pad_type).toBe('document');
    expect(body.display_name).toBe('Ma page');
    expect(body.content).toContain('*Description courte*');
    expect(body.content).toContain('# Section');
    expect(body.content).toContain('## Sous-section');
    expect(body.content).toContain('**gras**');
    expect(body.content).toContain('[externe](https://example.com/x)');
    expect(body.content).toContain('[[Sous-page]]');
    expect(body.content).toContain('- Un');
    expect(body.content).toContain('  - Imbriqué');
    expect(body.content).toContain('1. Premier');
    expect(body.content).toContain('- [x] Fait');
    expect(body.content).toContain('- [ ] À faire');
    expect(body.content).toContain('> Citation');
    expect(body.content).toContain('```ts\nconst x = 1;\n```');
    expect(body.content).toContain('![schéma](data:image/png;base64,');
    expect(body.content).toContain('*Légende*');
    expect(body.content).toContain('| Nom | Valeur |');
    expect(body.content).toContain('| a\\|b | 1 |');
    expect(body.content).toContain('**Toggle**');
    expect(body.content).toContain('Contenu caché');
    expect(body.content).toContain('Statut** : En cours');
    expect(body.content).toContain(`notion-id** : ${ID}`);
    expect(body.content).not.toContain('<style');
  });

  it('strips scripts, handlers and unsafe URLs, with warnings, never emitting raw HTML', async () => {
    const { convertNotionHtml } = await import('./obsidianImport');
    const evil = `<html><head><title>X</title><script>alert(1)</script></head><body>
      <article><div class="page-body">
      <p onclick="alert(1)">Clique <a href="javascript:alert(1)">ici</a>
      <a href="JaVaScRiPt:alert(2)">là</a>
      <a href="data:text/html;base64,PHNjcmlwdD4=">data</a>
      <a href="vbscript:msgbox">vb</a></p>
      <img src="x.png" onerror="alert(1)" alt="pic"/>
      <img src="data:image/svg+xml;base64,PHN2Zz4=" alt="svg"/>
      <iframe src="https://example.com/embed"></iframe>
      <form action="https://evil.example"><input type="text" value="v"/></form>
      <p>&lt;script&gt;texte&lt;/script&gt;</p>
      <svg onload="alert(1)"><circle/></svg>
      </div></article></body></html>`;
    const converted = convertNotionHtml(evil);
    expect(converted.content.replace(/\\</g, '')).not.toMatch(/<script|onclick|onerror|onload|javascript:|vbscript:|data:text\/html|data:image\/svg|<iframe|<form|<svg/i);
    expect(converted.content).toContain('Clique ici');
    expect(converted.content).toContain('![pic](x.png)');
    expect(converted.content).toContain('[Contenu intégré (iframe)](https://example.com/embed)');
    expect(converted.content).toContain('\\<script\\>texte\\</script\\>');
    expect(converted.warnings.join(' ')).toContain('schéma d\'URL refusé (javascript:)');
    expect(converted.warnings.join(' ')).toContain('<script>');
    expect(converted.warnings.join(' ')).toContain('<iframe>');
  });

  it('survives malformed HTML and reports an empty page instead of crashing', async () => {
    const { convertNotionHtml } = await import('./obsidianImport');
    const broken = convertNotionHtml('<div class="page-body"><h1>Titre<p>Paragraphe <strong>gras<ul><li>item<li>autre');
    expect(broken.content).toContain('Paragraphe');
    expect(broken.content).toContain('item');
    const empty = convertNotionHtml('<html><body><article><div class="page-body"></div></article></body></html>');
    expect(empty.content).toBe('');
    expect(empty.warnings.join(' ')).toContain('sans contenu convertible');
  });

  it('keeps a missing relative image as a link with an explicit warning', async () => {
    const request = okRequest();
    const html = `<article><header><h1 class="page-title">P</h1></header>
      <div class="page-body"><figure><img src="P/absent.png" alt="absent"/></figure></div></article>`;
    const results = await importObsidianFiles(
      [note('P.html', 'Export/P.html', html)], undefined, request,
    );
    expect(results[0]!.warning).toContain('introuvable : absent.png');
    expect(bodyOf(request).content).toContain('![absent](P/absent.png)');
  });

  it('bounds oversized HTML pages explicitly instead of truncating', async () => {
    const { convertNotionHtml, MAX_HTML_BYTES } = await import('./obsidianImport');
    expect(() => convertNotionHtml(`<p>${'x'.repeat(MAX_HTML_BYTES)}</p>`)).toThrow('trop volumineuse');
    const request = okRequest();
    const huge = { ...note('Gros.html', 'Export/Gros.html', '<p>x</p>'), size: MAX_HTML_BYTES + 1 } as unknown as File;
    const results = await importObsidianFiles([huge], undefined, request);
    expect(results[0]!.error).toContain('trop volumineuse');
    expect(request).not.toHaveBeenCalled();
  });

  it('dry-run counts HTML pages and re-import reuses the SHA-256 idempotency key', async () => {
    const { planVaultImport } = await import('./obsidianImport');
    const plan = planVaultImport([
      note(`Page ${ID}.html`, `Export/Page ${ID}.html`, page),
      note('Note.md', 'Export/Note.md', '# N'),
      binary('schema.png', 'Export/schema.png', PNG),
    ]);
    expect(plan).toMatchObject({ notes: 2, htmlPages: 1, databases: 0, notionIds: 1, attachments: 1, total: 2 });

    const request = okRequest();
    const mk = (content: string) => [note('P.html', 'Export/P.html', content)];
    const first = await importObsidianFiles(mk(page), undefined, request);
    const again = await importObsidianFiles(mk(page), undefined, request);
    const changed = await importObsidianFiles(mk(`${page}<!-- édité -->`), undefined, request);
    expect(first[0]!.idempotencyKey).toMatch(/^vault-import-[0-9a-f]{48}$/);
    expect(again[0]!.idempotencyKey).toBe(first[0]!.idempotencyKey);
    expect(changed[0]!.idempotencyKey).not.toBe(first[0]!.idempotencyKey);
  });

  it('imports a synthetic Notion HTML zip export end to end', async () => {
    const JSZip = (await import('jszip')).default;
    const { expandVaultZip, planVaultImport } = await import('./obsidianImport');
    const zip = new JSZip();
    zip.file(`Export/Ma page ${ID}.html`, page);
    zip.file(`Export/Ma page ${ID}/schema.png`, PNG);
    zip.file(`Export/Ma page ${ID}/Sous-page ${ID2}.html`,
      '<article><header><h1 class="page-title">Sous-page</h1></header><div class="page-body"><p>Corps</p></div></article>');
    zip.file('Export/.obsidian/config.html', '<p>secret</p>');
    const blob = await zip.generateAsync({ type: 'blob' });
    const files = await expandVaultZip(new File([blob], 'notion-html.zip'));
    expect(files.map(f => f.name).sort()).toEqual(
      [`Ma page ${ID}.html`, `Sous-page ${ID2}.html`, 'schema.png'].sort());
    expect(planVaultImport(files)).toMatchObject({ notes: 2, htmlPages: 2, attachments: 1 });

    const request = okRequest();
    const results = await importObsidianFiles(files, undefined, request);
    expect(results).toHaveLength(2);
    expect(results.map(r => r.name).sort()).toEqual(['Ma page', 'Sous-page']);
    expect(results.every(r => r.id === 'pad-html' && !r.error)).toBe(true);
  });
});
