import { normalizeWikilinks, parseMarkdownFrontmatter } from './obsidianImport';

/**
 * Import de l'export Markdown de Recall (recall.it, ex getrecall.ai).
 *
 * Format public documenté (docs.recall.it/getting-started/7-exporting-content) :
 * Settings → Export télécharge un zip contenant toutes les cartes en
 * Markdown ; l'export unitaire passe par le menu de la carte. Recall ne
 * documente pas le schéma interne de chaque fichier (frontmatter ou lignes
 * de métadonnées), et les liens internes sont en wikilinks. Ce parseur est
 * donc tolérant : il reconnaît les variantes plausibles (frontmatter YAML,
 * lignes `Source:` / `Tags:` / `Created:` en tête, titre H1, nom de fichier)
 * et ne jette rien — toute propriété inconnue est préservée dans le bloc de
 * provenance du pad créé.
 *
 * Échelle visée : une bibliothèque réelle de ~12 000 cartes, dont une
 * partie seulement curée. D'où : plafond zip relevé (20 000 cartes),
 * création en une requête par carte (tags + source_url à la création),
 * pool de concurrence borné, déduplication avant envoi (URL normalisée,
 * titre+contenu, contre les pads existants) et clé d'idempotence
 * déterministe — réimporter le même zip ne duplique rien.
 */

export interface RecallCard {
  /** Chemin dans le zip (ou nom de fichier). */
  sourcePath: string;
  title: string;
  /** Titre complet si `title` a dû être tronqué à 100 caractères. */
  fullTitle?: string;
  sourceUrl?: string;
  /** Date ISO (jour) si connue. */
  date?: string;
  /** video | podcast | pdf | article | note | valeur brute du frontmatter. */
  type: string;
  /** Tags d'origine Recall, sans le marqueur d'import. */
  tags: string[];
  /** Corps Markdown, provenance incluse, prêt à créer. */
  content: string;
  /** Dossier Alcove cible : `Recall` (+ sous-dossier du zip si présent). */
  folder: string;
  /** Aucun tag d'origine : fonds importé non trié, à distinguer du curé. */
  untriaged: boolean;
  /** Empreinte du corps d'origine (dédup contenu). */
  contentHash: string;
}

export type RecallImportStatus = 'created' | 'duplicate' | 'skipped' | 'error';

export interface RecallImportResult {
  name: string;
  sourcePath: string;
  status: RecallImportStatus;
  id?: string;
  /** Raison pour duplicate/skipped/error. */
  reason?: string;
  untriaged?: boolean;
}

export interface RecallImportReport {
  total: number;
  created: number;
  duplicates: number;
  skipped: number;
  errors: number;
  /** Cartes créées sans tag d'origine (taguées recall/non-trié). */
  untriaged: number;
  results: RecallImportResult[];
}

export interface ExistingPadSummary {
  display_name: string;
  source_url?: string | null;
  tags?: string[];
}

const MAX_ZIP_ENTRIES = 20_000;
const MAX_ZIP_TOTAL_BYTES = 512 * 1024 * 1024;
/** Le backend plafonne le contenu d'un pad à 2 Mo ; on garde une marge
 * pour le bloc de provenance et on signale la carte au lieu d'échouer. */
const MAX_CARD_BYTES = 1_900_000;
const CONCURRENCY = 4;
export const RECALL_IMPORT_TAG = 'recall/import';
export const RECALL_UNTRIAGED_TAG = 'recall/non-trié';

