import { render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad from './DocumentPad';

vi.mock('@monaco-editor/react', () => ({
  loader: { config: vi.fn() },
  default: ({ value, onChange, options }: { value: string; onChange: (value: string) => void; options: { readOnly?: boolean; ariaLabel?: string } }) => (
    <textarea aria-label={options.ariaLabel} value={value} readOnly={options.readOnly} onChange={event => onChange(event.target.value)} />
  ),
}));
vi.mock('monaco-editor/esm/vs/editor/editor.api', () => ({}));
vi.mock('monaco-editor/esm/vs/basic-languages/monaco.contribution', () => ({}));
vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }));
vi.mock('mermaid', () => ({
  default: { initialize: vi.fn(), render: vi.fn(async () => ({ svg: '<svg class="mermaid-test-svg"></svg>' })) },
}));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({ useRelatedPads: () => ({ related: [], notIndexed: false }) }));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }) }));

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });



async function renderPreview(content: string, padId: string) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('/backlinks?limit=100')) return response({ backlinks: [] });
    return response({ content, updated_at: 'version-1' });
  }));
  const { container } = render(<DocumentPad padId={padId} />);
  const preview = () => container.querySelector('.document-pad__preview') ?? container;
  return { container, preview };
}

function paragraphs(container: Element): string[] {
  const root = container.querySelector('.document-pad__preview') ?? container;
  return [...root.querySelectorAll('p')].map(p => (p.textContent ?? '').trim());
}

// Block widgets and placeholders inside containers (blockquote, callout,
// list item, code) and glued to neighbouring blocks. Reserve left by
// #444: the extraction regexes only matched at column 0, so a widget in
// a quote or a list item either stayed raw text, or left its container
// (mermaid also kept the `> ` prefixes in its source); callouts and
// display math were restored inside a paragraph (div in p) when glued
// to text; widgets and math inside code were replaced by tokens.
const TOKEN_RE = /HABIT_ITEM_\d|FLASHDECK_\d|MERMAID_PLACEHOLDER_\d|CALLOUT_BLOCK_\d|MATH_(?:BLOCK|INLINE)_\d/;
const MERMAID = ['```mermaid', 'graph TD; A-->B', '```'];
const quoted = (lines: string[]) => lines.map(l => `> ${l}`).join('\n');
const indented = (lines: string[], n: number) => lines.map(l => `${' '.repeat(n)}${l}`).join('\n');
const diagramOf = (node: Element | null) =>
  decodeURIComponent(escape(atob(node?.getAttribute('data-diagram') ?? '')));
const WAIT = { timeout: 4000 };

async function settle(preview: () => Element, selector: string) {
  await waitFor(() => expect(preview().querySelector(selector)).not.toBeNull(), WAIT);
}

function noDivInParagraph(container: Element) {
  // The browser closes a <p> before a <div>: an empty <p></p> or text
  // left directly in the preview root is the trace of a div-in-p restore.
  const root = container.querySelector('.document-pad__preview') ?? container;
  expect([...root.querySelectorAll('p')].filter(p => !p.textContent?.trim() && p.children.length === 0)).toHaveLength(0);
  const looseText = [...root.childNodes].filter(n => n.nodeType === 3 && n.textContent?.trim());
  expect(looseText.map(n => n.textContent)).toEqual([]);
}

