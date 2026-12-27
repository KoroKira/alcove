import { parseWikiLink } from './wikilinks';

export interface TocItem { level: number; text: string; slug: string; }

/** Slug stable, accents normalisés, doublons dédupliqués (-2, -3…). */
export function slugifyHeading(text: string, seen: Map<string, number>): string {
  const base = text
    .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .toLowerCase().replace(/[^a-z0-9\s-]/g, '').trim()
    .replace(/\s+/g, '-') || 'section';
  const n = (seen.get(base) ?? 0) + 1;
  seen.set(base, n);
  return n === 1 ? base : `${base}-${n}`;
}

function cleanHeadingText(raw: string): string {
  return raw
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    // Libellé réellement affiché par le rendu (alias, sinon dernier segment).
    .replace(/\[\[([^\]]+)\]\]/g, (_, inner: string) => parseWikiLink(inner).label)
    .replace(/<[^>]+>/g, '')
    .replace(/\*\*|__|~~|\*|_|`/g, '')
    .replace(/\s+#+\s*$/, '')
    .trim();
}

/** Sommaire H1-H3 ; titres dans les blocs de code ignorés. */
export function extractToc(md: string): TocItem[] {
  const items: TocItem[] = [];
  const seen = new Map<string, number>();
  let fence: string | null = null;
  for (const line of md.split('\n')) {
    const fenceMatch = line.match(/^\s{0,3}(`{3,}|~{3,})/);
    if (fenceMatch) {
      const marker = fenceMatch[1]![0]!;
      if (fence === null) fence = marker;
      else if (fence === marker) fence = null;
      continue;
    }
    if (fence !== null) continue;
    const m = line.match(/^(#{1,3})\s+(.+)$/);
    if (!m) continue;
    const text = cleanHeadingText(m[2] ?? '');
    if (!text) continue;
    items.push({ level: (m[1] ?? '').length, text, slug: slugifyHeading(text, seen) });
  }
  return items;
}

const HTML_ENTITIES: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };

/** marked échappe & < > " ' : revenir au texte source avant de slugifier. */
function decodeHtmlEntities(html: string): string {
  return html.replace(/&(#x[0-9a-f]+|#[0-9]+|[a-z]+);/gi, (entity, code: string) => {
    if (code[0] === '#') {
      const n = code[1] === 'x' || code[1] === 'X' ? parseInt(code.slice(2), 16) : parseInt(code.slice(1), 10);
      return Number.isFinite(n) && n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : entity;
    }
    return HTML_ENTITIES[code.toLowerCase()] ?? entity;
  });
}

/** Ids des titres rendus, alignés sur extractToc (même slug, même dédup).
 *  `sourceText` rend au texte d'un titre ce que le rendu y a remplacé
 *  par un jeton (formules : MATH_INLINE_n_END → `$x$`), pour slugifier
 *  le même texte que le sommaire. */
export function addHeadingIds(html: string, sourceText: (text: string) => string = t => t): string {
  const seen = new Map<string, number>();
  return html.replace(/<h([1-3])>([\s\S]*?)<\/h\1>/g, (_, level, content) => {
    const text = cleanHeadingText(sourceText(decodeHtmlEntities(String(content).replace(/<[^>]+>/g, ''))));
    return `<h${level} id="toc-${slugifyHeading(text, seen)}">${content}</h${level}>`;
  });
}
