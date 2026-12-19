/** A metadata edit advances a pad's timestamp without changing its body.
 * Retry only when the current server body still matches the body we last
 * saved or loaded. A real concurrent edit keeps the normal conflict flow.
 *
 * Two extra cases used to surface as a fake "modified on another device"
 * conflict and are handled here:
 * - our own save actually landed but its response was lost (or a second
 *   save raced it): the server body already equals the draft, so the
 *   write is done — report success with the server version instead of
 *   asking the user to choose between two identical boards;
 * - another metadata bump (rename, tags, thumbnail) lands between the
 *   re-read and the retry PUT: the retry 409s again even though the body
 *   never changed. Re-read and retry a bounded number of times. */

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

/** True when two structured pad bodies are the same document, ignoring
 * server-owned keys and JSONB key order. Used to recognise a local draft
 * that is already exactly what the server holds (no conflict, no banner). */
export function structuredBodiesEqual(a: unknown, b: unknown): boolean {
  return canonical(withoutServerKeys(a)) === canonical(withoutServerKeys(b));
}

export type StructuredSaveRequest = (path: string, init?: RequestInit) => Promise<Response>;

export async function retryStructuredSaveAfterMetadataChange(
  padId: string,
  persistedData: unknown,
  draftData: unknown,
  request: StructuredSaveRequest = fetch,
): Promise<Response | null> {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const latestResponse = await request(`/api/pad/${padId}`);
    if (!latestResponse.ok) throw new Error(`Impossible de relire le pad (${latestResponse.status}).`);
    const latest = await latestResponse.json();
    if (typeof latest?.updated_at !== 'string' || !latest.updated_at) return null;
    // GET /api/pad/:id returns the structured body at the top level
    // (columns/tasks/rows/source + updated_at, see pad_content server-side);
    // there is no `data` wrapper. Accept the wrapper too for safety.
    const latestData = isRecord(latest?.data) ? latest.data : latest;
    if (structuredBodiesEqual(latestData, draftData)) {
      // The draft is already the server body: nothing to write, and
      // certainly no conflict to arbitrate.
      return new Response(JSON.stringify({ updated_at: latest.updated_at }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (!structuredBodiesEqual(latestData, persistedData)) return null;
    const response = await request(`/api/pad/${padId}/data`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data: draftData, expected_updated_at: latest.updated_at }),
    });
    if (response.status !== 409) return response;
    // Another metadata-only bump landed between the re-read and this PUT:
    // loop to re-read and re-check the body before giving up.
  }
  return null;
}
