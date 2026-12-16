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
    if (!path || !(path.split('/').pop() ?? '').includes('.') || ext === 'md' || ext === 'csv' || ext === 'html' || ext === 'htm') return whole;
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
    if (!/\.(md|csv|html?)$/i.test(path)) return whole;
    const base = (path.split('/').pop() ?? '').replace(/\.(md|csv|html?)$/i, '').replace(/_all$/i, '');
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
  body = appendPreservedProperties(body, { ...parsed.properties, ...extraProperties }, preserved);
  return { ...parsed, content: body };
}

function appendPreservedProperties(
  body: string,
  properties: Record<string, string>,
  extraLines: string[] = [],
): string {
  const preserved = [...extraLines];
  for (const [key, value] of Object.entries(properties)) {
    preserved.push(`- **${key}** : ${value}`);
  }
  if (!preserved.length) return body;
  return `${body}\n\n<details>\n<summary>Propriétés importées</summary>\n\n${preserved.join('\n')}\n\n</details>`;
}

/* ------------------------------------------------------- Notion HTML */

/**
 * Notion "Export as HTML" produces one `.html` file per page (plus a
 * folder per page holding its sub-pages and attachments). Conversion to
 * Markdown is done by construction: the DOM is walked and only Markdown
 * is emitted, raw HTML is never copied through. That is the XSS story —
 * `<script>`, event handlers, `style`, `javascript:`/`vbscript:`/
 * `data:text/html` URLs and friends cannot survive because there is no
 * code path that writes them out; anything active or unsupported is
 * dropped with an explicit warning, never silently. Relative `.html`
 * links become Alcove wikilinks (resolved by cleaned title, like the
 * Markdown export), relative attachment references become Markdown
 * image/links so the existing bounded data-URI embedding (#185) and its
 * warnings apply unchanged.
 */
export const MAX_HTML_BYTES = 5 * 1024 * 1024;
const MAX_HTML_ELEMENTS = 100_000;

export interface ConvertedNotionHtml {
  title?: string;
  content: string;
  properties: Record<string, string>;
  warnings: string[];
}

interface HtmlCtx { warnings: Set<string> }

