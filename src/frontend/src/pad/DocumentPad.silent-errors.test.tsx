import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad from './DocumentPad';
import type { Tab } from '../hooks/usePadTabs';

vi.mock('@monaco-editor/react', () => ({
  loader: { config: vi.fn() },
  default: ({ value, onChange, options }: { value: string; onChange: (value: string) => void; options: { readOnly?: boolean; ariaLabel?: string } }) => (
    <textarea aria-label={options.ariaLabel} value={value} readOnly={options.readOnly} onChange={event => onChange(event.target.value)} />
  ),
}));
vi.mock('monaco-editor/esm/vs/editor/editor.api', () => ({}));
vi.mock('monaco-editor/esm/vs/basic-languages/monaco.contribution', () => ({}));
vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }));
vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), run: vi.fn() } }));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({ useRelatedPads: () => ({ related: [], notIndexed: false }) }));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'fr' } }) }));

type Reply = Response | Promise<never>;

function response(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

function tab(id: string, title: string): Tab {
  return {
    id, title, padType: 'document', ownerId: 'me', sharingPolicy: 'private',
    createdAt: '2026-12-27T00:00:00Z', updatedAt: '2026-12-27T00:00:00Z',
  } as Tab;
}

const TABS = [tab('source-pad', 'Source'), tab('target-pad', 'Cible')];

function renderPad(content: string, routes: { backlinks?: () => Reply; target?: () => Reply }) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('/backlinks?limit=100')) return routes.backlinks ? routes.backlinks() : response({ backlinks: [] });
    if (url.includes('/target-pad') && routes.target) return routes.target();
    if (url.endsWith('/my-role')) return response({ role: 'owner' });
    return response({ content, updated_at: 'version-1' });
  }));
  return render(<DocumentPad padId="source-pad" tabs={TABS} />);
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

describe('DocumentPad: backlinks failure is told apart from no backlinks', () => {
  it('a 500 on backlinks shows a message and no list', async () => {
    const { container } = renderPad('Texte', { backlinks: () => response({ detail: 'boom' }, 500) });
    expect(await screen.findByText('documentPad.backlinksFailed', {}, { timeout: 5000 })).toBeTruthy();
    expect(container.querySelector('.document-pad__backlinks-list')).toBeNull();
  });

  it('a network rejection on backlinks shows the same message', async () => {
    renderPad('Texte', { backlinks: () => Promise.reject(new TypeError('Failed to fetch')) });
    expect(await screen.findByText('documentPad.backlinksFailed', {}, { timeout: 5000 })).toBeTruthy();
  });

  it('an empty backlinks list shows neither message nor list', async () => {
    const { container } = renderPad('Texte chargé', { backlinks: () => response({ backlinks: [] }) });
    await waitFor(() => expect(container.querySelector('.document-pad__preview')?.textContent).toContain('Texte chargé'), { timeout: 5000 });
    expect(screen.queryByText('documentPad.backlinksFailed')).toBeNull();
    expect(container.querySelector('.document-pad__backlinks')).toBeNull();
  });
});

describe('DocumentPad: a failed transclusion no longer loads forever', () => {
  const SOURCE = 'Intro\n\n![[Cible]]\n';

  it.each([
    ['403', () => response({ detail: 'forbidden' }, 403)],
    ['network rejection', () => Promise.reject(new TypeError('Failed to fetch'))],
  ] as const)('%s on the target → visible failure, no endless "…"', async (_name, target) => {
    const { container } = renderPad(SOURCE, { target });
    await waitFor(() => expect(container.querySelector('.document-pad__preview .transclusion--error')).not.toBeNull(), { timeout: 5000 });
    const error = container.querySelector('.document-pad__preview .transclusion--error')!;
    expect(error.textContent).toContain('Cible');
    expect(error.textContent).toContain('documentPad.transclusionFailed');
    expect(container.querySelector('.document-pad__preview .transclusion--loading')).toBeNull();
  });

  it('a successful transclusion renders the target content (non-regression)', async () => {
    const { container } = renderPad(SOURCE, { target: () => response({ content: '# Cible\n\nContenu **cible**' }) });
    await waitFor(() => expect(container.querySelector('.document-pad__preview .transclusion__body')?.textContent).toContain('Contenu cible'), { timeout: 5000 });
    expect(container.querySelector('.document-pad__preview .transclusion--error')).toBeNull();
    expect(container.querySelector('.document-pad__preview .transclusion--loading')).toBeNull();
    expect(container.querySelector('.document-pad__preview')?.textContent).not.toContain('TRANSCLUSION');
  });

  it('an empty target pad renders an empty embed, not a loading chip', async () => {
    const { container } = renderPad(SOURCE, { target: () => response({ content: '' }) });
    await waitFor(() => expect(container.querySelector('.document-pad__preview .transclusion__title')?.textContent).toBe('Cible'), { timeout: 5000 });
    expect(container.querySelector('.document-pad__preview .transclusion--loading')).toBeNull();
    expect(container.querySelector('.document-pad__preview .transclusion--error')).toBeNull();
  });
});
