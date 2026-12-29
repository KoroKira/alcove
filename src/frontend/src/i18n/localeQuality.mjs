/**
 * Automated i18n quality gate for the five Alcove locales (issues #29/#30).
 *
 * This is NOT a native-speaker review: es and zh-CN still need one. It is a
 * reproducible guard against the mechanical error classes that slip into
 * locale files between reviews:
 *   - placeholder / HTML / markdown / URL / number drift vs en (and fr)
 *   - broken braces, replacement chars, TODO markers, "..." for "…"
 *   - punctuation and spacing rules per locale (es inverted marks,
 *     zh full-width punctuation and mainland quotes, fr space before :;!?)
 *   - product terms drifting (Alcove, pad/Pads, drawing page/Kanban/Gantt/LaTeX)
 *   - strings left identical to English outside the reviewed allowlist
 *   - aberrant length ratios and dropped sentences (truncated translations)
 *   - plural _one/_other pairs collapsing where the locale distinguishes them
 *
 * Glossary (see docs/i18n-glossary.md for the full table):
 *   Alcove stays "Alcove" everywhere; the generic noun is lowercase "pad"
 *   (plural "pads", group label "Pads") in fr/en/es/zh-CN, "Pad/Pads" in de.
 *   The canvas pad type is user-facing "drawing page" (#345:
 *   Page de dessin / Drawing page / Zeichenseite / Página de
 *   dibujo / 绘图页); "canvas" stays only the technical
 *   pad_type/API/MCP identifier. Kanban/Gantt/LaTeX stay in
 *   fr/en/de/es; zh-CN uses 看板/甘特图/LaTeX. es: tarjetas (flashcards), espacio de trabajo
 *   (workspace), etiquetas (tags). zh-CN: 闪卡, 工作区, 标签, 草稿 (scratch).
 *
 * Run it standalone:  node scripts/check-i18n-quality.mjs
 * It also runs in the vitest suite via localeQuality.test.ts.
 */

export const LOCALE_CODES = ['fr', 'en', 'de', 'es', 'zh-CN'];

/**
 * Strings legitimately identical to English, reviewed 2026-12-16.
 * Map: exact English value -> locales allowed to keep it verbatim.
 * Anything identical to en that is NOT listed here fails the gate, so a
 * newly untranslated string cannot land silently. Loanwords that a native
 * reviewer may still want to revisit (fr "Daily note", "Dashboard",
 * "Scratch"; es/fr "Daily standup", "Smart Research") are listed here and
 * tracked in docs/i18n-glossary.md, not hidden.
 */