const URL_RE = /https?:\/\/[^\s<>()[\]"']+/i;

function cleanTag(tag: string): string {
  return tag.replace(/^#/, '').trim().slice(0, 50);
}

/** Normalise une URL pour la déduplication : casse de l'hôte, paramètres de
 * tracking, slash final, et équivalence youtu.be ↔ youtube.com/watch. */
export function normalizeSourceUrl(raw: string): string {
  try {
    const url = new URL(raw.trim());
    url.protocol = 'https:';
    url.hostname = url.hostname.toLowerCase().replace(/^www\./, '');
    url.hash = '';
    for (const key of [...url.searchParams.keys()]) {
      if (/^(utm_|fbclid$|gclid$|mc_|ref$|si$|feature$)/i.test(key)) url.searchParams.delete(key);
    }
    if (url.hostname === 'youtu.be') {
      const id = url.pathname.slice(1);
      return `https://youtube.com/watch?v=${id}`;
    }
    if ((url.hostname === 'youtube.com' || url.hostname === 'm.youtube.com') && url.pathname === '/watch') {
      const id = url.searchParams.get('v');
      if (id) return `https://youtube.com/watch?v=${id}`;
    }
    url.hostname = url.hostname.replace(/^m\.youtube\.com$/, 'youtube.com');
    const path = url.pathname.replace(/\/+$/, '') || '/';
    const query = url.searchParams.toString();
    return `https://${url.hostname}${path}${query ? `?${query}` : ''}`;
  } catch {
    return raw.trim().toLowerCase();
  }
}

function normalizeTitle(title: string): string {
  return title.normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/\s+/g, ' ').trim();
}

async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
}

function inferType(sourceUrl: string | undefined, declared: string | undefined): string {
  if (declared?.trim()) return declared.trim().toLowerCase().slice(0, 50);
  if (!sourceUrl) return 'note';
  try {
    const { hostname, pathname } = new URL(sourceUrl);
    if (/(^|\.)youtube\.com$|(^|\.)youtu\.be$|(^|\.)vimeo\.com$/.test(hostname)) return 'video';
    if (/spotify\.com$|podcasts\.apple\.com$|deezer\.com$|soundcloud\.com$/.test(hostname)) return 'podcast';
    if (/\.pdf$/i.test(pathname)) return 'pdf';
    return 'article';
  } catch {
    return 'article';
  }
}

function parseDate(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  const match = raw.match(/(\d{4})-(\d{2})-(\d{2})/);
  if (match) return `${match[1]}-${match[2]}-${match[3]}`;
  const parsed = new Date(raw);
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString().slice(0, 10);
}

interface InlineMeta {
  sourceUrl?: string;
  date?: string;
  tags: string[];
  /** Lignes de métadonnées retirées du corps (déjà capturées). */
  consumed: Set<number>;
}

/** Métadonnées en tête de fichier, hors frontmatter : lignes
 * `Source: <url>`, `URL:`, `Created:`/`Date:`, `Tags: #a #b` dans les
 * 15 premières lignes. Le reste du corps est préservé tel quel. */
function parseInlineMeta(lines: string[]): InlineMeta {
  const meta: InlineMeta = { tags: [], consumed: new Set() };
  for (let i = 0; i < Math.min(lines.length, 15); i++) {
    const line = (lines[i] ?? '').trim();
    const pair = line.match(/^(?:[-*]\s*)?\*{0,2}(source(?:\s*url)?|url|link|created(?:\s*at)?|date|saved(?:\s*at)?|tags?)\*{0,2}\s*:\s*(.+)$/i);
    if (!pair) continue;
    const key = (pair[1] ?? '').toLowerCase();
    const value = (pair[2] ?? '').trim();
    if (key.startsWith('source') || key === 'url' || key === 'link') {
      const url = value.match(URL_RE)?.[0];
      if (url && !meta.sourceUrl) { meta.sourceUrl = url.replace(/[.,;]+$/, ''); meta.consumed.add(i); }
    } else if (key.startsWith('tag')) {
      const tags = value.split(/[,\s]+/).map(cleanTag).filter(Boolean);
      if (tags.length) { meta.tags.push(...tags); meta.consumed.add(i); }
    } else {
      const date = parseDate(value);
      if (date && !meta.date) { meta.date = date; meta.consumed.add(i); }
    }
  }
  return meta;
}

