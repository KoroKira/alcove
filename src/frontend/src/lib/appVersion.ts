/**
 * Which Alcove is this? (issue #271)
 *
 * The version comes from the frontend package (SemVer, bumped at release
 * time, see docs/RELEASE.md) and the build id from the image build
 * (`ALCOVE_BUILD_ID`, the commit SHA in CI). Both are baked in by Vite
 * `define` (vite.config.mts) so the About section, support requests and
 * security advisories can name the exact build a client runs. A local
 * dev build honestly reports build "local" instead of pretending to be a
 * release.
 */
declare const __ALCOVE_VERSION__: string | undefined;
declare const __ALCOVE_BUILD_ID__: string | undefined;

export const APP_VERSION: string =
  typeof __ALCOVE_VERSION__ === "string" && __ALCOVE_VERSION__
    ? __ALCOVE_VERSION__
    : "dev";

export const BUILD_ID: string =
  typeof __ALCOVE_BUILD_ID__ === "string" && __ALCOVE_BUILD_ID__
    ? __ALCOVE_BUILD_ID__
    : "local";

/** Short, human-copyable build identifier (7 chars for a commit SHA). */
export function shortBuildId(buildId: string = BUILD_ID): string {
  if (!buildId || buildId === "local") return "local";
  return buildId.length > 12 ? buildId.slice(0, 7) : buildId;
}

/** One line a user can paste into a support or security report. */
export function versionLine(
  version: string = APP_VERSION,
  buildId: string = BUILD_ID,
): string {
  return `Alcove ${version} (build ${shortBuildId(buildId)})`;
}