export const IDENTICAL_TO_EN_ALLOWLIST = {
  // Proper nouns, brands, formats, units
  'FR/EN': '*', LaTeX: '*', Markdown: '*', Microsoft: '*', 'Mistral AI': '*',
  Notion: '*', Obsidian: '*', OCR: '*', PDF: '*', Recall: '*', Reddit: '*',
  URL: '*', Webhooks: '*', YouTube: '*', '{{size}} RAM': ['fr', 'de', 'es'],
  'Markdown · wikilinks · KaTeX · Mermaid': ['fr', 'es'],
  'Transcription (Whisper)': ['fr'], 'Knowledge Hub (⌘D)': ['fr', 'de'],
  // Product type names / group labels kept across locales (glossary)
  Kanban: ['fr', 'de', 'es'],
  Gantt: ['fr', 'de', 'es'], Pads: '*',
  '{{count}} pad': ['fr', 'es'], '{{count}} pads': ['fr', 'es'],
  '{{count}} pad(s)': ['fr', 'es'],
  // Pure format strings (placeholders and symbols only)
  '{{current}} / {{total}} — {{label}}': '*',
  '{{answered}} · {{correct}} ✓': '*', '“{{query}}”': ['zh-CN'],
  // Attachment citation anchors (#466): page/section format strings
  'p. {{page}}': ['fr'], '§ {{section}}': '*', 'in {{pad}}': ['de'],
  // Cognates and established loanwords, per locale
  Accents: ['fr'], Admin: ['fr', 'de', 'es'], Agent: '*', Architecture: ['fr'],
  Assistant: ['fr'], Auto: ['fr', 'de', 'es'], Board: ['fr', 'de'],
  Brainstorm: ['fr'], Chat: ['fr', 'de', 'es'], 'Chat {{date}}': ['fr', 'de', 'es'],
  Code: ['fr', 'de'], Collection: ['fr'], Color: ['es'],
  'Color {{color}}': ['es'], Compact: ['fr'], Correct: ['fr'],
  'Daily note': ['fr'], 'Daily note (Cmd+T)': ['fr'],
  'Daily standup': ['fr', 'es'], Dashboard: ['fr', 'de'], Database: ['fr'],
  Date: ['fr'], Description: ['fr'], Desktop: ['de'], Destination: ['fr'],
  Details: ['de'], Diff: ['fr', 'de', 'es'], Document: ['fr'],
  Documents: ['fr'], 'Error {{status}}': ['es'], 'Error: {{message}}': ['es'],
  'Error: {{error}}': ['es'],
  '✗ Error': ['es'], Expert: ['fr'], Flashcards: ['fr'],
  '{{count}} flashcards': ['fr'], '{{count}} flashcard(s)': ['fr'],
  Focus: ['fr'], Graph: ['de'], Important: ['fr'], Interface: ['fr'],
  Introduction: ['fr'], Invitations: ['fr'], Link: ['de'], Links: ['de'],
  Logs: ['fr'], Manual: ['es'], Meeting: ['de'], Mentions: ['fr'],
  Name: ['de'], 'Name (optional)': ['de'], 'Name…': ['de'],
  Navigation: ['fr', 'de'], Note: ['fr'], Notes: ['fr'], 'Notes…': ['fr'],
  'Notes, wiki, markdown': ['fr'], Notifications: ['fr'], Offline: ['de'],
  Options: ['fr'], Orange: ['fr', 'de'], Palette: ['fr', 'de'],
  Pause: ['fr', 'de'], 'Permissions (scopes)': ['fr'],
  Persona: ['fr', 'de', 'es'], Personal: ['es'], 'Preset…': ['fr', 'de'],
  Quiz: ['fr', 'de'], Scratch: ['fr', 'de'], Sidebar: ['fr'],
  'Slide {{number}}': ['fr'], 'Smart Research': ['fr', 'de', 'es'],
  Source: ['fr'], 'Source {{number}}': ['fr'], Sources: ['fr'],
  '## Sources': ['fr'], Split: ['fr'], Start: ['de'], Status: ['de'],
  Table: ['fr'], Tags: ['fr', 'de'], 'Tags: {{tags}}': ['de'],
  Templates: ['fr'], Terminal: ['fr', 'de', 'es'], Text: ['de'],
  Theme: ['de'], Type: ['fr'], Versions: ['fr'], Web: ['fr', 'de', 'es'],
  admin: ['fr', 'es'], agent: ['fr'], editor: ['es'],
  extraction: ['fr'], import: ['fr'], manual: ['es'],
  '  ✓ {{count}} chunks': ['fr'], '{{name}} — {{chunks}} chunks': ['fr'],
  // Canvas template element labels (templates.canvas_*): French cognates
  // and language-neutral architecture terms, reviewed 2026-12-23.
  Participants: ['fr'], Actions: ['fr'], question: ['fr'],
  Frontend: ['fr', 'de', 'es'], Backend: ['fr', 'de', 'es'],
  Cache: ['fr', 'de', 'es'], Auth: ['fr', 'de', 'es'],
  'API / Gateway': ['fr', 'de', 'es'], 'pad-name': ['de'],
};

/**
 * Translations that legitimately merge two English sentences into one
 * (checked by hand 2026-12-16), exempt from the dropped-sentence rule.
 */
