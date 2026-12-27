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

const TOKEN_RE = /HABIT_ITEM_\d|FLASHDECK_\d|MERMAID_PLACEHOLDER_\d/;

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
  return [...container.querySelectorAll('p')].map(p => p.textContent ?? '');
}

// #443: a block widget (habit, flashcard deck, mermaid) that is not the
// last block of the note left its placeholder glued to the neighbouring
// line, inside the same markdown paragraph, so the restore (which only
// matches a paragraph holding the token alone) skipped it: raw
// HABIT_ITEM_0_END text on screen and no widget.
describe('DocumentPad block placeholders not last in the note (#443)', () => {
  it('renders a habit followed by a paragraph', async () => {
    const { container } = await renderPreview('- [ ] Lire 10 pages :: habit\nTexte apres', 'habit-then-text');
    await waitFor(() => expect(container.querySelector('.habit-tracker__name')?.textContent).toBe('Lire 10 pages'), { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
    expect(paragraphs(container)).toContain('Texte apres');
  }, 15000);

  it('renders a habit followed by a flashcard deck', async () => {
    const { container } = await renderPreview('- [ ] Courir :: habit\nQ: Capitale ?\nA: Paris', 'habit-then-deck');
    await waitFor(() => {
      expect(container.querySelector('.habit-tracker__name')?.textContent).toBe('Courir');
      expect(container.querySelector('.flashdeck__text')?.textContent).toBe('Capitale ?');
    }, { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('renders two consecutive habits', async () => {
    const { container } = await renderPreview('- [ ] Courir :: habit\n- [x] Lire :: habit\n', 'two-habits');
    await waitFor(() => {
      const names = [...container.querySelectorAll('.habit-tracker__name')].map(n => n.textContent);
      expect(names).toEqual(['Courir', 'Lire']);
    }, { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);

  it('renders a habit preceded by a paragraph', async () => {
    const { container } = await renderPreview('Mes habitudes\n- [ ] Courir :: habit', 'text-then-habit');
    await waitFor(() => expect(container.querySelector('.habit-tracker__name')?.textContent).toBe('Courir'), { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
    expect(paragraphs(container)).toContain('Mes habitudes');
  }, 15000);

  it('renders a flashcard deck followed by a paragraph', async () => {
    const { container } = await renderPreview('Q: Capitale ?\nA: Paris\nTexte apres', 'deck-then-text');
    await waitFor(() => expect(container.querySelector('.flashdeck__text')?.textContent).toBe('Capitale ?'), { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
    expect(paragraphs(container)).toContain('Texte apres');
  }, 15000);

  it('renders a flashcard deck preceded by a paragraph', async () => {
    const { container } = await renderPreview('Revision\nQ: Capitale ?\nA: Paris', 'text-then-deck');
    await waitFor(() => expect(container.querySelector('.flashdeck__text')?.textContent).toBe('Capitale ?'), { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
    expect(paragraphs(container)).toContain('Revision');
  }, 15000);

  it('renders a mermaid diagram surrounded by paragraphs', async () => {
    const { container } = await renderPreview('Avant\n```mermaid\ngraph TD; A-->B\n```\nApres', 'mermaid-between-text');
    await waitFor(() => expect(container.querySelector('.mermaid-placeholder')).not.toBeNull(), { timeout: 8000 });
    expect(container.textContent).not.toMatch(TOKEN_RE);
    const texts = paragraphs(container);
    expect(texts).toContain('Avant');
    expect(texts).toContain('Apres');
  }, 15000);

  it('keeps habit and deck payloads inert when followed by text (#434)', async () => {
    const habitPayload = '<img src=x onerror="window.__xss443=1">';
    const qPayload = '<svg onload="window.__xss443=2"></svg>Q';
    const content = `- [ ] ${habitPayload} :: habit\nQ: ${qPayload}\nA: R\nfin`;
    const { container } = await renderPreview(content, 'xss-not-last');
    await waitFor(() => {
      expect(container.querySelector('.habit-tracker__name')?.textContent).toBe(habitPayload);
      expect(container.querySelector('.flashdeck__text')?.textContent).toBe(qPayload);
    }, { timeout: 8000 });
    expect(container.querySelector('.habit-tracker img, .flashdeck svg')).toBeNull();
    expect((window as unknown as Record<string, unknown>).__xss443).toBeUndefined();
    expect(container.textContent).not.toMatch(TOKEN_RE);
  }, 15000);
});
