import { render, screen, waitFor } from '@testing-library/react';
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
vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), render: vi.fn() } }));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({ useRelatedPads: () => ({ related: [], notIndexed: false }) }));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }) }));

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

// #434: habit names and flashcard Q/A travel URI-encoded in data-*
// attributes (invisible to DOMPurify) and were interpolated raw into
// innerHTML. Payloads must render as inert text, never as elements.
describe('DocumentPad stored XSS (#434)', () => {
  it('escapes habit tracker names and flashcard Q/A in the preview', async () => {
    const habitPayload = '<img src=x onerror="window.__xss=1">';
    const qPayload = '<svg onload="window.__xss=2"></svg>Question ?';
    const aPayload = '<b onclick="window.__xss=3">Reponse</b>';
    const content = [
      `Q: ${qPayload}`,
      `A: ${aPayload}`,
      '',
      `- [ ] ${habitPayload} :: habit`,
    ].join('\n');
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (url.includes('/backlinks?limit=100')) return response({ backlinks: [] });
      return response({ content, updated_at: 'version-1' });
    }));
    const { container } = render(<DocumentPad padId="xss-document" />);

    await waitFor(() => {
      expect(container.querySelector('.habit-tracker__name')).not.toBeNull();
      expect(container.querySelector('.flashdeck__text')).not.toBeNull();
    }, { timeout: 8000 });

    const habitName = container.querySelector('.habit-tracker__name');
    expect(habitName?.textContent).toBe(habitPayload);
    expect(habitName?.querySelector('img')).toBeNull();

    const texts = [...container.querySelectorAll('.flashdeck__text')]
      .map(node => node.textContent);
    expect(texts).toEqual([qPayload, aPayload]);
    expect(container.querySelector('.flashdeck svg')).toBeNull();
    expect(container.querySelector('.flashdeck b')).toBeNull();
    expect((window as unknown as Record<string, unknown>).__xss).toBeUndefined();
    expect(screen.queryByRole('img')).toBeNull();
  }, 15000);
});
