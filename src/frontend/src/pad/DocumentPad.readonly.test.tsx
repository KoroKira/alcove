import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad, { isReadOnlyRole } from './DocumentPad';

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

function stubPad(role: string | null) {
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    if (url.includes('/backlinks?limit=100')) return response({ backlinks: [] });
    if (url.endsWith('/my-role')) return response({ pad_id: 'shared-pad', role });
    if (url.endsWith('/comments')) return response({ comments: [] });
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
