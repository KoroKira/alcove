export interface ListPage {
  total: number | null;
  next_cursor: string | null;
  has_more: boolean;
}

export function pageUrl(path: string, cursor?: string | null) {
  return path + '?limit=100' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '');
}

export function appendUnique<T>(current: T[], page: T[], key: (item: T) => string) {
  const seen = new Set(current.map(key));
  const result = [...current];
  for (const item of page) {
    const id = key(item);
    if (!seen.has(id)) result.push(item);
    seen.add(id);
  }
  return result;
}
