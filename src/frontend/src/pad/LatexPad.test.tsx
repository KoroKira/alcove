import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import LatexPad from './LatexPad';
import { writeStructuredPadDraft } from '../lib/structuredPadDraft';

vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange, options }: {
    value: string;
    onChange: (value: string) => void;
    options: { ariaLabel: string; readOnly?: boolean };
  }) => (
    <textarea
      aria-label={options.ariaLabel}
      readOnly={options.readOnly}
      value={value}
      onChange={event => onChange(event.target.value)}
    />
  ),
}));

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
}) as Response;

// Route the fetch stub by URL, same reason as HistoryPanel.test.tsx: with
// isolate: false, an async request leaked by another suite sharing this
// worker can land here, consume a mockResolvedValueOnce slot and break the
// save flow (observed at --maxWorkers=3, 2026-12-15). Foreign URLs get a
// harmless empty 200; assertions filter to this pad's URLs.
type FetchImpl = (url: string, init?: RequestInit) => Promise<Response>;

function stubLatexFetch(impl: FetchImpl) {
  const fetchMock = vi.fn((url: string, init?: RequestInit) =>
    String(url).startsWith('/api/pad/latex-')
      ? impl(String(url), init)
      : Promise.resolve(response({})));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const latexCalls = (fetchMock: ReturnType<typeof stubLatexFetch>) =>
  fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/pad/latex-'));

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  vi.useRealTimers();
});

