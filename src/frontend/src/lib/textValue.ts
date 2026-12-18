/**
 * Defensive text coercion for API payloads.
 *
 * Stored legacy data does not always match the TypeScript contract:
 * on 2026-12-18 the real library returned folder objects
 * ({ id, name, parent_id, sort_order }) where string[] was declared,
 * and the sidebar crashed on `a.localeCompare(b)`. Anything that
 * sorts, searches or renders API text goes through here so a
 * null / number / object degrades to a readable string instead of
 * taking the whole app down.
 */
export function textValue(value: unknown, fallback = ''): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    for (const key of ['name', 'display_name', 'title']) {
      const name = record[key];
      if (typeof name === 'string' && name.trim()) return name;
    }
  }
  return fallback;
}

/** localeCompare that never throws on non-string input. */
export function compareText(a: unknown, b: unknown): number {
  return textValue(a).localeCompare(textValue(b));
}

/** Normalize an unknown API list into deduped non-empty strings. */
export function textList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of value) {
    const text = textValue(item).trim();
    if (!text || seen.has(text.toLowerCase())) continue;
    seen.add(text.toLowerCase());
    out.push(text);
  }
  return out;
}
