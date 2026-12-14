export interface ObsidianImportResult {
  name: string;
  sourceKey: string;
  idempotencyKey?: string;
  id?: string;
  tags?: string[];
  warning?: string;
  error?: string;
}

type RelativeFile = File & { webkitRelativePath?: string };

export interface ParsedFrontmatter {
  title?: string;
  tags: string[];
  aliases: string[];
  /** Remaining scalar properties, preserved so import never loses data. */
  properties: Record<string, string>;
  body: string;
}

function unquote(value: string): string {
  const trimmed = value.trim();
  if ((trimmed.startsWith('"') && trimmed.endsWith('"')) || (trimmed.startsWith("'") && trimmed.endsWith("'"))) {
    return trimmed.slice(1, -1).trim();
  }
  return trimmed;
}

function parseYamlList(value: string): string[] {
  const trimmed = value.trim();
  if (!trimmed) return [];
  const inner = trimmed.startsWith('[') && trimmed.endsWith(']') ? trimmed.slice(1, -1) : trimmed;
  return inner.split(',').map(unquote).filter(Boolean);
}

function cleanTag(tag: string): string {
  return tag.replace(/^#/, '').trim().slice(0, 50);
}

/**
 * Parse the YAML frontmatter subset Obsidian/Notion exports actually use:
 * scalar `key: value`, inline lists `[a, b]` and block lists (`- item`).
 * Unknown scalar properties are returned, never dropped.
 */
export function parseMarkdownFrontmatter(content: string): ParsedFrontmatter {
  const empty: ParsedFrontmatter = { tags: [], aliases: [], properties: {}, body: content };
  const match = content.match(/^---\r?\n([\s\S]*?)\r?\n---[ \t]*\r?\n?/);
  if (!match) return empty;

  const result: ParsedFrontmatter = { tags: [], aliases: [], properties: {}, body: content.slice(match[0].length) };
  let currentList: 'tags' | 'aliases' | null = null;
  for (const line of (match[1] ?? "").split(/\r?\n/)) {
    const item = line.match(/^\s+-\s+(.*)$/);
    if (item && currentList) {
      result[currentList].push(unquote(item[1] ?? ""));
      continue;
    }
    const pair = line.match(/^([A-Za-z0-9_-]+):\s*(.*)$/);
    if (!pair) { currentList = null; continue; }
    const key = (pair[1] ?? "").toLowerCase();
    const value = (pair[2] ?? "").trim();
    currentList = null;
    if (key === 'title' || key === 'name') {
      if (value) result.title = unquote(value);
    } else if (key === 'tags' || key === 'tag') {
      if (value) result.tags.push(...parseYamlList(value)); else currentList = 'tags';
    } else if (key === 'aliases' || key === 'alias') {
      if (value) result.aliases.push(...parseYamlList(value)); else currentList = 'aliases';
    } else if (value) {
      result.properties[key] = unquote(value);
    }
  }
  result.tags = [...new Set(result.tags.map(cleanTag).filter(Boolean))].slice(0, 20);
  result.aliases = [...new Set(result.aliases.filter(Boolean))];
  return result;
}

const ATTACHMENT_EXT = /\.(png|jpe?g|gif|webp|svg|bmp|avif|mp3|wav|ogg|mp4|webm|pdf)$/i;

/**
 * Normalize Obsidian wikilinks for Alcove: strip `.md` from targets (Alcove
 * resolves by title), keep heading/block fragments and labels, and turn
 * attachment embeds `![[img.png]]` into plain Markdown images so they stay
 * visible as references until attachment import lands.
 */
export function normalizeWikilinks(content: string): string {
  return content.replace(/(!?)\[\[([^\]]+)\]\]/g, (whole, bang: string, inner: string) => {
    const [rawTarget, ...labelParts] = inner.split('|');
    const target = (rawTarget ?? "").trim();
    const label = labelParts.join('|').trim();
    if (bang && ATTACHMENT_EXT.test(target)) {
      const filename = target.split('/').pop() || target;
      return `![${label || filename}](${encodeURI(target)})`;
    }
    const cleanTarget = target.replace(/\.md(?=#|$)/i, '');
    return `[[${cleanTarget}${label ? `|${label}` : ''}]]`;
  });
}

/** Full note transform: frontmatter out, wikilinks normalized, leftover
 * properties/aliases preserved in a collapsed block at the end. */
export function transformImportedMarkdown(content: string): ParsedFrontmatter & { content: string } {
  const parsed = parseMarkdownFrontmatter(content);
  let body = normalizeWikilinks(parsed.body).trim();
  const preserved: string[] = [];
  if (parsed.aliases.length) preserved.push(`- **Aliases** : ${parsed.aliases.join(', ')}`);
  for (const [key, value] of Object.entries(parsed.properties)) preserved.push(`- **${key}** : ${value}`);
  if (preserved.length) {
    body = `${body}\n\n<details>\n<summary>Propriétés importées</summary>\n\n${preserved.join('\n')}\n\n</details>`;
  }
  return { ...parsed, content: body };
}

const MAX_ZIP_ENTRIES = 2000;
const MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024;
const MAX_NOTE_BYTES = 5 * 1024 * 1024;

function isVaultNote(path: string): boolean {
  const parts = path.split('/');
  return /\.md$/i.test(path)
    && !parts.some(part => part === '.obsidian' || part === '.trash' || part === '__MACOSX')
    && !parts.some(part => part === '..');
}

/**
 * Expand an Obsidian/Notion vault `.zip` into note Files carrying a
 * webkitRelativePath, so the folder-preserving import below applies as-is.
 * Guards: entry count, total/per-note size, path traversal, .obsidian/.trash.
 */
export async function expandVaultZip(file: File): Promise<File[]> {
  const { default: JSZip } = await import('jszip');
  const zip = await JSZip.loadAsync(file);
  const entries = Object.values(zip.files).filter(entry => !entry.dir && isVaultNote(entry.name.replace(/\\/g, '/')));
  if (entries.length > MAX_ZIP_ENTRIES) throw new Error(`Archive trop grande (${entries.length} notes, maximum ${MAX_ZIP_ENTRIES})`);

  // Strip a single common root folder (MyVault/...) so folders stay relative.
  const paths = entries.map(entry => entry.name.replace(/\\/g, '/'));
  const firstSegments = new Set(paths.map(path => path.split('/')[0]));
  const stripRoot = firstSegments.size === 1 && paths.every(path => path.includes('/'));

  const files: File[] = [];
  let total = 0;
  for (const [index, entry] of entries.entries()) {
    const text = await entry.async('string');
    const bytes = new TextEncoder().encode(text).length;
    if (bytes > MAX_NOTE_BYTES) throw new Error(`Note trop grande dans l'archive : ${paths[index]}`);
    total += bytes;
    if (total > MAX_ZIP_TOTAL_BYTES) throw new Error('Archive trop grande (100 Mo de notes maximum)');
    const entryPath = paths[index] ?? entry.name;
    const relative = stripRoot ? entryPath.split('/').slice(1).join('/') : entryPath;
    const note = new File([text], relative.split('/').pop() || 'note.md', { type: 'text/markdown' }) as RelativeFile;
    Object.defineProperty(note, 'webkitRelativePath', { value: `vault/${relative}` });
    files.push(note);
  }
  return files;
}

function noteLocation(file: RelativeFile): { name: string; folder: string | null } {
  const path = (file.webkitRelativePath || file.name).replace(/\\/g, '/');
  const segments = path.split('/').filter(part => part && part !== '.' && part !== '..');
  // Folder inputs include the selected vault's root directory. Strip that
  // container and preserve only the note's path inside the vault.
  const relative = file.webkitRelativePath ? segments.slice(1) : segments;
  const filename = relative.pop() || file.name;
  const name = filename.replace(/\.md$/i, '');
  return { name, folder: relative.length ? relative.join('/') : null };
}

function sourceKey(file: RelativeFile): string {
  return (file.webkitRelativePath || file.name).replace(/\\/g, '/');
}

async function responseError(response: Response): Promise<string> {
  try {
    const body = await response.json() as { detail?: unknown; message?: unknown };
    const detail = body.detail ?? body.message;
    if (typeof detail === 'string' && detail.trim()) return detail;
  } catch {
    // Fall through to a stable status message for non-JSON proxy errors.
  }
  return `Erreur serveur (${response.status})`;
}

/** Import Markdown notes into Alcove, preserving vault folders and reporting
 * every failed create. A note is considered successful only after the server
 * has acknowledged its content in the create request. Frontmatter title/tags
 * are mapped (tags via the tags endpoint), wikilinks normalized. */
export async function importObsidianFiles(
  files: File[],
  onProgress: (completed: number) => void = () => {},
  request: typeof fetch = fetch,
  idempotencyKeys: WeakMap<File, string> = new WeakMap(),
): Promise<ObsidianImportResult[]> {
  const notes = files
    .filter(file => /\.md$/i.test(file.name))
    .filter(file => !((file as RelativeFile).webkitRelativePath || '').split(/[\\/]/).some(part => part === '.obsidian' || part === '.trash'));
  const results: ObsidianImportResult[] = [];

  for (const file of notes) {
    const location = noteLocation(file as RelativeFile);
    const key = sourceKey(file as RelativeFile);
    let idempotencyKey: string | undefined;
    let displayName = location.name;
    try {
      const transformed = transformImportedMarkdown(await file.text());
      if (transformed.title) displayName = transformed.title.slice(0, 100);
      if (!displayName.trim()) throw new Error('Nom de note vide');
      if (displayName.length > 100) throw new Error('Nom trop long (100 caractères maximum)');
      if (location.folder && location.folder.length > 80) throw new Error('Chemin de dossier trop long (80 caractères maximum)');

      idempotencyKey = idempotencyKeys.get(file) || crypto.randomUUID();
      idempotencyKeys.set(file, idempotencyKey);

      const response = await request('/api/pad/new', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
        body: JSON.stringify({
          pad_type: 'document',
          display_name: displayName,
          content: transformed.content,
          ...(location.folder ? { folder: location.folder } : {}),
        }),
      });
      if (!response.ok) throw new Error(await responseError(response));
      const pad = await response.json() as { id?: unknown };
      if (typeof pad.id !== 'string' || !pad.id) throw new Error('Réponse serveur invalide : identifiant du pad absent');

      let warning: string | undefined;
      if (transformed.tags.length) {
        try {
          const tagResponse = await request(`/api/pad/${pad.id}/tags`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tags: transformed.tags }),
          });
          if (!tagResponse.ok) warning = `Note importée, tags non appliqués (${tagResponse.status})`;
        } catch {
          warning = 'Note importée, tags non appliqués';
        }
      }
      results.push({
        name: displayName,
        sourceKey: key,
        idempotencyKey,
        id: pad.id,
        ...(transformed.tags.length ? { tags: transformed.tags } : {}),
        ...(warning ? { warning } : {}),
      });
    } catch (cause) {
      results.push({
        name: displayName || file.name,
        sourceKey: key,
        ...(idempotencyKey ? { idempotencyKey } : {}),
        error: cause instanceof Error ? cause.message : String(cause),
      });
    } finally {
      onProgress(results.length);
    }
  }

  return results;
}
