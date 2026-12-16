export interface ObsidianImportResult {
  name: string;
  sourceKey: string;
  idempotencyKey?: string;
  id?: string;
  /** document (Markdown note) or database (Notion/CSV table). */
  kind?: 'document' | 'database';
  /** Row count for imported databases. */
  rows?: number;
  /** Distinct referenced attachments embedded into this note. */
  attachments?: number;
  /** True when the file was intentionally not imported (duplicate CSV view). */
  skipped?: boolean;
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

const ATTACHMENT_EXT = /\.(png|jpe?g|gif|webp|bmp|avif|mp3|wav|ogg|mp4|webm|pdf)$/i;


/* ---------------------------------------------------------- attachments */

/**
 * Alcove has no file-storage upload endpoint: document images live inline
 * as `data:` URIs in the Markdown content (the paste-image path in
 * DocumentPad), and pad content is capped server-side at 2,000,000 chars
 * (MAX_DATA_BYTES). Imported attachments therefore embed the same way,
 * bounded so a note can never exceed that cap: per-file and whole-note
 * limits below, anything past them is reported in the result warning and
 * its original link is kept, never silently dropped or truncated.
 * The 25 MiB ingest upload cap (#109) is looser than the pad cap, so the
 * pad cap is the binding one here.
 */
export const MAX_ATTACHMENT_BYTES = 1_400_000;
export const MAX_IMPORTED_CONTENT_CHARS = 1_900_000;

const ATTACHMENT_MIME: Record<string, string> = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif',
  webp: 'image/webp', avif: 'image/avif', bmp: 'image/bmp',
  pdf: 'application/pdf', mp3: 'audio/mpeg', wav: 'audio/wav',
  ogg: 'audio/ogg', mp4: 'video/mp4', webm: 'video/webm',
};
const IMAGE_MIME = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif', 'image/bmp']);

export function attachmentMime(name: string): string | undefined {
  const ext = name.split('.').pop()?.toLowerCase() ?? '';
  return ATTACHMENT_MIME[ext];
}

function isAttachmentFile(file: File): boolean {
  if (!attachmentMime(file.name)) return false;
  const path = ((file as RelativeFile).webkitRelativePath || '').replace(/\\/g, '/');
  return !path.split('/').some(part => part === '.obsidian' || part === '.trash' || part === '__MACOSX');
}

export interface AttachmentIndex {
  byPath: Map<string, File>;
  byBasename: Map<string, File[]>;
  files: File[];
}

export function buildAttachmentIndex(files: File[]): AttachmentIndex {
  const byPath = new Map<string, File>();
  const byBasename = new Map<string, File[]>();
  const kept: File[] = [];
  for (const file of files) {
    if (!isAttachmentFile(file)) continue;
    kept.push(file);
    byPath.set(sourceKey(file as RelativeFile).toLowerCase(), file);
    const base = file.name.toLowerCase();
    byBasename.set(base, [...(byBasename.get(base) ?? []), file]);
  }
  return { byPath, byBasename, files: kept };
}

function normalizeJoined(dir: string, href: string): string {
  const parts = href.startsWith('/') ? [] : dir.split('/').filter(Boolean);
  for (const part of href.split('/')) {
    if (!part || part === '.') continue;
    if (part === '..') parts.pop();
    else parts.push(part);
  }
  return parts.join('/');
}

type Resolution = { file: File } | { error: 'missing' | 'ambiguous' };