/** Parse une carte Recall (un fichier .md de l'export) en pad Alcove. */
export async function parseRecallCard(
  sourcePath: string,
  text: string,
  entryDate?: Date,
): Promise<RecallCard> {
  const parsed = parseMarkdownFrontmatter(text);
  const props = parsed.properties;
  const lines = parsed.body.split(/\r?\n/);
  const inline = parseInlineMeta(lines);

  const filenameTitle = (sourcePath.split('/').pop() ?? sourcePath).replace(/\.md$/i, '').trim();
  const h1 = parsed.body.match(/^#\s+(.+)$/m)?.[1]?.trim();
  const rawTitle = (parsed.title || h1 || filenameTitle || 'Sans titre').replace(/\s+/g, ' ').trim();
  const title = rawTitle.length > 100 ? `${rawTitle.slice(0, 99).trimEnd()}…` : rawTitle;

  const declaredUrl = props['source_url'] || props['source'] || props['url'] || props['link'];
  const sourceUrl = (declaredUrl?.match(URL_RE)?.[0] || inline.sourceUrl)?.replace(/[.,;]+$/, '');
  const date = parseDate(props['created_at'] || props['created'] || props['date'] || props['saved_at'])
    || inline.date
    || (entryDate && !Number.isNaN(entryDate.getTime()) ? entryDate.toISOString().slice(0, 10) : undefined);
  const type = inferType(sourceUrl, props['type'] || props['content_type'] || props['source_type']);
  const tags = [...new Set([...parsed.tags, ...inline.tags].map(cleanTag).filter(Boolean))].slice(0, 18);

  const bodyLines = lines.filter((_, i) => !inline.consumed.has(i));
  const body = normalizeWikilinks(bodyLines.join('\n')).trim();

  const provenance: string[] = ['- **Import** : Recall (export Markdown)'];
  if (rawTitle !== title) provenance.push(`- **Titre complet** : ${rawTitle}`);
  if (sourceUrl) provenance.push(`- **Source** : ${sourceUrl}`);
  if (date) provenance.push(`- **Date** : ${date}`);
  provenance.push(`- **Type** : ${type}`);
  provenance.push(`- **Fichier d'origine** : ${sourcePath}`);
  if (parsed.aliases.length) provenance.push(`- **Aliases** : ${parsed.aliases.join(', ')}`);
  const known = new Set(['source_url', 'source', 'url', 'link', 'created_at', 'created', 'date', 'saved_at', 'type', 'content_type', 'source_type']);
  for (const [key, value] of Object.entries(props)) {
    if (!known.has(key)) provenance.push(`- **${key}** : ${value}`);
  }
  const content = `${body}\n\n<details>\n<summary>Provenance Recall</summary>\n\n${provenance.join('\n')}\n\n</details>`;

  const segments = sourcePath.split('/').filter(part => part && part !== '.' && part !== '..');
  segments.pop();
  const folder = ['Recall', ...segments].join('/').slice(0, 80);

  return {
    sourcePath,
    title,
    ...(rawTitle !== title ? { fullTitle: rawTitle } : {}),
    ...(sourceUrl ? { sourceUrl } : {}),
    ...(date ? { date } : {}),
    type,
    tags,
    content,
    folder,
    untriaged: tags.length === 0,
    contentHash: await sha256(body),
  };
}

function isCardPath(path: string): boolean {
  const parts = path.split('/');
  return /\.md$/i.test(path)
    && !parts.some(part => part === '__MACOSX' || part === '..' || part.startsWith('.'));
}

export interface RecallZipEntry {
  path: string;
  text: string;
  date?: Date;
  /** Raison d'ignorer l'entrée (ex. trop grande), si applicable. */
  skipReason?: string;
}

/** Déplie le zip d'export Recall. Plafonds dimensionnés pour une vraie
 * bibliothèque (~12 000 cartes) ; une carte surdimensionnée est signalée
 * dans le rapport, elle n'avorte pas tout l'import. */
export async function expandRecallZip(file: File): Promise<RecallZipEntry[]> {
  const { default: JSZip } = await import('jszip');
  const zip = await JSZip.loadAsync(file);
  const entries = Object.values(zip.files).filter(entry => !entry.dir && isCardPath(entry.name.replace(/\\/g, '/')));
  if (entries.length > MAX_ZIP_ENTRIES) {
    throw new Error(`Archive trop grande (${entries.length} cartes, maximum ${MAX_ZIP_ENTRIES})`);
  }
  const paths = entries.map(entry => entry.name.replace(/\\/g, '/'));
  const firstSegments = new Set(paths.map(path => path.split('/')[0]));
  const stripRoot = firstSegments.size === 1 && paths.every(path => path.includes('/'));

  const out: RecallZipEntry[] = [];
  let total = 0;
  for (const [index, entry] of entries.entries()) {
    const text = await entry.async('string');
    const bytes = new TextEncoder().encode(text).length;
    total += bytes;
    if (total > MAX_ZIP_TOTAL_BYTES) throw new Error('Archive trop grande (512 Mo de cartes maximum)');
    const entryPath = paths[index] ?? entry.name;
    const relative = stripRoot ? entryPath.split('/').slice(1).join('/') : entryPath;
    out.push({
      path: relative,
      text,
      date: entry.date,
      ...(bytes > MAX_CARD_BYTES
        ? { skipReason: `carte trop grande (${Math.round(bytes / 1024)} Ko, maximum ${Math.round(MAX_CARD_BYTES / 1024)} Ko)` }
        : {}),
    });
  }
  return out;
}

async function responseError(response: Response): Promise<string> {
  try {
    const body = await response.json() as { detail?: unknown; message?: unknown };
    const detail = body.detail ?? body.message;
    if (typeof detail === 'string' && detail.trim()) return detail;
  } catch {
    // Réponse non-JSON (proxy) : message stable ci-dessous.
  }
  return `Erreur serveur (${response.status})`;
}

/**
 * Importe les cartes parsées : déduplication (dans le zip, puis contre les
 * pads existants par URL normalisée et par titre déjà importé), création
 * avec provenance en une requête par carte, rapport complet.
 */
export async function importRecallCards(
  cards: RecallCard[],
  options: {
    existing?: ExistingPadSummary[];
    skipped?: { name: string; sourcePath: string; reason: string }[];
    onProgress?: (completed: number, total: number) => void;
    request?: typeof fetch;
  } = {},
): Promise<RecallImportReport> {
  const request = options.request ?? fetch;
  const onProgress = options.onProgress ?? (() => {});
  const results: RecallImportResult[] = (options.skipped ?? []).map(s => ({
    name: s.name, sourcePath: s.sourcePath, status: 'skipped' as const, reason: s.reason,
  }));

  const existingUrls = new Set(
    (options.existing ?? []).flatMap(pad => pad.source_url ? [normalizeSourceUrl(pad.source_url)] : []),
  );
  const existingImportedTitles = new Set(
    (options.existing ?? [])
      .filter(pad => (pad.tags ?? []).includes(RECALL_IMPORT_TAG))
      .map(pad => normalizeTitle(pad.display_name)),
  );

  const seenUrls = new Set<string>();
  const seenTitleHash = new Set<string>();
  const seenHash = new Set<string>();
  const toCreate: RecallCard[] = [];

  for (const card of cards) {
    const urlKey = card.sourceUrl ? normalizeSourceUrl(card.sourceUrl) : null;
    const titleHashKey = `${normalizeTitle(card.fullTitle ?? card.title)}|${card.contentHash}`;
    const emptyBody = card.content.replace(/<details>[\s\S]*<\/details>/, '').trim().length === 0;
    if (emptyBody && !card.sourceUrl) {
      results.push({ name: card.title, sourcePath: card.sourcePath, status: 'skipped', reason: 'carte vide (ni contenu ni source)' });
    } else if (urlKey && (seenUrls.has(urlKey) || existingUrls.has(urlKey))) {
      results.push({ name: card.title, sourcePath: card.sourcePath, status: 'duplicate', reason: seenUrls.has(urlKey) ? 'même URL dans le zip' : 'URL déjà présente dans Alcove' });
    } else if (seenHash.has(card.contentHash) || seenTitleHash.has(titleHashKey)) {
      results.push({ name: card.title, sourcePath: card.sourcePath, status: 'duplicate', reason: 'contenu identique dans le zip' });
    } else if (!urlKey && existingImportedTitles.has(normalizeTitle(card.title))) {
      results.push({ name: card.title, sourcePath: card.sourcePath, status: 'duplicate', reason: 'titre déjà importé depuis Recall' });
    } else {
      toCreate.push(card);
    }
    if (urlKey) seenUrls.add(urlKey);
    seenHash.add(card.contentHash);
    seenTitleHash.add(titleHashKey);
  }

  let completed = results.length;
  const total = cards.length + (options.skipped?.length ?? 0);
  onProgress(completed, total);

  let cursor = 0;
  const worker = async () => {
    while (cursor < toCreate.length) {
      const card = toCreate[cursor++]!;
      try {
        // Clé déterministe : réimporter le même zip rejoue les créations
        // au lieu de dupliquer, même si la liste des pads existants est
        // périmée.
        const identity = card.sourceUrl ? normalizeSourceUrl(card.sourceUrl) : `${normalizeTitle(card.title)}|${card.contentHash}`;
        const idempotencyKey = `recall-import-${await sha256(identity)}`;
        const tags = [RECALL_IMPORT_TAG, ...card.tags, ...(card.untriaged ? [RECALL_UNTRIAGED_TAG] : [])].slice(0, 20);
        const response = await request('/api/pad/new', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
          body: JSON.stringify({
            pad_type: 'document',
            display_name: card.title,
            content: card.content,
            folder: card.folder,
            tags,
            ...(card.sourceUrl ? { source_url: card.sourceUrl } : {}),
          }),
        });
        if (!response.ok) throw new Error(await responseError(response));
        const pad = await response.json() as { id?: unknown };
        if (typeof pad.id !== 'string' || !pad.id) throw new Error('Réponse serveur invalide : identifiant du pad absent');
        results.push({ name: card.title, sourcePath: card.sourcePath, status: 'created', id: pad.id, untriaged: card.untriaged });
      } catch (cause) {
        results.push({
          name: card.title, sourcePath: card.sourcePath, status: 'error',
          reason: cause instanceof Error ? cause.message : String(cause),
        });
      } finally {
        completed += 1;
        onProgress(completed, total);
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, toCreate.length) }, worker));

  const count = (status: RecallImportStatus) => results.filter(r => r.status === status).length;
  return {
    total,
    created: count('created'),
    duplicates: count('duplicate'),
    skipped: count('skipped'),
    errors: count('error'),
    untriaged: results.filter(r => r.status === 'created' && r.untriaged).length,
    results,
  };
}

