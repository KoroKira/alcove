/** Strip only leading metadata, before Markdown rules erase the delimiters. */
export function withoutFrontmatter(raw: string): string {
  const text = raw.trimStart();
  const yaml = /^---[ \t]*\r?\n(?=[\w.-]+:)[\s\S]*?^---[ \t]*\r?$/m;
  const header = text.startsWith('---') && yaml.exec(text);
  if (header && header.index === 0) {
    return text.slice(header[0].length).trimStart();
  }
  return text.replace(/^title:[^\n]*\ntags:[^\n]*\n(?:[ \t]*-[^\n]*\n)*createdAt:[^\n]*(?:\n|$)/, '').trimStart();
}

/**
 * Turn a raw Markdown excerpt into a clean one-line plain-text snippet.
 *
 * Search excerpts come straight from pad content, so the Cmd+K palette used
 * to show `## Titre **gras** [[Lien]] - [ ] tâche` verbatim. A preview line
 * should read like prose: keep the words (and #tags), drop the syntax.
 */
export function cleanSnippet(raw: string): string {
  return withoutFrontmatter(raw)
    // Fenced code markers (keep the code words themselves).
    .replace(/^\s*```[^\n]*$/gm, ' ')
    // Images: keep the alt text, drop the URL.
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    // Links: keep the label, drop the URL.
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    // Wiki links: [[Cible|alias]] -> alias, [[Cible]] -> Cible.
    .replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_m, target: string, alias?: string) => alias ?? target)
    // HTML tags.
    .replace(/<[^>]+>/g, ' ')
    // Line-leading structure: headings, quotes, list bullets, checkboxes,
    // numbered items. A leading "#tag" (no space) is content, not a heading.
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s*>\s?/gm, '')
    .replace(/^\s*[-*+]\s+\[[ xX]\]\s+/gm, '')
    // Excerpts are sliced mid-content, so a checkbox marker can also appear
    // mid-line; that exact shape is never prose.
    .replace(/\s[-*+]\s+\[[ xX]\]\s+/g, ' ')
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/^\s*\d+[.)]\s+/gm, '')
    // Table rows: drop separator rows, turn cell pipes into middots.
    .replace(/^\s*\|?[\s:|-]+\|[\s:|-]*$/gm, ' ')
    .replace(/\s*\|\s*/g, ' · ')
    // Horizontal rules.
    .replace(/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/gm, ' ')
    // Emphasis / code / strikethrough markers, keeping the inner text.
    .replace(/(\*\*|__)(.+?)\1/g, '$2')
    .replace(/~~(.+?)~~/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/(^|[\s(])\*([^*\n]+)\*/g, '$1$2')
    // Single-underscore emphasis only at word boundaries, so snake_case
    // identifiers in notes survive untouched.
    .replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,;:!?]|$)/g, '$1$2')
    // Collapse all whitespace (including newlines) into single spaces and
    // trim dangling separators left by stripped structure.
    .replace(/\s+/g, ' ')
    .replace(/(· )+/g, '· ')
    .replace(/^[\s·—-]+|[\s·—-]+$/g, '')
    .trim();
}