function resolveAttachment(note: RelativeFile, href: string, index: AttachmentIndex): Resolution {
  const notePath = sourceKey(note);
  const dir = notePath.includes('/') ? notePath.slice(0, notePath.lastIndexOf('/')) : '';
  const root = notePath.split('/')[0] ?? '';
  const candidates = [
    normalizeJoined(dir, href),
    normalizeJoined('', href),
    root ? normalizeJoined(root, href.replace(/^\//, '')) : '',
  ].filter(Boolean);
  for (const candidate of candidates) {
    const hit = index.byPath.get(candidate.toLowerCase());
    if (hit) return { file: hit };
  }
  // Obsidian resolves bare filenames vault-wide; only trust a unique match,
  // an ambiguous basename is reported instead of guessed.
  const base = (href.split('/').pop() ?? '').toLowerCase();
  const matches = index.byBasename.get(base) ?? [];
  if (matches.length === 1 && matches[0]) return { file: matches[0] };
  return { error: matches.length > 1 ? 'ambiguous' : 'missing' };
}

export interface EncodedAttachment { dataUri: string; hash: string }
export type AttachmentCache = Map<File, Promise<EncodedAttachment>>;

async function encodeAttachment(file: File, cache: AttachmentCache): Promise<EncodedAttachment> {
  const cached = cache.get(file);
  if (cached) return cached;
  const pending = (async () => {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = '';
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    }
    let hash: string;
    try {
      const digest = await crypto.subtle.digest('SHA-256', bytes);
      hash = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
    } catch {
      hash = `unhashed-${bytes.length}`;
    }
    return { dataUri: `data:${attachmentMime(file.name)};base64,${btoa(binary)}`, hash };
  })();
  cache.set(file, pending);
  return pending;
}

export interface EmbeddedAttachments {
  content: string;
  /** Distinct embedded files, for the idempotency key and the report. */
  embedded: { path: string; hash: string }[];
  warnings: string[];
}

/**
 * Rewrite relative attachment references (Markdown image/link and Obsidian
 * `[[file.pdf]]` wikilinks; `![[img.png]]` embeds arrive here already
 * normalized to Markdown images) to inline `data:` URIs. External URLs,
 * anchors and note links are untouched. Broken, ambiguous, unsupported or
 * oversized references keep their original link and produce a warning.
 */
export async function embedReferencedAttachments(
  content: string,
  note: File,
  index: AttachmentIndex,
  cache: AttachmentCache = new Map(),
): Promise<EmbeddedAttachments> {
  const warnings = new Set<string>();
  const embedded = new Map<string, { path: string; hash: string }>();
  let projectedLength = content.length;

  const replacement = async (
    whole: string, rawHref: string, label: string, asImage: boolean,
  ): Promise<string> => {
    let href = rawHref;
    try { href = decodeURIComponent(rawHref); } catch { /* keep raw href */ }
    if (/^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith('#') || href.startsWith('//')) return whole;
    const [path, ...fragmentParts] = href.split('#');
    const fragment = fragmentParts.length ? `#${fragmentParts.join('#')}` : '';
    const ext = (path ?? '').split('.').pop()?.toLowerCase() ?? '';
    if (!path || !(path.split('/').pop() ?? '').includes('.') || ext === 'md' || ext === 'csv') return whole;
    const mime = ATTACHMENT_MIME[ext];
    const filename = path.split('/').pop() || path;
    if (!mime) {
      warnings.add(`Pièce jointe non prise en charge : ${filename} (lien conservé)`);
      return whole;
    }
    const resolved = resolveAttachment(note as RelativeFile, path, index);
    if ('error' in resolved) {
      warnings.add(resolved.error === 'ambiguous'
        ? `Pièce jointe ambiguë (plusieurs fichiers du même nom) : ${filename} (lien conservé)`
        : `Pièce jointe introuvable : ${filename} (lien conservé)`);
      return whole;
    }
    const file = resolved.file;
    if (file.size > MAX_ATTACHMENT_BYTES) {
      warnings.add(`Pièce jointe trop volumineuse : ${file.name} (${(file.size / 1_000_000).toFixed(1)} Mo, maximum ${(MAX_ATTACHMENT_BYTES / 1_000_000).toFixed(1)} Mo, lien conservé)`);
      return whole;
    }
    const encoded = await encodeAttachment(file, cache);
    const safeLabel = (label.trim() || file.name).replace(/[\[\]]/g, '');
    const text = `${asImage && IMAGE_MIME.has(mime) ? '!' : ''}[${safeLabel}](${encoded.dataUri}${fragment})`;
    if (projectedLength + (text.length - whole.length) > MAX_IMPORTED_CONTENT_CHARS) {
      warnings.add(`Pièce jointe non intégrée (note pleine) : ${file.name} (lien conservé)`);
      return whole;
    }
    projectedLength += text.length - whole.length;
    const key = sourceKey(file as RelativeFile);
    embedded.set(key, { path: key, hash: encoded.hash });
    return text;
  };

  const rewrite = async (
    input: string,
    pattern: RegExp,
    map: (match: RegExpMatchArray) => Promise<string>,
  ): Promise<string> => {
    let out = '';
    let last = 0;
    for (const match of input.matchAll(pattern)) {
      out += input.slice(last, match.index) + await map(match);
      last = (match.index ?? 0) + match[0].length;
    }
    return out + input.slice(last);
  };

  // Obsidian wikilink to a file: [[doc.pdf]] / [[doc.pdf|label]]
  // (![[img.png]] was already normalized to a Markdown image upstream).
  let result = await rewrite(content, /(!?)\[\[([^\]]+)\]\]/g, async match => {
    const [rawTarget, ...labelParts] = (match[2] ?? '').split('|');
    const target = (rawTarget ?? '').trim();
    if (!/\.[a-z0-9]{2,5}$/i.test(target) || /\.md$/i.test(target)) return match[0];
    return replacement(match[0], target, labelParts.join('|').trim(), match[1] === '!');
  });
  result = await rewrite(result, /(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, async match =>
    replacement(match[0], match[3] ?? '', match[2] ?? '', match[1] === '!'));

  return { content: result, embedded: [...embedded.values()], warnings: [...warnings] };
}

/**
 * Notion exports suffix every page/database name (files and folders) with
 * its 32-hex id: `Ma page 1a2b…32hex.md`. Strip it for display while
 * returning the id so callers can preserve it instead of losing it.
 */
export function stripNotionId(name: string): { name: string; notionId?: string } {
  const match = name.match(/^(.*?)[\s_]([0-9a-f]{32})$/i);
  if (!match || !(match[1] ?? '').trim()) return { name };
  return { name: (match[1] ?? '').trim(), notionId: (match[2] ?? '').toLowerCase() };
}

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
    const cleanTarget = stripNotionId(target.replace(/\.md(?=#|$)/i, '')).name;
    return `[[${cleanTarget}${label ? `|${label}` : ''}]]`;
  });
}

/**
 * Notion Markdown exports link sub-pages relatively:
 * `[Titre](Dossier/Titre%20<32hex>.md)` (and databases as `.csv`).
 * Rewrite those to Alcove wikilinks resolved by cleaned title; external
 * URLs, anchors and attachment links are left untouched.
 */
export function normalizeNotionLinks(content: string): string {
  return content.replace(/(?<!!)\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (whole, rawLabel: string, rawHref: string) => {
    let href = rawHref;
    try { href = decodeURIComponent(rawHref); } catch { /* keep raw href */ }
    if (/^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith('#') || href.startsWith('//')) return whole;
    const path = href.split('#')[0] ?? '';
    if (!/\.(md|csv)$/i.test(path)) return whole;
    const base = (path.split('/').pop() ?? '').replace(/\.(md|csv)$/i, '').replace(/_all$/i, '');
    const target = stripNotionId(base).name;
    if (!target) return whole;
    const label = stripNotionId(rawLabel.trim()).name;
    return label && label !== target ? `[[${target}|${label.replace(/\|/g, '/')}]]` : `[[${target}]]`;
  });
}

/** Full note transform: frontmatter out, wikilinks normalized, leftover
 * properties/aliases preserved in a collapsed block at the end. */
export function transformImportedMarkdown(
  content: string,
  extraProperties: Record<string, string> = {},
): ParsedFrontmatter & { content: string } {
  const parsed = parseMarkdownFrontmatter(content);
  let body = normalizeNotionLinks(normalizeWikilinks(parsed.body)).trim();
  const preserved: string[] = [];
  if (parsed.aliases.length) preserved.push(`- **Aliases** : ${parsed.aliases.join(', ')}`);
  for (const [key, value] of Object.entries({ ...parsed.properties, ...extraProperties })) {
    preserved.push(`- **${key}** : ${value}`);
  }
  if (preserved.length) {
    body = `${body}\n\n<details>\n<summary>Propriétés importées</summary>\n\n${preserved.join('\n')}\n\n</details>`;
  }
  return { ...parsed, content: body };
}

/* ------------------------------------------------------------------ CSV */

export interface DatabaseImportData {
  columns: { id: string; name: string }[];
  rows: { id: string; cells: Record<string, string> }[];
  groupBy: null;
}

const MAX_CSV_COLUMNS = 100;
const MAX_CSV_ROWS = 10_000;
const MAX_DATABASE_BYTES = 1_900_000;

function sniffDelimiter(text: string): string {
  const firstLine = text.split(/\r?\n/, 1)[0] ?? '';
  let best = ',';
  let bestCount = -1;
  for (const candidate of [',', ';', '\t']) {
    let count = 0;
    let quoted = false;
    for (const char of firstLine) {
      if (char === '"') quoted = !quoted;
      else if (char === candidate && !quoted) count += 1;
    }
    if (count > bestCount) { best = candidate; bestCount = count; }
  }
  return best;
}

/** RFC 4180 CSV parsing: quoted fields, escaped quotes, CRLF, BOM.
 * Cell text is preserved verbatim (no trimming, no type coercion). */
export function parseCsv(text: string): string[][] {
  const input = text.replace(/^\uFEFF/, '');
  const delimiter = sniffDelimiter(input);
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < input.length; i += 1) {
    const char = input[i] ?? '';
    if (quoted) {
      if (char === '"') {
        if (input[i + 1] === '"') { cell += '"'; i += 1; } else quoted = false;
      } else cell += char;
    } else if (char === '"' && cell === '') {
      quoted = true;
    } else if (char === delimiter) {
      row.push(cell); cell = '';
    } else if (char === '\n' || char === '\r') {
      if (char === '\r' && input[i + 1] === '\n') i += 1;
      row.push(cell); cell = '';
      rows.push(row); row = [];
    } else cell += char;
  }
  if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
  while (rows.length && (rows[rows.length - 1] ?? []).every(value => value === '')) rows.pop();
  return rows;
}

