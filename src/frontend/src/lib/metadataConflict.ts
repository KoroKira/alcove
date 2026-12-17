/** A metadata edit advances a pad's timestamp without changing its body.
 * Retry once only when the current server body still matches the body we last
 * saved or loaded. A real concurrent edit keeps the normal conflict flow. */

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

/** Server-owned keys that are not part of the client body: the concurrency
 * token itself and the schema stamp `stamp_schema_version` adds on write.
 * The client body we last saved carries neither (it may carry a stale
 * `updated_at` from the initial load), so both sides drop them. */
function withoutServerKeys(value: unknown): unknown {
  if (!isRecord(value)) return value;
  const { updated_at: _version, schema_version: _schema, ...body } = value;
  return body;
}

/** Key-order-insensitive JSON: PostgreSQL JSONB does not preserve the
 * client's key order, so a plain JSON.stringify comparison against the
 * server body never matches after a save and every metadata bump (rename,
 * tags, the thumbnail snapshot that fires right after a structured save)
 * surfaced as a fake "modified on another device" conflict. */
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (isRecord(value)) {
    const entries = Object.keys(value)
      .filter(key => value[key] !== undefined)
      .sort()
      .map(key => `${JSON.stringify(key)}:${canonical(value[key])}`);
    return `{${entries.join(',')}}`;
  }
  return JSON.stringify(value) ?? 'undefined';
}

export async function retryStructuredSaveAfterMetadataChange(
  padId: string,
  persistedData: unknown,
  draftData: unknown,
  request: typeof fetch = fetch,
): Promise<Response | null> {
  const latestResponse = await request(`/api/pad/${padId}`);
  if (!latestResponse.ok) throw new Error(`Impossible de relire le pad (${latestResponse.status}).`);
  const latest = await latestResponse.json();
  if (typeof latest?.updated_at !== 'string' || !latest.updated_at) return null;
  // GET /api/pad/:id returns the structured body at the top level
  // (columns/tasks/rows/source + updated_at, see pad_content server-side);
  // there is no `data` wrapper. Accept the wrapper too for safety.
  const latestData = isRecord(latest?.data) ? latest.data : latest;
  if (canonical(withoutServerKeys(latestData)) !== canonical(withoutServerKeys(persistedData))) return null;
  return request(`/api/pad/${padId}/data`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ data: draftData, expected_updated_at: latest.updated_at }),
  });
}