export const SENTENCE_MERGE_ALLOWLIST = new Set([
  'fr:ai.customPromptPlaceholder', 'es:ai.customPromptPlaceholder',
  'zh-CN:ai.customPromptPlaceholder', 'fr:obsidian.dropNote',
  'de:obsidian.dropNote', 'zh-CN:command.searchUnavailable',
  'zh-CN:account.error',
]);

/** Pad type labels pinned by the glossary, per locale. */
export const TYPE_LABELS = {
  'templates.padType_canvas': { fr: 'Page de dessin', en: 'Drawing page', de: 'Zeichenseite', es: 'Página de dibujo', 'zh-CN': '绘图页' },
  'templates.padType_kanban': { fr: 'Kanban', en: 'Kanban', de: 'Kanban', es: 'Kanban', 'zh-CN': '看板' },
  'templates.padType_gantt': { fr: 'Gantt', en: 'Gantt', de: 'Gantt', es: 'Gantt', 'zh-CN': '甘特图' },
  'templates.padType_latex': { fr: 'LaTeX', en: 'LaTeX', de: 'LaTeX', es: 'LaTeX', 'zh-CN': 'LaTeX' },
  'dashboard.typeCanvas': { fr: 'Page de dessin', en: 'Drawing page', de: 'Zeichenseite', es: 'Página de dibujo', 'zh-CN': '绘图页' },
  'shortcuts.canvas': { fr: 'Page de dessin', en: 'Drawing page', de: 'Zeichenseite', es: 'Página de dibujo', 'zh-CN': '绘图页' },
  'dashboard.pads': { fr: 'Pads', en: 'Pads', de: 'Pads', es: 'Pads', 'zh-CN': 'Pads' },
  'command.groupPads': { fr: 'Pads', en: 'Pads', de: 'Pads', es: 'Pads', 'zh-CN': 'Pads' },
};

export function flatten(tree, prefix = '', out = {}) {
  for (const [key, value] of Object.entries(tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === 'string') out[path] = value;
    else flatten(value, path, out);
  }
  return out;
}

const sorted = (arr) => [...arr].sort();
const placeholders = (s) => sorted([...s.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]));
const htmlTags = (s) => sorted([...s.matchAll(/<\/?([A-Za-z][\w-]*)/g)].map((m) => m[1]));
const urls = (s) => sorted(s.match(/https?:\/\/[^\s)]+/g) ?? []);
const numbers = (s) =>
  sorted((s.replace(/\{\{\w+\}\}/g, '').match(/\d+(?:[.,]\d+)?/g) ?? [])
    .map((n) => n.replace(',', '.')));
const count = (s, re) => (s.match(re) ?? []).length;

function sentenceCount(s) {
  const cleaned = s.replace(/\b(e\.g|i\.e|etc|max|min|z\. B|vs)\./gi, '');
  return count(cleaned, /[.!?。！？]/g);
}