describe('LatexPad persistence', () => {
  it('loads the source and saves edits to the versioned data endpoint', async () => {
    const fetchMock = stubLatexFetch(vi.fn()
      .mockResolvedValueOnce(response({ source: 'server source', updated_at: 'version-1' }))
      .mockResolvedValueOnce(response({ updated_at: 'version-2' })));
    render(<LatexPad padId="latex-1" />);

    const editor = await screen.findByRole('textbox', { name: 'latex.editorLabel' });
    await waitFor(() => expect(editor).toHaveValue('server source'));
    fireEvent.change(editor, { target: { value: 'updated source' } });

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/latex-1/data',
      expect.objectContaining({ method: 'PUT' }),
    ), { timeout: 2000 });
    const saveCall = latexCalls(fetchMock).find(([url, init]) => String(url) === '/api/pad/latex-1/data' && init?.method === 'PUT');
    expect(JSON.parse(String(saveCall?.[1]?.body))).toEqual({
      data: { source: 'updated source' },
      expected_updated_at: 'version-1',
    });
    expect(await screen.findByText('editor.saved')).toBeInTheDocument();
    expect(localStorage.getItem('alcove:structured-pad-draft:latex-1')).toBeNull();
  });

  it('loads legacy LaTeX stored in the content field without replacing it with the template', async () => {
    const fetchMock = stubLatexFetch(vi.fn().mockResolvedValueOnce(response({ content: 'legacy source', updated_at: 'version-1' })));
    render(<LatexPad padId="latex-legacy" />);

    expect(await screen.findByRole('textbox', { name: 'latex.editorLabel' })).toHaveValue('legacy source');
    expect(latexCalls(fetchMock)).toHaveLength(1);
  });

  it('keeps a local draft after failure and retries it on request', async () => {
    const fetchMock = stubLatexFetch(vi.fn()
      .mockResolvedValueOnce(response({ source: 'server source', updated_at: 'version-1' }))
      .mockResolvedValueOnce(response({ detail: 'unavailable' }, 503))
      .mockResolvedValueOnce(response({ updated_at: 'version-2' })));
    render(<LatexPad padId="latex-1" />);

    const editor = await screen.findByRole('textbox', { name: 'latex.editorLabel' });
    await waitFor(() => expect(editor).toHaveValue('server source'));
    fireEvent.change(editor, { target: { value: 'keep this source' } });

    expect(await screen.findByRole('alert')).toHaveTextContent('latex.saveFailed');
    expect(JSON.parse(localStorage.getItem('alcove:structured-pad-draft:latex-1') || '{}').data)
      .toEqual({ source: 'keep this source' });

    fireEvent.click(screen.getByRole('button', { name: 'latex.retry' }));
    await waitFor(() => expect(latexCalls(fetchMock)).toHaveLength(3), { timeout: 2000 });
    expect(await screen.findByText('editor.saved')).toBeInTheDocument();
    expect(localStorage.getItem('alcove:structured-pad-draft:latex-1')).toBeNull();
  });

  it('restores a local draft after reload when its server baseline still matches', async () => {
    writeStructuredPadDraft('latex-recovered', { source: 'recovered local source' }, 'version-1');
    const fetchMock = stubLatexFetch(vi.fn()
      .mockResolvedValueOnce(response({ source: 'server source', updated_at: 'version-1' }))
      .mockResolvedValueOnce(response({ updated_at: 'version-2' })));
    render(<LatexPad padId="latex-recovered" />);

    expect(await screen.findByText('latex.draftRecovered')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'latex.editorLabel' })).toHaveValue('recovered local source');
    expect(latexCalls(fetchMock)).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'latex.saveNow' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/latex-recovered/data',
      expect.objectContaining({ method: 'PUT' }),
    ), { timeout: 2000 });
    expect(JSON.parse(String(latexCalls(fetchMock)[1]![1]?.body))).toEqual({
      data: { source: 'recovered local source' },
      expected_updated_at: 'version-1',
    });
  });

  it('retries a save after a metadata-only version change', async () => {
    const fetchMock = stubLatexFetch(vi.fn()
      .mockResolvedValueOnce(response({ source: 'server source', updated_at: 'version-1' }))
      .mockResolvedValueOnce(response({}, 409))
      .mockResolvedValueOnce(response({ source: 'server source', updated_at: 'version-2' }))
      .mockResolvedValueOnce(response({ updated_at: 'version-3' })));
    render(<LatexPad padId="latex-renamed" />);

    const editor = await screen.findByRole('textbox', { name: 'latex.editorLabel' });
    await waitFor(() => expect(editor).toHaveValue('server source'));
    fireEvent.change(editor, { target: { value: 'new content' } });

    await waitFor(() => expect(latexCalls(fetchMock)).toHaveLength(4), { timeout: 2000 });
    expect(latexCalls(fetchMock).map(([url]) => String(url))).toEqual([
      '/api/pad/latex-renamed',
      '/api/pad/latex-renamed/data',
      '/api/pad/latex-renamed',
      '/api/pad/latex-renamed/data',
    ]);
    expect(JSON.parse(String(latexCalls(fetchMock)[3]![1]?.body))).toEqual({
      data: { source: 'new content' },
      expected_updated_at: 'version-2',
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('protects the server revision before restoring a stale local draft', async () => {
    writeStructuredPadDraft('latex-stale', { source: 'local draft' }, 'version-1');
    const fetchMock = stubLatexFetch(async (input: string, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/versions/snapshot')) return response({ id: 'snapshot-1' });
      if (url.endsWith('/data') && init?.method === 'PUT') return response({ updated_at: 'version-3' });
      return response({ source: 'new server source', updated_at: 'version-2' });
    });
    render(<LatexPad padId="latex-stale" />);

    expect(await screen.findByRole('alert')).toHaveTextContent('latex.conflict');
    expect(screen.getByRole('textbox', { name: 'latex.editorLabel' })).toHaveValue('new server source');
    expect(latexCalls(fetchMock)).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'latex.keepDraft' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/latex-stale/versions/snapshot',
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    ));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/pad/latex-stale/data',
      expect.objectContaining({ method: 'PUT' }),
    ), { timeout: 2000 });
    expect(latexCalls(fetchMock).map(([url]) => String(url))).toEqual([
      '/api/pad/latex-stale',
      '/api/pad/latex-stale',
      '/api/pad/latex-stale/versions/snapshot',
      '/api/pad/latex-stale/data',
    ]);
    expect(JSON.parse(String(latexCalls(fetchMock)[3]![1]?.body))).toEqual({
      data: { source: 'local draft' },
      expected_updated_at: 'version-2',
    });
  });
});
