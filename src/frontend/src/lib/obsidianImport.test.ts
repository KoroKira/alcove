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

  it('maps frontmatter title and tags onto the created pad', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ id: 'pad-1' }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ tags: ['x'] }) }) as unknown as typeof fetch;
    const results = await importObsidianFiles(
      [note('fichier.md', 'Vault/fichier.md', '---\ntitle: Beau titre\ntags:\n  - x\n---\nCorps')],
      undefined, request,
    );
    expect(results[0]).toMatchObject({ name: 'Beau titre', id: 'pad-1', tags: ['x'] });
    const calls = (request as unknown as ReturnType<typeof vi.fn>).mock.calls as unknown[][];
    expect(JSON.parse((calls[0]![1] as RequestInit).body as string)).toMatchObject({ display_name: 'Beau titre', content: 'Corps' });
    expect(calls[1]?.[0]).toBe('/api/pad/pad-1/tags');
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
    expect(files).toHaveLength(2);
    const paths = files.map(f => (f as File & { webkitRelativePath?: string }).webkitRelativePath).sort();
    expect(paths).toEqual(['vault/Projects/Note.md', 'vault/Racine.md']);
    expect(await files[0]!.text()).toContain('#');
  });
});
