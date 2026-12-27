/**
 * Wikilinks `[[name]]` and transclusions `![[name]]` of the document
 * preview as placeholder tokens (mobile render audit 2026-12-27).
 *
 * The old pass replaced them with HTML straight in the markdown source:
 * inside inline code (the start guide shows `[[nom-du-pad]]` as an
 * example) marked then escaped the inserted tags and the reader saw
 * `[[nom-du-pad</span>`; a label holding HTML went through as real
 * markup; a callout body (parsed on its own before the pass) kept its
 * links raw. Here code is masked first (lib/documentBlocks maskCode) so
 * it stays literal, each link becomes a token that the caller restores
 * after sanitization with HTML built from escaped text, and a
 * transclusion alone on its line is framed as its own paragraph with the
 * line's quote prefix, so it stays in its blockquote or callout.
 */
import { maskCode } from './documentBlocks';

export const linkToken = (id: number) => `DOCLINK_${id}_END`;
export const embedToken = (id: number) => `DOCEMBED_${id}_END`;

export interface LinkRenderer {
  /** HTML for `[[name]]` (label and attributes already escaped). */
  link: (name: string) => string;
  /** HTML for `![[name]]`; `block` when it is an embedded pad (a div). */
  embed: (name: string) => { html: string; block: boolean };
}

export interface ExtractedLinks {
  text: string;
  /** Token → HTML, for restorePlaceholders. */
  entries: Map<string, string>;
  /** Token → visible label (heading ids are slugged from it). */
  labels: Map<string, string>;
}

const EMBED_LINE_RE = /^((?:[ \t]*>)*[ \t]{0,3})!\[\[([^\]\n]+)\]\][ \t]*$/;
const LINK_RE = /(!?)\[\[([^\]\n]+)\]\]/g;

export function extractLinks(
  text: string,
  renderer: LinkRenderer,
  label: (name: string) => string,
): ExtractedLinks {
  const entries = new Map<string, string>();
  const labels = new Map<string, string>();
  if (!text.includes('[[')) return { text, entries, labels };
  const code = maskCode(text);
  let id = 0;
  const add = (html: string, name: string, block: boolean): string => {
    const token = block ? embedToken(id) : linkToken(id);
    id++;
    entries.set(token, html);
    labels.set(token, label(name));
    return token;
  };
  const out: string[] = [];
  for (const line of code.text.split('\n')) {
    const alone = EMBED_LINE_RE.exec(line);
    if (alone) {
      const prefix = alone[1] ?? '';
      const name = alone[2] ?? '';
      const { html, block } = renderer.embed(name);
      if (block) {
        // Own paragraph inside the same container (see documentBlocks framed).
        const blank = prefix.trimEnd();
        out.push(blank, prefix + add(html, name, true), blank);
        continue;
      }
      out.push(prefix + add(html, name, false));
      continue;
    }
    out.push(line.replace(LINK_RE, (_, bang: string, name: string) => {
      if (!bang) return add(renderer.link(name), name, false);
      const { html, block } = renderer.embed(name);
      return add(html, name, block);
    }));
  }
  return { text: code.restore(out.join('\n')), entries, labels };
}

/** Heading text with link tokens back to their visible label. */
export function linkLabelsIn(text: string, labels: ReadonlyMap<string, string>): string {
  if (labels.size === 0) return text;
  return text.replace(/DOC(?:LINK|EMBED)_\d+_END/g, token => labels.get(token) ?? token);
}
