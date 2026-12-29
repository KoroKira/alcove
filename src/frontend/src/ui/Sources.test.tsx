import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Sources from './Sources';

const source = {
  id: 'src-1', url: 'https://example.com/feed.xml', label: 'Blog de test',
  enabled: true, last_checked_at: null, last_check_ok: null,
  last_check_error: null, last_new_count: 0, last_duplicate_count: 0,
};
const response = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body } as Response);

function setup(sources: unknown[] = []) {
  const fetchMock = vi.fn().mockResolvedValueOnce(response({ sources, max_sources: 20 }));
  vi.stubGlobal('fetch', fetchMock);
  render(<Sources />);
  return fetchMock;
}
afterEach(() => vi.unstubAllGlobals());

describe('Sources', () => {
  it('follows a new source and lists it', async () => {
    const fetchMock = setup();
    fetchMock.mockResolvedValueOnce(response({ source }, 201));
    fireEvent.change(await screen.findByLabelText('sourceFeeds.urlLabel'), {
      target: { value: 'https://example.com/feed.xml' },
    });
    fireEvent.change(screen.getByLabelText('sourceFeeds.labelLabel'), {
      target: { value: 'Blog de test' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'sourceFeeds.create' }));
    await screen.findByText('Blog de test');
    expect(fetchMock).toHaveBeenLastCalledWith('/api/sources', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ url: 'https://example.com/feed.xml', label: 'Blog de test' }),
    }));
  });

  it('toggles enabled/disabled and requires confirmation before deleting', async () => {
    const fetchMock = setup([source]);
    fetchMock.mockResolvedValueOnce(response({ source: { ...source, enabled: false } }));
    fireEvent.click(await screen.findByRole('button', { name: 'sourceFeeds.deactivate:Blog de test' }));
    await waitFor(() => expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/sources/src-1',
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ enabled: false }) }),
    ));

    fireEvent.click(screen.getByRole('button', { name: 'sourceFeeds.delete:Blog de test' }));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fetchMock.mockResolvedValueOnce(response({ deleted: true }));
    fireEvent.click(screen.getByRole('button', { name: 'sourceFeeds.confirmDelete:Blog de test' }));
    await waitFor(() => expect(screen.getByText('sourceFeeds.none')).toBeInTheDocument());
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/sources/src-1',
      expect.objectContaining({ method: 'DELETE' }),
    );
  });

  it('checks a source now and shows the bounded result', async () => {
    const fetchMock = setup([source]);
    fetchMock.mockResolvedValueOnce(response({
      source: { ...source, last_new_count: 2, last_duplicate_count: 1 }, new: 2, duplicate: 1, error: null,
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'sourceFeeds.checkNow:Blog de test' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('sourceFeeds.checkDone:2:1'));
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/sources/src-1/check',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('opens the global digest and captures a new entry', async () => {
    const fetchMock = setup([source]);
    fetchMock.mockResolvedValueOnce(response({
      items: [{
        id: 'entry-1', source_id: 'src-1', source_label: 'Blog de test',
        title: 'Un article', summary: null, canonical_url: 'https://example.com/a',
        discovered_at: '2026-12-29T10:00:00Z', status: 'new', duplicate_reason: null,
      }],
    }));
    fireEvent.click(await screen.findByRole('button', { name: 'sourceFeeds.globalDigest' }));
    await screen.findByText('Un article');

    fetchMock.mockResolvedValueOnce(response({ pad: { id: 'pad-1' }, entry: { id: 'entry-1', status: 'captured' } }, 201));
    fireEvent.click(screen.getByRole('button', { name: 'sourceFeeds.entryCapture' }));
    await waitFor(() => expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/sources/entries/entry-1/capture',
      expect.objectContaining({ method: 'POST' }),
    ));
    await screen.findByText('sourceFeeds.entryCapturedBadge');
  });

  it('reports a load failure without pretending there are no sources', async () => {
    const fetchMock = vi.fn().mockResolvedValue(response({ detail: 'Reconnectez-vous à Alcove.' }, 401));
    vi.stubGlobal('fetch', fetchMock);
    render(<Sources />);
    expect(await screen.findByRole('button', { name: 'sourceFeeds.reload' })).toBeInTheDocument();
  });
});
