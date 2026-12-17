import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { renderChatContent } from './chatTypes';
import i18n from '../i18n';

// renderChatContent reads the real i18n instance; pin the language these
// assertions are written in (same reason as chatTypes.citations.test).
beforeAll(async () => { await i18n.changeLanguage('en'); });

const wrap = (node: React.ReactNode) => render(<div className="ai-msg__content">{node}</div>);

describe('chat markdown tables (anti-slop lot 19)', () => {
  it('renders a GFM table as a real table, prose around it unchanged', () => {
    const { container } = wrap(renderChatContent(
      'Intro line.\n\n| Face | Gap | Verdict |\n|---|---|---|\n| Main | 0.21 mm | out |\n| Side | 0.12 mm | ok |\n\nConclusion.',
    ));
    expect(screen.getByRole('region', { name: /Table \(scroll horizontally/ })).toBeInTheDocument();
    expect(screen.getAllByRole('columnheader').map(th => th.textContent)).toEqual(['Face', 'Gap', 'Verdict']);
    expect(container.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(screen.getByText('0.21 mm')).toBeInTheDocument();
    expect(container.textContent).toContain('Intro line.');
    expect(container.textContent).toContain('Conclusion.');
    expect(container.textContent).not.toContain('|');
  });

  it('keeps column alignments from the delimiter row', () => {
    const { container } = wrap(renderChatContent(
      '| L | R | C | N |\n|:---|---:|:---:|---|\n| a | b | c | d |',
    ));
    const aligns = [...container.querySelectorAll('thead th')].map(th => th.getAttribute('align'));
    expect(aligns).toEqual(['left', 'right', 'center', null]);
    const cellAligns = [...container.querySelectorAll('tbody td')].map(td => td.getAttribute('align'));
    expect(cellAligns).toEqual(['left', 'right', 'center', null]);
  });

  it('renders bold, code and escaped pipes inside cells', () => {
    const { container } = wrap(renderChatContent(
      '| Face | Verdict |\n|---|---|\n| **Main** | `out of tol` |\n| a \\| b | ok |',
    ));
    expect(container.querySelector('strong')?.textContent).toBe('Main');
    expect(container.querySelector('code')?.textContent).toBe('out of tol');
    expect(screen.getByText('a | b')).toBeInTheDocument();
  });

  it('accepts tables without outer pipes and several tables per message', () => {
    const { container } = wrap(renderChatContent(
      'A | B\n--|--\n1 | 2\n\nMiddle.\n\n| C |\n|---|\n| 3 |',
    ));
    expect(container.querySelectorAll('table')).toHaveLength(2);
    expect(container.textContent).toContain('Middle.');
  });

  it('falls back to plain text for a malformed table (delimiter mismatch)', () => {
    const { container } = wrap(renderChatContent(
      'Broken:\n\n| Face | Gap |\n|---|\n| Main | 0.21 mm |',
    ));
    expect(container.querySelector('table')).toBeNull();
    expect(container.textContent).toContain('| Face | Gap |');
  });

  it('falls back to plain text for a header-only table (streaming)', () => {
    const { container } = wrap(renderChatContent('| Face | Gap |\n|---|---|'));
    expect(container.querySelector('table')).toBeNull();
    expect(container.textContent).toContain('| Face | Gap |');
  });

  it('does not render tables inside fenced code blocks', () => {
    const { container } = wrap(renderChatContent(
      'Source:\n\n```markdown\n| Face | Gap |\n|---|---|\n| Main | 0.21 mm |\n```\n\nDone.',
    ));
    expect(container.querySelector('table')).toBeNull();
    expect(container.textContent).toContain('| Face | Gap |');
  });

  it('neutralises XSS attempts in cells via the shared sanitizer', () => {
    const { container } = wrap(renderChatContent(
      '| A | B | C |\n|---|---|---|\n| <img src=x onerror="alert(1)"> | <script>alert(2)</script> | [x](javascript:alert(3)) |',
    ));
    expect(container.querySelector('table')).not.toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('[onerror]')).toBeNull();
    const link = container.querySelector('a');
    expect(link?.getAttribute('href') ?? '').not.toMatch(/^javascript:/i);
    expect(container.innerHTML).not.toContain('onerror');
  });

  it('keeps [[N]] citations in cells as clickable chips, invented ones inert', () => {
    const onCite = vi.fn();
    const { container } = wrap(renderChatContent(
      'Fact [[1]].\n\n| Face | Source |\n|---|---|\n| Main | conforme [[1]] |\n| Side | inventé [[9]] |',
      { onCite, knownSources: new Set([1]) },
    ));
    const chip = screen.getByRole('link', { name: 'Source 1' });
    fireEvent.click(chip);
    expect(onCite).toHaveBeenCalledWith(1);
    expect(screen.queryByRole('link', { name: 'Source 9' })).not.toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Citation 9 with no matching source/ })).toBeInTheDocument();
    // Prose citation still renders as the original button chip.
    expect(screen.getByRole('button', { name: 'Source 1' })).toBeInTheDocument();
    expect(container.textContent).not.toContain('[[1]]');
  });

  it('leaves citation markers literal inside code spans and without cite handlers', () => {
    const { container } = wrap(renderChatContent(
      '| A |\n|---|\n| `[[1]]` |',
      { onCite: vi.fn(), knownSources: new Set([1]) },
    ));
    expect(container.querySelector('code')?.textContent).toBe('[[1]]');

    const plain = wrap(renderChatContent('| A |\n|---|\n| conforme [[1]] |'));
    expect(plain.container.querySelector('table')).not.toBeNull();
    expect(plain.container.textContent).toContain('[[1]]');
  });
});
