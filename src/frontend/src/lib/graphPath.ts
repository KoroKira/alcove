/** Plus court chemin (BFS) entre deux notes du graphe, liens non orientés. */
export function shortestPath(
  adjacency: Map<string, string[]>,
  from: string,
  to: string,
): string[] | null {
  if (from === to) return [from];
  const prev = new Map<string, string | null>([[from, null]]);
  const queue = [from];
  for (let head = 0; head < queue.length; head++) {
    const current = queue[head]!;
    for (const next of adjacency.get(current) || []) {
      if (prev.has(next)) continue;
      prev.set(next, current);
      if (next === to) {
        const path = [to];
        let cursor: string | null = current;
        while (cursor !== null) { path.unshift(cursor); cursor = prev.get(cursor) ?? null; }
        return path;
      }
      queue.push(next);
    }
  }
  return null;
}