function escapeMarkdownText(text: string): string {
  return text.replace(/([\\`*_[\]<>~])/g, '\\$1');
}

function encodeMarkdownUrl(url: string): string {
  return encodeURI(url.trim())
    .replace(/\(/g, '%28').replace(/\)/g, '%29')
    .replace(/</g, '%3C').replace(/>/g, '%3E').replace(/"/g, '%22');
}

type UrlKind =
  | { kind: 'external'; url: string }
  | { kind: 'page'; target: string }
  | { kind: 'relative'; url: string }
  | { kind: 'anchor'; url: string }
  | { kind: 'data-image'; url: string }
  | { kind: 'unsafe'; scheme: string };

function classifyUrl(rawHref: string): UrlKind {
  const href = rawHref.trim();
  // Browsers ignore ASCII whitespace/control inside the scheme
  // ("java\tscript:"); classify on the same normalized form.
  const compact = href.replace(/[\u0000-\u0020\u007f]/g, '');
  const scheme = compact.match(/^([a-z][a-z0-9+.-]*):/i)?.[1]?.toLowerCase();
  if (scheme) {
    if (['http', 'https', 'mailto', 'tel'].includes(scheme)) {
      return { kind: 'external', url: encodeMarkdownUrl(href) };
    }
    if (scheme === 'data'
      && /^data:image\/(?:png|jpeg|gif|webp|avif|bmp);base64,[a-z0-9+/=]+$/i.test(compact)) {
      return { kind: 'data-image', url: compact };
    }
    return { kind: 'unsafe', scheme };
  }
  if (href.startsWith('//')) return { kind: 'external', url: encodeMarkdownUrl(`https:${href}`) };
  if (href.startsWith('#')) return { kind: 'anchor', url: encodeMarkdownUrl(href) };
  let decoded = href;
  try { decoded = decodeURIComponent(href); } catch { /* keep raw href */ }
  const path = decoded.split('#')[0] ?? '';
  if (/\.html?$/i.test(path)) {
    const base = (path.split('/').pop() ?? '').replace(/\.html?$/i, '');
    const target = stripNotionId(base).name;
    if (target) return { kind: 'page', target };
  }
  return { kind: 'relative', url: encodeMarkdownUrl(href) };
}

const ACTIVE_TAGS = new Set([
  'script', 'style', 'iframe', 'object', 'embed', 'form', 'button',
  'select', 'textarea', 'svg', 'math', 'canvas', 'link', 'meta', 'base',
  'title', 'noscript', 'template', 'frame', 'frameset', 'applet',
]);

function inlineChildren(el: Element, ctx: HtmlCtx): string {
  return [...el.childNodes].map(node => inlineNode(node, ctx)).join('');
}

function imageMarkdown(img: Element, ctx: HtmlCtx): string {
  const alt = escapeMarkdownText((img.getAttribute('alt') ?? '').trim());
  const src = img.getAttribute('src') ?? '';
  if (!src.trim()) {
    ctx.warnings.add(`Image sans source ignorée${alt ? ` : ${alt}` : ''}`);
    return alt;
  }
  const classified = classifyUrl(src);
  if (classified.kind === 'unsafe') {
    ctx.warnings.add(`Image au schéma d'URL refusé (${classified.scheme}:) ignorée${alt ? ` : ${alt}` : ''}`);
    return alt;
  }
  if (classified.kind === 'data-image' && classified.url.length > MAX_IMPORTED_CONTENT_CHARS) {
    ctx.warnings.add('Image intégrée en data URI trop volumineuse ignorée (texte alternatif conservé)');
    return alt;
  }
  if (classified.kind === 'page' || classified.kind === 'anchor') {
    ctx.warnings.add(`Image pointant vers une page ignorée : ${src}`);
    return alt;
  }
  return `![${alt}](${classified.url})`;
}

function linkMarkdown(a: Element, ctx: HtmlCtx): string {
  const href = a.getAttribute('href') ?? '';
  // Notion wraps full-size images in a link to the attachment file.
  const onlyImg = a.children.length === 1 && a.firstElementChild?.tagName === 'IMG'
    ? a.firstElementChild : null;
  if (onlyImg && href) {
    const target = classifyUrl(href);
    if (target.kind === 'relative' || target.kind === 'external' || target.kind === 'data-image') {
      const alt = escapeMarkdownText((onlyImg.getAttribute('alt') ?? '').trim());
      return `![${alt}](${target.url})`;
    }
  }
  const label = inlineChildren(a, ctx).replace(/\s*\n\s*/g, ' ').trim();
  if (!href.trim()) return label;
  const classified = classifyUrl(href);
  switch (classified.kind) {
    case 'unsafe':
      ctx.warnings.add(`Lien au schéma d'URL refusé (${classified.scheme}:) retiré, texte conservé${label ? ` : ${label}` : ''}`);
      return label;
    case 'page': {
      const cleanLabel = stripNotionId(label.replace(/\\([[\]])/g, '$1')).name;
      return cleanLabel && cleanLabel !== classified.target
        ? `[[${classified.target}|${cleanLabel.replace(/\|/g, '/')}]]`
        : `[[${classified.target}]]`;
    }
    case 'data-image':
      ctx.warnings.add('Lien data URI non pris en charge retiré, texte conservé');
      return label;
    default:
      return `[${label || classified.url}](${classified.url})`;
  }
}

function inlineNode(node: Node, ctx: HtmlCtx): string {
  if (node.nodeType === 3) return escapeMarkdownText(node.textContent ?? '');
  if (node.nodeType !== 1) return '';
  const el = node as Element;
  const tag = el.tagName.toLowerCase();
  if (ACTIVE_TAGS.has(tag)) {
    const src = el.getAttribute('src') ?? el.getAttribute('data') ?? '';
    const classified = src ? classifyUrl(src) : null;
    ctx.warnings.add(`Contenu actif ou non pris en charge ignoré : <${tag}>`);
    if (classified && classified.kind === 'external') {
      return `[Contenu intégré (${tag})](${classified.url})`;
    }
    return '';
  }
  switch (tag) {
    case 'br': return '  \n';
    case 'img': return imageMarkdown(el, ctx);
    case 'a': return linkMarkdown(el, ctx);
    case 'input': return ''; // to-do checkbox state is read by the list walker
    case 'strong': case 'b': {
      const inner = inlineChildren(el, ctx).trim();
      return inner ? `**${inner}**` : '';
    }
    case 'em': case 'i': {
      const inner = inlineChildren(el, ctx).trim();
      return inner ? `*${inner}*` : '';
    }
    case 's': case 'del': case 'strike': {
      const inner = inlineChildren(el, ctx).trim();
      return inner ? `~~${inner}~~` : '';
    }
    case 'code': {
      const raw = (el.textContent ?? '').replace(/\s*\n\s*/g, ' ');
      if (!raw.trim()) return '';
      const fence = raw.includes('`') ? '``' : '`';
      return `${fence}${raw}${fence}`;
    }
    case 'audio': case 'video': {
      const src = el.getAttribute('src')
        ?? el.querySelector('source')?.getAttribute('src') ?? '';
      ctx.warnings.add(`Média <${tag}> converti en lien`);
      if (!src) return '';
      const classified = classifyUrl(src);
      if (classified.kind === 'relative' || classified.kind === 'external') {
        const name = escapeMarkdownText(src.split('/').pop() || tag);
        return `[${name}](${classified.url})`;
      }
      return '';
    }
    default:
      // span, u, mark, sub, sup, small, time, font, unknown inline tags:
      // transparent, attributes (handlers, style) are never emitted.
      return inlineChildren(el, ctx);
  }
}

function inlineText(el: Element, ctx: HtmlCtx): string {
  return inlineChildren(el, ctx).replace(/[ \t]+/g, ' ').trim();
}

function listMarkdown(list: Element, ctx: HtmlCtx, depth: number): string {
  const ordered = list.tagName.toLowerCase() === 'ol';
  const start = Number.parseInt(list.getAttribute('start') ?? '1', 10) || 1;
  const lines: string[] = [];
  let index = 0;
  for (const item of [...list.children].filter(child => child.tagName === 'LI')) {
    const checkbox = item.querySelector(':scope > input[type="checkbox"], :scope > label > input[type="checkbox"]');
    const nested = [...item.children].filter(child => ['UL', 'OL'].includes(child.tagName));
    const own = [...item.childNodes]
      .filter(node => !(node.nodeType === 1 && ['UL', 'OL'].includes((node as Element).tagName)))
      .map(node => inlineNode(node, ctx)).join('')
      .replace(/[ \t]+/g, ' ').trim();
    const marker = checkbox
      ? `- [${(checkbox as HTMLInputElement).checked || checkbox.hasAttribute('checked') ? 'x' : ' '}]`
      : ordered ? `${start + index}.` : '-';
    lines.push(`${'  '.repeat(depth)}${marker} ${own}`.trimEnd());
    for (const sub of nested) lines.push(listMarkdown(sub, ctx, depth + 1));
    index += 1;
  }
  return lines.join('\n');
}

function tableMarkdown(table: Element, ctx: HtmlCtx): string {
  const rows = [...table.querySelectorAll(':scope > thead > tr, :scope > tbody > tr, :scope > tr')];
  if (!rows.length) return '';
  const cells = rows.map(row => [...row.children]
    .filter(cell => ['TH', 'TD'].includes(cell.tagName))
    .map(cell => inlineText(cell, ctx).replace(/\|/g, '\\|').replace(/\s*\n\s*/g, ' ')));
  const width = Math.max(...cells.map(row => row.length), 0);
  if (!width) return '';
  const render = (row: string[]) =>
    `| ${Array.from({ length: width }, (_, i) => row[i] ?? '').join(' | ')} |`;
  const [head, ...body] = cells;
  return [render(head ?? []), `| ${Array.from({ length: width }, () => '---').join(' | ')} |`,
    ...body.map(render)].join('\n');
}

const BLOCK_TAGS = new Set([
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'ul', 'ol', 'blockquote',
  'pre', 'hr', 'table', 'figure', 'details', 'div', 'article', 'section',
  'main', 'aside', 'header', 'footer', 'nav', 'li', 'figcaption',
]);

function blockChildren(el: Element, ctx: HtmlCtx): string[] {
  const blocks: string[] = [];
  let inlineRun: Node[] = [];
  const flush = () => {
    if (!inlineRun.length) return;
    const text = inlineRun.map(node => inlineNode(node, ctx)).join('')
      .replace(/[ \t]+/g, ' ').trim();
    inlineRun = [];
    if (text) blocks.push(text);
  };
  for (const node of [...el.childNodes]) {
    const tag = node.nodeType === 1 ? (node as Element).tagName.toLowerCase() : '';
    if (tag && BLOCK_TAGS.has(tag)) {
      flush();
      blocks.push(...blockElement(node as Element, ctx));
    } else if (tag && ACTIVE_TAGS.has(tag)) {
      flush();
      const rendered = inlineNode(node, ctx).trim();
      if (rendered) blocks.push(rendered);
    } else {
      inlineRun.push(node);
    }
  }
  flush();
  return blocks;
}

function blockElement(el: Element, ctx: HtmlCtx): string[] {
  const tag = el.tagName.toLowerCase();
  const cls = el.getAttribute('class') ?? '';
  if (ACTIVE_TAGS.has(tag)) {
    const rendered = inlineNode(el, ctx).trim();
    return rendered ? [rendered] : [];
  }
  if (/^h[1-6]$/.test(tag)) {
    const text = inlineText(el, ctx);
    return text ? [`${'#'.repeat(Number(tag[1]))} ${text}`] : [];
  }
  switch (tag) {
    case 'p': {
      const text = inlineChildren(el, ctx).replace(/[ \t]+/g, ' ').trim();
      return text ? [text] : [];
    }
    case 'hr': return ['---'];
    case 'ul': case 'ol': {
      const text = listMarkdown(el, ctx, 0);
      return text ? [text] : [];
    }
    case 'pre': {
      const code = el.querySelector('code');
      const lang = (code?.getAttribute('class') ?? cls)
        .match(/language-([a-z0-9+#-]+)/i)?.[1] ?? '';
      const raw = (code?.textContent ?? el.textContent ?? '').replace(/\n$/, '');
      const fence = raw.includes('```') ? '````' : '```';
      return [`${fence}${lang}\n${raw}\n${fence}`];
    }
    case 'blockquote': {
      const inner = blockChildren(el, ctx);
      const text = (inner.length ? inner : [inlineText(el, ctx)]).join('\n\n');
      return text.trim() ? [text.split('\n').map(line => line ? `> ${line}` : '>').join('\n')] : [];
    }
    case 'table': {
      const text = tableMarkdown(el, ctx);
      return text ? [text] : [];
    }
    case 'details': {
      const summary = el.querySelector(':scope > summary');
      const rest = [...el.childNodes].filter(node => node !== summary);
      const holder = el.ownerDocument.createElement('div');
      rest.forEach(node => holder.appendChild(node.cloneNode(true)));
      const blocks = blockChildren(holder, ctx);
      const head = summary ? `**${inlineText(summary, ctx)}**` : '';
      return [head, ...blocks].filter(Boolean);
    }
    case 'figure': {
      if (/\bequation\b/.test(cls)) {
        ctx.warnings.add('Équation convertie en texte brut, à vérifier');
        const raw = (el.textContent ?? '').trim();
        return raw ? [`$$\n${raw}\n$$`] : [];
      }
      const blocks = blockChildren(el, ctx);
      return blocks;
    }
    case 'figcaption': {
      const text = inlineText(el, ctx);
      return text ? [`*${text}*`] : [];
    }
    case 'li': {
      const text = inlineText(el, ctx);
      return text ? [`- ${text}`] : [];
    }
    default: {
      // div/article/section/aside/... containers (Notion column lists,
      // callouts, toggles, bookmarks): recurse; callouts quote their body.
      if (/\bcallout\b/.test(cls)) {
        const inner = blockChildren(el, ctx).join('\n\n');
        return inner.trim()
          ? [inner.split('\n').map(line => line ? `> ${line}` : '>').join('\n')] : [];
      }
      return blockChildren(el, ctx);
    }
  }
}

/**
 * Convert one Notion HTML-export page to Markdown. Throws (never
 * truncates) past the size/element bounds, mirroring the CSV limits.
 */
export function convertNotionHtml(html: string): ConvertedNotionHtml {
  if (html.length > MAX_HTML_BYTES) {
    throw new Error(`Page HTML trop volumineuse (${(html.length / 1_000_000).toFixed(1)} Mo, maximum ${(MAX_HTML_BYTES / 1_000_000).toFixed(0)} Mo), rien n'a été tronqué`);
  }
  const ctx: HtmlCtx = { warnings: new Set() };
  const doc = new DOMParser().parseFromString(html, 'text/html');
  if (doc.getElementsByTagName('*').length > MAX_HTML_ELEMENTS) {
    throw new Error(`Page HTML trop complexe (plus de ${MAX_HTML_ELEMENTS} éléments), rien n'a été tronqué`);
  }
  // Active content anywhere (head included) is reported once per tag.
  for (const tag of ['script', 'style', 'iframe', 'object', 'embed', 'form']) {
    if (doc.getElementsByTagName(tag).length) {
      ctx.warnings.add(`Contenu actif ou non pris en charge ignoré : <${tag}>`);
    }
  }

  const properties: Record<string, string> = {};
  const propsTable = doc.querySelector('table.properties, .properties table');
  if (propsTable) {
    for (const row of [...propsTable.querySelectorAll('tr')]) {
      const key = row.querySelector('th')?.textContent?.trim();
      const valueCell = row.querySelector('td');
      if (key && valueCell) properties[key] = inlineText(valueCell, ctx);
    }
    propsTable.remove();
  }

  const titleEl = doc.querySelector('h1.page-title, .page-title');
  const title = (titleEl?.textContent ?? doc.title ?? '').trim() || undefined;
  titleEl?.remove();

  const blocks: string[] = [];
  const cover = doc.querySelector('header img.page-cover, img.page-cover');
  if (cover) {
    const rendered = imageMarkdown(cover, ctx);
    if (rendered) blocks.push(rendered);
    cover.remove();
  }
  const description = doc.querySelector('p.page-description, .page-description');
  if (description) {
    const text = inlineText(description, ctx);
    if (text) blocks.push(`*${text}*`);
    description.remove();
  }

  const body = doc.querySelector('.page-body') ?? doc.querySelector('article') ?? doc.body;
  if (body) blocks.push(...blockChildren(body, ctx));

  const content = blocks.filter(block => block.trim()).join('\n\n').trim();
  if (!content) ctx.warnings.add('Page HTML sans contenu convertible (pad créé vide)');
  if (content.length > MAX_IMPORTED_CONTENT_CHARS) {
    throw new Error('Page HTML convertie trop volumineuse pour un pad (1,9 M caractères maximum), rien n\'a été tronqué');
  }
  return {
    ...(title ? { title } : {}),
    content,
    properties,
    warnings: [...ctx.warnings],
  };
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
  return (/\.(md|csv|html?)$/i.test(path) || Boolean(attachmentMime(path)))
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
      file = new File([text], name, { type: /\.csv$/i.test(name) ? 'text/csv' : /\.html?$/i.test(name) ? 'text/html' : 'text/markdown' }) as RelativeFile;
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
  const rawName = filename.replace(/\.(md|csv|html?)$/i, '').replace(/_all$/i, '');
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
    .filter(file => /\.(md|csv|html?)$/i.test(file.name))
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
  /** Subset of notes coming from a Notion HTML export. */
  htmlPages: number;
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
  let htmlPages = 0;
  let databases = 0;
  let notionIds = 0;
  for (const file of selected) {
    if (/\.csv$/i.test(file.name)) databases += 1; else { notes += 1; if (/\.html?$/i.test(file.name)) htmlPages += 1; }
    const location = noteLocation(file as RelativeFile);
    if (location.folder) folders.add(location.folder);
    if (location.notionId) notionIds += 1;
  }
  const attachments = buildAttachmentIndex(files).files;
  return {
    notes,
    htmlPages,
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
      } else if (/\.html?$/i.test(file.name)) {
        if (file.size && file.size > MAX_HTML_BYTES) {
          throw new Error(`Page HTML trop volumineuse (${(file.size / 1_000_000).toFixed(1)} Mo, maximum ${(MAX_HTML_BYTES / 1_000_000).toFixed(0)} Mo), rien n'a été tronqué`);
        }
        const converted = convertNotionHtml(raw);
        if (converted.title) displayName = stripNotionId(converted.title).name;
        const extra: Record<string, string> = { ...converted.properties };
        if (location.notionId) extra['notion-id'] = location.notionId;
        const withProperties = appendPreservedProperties(converted.content, extra);
        const embedded = await embedReferencedAttachments(
          withProperties, file, attachmentIndex, attachmentCache,
        );
        attachmentCount = embedded.embedded.length;
        const allWarnings = [...converted.warnings, ...embedded.warnings];
        if (allWarnings.length) warning = allWarnings.join(' ; ');
        attachmentMaterial = embedded.embedded
          .map(item => `${item.path}:${item.hash}`).sort().join('\n');
        payload = { content: embedded.content };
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
