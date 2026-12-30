import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad from './DocumentPad';
import type { Tab } from '../hooks/usePadTabs';
import { syncBlockSyntax } from '../lib/syncBlocks';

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

const BLOCK = '11111111-1111-4111-8111-111111111111';
const HOST = '22222222-2222-4222-8222-222222222222';

function response(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

const TABS = [{
  id: HOST, title: 'Hôte', padType: 'document', ownerId: 'me',
  sharingPolicy: 'private', createdAt: '2026-12-28T00:00:00Z',
  updatedAt: '2026-12-28T00:00:00Z',
} as Tab];

function renderHost(resolve: () => unknown, content = `Intro\n\n${syncBlockSyntax(BLOCK)}\n`) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.includes('/templates/pages?')) return response(resolve());
    if (url.includes('/sync-blocks/resolve')) return response(resolve());
    if (url.endsWith('/backlinks')) return response({ backlinks: [] });
    if (url.endsWith('/my-role')) return response({ role: 'owner' });
    return response({ content, updated_at: 'version-1' });
  }));
  return render(<DocumentPad padId={HOST} tabs={TABS} />);
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

describe('DocumentPad: synchronized blocks (#464)', () => {
  it('renders the resolved source with badge, title and edit affordance', async () => {
    const { container } = renderHost(() => ({
      blocks: [{
        id: BLOCK, status: 'ok', title: 'Signature',
        content: 'Contenu **partagé**', can_write: true,
      }],
    }));
    await waitFor(
      () => expect(container.querySelector('.sync-block__body')?.textContent)
        .toContain('Contenu partagé'),
      { timeout: 5000 },
    );
    expect(container.querySelector('.sync-block__title')?.textContent).toBe('Signature');
    expect(container.querySelector('[data-sync-edit]')).not.toBeNull();
    expect(container.querySelector('.document-pad__preview')?.textContent)
      .not.toContain(`sync:${BLOCK}`);
  });

  it('unavailable and deleted are explicit tombstones without content', async () => {
    for (const [status, label] of [
      ['unavailable', 'documentPad.syncUnavailable'],
      ['deleted', 'documentPad.syncDeleted'],
    ] as const) {
      const { container, unmount } = renderHost(() => ({
        blocks: [{ id: BLOCK, status }],
      }));
      await waitFor(
        () => expect(container.querySelector('.sync-block--tombstone')?.textContent)
          .toContain(label),
        { timeout: 5000 },
      );
      expect(container.querySelector('.sync-block__body')).toBeNull();
      unmount();
    }
  });

  it('an edit elsewhere propagates on focus re-resolve', async () => {
    let version = 1;
    const { container } = renderHost(() => ({
      blocks: [{
        id: BLOCK, status: 'ok', title: 'Signature',
        content: `version ${version}`, can_write: false,
      }],
    }));
    await waitFor(
      () => expect(container.querySelector('.sync-block__body')?.textContent)
        .toContain('version 1'),
      { timeout: 5000 },
    );
    version = 2;
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    await waitFor(
      () => expect(container.querySelector('.sync-block__body')?.textContent)
        .toContain('version 2'),
      { timeout: 5000 },
    );
  });

  it('a sync reference inside code stays literal and never resolves', async () => {
    const resolve = vi.fn(() => ({ blocks: [] }));
    const { container } = renderHost(
      resolve,
      `Exemple :\n\n\`\`\`\n${syncBlockSyntax(BLOCK)}\n\`\`\`\n`,
    );
    await waitFor(
      () => expect(container.querySelector('.document-pad__preview')?.textContent)
        .toContain(`sync:${BLOCK}`),
      { timeout: 5000 },
    );
    expect(container.querySelector('.sync-block')).toBeNull();
    expect(resolve).not.toHaveBeenCalled();
  });
});

it('resolves at most four page lists and paginates without injecting titles', async () => {
  let second = false;
  const { container, getAllByText } = renderHost(() => ({
    pages: [{ id: BLOCK, title: second ? 'Suite' : '<img src=x>' }], has_more: !second,
  }), '```pages\n#été\n```\n\n' + '```pages\nrecent\n```\n\n'.repeat(5));
  await waitFor(() => expect(getAllByText('<img src=x>')).toHaveLength(4));
  const requests = () => vi.mocked(fetch).mock.calls.map(([url]) => String(url))
    .filter(url => url.includes('/templates/pages?'));
  expect(requests()).toHaveLength(4);
  expect(requests()[0]).toContain('tag=%C3%A9t%C3%A9');
  expect(container.querySelector('.page-block img')).toBeNull();
  second = true;
  fireEvent.click(getAllByText('listenQueue.next')[0]!);
  await waitFor(() => expect(getAllByText('Suite')).toHaveLength(1));
  expect(requests().at(-1)).toContain('page=1');
});
