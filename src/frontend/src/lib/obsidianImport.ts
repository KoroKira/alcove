export interface ObsidianImportResult {
  name: string;
  sourceKey: string;
  idempotencyKey?: string;
  id?: string;
  /** document (Markdown note) or database (Notion/CSV table). */
  kind?: 'document' | 'database';
  /** Row count for imported databases. */
  rows?: number;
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

const ATTACHMENT_EXT = /\.(png|jpe?g|gif|webp|svg|bmp|avif|mp3|wav|ogg|mp4|webm|pdf)$/i;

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
  return /\.(md|csv)$/i.test(path)
    && !parts.some(part => part === '.obsidian' || part === '.trash' || part === '__MACOSX')
    && !parts.some(part => part === '..');
}

/**
 * Expand an Obsidian/Notion vault `.zip` into note/database Files carrying
 * a webkitRelativePath, so the folder-preserving import below applies
 * as-is. Guards: entry count, total/per-note size, path traversal,
 * .obsidian/.trash. Attachments are not expanded yet (reported in the UI).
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
    const text = await entry.async('string');
    const bytes = new TextEncoder().encode(text).length;
    if (bytes > MAX_NOTE_BYTES) throw new Error(`Fichier trop grand dans l'archive : ${paths[index]}`);
    total += bytes;
    if (total > MAX_ZIP_TOTAL_BYTES) throw new Error('Archive trop grande (100 Mo de notes maximum)');
    const entryPath = paths[index] ?? entry.name;
    const relative = stripRoot ? entryPath.split('/').slice(1).join('/') : entryPath;
    const name = relative.split('/').pop() || 'note.md';
    const note = new File([text], name, { type: /\.csv$/i.test(name) ? 'text/csv' : 'text/markdown' }) as RelativeFile;
    Object.defineProperty(note, 'webkitRelativePath', { value: `vault/${relative}` });
    files.push(note);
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
  return {
    notes,
    databases,
    folders: folders.size,
    skippedDuplicates: skippedDuplicates.length,
    notionIds,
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
        payload = { content: transformed.content };
      }

      if (!displayName.trim()) throw new Error('Nom de note vide');
      if (displayName.length > 100) {
        // Never lose the full title: it stays readable in the pad name
        // prefix and the result warning reports the truncation.
        warning = `Titre tronqué à 100 caractères : ${displayName}`;
        displayName = displayName.slice(0, 100).trimEnd();
      }
      if (location.folder && location.folder.length > 80) throw new Error('Chemin de dossier trop long (80 caractères maximum)');

      idempotencyKey = idempotencyKeys.get(file) || await deterministicKey(key, raw);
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
