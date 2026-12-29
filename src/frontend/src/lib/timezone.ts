/**
 * The browser's IANA timezone name (e.g. "Europe/Paris"), or undefined
 * when the platform cannot name one.
 *
 * Sent with template-gallery requests (issue #469) so the server reads
 * the {{date}}/{{heure}} built-ins in the user's local time instead of
 * the container's UTC clock. Alcove stores no profile timezone, so the
 * browser is the only user-local source; when this returns undefined
 * the server falls back to Europe/Paris rather than UTC.
 */
export function browserTimeZone(): string | undefined {
  try {
    const name = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return name && name.trim() ? name : undefined;
  } catch {
    return undefined;
  }
}
