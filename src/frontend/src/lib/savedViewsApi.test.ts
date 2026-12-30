import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  createSavedView, deleteSavedView, listSavedViews, savedViewErrorMessage, updateSavedView,
} from './savedViewsApi';
import { ApiError } from '../api/client';

const response = (body: unknown, status = 200) =>
  ({ ok: status < 400, status, json: async () => body }) as Response;

afterEach(() => vi.unstubAllGlobals());

describe('savedViewsApi', () => {
  it('lists views and normalizes a missing max_views to the default', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response({ views: [{ id: 'v1' }] }));
    vi.stubGlobal('fetch', fetchMock);
    const result = await listSavedViews();
    expect(result).toEqual({ views: [{ id: 'v1' }], maxViews: 30 });
    expect(fetchMock).toHaveBeenCalledWith('/api/saved-views', expect.objectContaining({ method: 'GET' }));
  });

  it('lists views and keeps a provided max_views', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response({ views: [], max_views: 5 }));
    vi.stubGlobal('fetch', fetchMock);
    const result = await listSavedViews();
    expect(result).toEqual({ views: [], maxViews: 5 });
  });

  it('creates a view with the exact filters payload, pinned by default', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response(
      { view: { id: 'v2', name: 'Retard', filters: { status: 'ready' }, pinned: true, position: 0 } }, 201,
    ));
    vi.stubGlobal('fetch', fetchMock);
    const view = await createSavedView('Retard', { status: 'ready' });
    expect(view.name).toBe('Retard');
    expect(fetchMock).toHaveBeenCalledWith('/api/saved-views', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ name: 'Retard', filters: { status: 'ready' }, pinned: true }),
    }));
  });

  it('updates a view by id, URL-encoded', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response(
      { view: { id: 'v/3', name: 'Renamed', filters: {}, pinned: false, position: 0 } },
    ));
    vi.stubGlobal('fetch', fetchMock);
    const view = await updateSavedView('v/3', { pinned: false });
    expect(view.pinned).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith('/api/saved-views/v%2F3', expect.objectContaining({
      method: 'PATCH',
      body: JSON.stringify({ pinned: false }),
    }));
  });

  it('deletes a view by id', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response({ deleted: true }));
    vi.stubGlobal('fetch', fetchMock);
    await deleteSavedView('v4');
    expect(fetchMock).toHaveBeenCalledWith('/api/saved-views/v4', expect.objectContaining({ method: 'DELETE' }));
  });

  it('surfaces the backend cap message through ApiError', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response(
      { detail: { code: 'saved_view_cap_reached', message: 'Limite de 30 vues atteinte : supprimez-en une d\'abord.' } },
      409,
    ));
    vi.stubGlobal('fetch', fetchMock);
    await expect(createSavedView('One too many', {})).rejects.toThrow(
      "Limite de 30 vues atteinte : supprimez-en une d'abord.",
    );
  });
});

describe('savedViewErrorMessage', () => {
  it('prefers the ApiError message over the fallback', () => {
    const error = new ApiError('Vue introuvable.', 404, 'not_found');
    expect(savedViewErrorMessage(error, 'fallback')).toBe('Vue introuvable.');
  });

  it('falls back for a non-ApiError (e.g. offline network failure)', () => {
    expect(savedViewErrorMessage(new Error('boom'), 'fallback')).toBe('fallback');
    expect(savedViewErrorMessage(new ApiError('', 0, 'network'), 'fallback')).toBe('fallback');
  });
});
