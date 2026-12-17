import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { renderChatContent } from './chatTypes';
import i18n from '../i18n';

// renderChatContent reads the real i18n instance; pin the language these
// assertions are written in (same reason as chatTypes.table.test).
beforeAll(async () => { await i18n.changeLanguage('en'); });

const wrap = (node: React.ReactNode) => render(<div className="ai-msg__content">{node}</div>);

describe('chat markdown prose', () => {
  it('renders headings, bold, italic, lists and inline code', () => {
    const { container } = wrap(renderChatContent(
      '## Verdict\n\nThe gap is **localised** and *measured* at `0.21 mm`.\n\n- first **step**\n- second step\n\n1. print\n2. scan\n\n### Next',
    ));
    expect(screen.getByRole('heading', { level: 2, name: 'Verdict' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 3, name: 'Next' })).toBeInTheDocument();
    expect(container.querySelector('strong')?.textContent).toBe('localised');
    expect(container.querySelector('em')?.textContent).toBe('measured');
    expect(container.querySelector('code')?.textContent).toBe('0.21 mm');
    expect(container.querySelectorAll('ul li')).toHaveLength(2);
    expect(container.querySelectorAll('ol li')).toHaveLength(2);
    expect(container.textContent).not.toContain('**');
    expect(container.textContent).not.toContain('##');
  });

  it('keeps single newlines as line breaks, as plain chat prose did', () => {
    const { container } = wrap(renderChatContent('line one\nline two'));
    expect(container.querySelector('p')?.innerHTML).toContain('line one<br>line two');
  });

  it('renders fenced code blocks verbatim, citations and markdown untouched inside', () => {
    const onCite = vi.fn();
    const { container } = wrap(renderChatContent(
      'Control [[1]]:\n\n```python\nprint("**not bold** [[1]]")\n```\n\nDone.',
      { onCite, knownSources: new Set([1]) },
    ));
    const pre = container.querySelector('pre');
    expect(pre?.textContent).toContain('print("**not bold** [[1]]")');
    expect(pre?.querySelector('strong')).toBeNull();
    expect(pre?.getAttribute('tabindex')).toBe('0');
    // Only the prose citation became a chip.
    expect(screen.getAllByRole('link', { name: 'Source 1' })).toHaveLength(1);
  });

  it('renders blockquotes, task lists and horizontal rules', () => {
    const { container } = wrap(renderChatContent(
      '> never conclude on one scan\n\n- [x] scanned\n- [ ] printed\n\n---\n\nEnd.',
    ));
    expect(container.querySelector('blockquote')?.textContent).toContain('never conclude');
    const boxes = container.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    expect(boxes).toHaveLength(2);
    expect(boxes[0]?.checked).toBe(true);
    expect(boxes[0]?.disabled).toBe(true);
    expect(boxes[1]?.checked).toBe(false);
    expect(container.querySelector('hr')).not.toBeNull();
  });

  it('keeps [[N]] citations clickable in headings, lists, bold and link text', () => {
    const onCite = vi.fn();
    const { container } = wrap(renderChatContent(
      '## Result [[1]]\n\n- **fact [[1]]**\n- see [the procedure [[1]]](https://example.com/p)\n\nInvented [[9]] stays inert.',
      { onCite, knownSources: new Set([1]) },
    ));
    const chips = screen.getAllByRole('link', { name: 'Source 1' });
    expect(chips).toHaveLength(2); // heading + bold list item
    fireEvent.click(chips[0]!);
    expect(onCite).toHaveBeenCalledWith(1);
    // Inside link text the chip is a span the handler intercepts instead of
    // nesting anchors; clicking it cites rather than navigating.
    const inLink = container.querySelector('[data-rag-cite="1"]');
    expect(inLink).not.toBeNull();
    expect(inLink?.closest('a')?.getAttribute('href')).toBe('https://example.com/p');
    fireEvent.click(inLink!);
    expect(onCite).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('link', { name: 'Source 9' })).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Citation 9 with no matching source/ })).toBeInTheDocument();
    expect(container.textContent).not.toContain('[[1]]');
  });

  it('leaves citation markers literal in inline code and without cite handlers', () => {
    const { container } = wrap(renderChatContent(
      'Marker `[[1]]` quoted, fact [[1]].',
      { onCite: vi.fn(), knownSources: new Set([1]) },
    ));
    expect(container.querySelector('code')?.textContent).toBe('[[1]]');
    expect(screen.getAllByRole('link', { name: 'Source 1' })).toHaveLength(1);

    const plain = wrap(renderChatContent('Classic chat **bold** [[1]]'));
    expect(plain.container.querySelector('strong')?.textContent).toBe('bold');
    expect(plain.container.textContent).toContain('[[1]]');
    expect(plain.container.querySelector('.ai-msg__cite')).toBeNull();
  });

  it('opens external links in a new tab with noopener, leaves internal ones alone', () => {
    const { container } = wrap(renderChatContent(
      '[doc](https://example.com/a) [pad](/pad/abc) [mail](mailto:a@example.com) [raw](//example.com/b)',
    ));
    const byText = (t: string) => [...container.querySelectorAll('a')].find(a => a.textContent === t);
    expect(byText('doc')?.getAttribute('target')).toBe('_blank');
    expect(byText('doc')?.getAttribute('rel')).toBe('noopener noreferrer');
    expect(byText('raw')?.getAttribute('rel')).toBe('noopener noreferrer');
    expect(byText('pad')?.getAttribute('target')).toBeNull();
    expect(byText('mail')?.getAttribute('target')).toBeNull();
  });

  it('neutralises XSS: script, onerror, javascript:, overlay style, spoofed id, form', () => {
    const { container } = wrap(renderChatContent(
      'Hi <script>alert(1)</script> <img src=x onerror="alert(2)"> [x](javascript:alert(3)) '
      + '<div style="position:fixed;inset:0" id="rag-src-0-1">overlay</div> '
      + '<a href="https://example.com" onclick="alert(4)">y</a> '
      + '<iframe src="https://example.com"></iframe> '
      + '<form action="https://example.com"><input type="password"></form>',
    ));
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('iframe')).toBeNull();
    expect(container.querySelector('form')).toBeNull();
    expect(container.querySelector('input[type="password"]')).toBeNull();
    expect(container.querySelector('[onerror]')).toBeNull();
    expect(container.querySelector('[onclick]')).toBeNull();
    expect(container.querySelector('[style]')).toBeNull();
    expect(container.querySelector('#rag-src-0-1')).toBeNull();
    for (const a of container.querySelectorAll('a')) {
      expect(a.getAttribute('href') ?? '').not.toMatch(/^javascript:/i);
    }
    expect(container.innerHTML).not.toContain('onerror');
    expect(container.textContent).toContain('overlay');
  });

  it('wraps tables nested in a blockquote or list in the scroll box', () => {
    const { container } = wrap(renderChatContent(
      '> | A | B |\n> |---|---|\n> | 1 | 2 |\n\n- item\n\n  | C | D |\n  |---|---|\n  | 3 | 4 |',
    ));
    expect(container.querySelectorAll('table')).toHaveLength(2);
    expect(container.querySelectorAll('.ai-msg__table-wrap table')).toHaveLength(2);
    expect(screen.getAllByRole('region', { name: /Table \(scroll horizontally/ })).toHaveLength(2);
  });

  it('keeps a header-only table literal while streaming, prose around it rendered', () => {
    const { container } = wrap(renderChatContent(
      '**Intro**\n\n| Face | Gap |\n|---|---|\n\nConclusion.',
    ));
    expect(container.querySelector('table')).toBeNull();
    expect(container.querySelector('strong')?.textContent).toBe('Intro');
    expect(container.textContent).toContain('| Face | Gap |');
    expect(container.textContent).toContain('Conclusion.');
  });

  it('does not swallow prose after a header-only table into a table cell', () => {
    const { container } = wrap(renderChatContent(
      '| Face | Gap |\n|---|---|\nConclusion without pipes',
    ));
    expect(container.querySelector('table')).toBeNull();
    expect(container.textContent).toContain('Conclusion without pipes');
  });

  it('renders prose around a segmented table as markdown', () => {
    const { container } = wrap(renderChatContent(
      '**Before**\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n- after item',
    ));
    expect(container.querySelector('table')).not.toBeNull();
    expect(container.querySelector('strong')?.textContent).toBe('Before');
    expect(container.querySelector('ul li')?.textContent).toBe('after item');
  });

  it('survives partial markdown while streaming', () => {
    const { container } = wrap(renderChatContent('Texte **gras non fermé et [lien cassé](https://'));
    expect(container.textContent).toContain('gras non fermé');
    const fence = wrap(renderChatContent('```python\nprint(1)'));
    expect(fence.container.querySelector('pre')?.textContent).toContain('print(1)');
  });

  it('lazy-loads images and keeps alt text', () => {
    const { container } = wrap(renderChatContent('![scan](https://example.com/scan.png)'));
    const img = container.querySelector('img');
    expect(img?.getAttribute('alt')).toBe('scan');
    expect(img?.getAttribute('loading')).toBe('lazy');
  });
});