describe('mermaid in containers', () => {
  it('stays inside a blockquote with a clean diagram source', async () => {
    const { container, preview } = await renderPreview(quoted(MERMAID), 'mermaid-quote');
    await settle(preview, '.mermaid-placeholder');
    const node = container.querySelector('blockquote .mermaid-placeholder');
    expect(node).not.toBeNull();
    expect(diagramOf(node)).toBe('graph TD; A-->B');
  }, 15000);

  it('keeps a multi-line quote whole: text, diagram, text', async () => {
    const { container, preview } = await renderPreview(quoted(['Avant', ...MERMAID, 'Apres']), 'mermaid-quote-multi');
    await settle(preview, '.mermaid-placeholder');
    const quotes = container.querySelectorAll('blockquote');
    expect(quotes).toHaveLength(1);
    expect(quotes[0]!.querySelector('.mermaid-placeholder')).not.toBeNull();
    expect(paragraphs(quotes[0]!)).toEqual(['Avant', 'Apres']);
  }, 15000);

  it('stays inside a callout body', async () => {
    const { container, preview } = await renderPreview(quoted(['[!TIP]', ...MERMAID]), 'mermaid-callout');
    await settle(preview, '.mermaid-placeholder');
    const node = container.querySelector('.callout__body .mermaid-placeholder');
    expect(node).not.toBeNull();
    expect(diagramOf(node)).toBe('graph TD; A-->B');
  }, 15000);

  it('stays inside its bullet list item without splitting the list', async () => {
    const content = `- item\n${indented(MERMAID, 2)}\n- suite`;
    const { container, preview } = await renderPreview(content, 'mermaid-li');
    await settle(preview, '.mermaid-placeholder');
    expect(container.querySelectorAll('ul')).toHaveLength(1);
    const items = container.querySelectorAll('li');
    expect(items[0]!.querySelector('.mermaid-placeholder')).not.toBeNull();
    expect(items[0]!.textContent).toContain('item');
    expect(items[1]!.textContent).toContain('suite');
  }, 15000);

  it('stays inside its ordered list item, numbering in one list', async () => {
    const content = `1. un\n${indented(MERMAID, 3)}\n2. deux`;
    const { container, preview } = await renderPreview(content, 'mermaid-ol');
    await settle(preview, '.mermaid-placeholder');
    expect(container.querySelectorAll('ol')).toHaveLength(1);
    expect(container.querySelector('ol > li .mermaid-placeholder')).not.toBeNull();
    expect([...container.querySelectorAll('ol > li')].map(li => li.textContent?.trim())).toEqual(['un', 'deux']);
  }, 15000);
});

