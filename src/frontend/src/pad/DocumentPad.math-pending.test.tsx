/**
 * Défaut 6 (audit iPhone 2026-12-27) : tant que KaTeX (chargé à la
 * demande) n'est pas arrivé, la formule s'affichait avec ses
 * délimiteurs bruts `$…$` / `$$…$$`. Ici le module katex ne se résout
 * jamais : l'état d'attente reste observable.
 */
import { render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad from './DocumentPad';

vi.mock('katex', () => new Promise(() => {}));
vi.mock('@monaco-editor/react', () => ({
  loader: { config: vi.fn() },
  default: ({ value }: { value: string }) => <textarea value={value} readOnly />,
}));
vi.mock('monaco-editor/esm/vs/editor/editor.api', () => ({}));
vi.mock('monaco-editor/esm/vs/basic-languages/monaco.contribution', () => ({}));
vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }));
vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), render: vi.fn() } }));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({ useRelatedPads: () => ({ related: [], notIndexed: false }) }));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

async function renderPreview(content: string) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/backlinks')) return response({ backlinks: [] });
    return response({ content, updated_at: 'version-1' });
  }));
  const { container } = render(<DocumentPad padId="math-pending" />);
  await waitFor(() => expect(container.querySelector('.document-pad__preview')?.innerHTML || '').not.toBe(''), { timeout: 8000 });
  return container.querySelector('.document-pad__preview')!;
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe('formules en attente de KaTeX', () => {
  it('inline, bloc et callout : TeX sans délimiteurs, texte voisin intact', async () => {
    const preview = await renderPreview(
      'Euler $e^{i\\pi} + 1 = 0$ fin\n\n$$\n\\int_0^1 x\\,dx\n$$\n\n> [!NOTE]\n> Dans un callout $a<b$ ok\n',
    );
    const pending = [...preview.querySelectorAll('.katex-pending')];
    expect(pending.map(n => n.textContent)).toEqual(['e^{i\\pi} + 1 = 0', '\\int_0^1 x\\,dx', 'a<b']);
    expect(preview.querySelector('.katex-block.katex-pending')).not.toBeNull();
    expect(preview.querySelector('.callout__body .katex-pending')).not.toBeNull();
    expect(preview.textContent).not.toMatch(/\$/);
    expect(preview.textContent).toContain('Euler');
    expect(preview.textContent).toContain('fin');
    expect(preview.textContent).toContain('ok');
  }, 20000);

  it('le code garde ses dollars ($HOME, exemple `$…$` du guide)', async () => {
    const preview = await renderPreview('Commande `echo $HOME` et exemple `$…$`\n\n```sh\necho $PATH $HOME\n```\n');
    const codes = [...preview.querySelectorAll('code')].map(c => c.textContent);
    expect(codes).toContain('echo $HOME');
    expect(codes).toContain('$…$');
    expect(codes.some(c => c?.includes('echo $PATH $HOME'))).toBe(true);
    expect(preview.querySelector('.katex-pending')).toBeNull();
  }, 20000);

  it('payload HTML dans une formule en attente : texte, aucun élément', async () => {
    const preview = await renderPreview('x $<img src=x onerror="window.__xssPending=1">$ y');
    expect(preview.querySelector('img, [onerror]')).toBeNull();
    expect(preview.querySelector('.katex-pending')?.textContent).toBe('<img src=x onerror="window.__xssPending=1">');
    expect((window as unknown as Record<string, unknown>).__xssPending).toBeUndefined();
  }, 20000);
});