/**
 * Convert a Notion database CSV (or any CSV) to Alcove database-pad data.
 * Throws instead of truncating when a limit is exceeded: an import must
 * never silently drop rows or columns.
 */
export function csvToDatabaseData(text: string): DatabaseImportData {
  const parsed = parseCsv(text);
  if (!parsed.length) throw new Error('Fichier CSV vide');
  const width = Math.max(...parsed.map(row => row.length));
  if (width > MAX_CSV_COLUMNS) throw new Error(`CSV trop large (${width} colonnes, maximum ${MAX_CSV_COLUMNS})`);
  const body = parsed.slice(1);
  if (body.length > MAX_CSV_ROWS) throw new Error(`CSV trop grand (${body.length} lignes, maximum ${MAX_CSV_ROWS})`);

  const seen = new Map<string, number>();
  const columns = Array.from({ length: width }, (_, index) => {
    const raw = ((parsed[0] ?? [])[index] ?? '').trim() || `Colonne ${index + 1}`;
    const count = (seen.get(raw) ?? 0) + 1;
    seen.set(raw, count);
    return { id: `c${index + 1}`, name: count > 1 ? `${raw} (${count})` : raw };
  });
  const rows = body.map((values, rowIndex) => ({
    id: `r${rowIndex + 1}`,
    cells: Object.fromEntries(columns.map((column, index) => [column.id, values[index] ?? ''])),
  }));
  const data: DatabaseImportData = { columns, rows, groupBy: null };
  if (new TextEncoder().encode(JSON.stringify(data)).length > MAX_DATABASE_BYTES) {
    throw new Error('Base CSV trop volumineuse pour un pad (1,9 Mo maximum), rien n\'a été tronqué');
  }
  return data;
}