describe('habit items in containers', () => {
  it('renders the widget inside a blockquote', async () => {
    const { container, preview } = await renderPreview('> - [ ] Courir :: habit', 'habit-quote');
    await settle(preview, '.habit-tracker__name');
    expect(container.querySelector('blockquote .habit-tracker__name')?.textContent).toBe('Courir');
    expect(container.textContent).not.toContain(':: habit');
  }, 15000);

  it('keeps text before and after in a multi-line quote', async () => {
    const { container, preview } = await renderPreview(quoted(['Avant', '- [ ] Courir :: habit', 'Apres']), 'habit-quote-multi');
    await settle(preview, '.habit-tracker__name');
    const quotes = container.querySelectorAll('blockquote');
    expect(quotes).toHaveLength(1);
    expect(quotes[0]!.querySelector('.habit-tracker__name')?.textContent).toBe('Courir');
    expect(paragraphs(quotes[0]!)).toEqual(['Avant', 'Apres']);
  }, 15000);

  it('renders the widget inside a parent list item', async () => {
    const { container, preview } = await renderPreview('- item\n  - [ ] Courir :: habit\n- suite', 'habit-li');
    await settle(preview, '.habit-tracker__name');
    const items = container.querySelectorAll('ul > li');
    expect(items).toHaveLength(2);
    expect(items[0]!.querySelector('.habit-tracker__name')?.textContent).toBe('Courir');
    expect(items[1]!.textContent).toContain('suite');
  }, 15000);

  it('renders the widget inside a callout', async () => {
    const { container, preview } = await renderPreview(quoted(['[!NOTE]', '- [ ] Courir :: habit']), 'habit-callout');
    await settle(preview, '.habit-tracker__name');
    expect(container.querySelector('.callout__body .habit-tracker__name')?.textContent).toBe('Courir');
  }, 15000);

  // Accepted, documented: a habit line between list items is a block
  // widget, not a list item, so the list closes before it and reopens
  // after. No text is lost, order is kept, and an ordered list resumes
  // its numbering (marked emits start="2").
  it('splits a surrounding list without losing text or numbering (accepted)', async () => {
    const { container, preview } = await renderPreview('1. un\n- [ ] Courir :: habit\n2. deux\n3. trois', 'habit-mid-ol');
    await settle(preview, '.habit-tracker__name');
    const lists = container.querySelectorAll('ol');
    expect(lists).toHaveLength(2);
    expect(lists[1]!.getAttribute('start')).toBe('2');
    expect(container.textContent).toMatch(/un[\s\S]*Courir[\s\S]*deux[\s\S]*trois/);
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('splits a task list around the habit, all tasks kept (accepted)', async () => {
    const { container, preview } = await renderPreview('- [ ] tache\n- [ ] Courir :: habit\n- [x] autre', 'habit-tasks');
    await settle(preview, '.habit-tracker__name');
    expect([...container.querySelectorAll('li')].map(li => li.textContent?.trim())).toEqual(['tache', 'autre']);
    expect(container.querySelectorAll('li input[type=checkbox]')).toHaveLength(2);
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);
});

describe('flashcard decks in containers', () => {
  it('renders the deck inside a blockquote', async () => {
    const { container, preview } = await renderPreview(quoted(['Q: Capitale ?', 'A: Paris']), 'deck-quote');
    await settle(preview, '.flashdeck__text');
    expect(container.querySelector('blockquote .flashdeck__text')?.textContent).toBe('Capitale ?');
  }, 15000);

  it('keeps text around the deck in a multi-line quote', async () => {
    const { container, preview } = await renderPreview(quoted(['Avant', 'Q: Capitale ?', 'A: Paris', 'Apres']), 'deck-quote-multi');
    await settle(preview, '.flashdeck__text');
    const quotes = container.querySelectorAll('blockquote');
    expect(quotes).toHaveLength(1);
    expect(quotes[0]!.querySelector('.flashdeck')).not.toBeNull();
    expect(paragraphs(quotes[0]!)).toEqual(['Avant', 'Apres']);
  }, 15000);

  it('renders the deck inside a list item', async () => {
    const { container, preview } = await renderPreview('- item\n  Q: Capitale ?\n  A: Paris\n- suite', 'deck-li');
    await settle(preview, '.flashdeck__text');
    const items = container.querySelectorAll('ul > li');
    expect(items).toHaveLength(2);
    expect(items[0]!.querySelector('.flashdeck__text')?.textContent).toBe('Capitale ?');
    expect(items[0]!.textContent).toContain('item');
  }, 15000);
});

describe('widgets glued to headings, tasks and other widgets', () => {
  it('renders habit, deck and mermaid glued to each other and to text', async () => {
    const content = ['Texte', '- [ ] Courir :: habit', 'Q: q ?', 'A: r', ...MERMAID, 'Fin'].join('\n');
    const { container, preview } = await renderPreview(content, 'glued-chain');
    await settle(preview, '.habit-tracker__name');
    await settle(preview, '.flashdeck__text');
    expect(container.querySelector('.mermaid-placeholder')).not.toBeNull();
    expect(paragraphs(container)).toEqual(['Texte', 'Fin']);
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('renders each widget between two headings', async () => {
    const content = ['# T1', '- [ ] Courir :: habit', '## T2', 'Q: q ?', 'A: r', '## T3', ...MERMAID, '## T4'].join('\n');
    const { container, preview } = await renderPreview(content, 'glued-headings');
    await settle(preview, '.habit-tracker__name');
    await settle(preview, '.flashdeck__text');
    expect(container.querySelector('.mermaid-placeholder')).not.toBeNull();
    expect([...container.querySelectorAll('h1, h2')].filter(h => !h.closest('dialog')).map(h => h.textContent)).toEqual(['T1', 'T2', 'T3', 'T4']);
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('renders deck and mermaid between task list items', async () => {
    const content = ['- [ ] tache', 'Q: q ?', 'A: r', '- [ ] milieu', ...MERMAID, '- [x] autre'].join('\n');
    const { container, preview } = await renderPreview(content, 'glued-tasks');
    await settle(preview, '.flashdeck__text');
    expect(container.querySelector('.mermaid-placeholder')).not.toBeNull();
    expect([...container.querySelectorAll('li')].map(li => li.textContent?.trim())).toEqual(['tache', 'milieu', 'autre']);
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);
});

describe('callouts and math glued or nested', () => {
  it('renders a callout glued to text without breaking the paragraphs', async () => {
    const { container, preview } = await renderPreview('Avant\n> [!NOTE]\n> corps\nApres', 'callout-glued');
    await settle(preview, '.callout');
    expect(paragraphs(container)).toEqual(['Avant', 'corps', 'Apres']);
    noDivInParagraph(container);
  }, 15000);

  it('only turns a quote into a callout when the marker opens it (GFM)', async () => {
    const { container, preview } = await renderPreview('> Avant\n> [!NOTE] corps\n> Apres', 'callout-late-marker');
    await settle(preview, 'blockquote');
    expect(container.querySelector('.callout')).toBeNull();
    expect(container.querySelector('blockquote')?.textContent).toContain('Avant');
    expect(container.querySelector('blockquote')?.textContent).toContain('Apres');
  }, 15000);

  // Accepted, documented: GFM alerts cannot be nested in a list item
  // either; the quote renders as a plain blockquote, text intact.
  it('leaves a callout nested in a list item as a plain quote (accepted)', async () => {
    const { container, preview } = await renderPreview('- item\n  > [!NOTE]\n  > corps\n- suite', 'callout-li');
    await settle(preview, 'li blockquote');
    expect(container.querySelector('li blockquote')?.textContent).toContain('corps');
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('renders math inside a callout', async () => {
    const { container, preview } = await renderPreview('> [!NOTE]\n> Aire $x^2$ ok', 'math-callout');
    await settle(preview, '.callout');
    // KaTeX is lazy-loaded: .katex-inline first appears as .katex-pending
    // holding the raw source, then the preview re-renders once the module
    // lands. Wait for the rendered state, not the placeholder (flake on
    // push CI f55a4ef, twice, while the PR run had KaTeX already warm).
    await waitFor(() => {
      expect(container.querySelector('.callout__body .katex-inline:not(.katex-pending)')).not.toBeNull();
      expect(container.querySelector('.callout__body')?.textContent).not.toContain('$x^2$');
    }, WAIT);
  }, 15000);

  it('renders display math glued to text without breaking the paragraph', async () => {
    const { container, preview } = await renderPreview('Avant\n$$x^2$$\nApres', 'math-glued');
    await settle(preview, '.katex-block');
    expect(paragraphs(container).join(' ')).toMatch(/Avant[\s\S]*Apres/);
    noDivInParagraph(container);
  }, 15000);

  it('renders display math in a multi-line quote, text kept in the quote', async () => {
    const { container, preview } = await renderPreview('> Avant\n> $$x^2$$\n> Apres', 'math-quote');
    await settle(preview, 'blockquote .katex-block');
    const quote = container.querySelector('blockquote')!;
    expect(quote.textContent).toContain('Avant');
    expect(quote.textContent).toContain('Apres');
    expect([...quote.querySelectorAll('p')].filter(p => !p.textContent?.trim())).toHaveLength(0);
  }, 15000);

  it('gives a heading with inline math the id its outline entry targets', async () => {
    const { container, preview } = await renderPreview('# Titre $x$\n\ntexte', 'math-heading');
    await settle(preview, 'h1');
    expect(container.querySelector('h1')?.id).toBe('toc-titre-x');
  }, 15000);
});

describe('widgets and math inside code stay literal', () => {
  it('keeps a habit line inside a fenced code block as code', async () => {
    const { container, preview } = await renderPreview('```\n- [ ] Courir :: habit\nQ: q ?\nA: r\n```', 'code-habit');
    await settle(preview, 'pre code');
    expect(container.querySelector('pre code')?.textContent).toContain('- [ ] Courir :: habit');
    expect(container.querySelector('pre code')?.textContent).toContain('Q: q ?');
    expect(container.textContent).not.toMatch(TOKEN_RE);
    expect(container.querySelector('.habit-item, .flashdeck')).toBeNull();
  }, 15000);

  it('keeps dollar signs in inline and fenced code literal', async () => {
    const { container, preview } = await renderPreview('Lancer `echo $HOME $PATH` puis\n\n```sh\nA=$1 B=$2\n```', 'code-dollars');
    await settle(preview, 'pre code');
    expect(container.querySelector('p code')?.textContent).toBe('echo $HOME $PATH');
    expect(container.querySelector('pre code')?.textContent).toContain('A=$1 B=$2');
    expect(container.querySelector('code .katex-inline, code .katex-block')).toBeNull();
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('keeps a mermaid fence quoted inside a code block as code', async () => {
    const content = '````md\n```mermaid\ngraph TD; A-->B\n```\n````';
    const { container, preview } = await renderPreview(content, 'code-mermaid');
    await settle(preview, 'pre code');
    expect(container.querySelector('pre code')?.textContent).toContain('```mermaid');
    expect(container.querySelector('.mermaid-placeholder')).toBeNull();
  }, 15000);
});

describe('fence and indentation edge cases', () => {
  it('keeps a mermaid fence opened on a list marker line in its item', async () => {
    const content = '- un\n- ```mermaid\n  graph TD; A-->B\n  ```\n- deux';
    const { container, preview } = await renderPreview(content, 'mermaid-marker-line');
    await settle(preview, '.mermaid-placeholder');
    expect(container.querySelectorAll('ul')).toHaveLength(1);
    const items = container.querySelectorAll('ul > li');
    expect(items).toHaveLength(3);
    expect(items[1]!.querySelector('.mermaid-placeholder')).not.toBeNull();
    expect(diagramOf(items[1]!.querySelector('.mermaid-placeholder'))).toBe('graph TD; A-->B');
  }, 15000);

  it('renders a mermaid fence followed by another code fence', async () => {
    const content = [...MERMAID, 'texte', '```js', 'const a = 1;', '```', '- [ ] Courir :: habit'].join('\n');
    const { container, preview } = await renderPreview(content, 'mermaid-then-code');
    await settle(preview, '.mermaid-placeholder');
    await settle(preview, '.habit-tracker__name');
    expect(container.querySelector('pre code')?.textContent).toContain('const a = 1;');
    expect(paragraphs(container)).toContain('texte');
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('leaves a habit line in an indented code block as code', async () => {
    const { container, preview } = await renderPreview('Para\n\n    - [ ] Courir :: habit\n', 'habit-indented-code');
    await settle(preview, 'pre code');
    expect(container.querySelector('pre code')?.textContent).toContain('- [ ] Courir :: habit');
    expect(container.querySelector('.habit-item')).toBeNull();
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('renders a habit nested four columns deep in a list', async () => {
    const content = '- a\n  - b\n    - [ ] Courir :: habit\n- c';
    const { container, preview } = await renderPreview(content, 'habit-deep-li');
    await settle(preview, '.habit-tracker__name');
    expect(container.querySelector('li li .habit-tracker__name')?.textContent).toBe('Courir');
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('keeps an unclosed code fence literal to the end', async () => {
    const { container, preview } = await renderPreview('Texte\n```\n- [ ] Courir :: habit\n$x$', 'unclosed-fence');
    await settle(preview, 'pre code');
    expect(container.querySelector('pre code')?.textContent).toContain('- [ ] Courir :: habit\n$x$');
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);
});

// #434 payloads in the new extraction contexts: names and Q/A taken
// from a quote or a list item must stay inert text.
describe('XSS payloads in containers (#434)', () => {
  it('keeps habit and deck payloads inert in a quote and a list item', async () => {
    const habitPayload = '<img src=x onerror="window.__xssc=1">';
    const qPayload = '<svg onload="window.__xssc=2"></svg>Q';
    const aPayload = '<b onclick="window.__xssc=3">R</b>';
    const content = [
      quoted([`- [ ] ${habitPayload} :: habit`]),
      '',
      '- item',
      `  Q: ${qPayload}`,
      `  A: ${aPayload}`,
    ].join('\n');
    const { container, preview } = await renderPreview(content, 'xss-containers');
    await settle(preview, '.habit-tracker__name');
    await settle(preview, '.flashdeck__text');
    expect(container.querySelector('blockquote .habit-tracker__name')?.textContent).toBe(habitPayload);
    expect([...container.querySelectorAll('li .flashdeck__text')].map(n => n.textContent)).toEqual([qPayload, aPayload]);
    expect(container.querySelector('.habit-tracker img, .flashdeck svg, .flashdeck b, blockquote img, li img')).toBeNull();
    expect((window as unknown as Record<string, unknown>).__xssc).toBeUndefined();
  }, 15000);

  it('keeps a mermaid source in a quote inert until mermaid renders it', async () => {
    const content = quoted(['```mermaid', 'graph TD; A["<img src=x onerror=window.__xssm=1>"]', '```']);
    const { container, preview } = await renderPreview(content, 'xss-mermaid-quote');
    await settle(preview, '.mermaid-placeholder');
    expect(container.querySelector('blockquote img')).toBeNull();
    expect((window as unknown as Record<string, unknown>).__xssm).toBeUndefined();
  }, 15000);
});
