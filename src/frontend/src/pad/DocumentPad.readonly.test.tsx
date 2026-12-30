import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Tab } from '../hooks/usePadTabs';
import { videoReport } from '../lib/videoReport';
import DocumentPad, { isReadOnlyRole } from './DocumentPad';

vi.mock('../lib/videoReport', () => ({ videoReport: vi.fn() }));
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

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

function stubPad(role: string | null | undefined, video = false) {
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    if (url.includes('/backlinks?limit=100')) return response({ backlinks: [] });
    if (url.endsWith('/my-role') && role === undefined) throw new Error('offline');
    if (url.endsWith('/my-role')) return response({ pad_id: 'shared-pad', role });
    if (url.endsWith('/comments')) return response({ comments: [] });
    if (video) return response({
      content: '<!-- alcove:video {"author":"Alcove vidéo"} -->\nRapport initial',
      video: { transcript_segments: [{ text: 'Bonjour' }] },
    });
    return response({ content: '# Partagé\n\nTexte du pad.', updated_at: 'version-1' });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

describe('DocumentPad for a reader (viewer on a shared folder)', () => {
  it('shows the reading view only: no edit/split tabs, no source editor, no "Saved"', async () => {
    const fetchMock = stubPad('viewer');
    render(<DocumentPad padId="shared-pad" />);

    expect(await screen.findByText('guest.readOnly', {}, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'editor.edit' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'editor.split' })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'editor.markdownEditorLabel' })).not.toBeInTheDocument();
    expect(screen.queryByText('editor.saved')).not.toBeInTheDocument();
    expect(await screen.findByText('Texte du pad.', {}, { timeout: 5000 })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false);
  });

  it('keeps the editor, tabs and save status for an editor', async () => {
    stubPad('editor');
    render(<DocumentPad padId="shared-pad" />);

    expect(await screen.findByRole('textbox', { name: 'editor.markdownEditorLabel' }, { timeout: 5000 })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'editor.edit' })).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'editor.split' })).toBeInTheDocument();
    expect(screen.getByText('editor.saved')).toBeInTheDocument();
    expect(screen.queryByText('guest.readOnly')).not.toBeInTheDocument();
  });
});

describe('video report regeneration', () => {
  it.each(['viewer', 'commenter'])('keeps the player without report editing for a %s', async role => {
    stubPad(role, true);
    render(<DocumentPad padId="shared-pad" />);
    expect(await screen.findByText('guest.readOnly')).toBeVisible();
    expect(await screen.findByText('Alcove vidéo')).toBeVisible();
    expect(screen.queryByText('video.regenerate')).toBeNull();
  });

  it('discards a pending report when a public pad becomes read-only for an editor', async () => {
    stubPad('editor', true);
    let finish!: () => void;
    vi.mocked(videoReport).mockImplementationOnce(async (_, __, emit) => {
      await new Promise<void>(resolve => { finish = resolve; });
      emit({ kind: 'document', content: 'Rapport remplacé' });
    });
    const onContentChange = vi.fn();
    const props = { padId: 'shared-pad', onContentChange };
    const { rerender } = render(<DocumentPad {...props} />);
    fireEvent.click(await screen.findByText('video.regenerate'));
    await waitFor(() => expect(videoReport).toHaveBeenCalled());
    onContentChange.mockClear();
    rerender(<DocumentPad {...props} tabs={[{ id: props.padId, sharingPolicy: 'public' } as Tab]} />);
    expect(await screen.findByText('guest.readOnly')).toBeVisible();
    expect(screen.queryByText('video.regenerate')).toBeNull();
    await act(async () => finish());
    expect(onContentChange).not.toHaveBeenCalled();
    expect(screen.getByText('Rapport initial')).toBeVisible();
  });

  it.each(['owner', 'editor', undefined])('keeps regeneration and the editor for role %s', async role => {
    stubPad(role, true);
    render(<DocumentPad padId="shared-pad" />);
    expect(await screen.findByText('video.regenerate')).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'editor.markdownEditorLabel' })).toBeEnabled();
  });
});

describe('isReadOnlyRole', () => {
  it('mirrors the server write rule (editor and up, public read-only for non-owners)', () => {
    expect(isReadOnlyRole('viewer')).toBe(true);
    expect(isReadOnlyRole('commenter')).toBe(true);
    expect(isReadOnlyRole(null)).toBe(true);
    expect(isReadOnlyRole('editor')).toBe(false);
    expect(isReadOnlyRole('admin')).toBe(false);
    expect(isReadOnlyRole('owner')).toBe(false);
    expect(isReadOnlyRole('editor', 'public')).toBe(true);
    expect(isReadOnlyRole('owner', 'public')).toBe(false);
    // Unknown (loading / my-role failed): keep editing, server enforces.
    expect(isReadOnlyRole(undefined)).toBe(false);
    expect(isReadOnlyRole(undefined, 'public')).toBe(false);
  });
});