/* ------------------------------------------------------------- selection */

const MAX_ZIP_ENTRIES = 2000;
const MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024;
const MAX_NOTE_BYTES = 5 * 1024 * 1024;

function isImportablePath(path: string): boolean {
  const parts = path.split('/');
  return (/\.(md|csv)$/i.test(path) || Boolean(attachmentMime(path)))
    && !parts.some(part => part === '.obsidian' || part === '.trash' || part === '__MACOSX')
    && !parts.some(part => part === '..');
}

/**
 * Expand an Obsidian/Notion vault `.zip` into note/database Files carrying
 * a webkitRelativePath, so the folder-preserving import below applies
 * as-is. Guards: entry count, total/per-note size, path traversal,
 * .obsidian/.trash. Referenced attachments (images, PDF, audio, video)
 * are expanded as binary Files so the importer can embed them.
 */
export async function expandVaultZip(file: File): Promise<File[]> {
  const { default: JSZip } = await import('jszip');
  const zip = await JSZip.loadAsync(file);
  const entries = Object.values(zip.files).filter(entry => !entry.dir && isImportablePath(entry.name.replace(/\\/g, '/')));
  if (entries.length > MAX_ZIP_ENTRIES) throw new Error(`Archive trop grande (${entries.length} fichiers, maximum ${MAX_ZIP_ENTRIES})`);

  // Strip a single common root folder (MyVault/...) so folders stay relative.
  const paths = entries.map(entry => entry.name.replace(/\\/g, '/'));
  const firstSegments = new Set(paths.map(path => path.split('/')[0]));
  const stripRoot = firstSegments.size === 1 && paths.every(path => path.includes('/'));

  const files: File[] = [];
  let total = 0;
  for (const [index, entry] of entries.entries()) {
    const entryPath = paths[index] ?? entry.name;
    const relative = stripRoot ? entryPath.split('/').slice(1).join('/') : entryPath;
    const name = relative.split('/').pop() || 'note.md';
    const mime = attachmentMime(name);
    let file: RelativeFile;
    if (mime) {
      const buffer = await entry.async('arraybuffer');
      total += buffer.byteLength;
      if (total > MAX_ZIP_TOTAL_BYTES) throw new Error('Archive trop grande (100 Mo maximum)');
      file = new File([buffer], name, { type: mime }) as RelativeFile;
    } else {
      const text = await entry.async('string');
      const bytes = new TextEncoder().encode(text).length;
      if (bytes > MAX_NOTE_BYTES) throw new Error(`Fichier trop grand dans l'archive : ${paths[index]}`);
      total += bytes;
      if (total > MAX_ZIP_TOTAL_BYTES) throw new Error('Archive trop grande (100 Mo maximum)');
      file = new File([text], name, { type: /\.csv$/i.test(name) ? 'text/csv' : 'text/markdown' }) as RelativeFile;
    }
    Object.defineProperty(file, 'webkitRelativePath', { value: `vault/${relative}` });
    files.push(file);
  }
  return files;
}

