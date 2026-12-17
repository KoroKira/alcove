import { describe, expect, it, vi } from 'vitest';
import { retryStructuredSaveAfterMetadataChange } from './metadataConflict';

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
}) as Response;

describe('structured pad metadata conflicts', () => {
  it('retries against the new timestamp when a rename left the body unchanged', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(response({ updated_at: 'version-2', data: { columns: [], rows: [] } }))
      .mockResolvedValueOnce(response({ updated_at: 'version-3' }));
    const result = await retryStructuredSaveAfterMetadataChange(
      'pad-1', { columns: [], rows: [], updated_at: 'version-1' },
      { columns: [{ id: 'col-1', name: 'Task' }], rows: [] }, request,
    );
    expect(result?.ok).toBe(true);
    expect(request).toHaveBeenLastCalledWith('/api/pad/pad-1/data', expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({ data: { columns: [{ id: 'col-1', name: 'Task' }], rows: [] }, expected_updated_at: 'version-2' }),
    }));
  });

  it('retries on the real top-level kanban shape despite JSONB key order and the schema stamp', async () => {
    // GET /api/pad/:id returns the body at the top level (no `data`
    // wrapper), PostgreSQL JSONB reorders keys, and writes stamp
    // schema_version. The thumbnail snapshot after a save bumps
    // updated_at, so this is the exact single-session sequence from the
    // 2026-12-17 launch audit: it must not surface as a 409 conflict.
    const persisted = {
      columns: [{ id: 'todo', title: 'À faire', cards: [{ id: 'c1', title: 'Nouvelle carte', priority: 'none', fields: [], attachments: [] }] }],
      fieldSchema: [],
      cardTemplates: [],
    };
    const serverBody = {
      schema_version: 1,
      cardTemplates: [],
      columns: [{ cards: [{ attachments: [], fields: [], priority: 'none', title: 'Nouvelle carte', id: 'c1' }], title: 'À faire', id: 'todo' }],
      fieldSchema: [],
      updated_at: 'version-2',
    };
    const request = vi.fn()
      .mockResolvedValueOnce(response(serverBody))
      .mockResolvedValueOnce(response({ updated_at: 'version-3' }));
    const draft = { ...persisted, columns: [{ id: 'todo', title: 'À faire', cards: [{ id: 'c1', title: 'AUDIT carte jetable', priority: 'none', fields: [], attachments: [] }] }] };
    const result = await retryStructuredSaveAfterMetadataChange('kanban-pad', persisted, draft, request);
    expect(result?.ok).toBe(true);
    expect(request).toHaveBeenLastCalledWith('/api/pad/kanban-pad/data', expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({ data: draft, expected_updated_at: 'version-2' }),
    }));
  });

  it('does not overwrite a different top-level body from another device', async () => {
    const request = vi.fn().mockResolvedValue(response({
      columns: [{ id: 'todo', title: 'À faire', cards: [{ id: 'other', title: 'Autre appareil' }] }],
      fieldSchema: [], cardTemplates: [], schema_version: 1, updated_at: 'version-2',
    }));
    const result = await retryStructuredSaveAfterMetadataChange(
      'kanban-pad',
      { columns: [{ id: 'todo', title: 'À faire', cards: [] }], fieldSchema: [], cardTemplates: [] },
      { columns: [{ id: 'todo', title: 'À faire', cards: [{ id: 'mine', title: 'Moi' }] }], fieldSchema: [], cardTemplates: [] },
      request,
    );
    expect(result).toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('does not overwrite a different body from another device', async () => {
    const request = vi.fn().mockResolvedValue(response({ updated_at: 'version-2', data: { columns: [{ id: 'other' }], rows: [] } }));
    const result = await retryStructuredSaveAfterMetadataChange(
      'pad-1', { columns: [], rows: [] }, { columns: [{ id: 'mine' }], rows: [] }, request,
    );
    expect(result).toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('recognizes the legacy top-level LaTeX response shape after a rename', async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(response({ source: 'saved source', updated_at: 'version-2' }))
      .mockResolvedValueOnce(response({ updated_at: 'version-3' }));
    const result = await retryStructuredSaveAfterMetadataChange(
      'latex-pad', { source: 'saved source' }, { source: 'new source' }, request,
    );

    expect(result?.ok).toBe(true);
    expect(request).toHaveBeenLastCalledWith('/api/pad/latex-pad/data', expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({ data: { source: 'new source' }, expected_updated_at: 'version-2' }),
    }));
  });
});
