/**
 * Guest share-link URLs (issue #63).
 *
 * Canonical form: ``/guest#<token>`` — the token sits in the fragment,
 * which browsers never send to the server, so it stays out of access
 * logs, Referer headers and proxy traces. The guest page then sends it
 * to the API in the ``X-Share-Token`` header. ``/guest/<token>`` and
 * ``/guest?token=<token>`` are accepted on read for hand-built links,
 * but nothing in the app generates them.
 */

export function buildGuestUrl(origin: string, token: string): string {
  return `${origin.replace(/\/$/, '')}/guest#${encodeURIComponent(token)}`;
}

/** Token from a guest-page location, or '' when there is none. */
export function parseGuestToken(location: {
  pathname: string;
  hash: string;
  search: string;
}): string {
  const fromHash = location.hash.replace(/^#/, '');
  if (fromHash) {
    try {
      return decodeURIComponent(fromHash);
    } catch {
      return fromHash;
    }
  }
  const pathMatch = /^\/guest\/(.+)$/.exec(location.pathname);
  if (pathMatch?.[1]) {
    try {
      return decodeURIComponent(pathMatch[1]);
    } catch {
      return pathMatch[1];
    }
  }
  return new URLSearchParams(location.search).get('token') ?? '';
}

export function isGuestPath(pathname: string): boolean {
  return pathname === '/guest' || pathname.startsWith('/guest/');
}