function noteLocation(file: RelativeFile): { name: string; folder: string | null; notionId?: string } {
  const path = (file.webkitRelativePath || file.name).replace(/\\/g, '/');
  const segments = path.split('/').filter(part => part && part !== '.' && part !== '..');
  // Folder inputs include the selected vault's root directory. Strip that
  // container and preserve only the note's path inside the vault.
  const relative = file.webkitRelativePath ? segments.slice(1) : segments;
  const filename = relative.pop() || file.name;
  const rawName = filename.replace(/\.(md|csv)$/i, '').replace(/_all$/i, '');
  const { name, notionId } = stripNotionId(rawName);
  const folderParts = relative.map(part => stripNotionId(part).name).filter(Boolean);
  return {
    name,
    folder: folderParts.length ? folderParts.join('/') : null,
    ...(notionId ? { notionId } : {}),
  };
}

function sourceKey(file: RelativeFile): string {
  return (file.webkitRelativePath || file.name).replace(/\\/g, '/');
}

function importableFiles(files: File[]): File[] {
  return files
    .filter(file => /\.(md|csv)$/i.test(file.name))
    .filter(file => !((file as RelativeFile).webkitRelativePath || '').split(/[\\/]/).some(part => part === '.obsidian' || part === '.trash'));
}

/**
 * Notion exports each database twice: `Db <id>.csv` (current view) and
 * `Db <id>_all.csv` (every row). Importing both would duplicate the
 * database, so when the `_all` superset is present the view CSV is
 * reported as skipped instead of imported.
 */
