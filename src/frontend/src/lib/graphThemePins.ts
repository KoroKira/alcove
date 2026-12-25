// Pinned graph themes (#343).
//
// The themes-first level ranks themes by score, so a theme the user
// cares about moves -- or falls out of the bounded top list -- as
// the library grows. Pinning a theme stores it server-side per user
// and per graph scope; the panel then shows pinned themes first, in
// pin order, on reload and on another device. A pinned theme that
// faded below the theme floor (or vanished) is kept in place and
// reported unavailable, never silently dropped: the user can see
// what happened and unpin it.

export interface GraphThemeLike {
  id: string;
  kind: 'tag' | 'term';
  label: string;
  count: number;
}

export interface GraphPinnedTheme extends GraphThemeLike {
  position: number;
  available: boolean;
}

export interface OrderedGraphTheme {
  theme: GraphThemeLike;
  pinned: boolean;
  /** False only for a pinned theme that faded/vanished. */
  available: boolean;
}

/**
 * Pinned themes first (pin order), then the ranked themes that are
 * not pinned, in their ranked order. A pinned theme still in the
 * ranked list uses the ranked entry's exact count; one that fell
 * out of the bounded list uses the pinned entry's server count, so
 * pinning really keeps its place however large the library grows.
 */
export function orderGraphThemes(
  themes: GraphThemeLike[],
  pinned: GraphPinnedTheme[],
): OrderedGraphTheme[] {
  const rankedById = new Map(themes.map(theme => [theme.id, theme]));
  const orderedPinned = [...pinned]
    .sort((a, b) => a.position - b.position || a.id.localeCompare(b.id))
    .map(pin => ({
      theme: rankedById.get(pin.id) ?? pin,
      pinned: true,
      available: pin.available,
    }));
  const pinnedIds = new Set(pinned.map(pin => pin.id));
  const rest = themes
    .filter(theme => !pinnedIds.has(theme.id))
    .map(theme => ({ theme, pinned: false, available: true }));
  return [...orderedPinned, ...rest];
}