function terminalClass(s) {
  const t = s.trim().replace(/[”»」"')\]）】]+$/, '');
  const last = t.slice(-1);
  return { '.': '.', '。': '.', '!': '!', '！': '!', '?': '?', '？': '?',
    ':': ':', '：': ':', '…': '…' }[last] ?? '';
}

/**
 * Check every locale against en (reference) and fr (placeholder source).
 * @param {Record<string, Record<string, string>>} flatByLocale flattened locales
 * @returns {{locale: string, key: string, rule: string, detail: string}[]}
 */
export function checkLocales(flatByLocale) {
  const issues = [];
  const add = (locale, key, rule, detail) => issues.push({ locale, key, rule, detail });
  const en = flatByLocale.en;
  const fr = flatByLocale.fr;

  for (const locale of LOCALE_CODES) {
    const flat = flatByLocale[locale];
    if (!flat) { add(locale, '', 'missing-locale', 'locale not provided'); continue; }

    for (const key of Object.keys(en)) {
      if (!(key in flat)) add(locale, key, 'missing-key', 'key absent');
    }
    for (const key of Object.keys(flat)) {
      if (!(key in en)) add(locale, key, 'extra-key', 'key not in en');
    }

    for (const [key, value] of Object.entries(flat)) {
      const ref = en[key];
      if (ref === undefined) continue;

      // --- structural parity vs en (and fr for placeholders) ---
      if (JSON.stringify(placeholders(value)) !== JSON.stringify(placeholders(ref)))
        add(locale, key, 'placeholders', `{{…}} differ from en: ${value}`);
      if (locale !== 'fr' && fr?.[key] !== undefined &&
          JSON.stringify(placeholders(value)) !== JSON.stringify(placeholders(fr[key])))
        add(locale, key, 'placeholders-fr', `{{…}} differ from fr: ${value}`);
      if (JSON.stringify(htmlTags(value)) !== JSON.stringify(htmlTags(ref)))
        add(locale, key, 'html-tags', `HTML tags differ from en: ${value}`);
      if (JSON.stringify(urls(value)) !== JSON.stringify(urls(ref)))
        add(locale, key, 'urls', `URLs differ from en: ${value}`);
      if (JSON.stringify(numbers(value)) !== JSON.stringify(numbers(ref)))
        add(locale, key, 'numbers', `numbers differ from en: ${value}`);
      for (const [rule, re] of [['code-spans', /`[^`]+`/g], ['bold', /\*\*[^*]+\*\*/g],
                                ['wikilinks', /\[\[[^\]]+\]\]/g],
                                ['md-links', /\[[^\]]*\]\([^)]*\)/g]]) {
        if (count(value, re) !== count(ref, re))
          add(locale, key, rule, `${rule} count differs from en: ${value}`);
      }
      const mdTargets = (s) => sorted([...s.matchAll(/\]\(([^)]*)\)/g)].map((m) => m[1]));
      if (JSON.stringify(mdTargets(value)) !== JSON.stringify(mdTargets(ref)))
        add(locale, key, 'md-link-targets', `link targets differ from en: ${value}`);

      // --- corruption / unfinished markers ---
      if (value.includes('�') || /[\u0000-\u0008\u000B-\u001F]/.test(value))
        add(locale, key, 'corrupt-chars', `replacement/control char: ${value}`);
      if (/\b(TODO|FIXME|XXX)\b/.test(value))
        add(locale, key, 'todo-marker', value);
      // Markdown document bodies (templates.*_content,
      // onboarding.guide_content): aligned tables, "- [ ]" checkboxes
      // and LaTeX braces are document structure, not UI punctuation.
      const isDocumentBody = key.endsWith('_content');
      if (value.includes('...'))
        add(locale, key, 'three-dots', `use … instead of ...: ${value}`);
      const braces = value.replace(/\{\{\w+\}\}/g, '').replace(/\\[A-Za-z]+\{\}/g, '');
      if (!isDocumentBody && /[{}]/.test(braces))
        add(locale, key, 'broken-braces', `stray brace outside {{placeholder}}: ${value}`);

      // --- whitespace ---
      const lead = (s) => s.match(/^\s*/)[0];
      const trail = (s) => s.match(/\s*$/)[0];
      if (lead(value) !== lead(ref) || trail(value) !== trail(ref))
        add(locale, key, 'edge-whitespace', `leading/trailing space differs from en: ${JSON.stringify(value)}`);
      if (!isDocumentBody && / {2,}/.test(value.trim()))
        add(locale, key, 'double-space', value);
      // Space before closing punctuation; " .json" file extensions exempt,
      // fr keeps its space before : ; ! ?
      const noExt = value.replace(/ \.(json|zip|md|csv|html|png|pdf)\b/g, '.$1');
      if (!isDocumentBody && / [.,)\]]/.test(noExt))
        add(locale, key, 'space-before-punct', value);
      if (!isDocumentBody && locale !== 'fr' && / [;:!?]/.test(value))
        add(locale, key, 'space-before-punct', value);

      // --- locale punctuation ---
      if (locale === 'es') {
        // Callout markers [!TIP] and transclusion embeds ![[pad]] are
        // Markdown syntax, not Spanish exclamations.
        const stripped = value.replace(/\(\?\)/g, '')
          .replace(/\[![A-Z]+\]/g, '').replace(/!\[\[[^\]]+\]\]/g, '');
        if (stripped.includes('?') && !stripped.includes('¿'))
          add(locale, key, 'es-inverted-question', `missing ¿: ${value}`);
        if (stripped.includes('!') && !stripped.includes('¡'))
          add(locale, key, 'es-inverted-exclaim', `missing ¡: ${value}`);
      }
      if (locale === 'zh-CN') {
        if (/[「」]/.test(value))
          add(locale, key, 'zh-corner-quotes', `use “” in zh-CN, not 「」: ${value}`);
        const noTagSyntax = value.replace(/tag:/g, 'tag：');
        if (/[\u4e00-\u9fff][,;:?!]|[,;:?!][\u4e00-\u9fff]/.test(noTagSyntax) ||
            /[\u4e00-\u9fff]\.(?!\d)/.test(noTagSyntax))
          add(locale, key, 'zh-ascii-punct', `half-width punctuation next to CJK: ${value}`);
        if (/\bPad\b/.test(value.replace(/\{\{\w+\}\}/g, '')))
          add(locale, key, 'zh-pad-case', `generic noun is lowercase "pad" (group label "Pads"): ${value}`);
      }

      // --- product terms ---
      if (count(value, /Alcove/g) !== count(ref, /Alcove/g) ||
          count(value, /\balcove\b/g) !== count(ref, /\balcove\b/g))
        add(locale, key, 'product-term-alcove', `Alcove mentions differ from en: ${value}`);
      const pinned = TYPE_LABELS[key]?.[locale];
      if (pinned !== undefined && value !== pinned)
        add(locale, key, 'type-label', `expected "${pinned}", got "${value}"`);

      if (locale === 'en') continue;

      // --- identical to English outside the reviewed allowlist ---
      if (value === ref && value.length >= 3 && /[A-Za-z]/.test(value)) {
        const allowed = IDENTICAL_TO_EN_ALLOWLIST[value];
        if (allowed !== '*' && !(Array.isArray(allowed) && allowed.includes(locale)))
          add(locale, key, 'identical-to-en', `untranslated? "${value}"`);
      }

      // --- aberrant length / dropped sentences (truncation) ---
      if (ref.length >= 30) {
        const ratio = value.length / ref.length;
        const [lo, hi] = locale === 'zh-CN' ? [0.15, 1.1] : [0.55, 1.9];
        if (ratio < lo || ratio > hi)
          add(locale, key, 'length-ratio', `ratio ${ratio.toFixed(2)} vs en: ${value}`);
      }
      if (ref.length >= 40 && sentenceCount(ref) >= 2 &&
          sentenceCount(value) < sentenceCount(ref) &&
          !SENTENCE_MERGE_ALLOWLIST.has(`${locale}:${key}`))
        add(locale, key, 'dropped-sentence', `fewer sentences than en: ${value}`);

      // --- terminal punctuation class ---
      const refTerm = terminalClass(ref);
      if (refTerm && terminalClass(value) !== refTerm &&
          !(refTerm === '…' && value.includes('…')))
        add(locale, key, 'terminal-punct', `en ends "${refTerm}": ${value}`);
    }

    // --- plural pairs (zh-CN has no plural distinction) ---
    if (locale !== 'zh-CN') {
      for (const key of Object.keys(flat)) {
        if (!key.endsWith('_one')) continue;
        const other = `${key.slice(0, -4)}_other`;
        if (flat[other] !== undefined && flat[key] === flat[other] && en[key] !== en[other])
          add(locale, key, 'plural-collapsed', `_one equals _other: ${flat[key]}`);
      }
    }
  }
  return issues;
}