export function selectImportFiles(files: File[]): { selected: File[]; skippedDuplicates: File[] } {
  const importable = importableFiles(files);
  const groups = new Map<string, File[]>();
  for (const file of importable) {
    if (!/\.csv$/i.test(file.name)) continue;
    const location = noteLocation(file as RelativeFile);
    const key = `${location.folder ?? ''}/${location.name}`.toLowerCase();
    groups.set(key, [...(groups.get(key) ?? []), file]);
  }
  const skipped = new Set<File>();
  for (const group of groups.values()) {
    const all = group.filter(file => /_all\.csv$/i.test(file.name));
    if (all.length && group.length > all.length) {
      group.filter(file => !/_all\.csv$/i.test(file.name)).forEach(file => skipped.add(file));
    }
  }
  return {
    selected: importable.filter(file => !skipped.has(file)),
    skippedDuplicates: importable.filter(file => skipped.has(file)),
  };
}

export interface VaultImportPlan {
  notes: number;
  databases: number;
  folders: number;
  skippedDuplicates: number;
  notionIds: number;
  /** Supported attachment files present in the selection. */
  attachments: number;
  attachmentBytes: number;
  /** Attachments past the per-file embed cap (kept as links, reported). */
  oversizedAttachments: number;
  total: number;
}

/** Dry-run report shown before anything is written. */
export function planVaultImport(files: File[]): VaultImportPlan {
  const { selected, skippedDuplicates } = selectImportFiles(files);
  const folders = new Set<string>();
  let notes = 0;
  let databases = 0;
  let notionIds = 0;
  for (const file of selected) {
    if (/\.csv$/i.test(file.name)) databases += 1; else notes += 1;
    const location = noteLocation(file as RelativeFile);
    if (location.folder) folders.add(location.folder);
    if (location.notionId) notionIds += 1;
  }
  const attachments = buildAttachmentIndex(files).files;
  return {
    notes,
    databases,
    folders: folders.size,
    skippedDuplicates: skippedDuplicates.length,
    notionIds,
    attachments: attachments.length,
    attachmentBytes: attachments.reduce((sum, file) => sum + (file.size || 0), 0),
    oversizedAttachments: attachments.filter(file => file.size > MAX_ATTACHMENT_BYTES).length,
    total: selected.length + skippedDuplicates.length,
  };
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

/**
 * Deterministic idempotency key (source path + raw content): re-importing
 * the same unchanged vault replays the original pads instead of
 * duplicating them, while edited content imports as a new pad.
 */
async function deterministicKey(key: string, rawContent: string): Promise<string> {
  try {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`${key}\0${rawContent}`));
    const hex = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
    return `vault-import-${hex.slice(0, 48)}`;
  } catch {
    return crypto.randomUUID();
  }
}

/**
 * Import Markdown notes and CSV databases into Alcove, preserving vault
 * folders and reporting every failed create. A file is considered
 * successful only after the server has acknowledged its content in the
 * create request. Frontmatter title/tags are mapped, wikilinks and Notion
 * relative links normalized, Notion ids preserved as properties, CSV
 * databases created atomically as database pads.
 */