/** Pipeline complet : zip (ou fichiers .md) → cartes → import + rapport. */
export async function importRecallExport(
  files: File[],
  options: {
    onProgress?: (completed: number, total: number) => void;
    request?: typeof fetch;
  } = {},
): Promise<RecallImportReport> {
  const request = options.request ?? fetch;
  const entries: RecallZipEntry[] = [];
  for (const file of files) {
    if (/\.zip$/i.test(file.name)) entries.push(...await expandRecallZip(file));
    else if (/\.md$/i.test(file.name)) entries.push({ path: file.name, text: await file.text() });
  }
  if (!entries.length) throw new Error('Aucune carte Markdown trouvée dans cette sélection.');

  const cards: RecallCard[] = [];
  const skipped: { name: string; sourcePath: string; reason: string }[] = [];
  for (const entry of entries) {
    if (entry.skipReason) {
      skipped.push({ name: entry.path.split('/').pop() ?? entry.path, sourcePath: entry.path, reason: entry.skipReason });
    } else {
      cards.push(await parseRecallCard(entry.path, entry.text, entry.date));
    }
  }

  // Pads existants pour la déduplication inter-imports. Si la liste échoue,
  // les clés d'idempotence déterministes protègent quand même des doublons.
  let existing: ExistingPadSummary[] = [];
  try {
    const response = await request('/api/v1/pads');
    if (response.ok) {
      const pads = await response.json() as ExistingPadSummary[];
      if (Array.isArray(pads)) existing = pads;
    }
  } catch {
    existing = [];
  }

  return importRecallCards(cards, { existing, skipped, ...(options.onProgress ? { onProgress: options.onProgress } : {}), request });
}