export async function importObsidianFiles(
  files: File[],
  onProgress: (completed: number) => void = () => {},
  request: typeof fetch = fetch,
  idempotencyKeys: WeakMap<File, string> = new WeakMap(),
): Promise<ObsidianImportResult[]> {
  const { selected, skippedDuplicates } = selectImportFiles(files);
  const attachmentIndex = buildAttachmentIndex(files);
  const attachmentCache: AttachmentCache = new Map();
  const results: ObsidianImportResult[] = [];

  for (const file of skippedDuplicates) {
    results.push({
      name: noteLocation(file as RelativeFile).name,
      sourceKey: sourceKey(file as RelativeFile),
      kind: 'database',
      skipped: true,
      warning: 'Vue CSV ignorée : le fichier _all.csv complet est importé à la place',
    });
    onProgress(results.length);
  }

  for (const file of selected) {
    const location = noteLocation(file as RelativeFile);
    const key = sourceKey(file as RelativeFile);
    const isDatabase = /\.csv$/i.test(file.name);
    let idempotencyKey: string | undefined;
    let displayName = location.name;
    try {
      const raw = await file.text();
      let payload: Record<string, unknown>;
      let tags: string[] = [];
      let rows: number | undefined;
      let warning: string | undefined;
      let attachmentCount = 0;
      let attachmentMaterial = '';

      if (isDatabase) {
        const data = csvToDatabaseData(raw);
        rows = data.rows.length;
        payload = { data };
      } else {
        const extra: Record<string, string> = {};
        if (location.notionId) extra['notion-id'] = location.notionId;
        const transformed = transformImportedMarkdown(raw, extra);
        if (transformed.title) displayName = stripNotionId(transformed.title).name;
        tags = transformed.tags;
        const embedded = await embedReferencedAttachments(
          transformed.content, file, attachmentIndex, attachmentCache,
        );
        attachmentCount = embedded.embedded.length;
        if (embedded.warnings.length) warning = embedded.warnings.join(' ; ');
        // Attachment hashes join the idempotency material: a changed image
        // must import as new content, never silently overwrite/replay.
        attachmentMaterial = embedded.embedded
          .map(item => `${item.path}:${item.hash}`).sort().join('\n');
        payload = { content: embedded.content };
      }

      if (!displayName.trim()) throw new Error('Nom de note vide');
      if (displayName.length > 100) {
        // Never lose the full title: it stays readable in the pad name
        // prefix and the result warning reports the truncation.
        warning = [warning, `Titre tronqué à 100 caractères : ${displayName}`].filter(Boolean).join(' ; ');
        displayName = displayName.slice(0, 100).trimEnd();
      }
      if (location.folder && location.folder.length > 80) throw new Error('Chemin de dossier trop long (80 caractères maximum)');

      idempotencyKey = idempotencyKeys.get(file)
        || await deterministicKey(key, attachmentMaterial ? `${raw}\0${attachmentMaterial}` : raw);
      idempotencyKeys.set(file, idempotencyKey);

      const response = await request('/api/pad/new', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
        body: JSON.stringify({
          pad_type: isDatabase ? 'database' : 'document',
          display_name: displayName,
          ...payload,
          ...(location.folder ? { folder: location.folder } : {}),
          ...(tags.length ? { tags } : {}),
        }),
      });
      if (!response.ok) throw new Error(await responseError(response));
      const pad = await response.json() as { id?: unknown };
      if (typeof pad.id !== 'string' || !pad.id) throw new Error('Réponse serveur invalide : identifiant du pad absent');

      results.push({
        name: displayName,
        sourceKey: key,
        idempotencyKey,
        id: pad.id,
        kind: isDatabase ? 'database' : 'document',
        ...(rows !== undefined ? { rows } : {}),
        ...(attachmentCount ? { attachments: attachmentCount } : {}),
        ...(tags.length ? { tags } : {}),
        ...(warning ? { warning } : {}),
      });
    } catch (cause) {
      results.push({
        name: displayName || file.name,
        sourceKey: key,
        kind: isDatabase ? 'database' : 'document',
        ...(idempotencyKey ? { idempotencyKey } : {}),
        error: cause instanceof Error ? cause.message : String(cause),
      });
    } finally {
      onProgress(results.length);
    }
  }

  return results;
}
