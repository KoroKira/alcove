import { DEFAULT_SETTINGS, INITIAL_APP_DATA } from '../constants';
import type { AppState } from '@atyrode/excalidraw/types';

/** Keep Excalidraw's renderer-required collaborator collection on partial updates. */
export function ensureCanvasCollaborators<K extends keyof AppState>(
  appState: Pick<AppState, K>,
): Pick<AppState, K> & { collaborators: AppState['collaborators'] } {
  return {
    ...appState,
    collaborators: (appState as Partial<AppState>).collaborators ?? new Map(),
  };
}

function parseHex(hex: string): [number, number, number] | null {
  const m = hex.replace('#', '').match(/.{2}/g);
  if (!m || m.length < 3) return null;
  return m.slice(0, 3).map(x => parseInt(x, 16)) as [number, number, number];
}

/** Linear blend of two hex colours; `t` is the weight of `b`. */
export function mixHex(a: string, b: string, t: number): string {
  const ca = parseHex(a); const cb = parseHex(b);
  if (!ca || !cb) return a;
  const out = ca.map((v, i) => Math.round(v + ((cb[i] ?? v) - v) * t));
  return '#' + out.map(v => v.toString(16).padStart(2, '0')).join('');
}

/**
 * Paper colour for the canvas, derived from the active theme's --ap-bg0.
 *
 * Drawings are authored against Excalidraw's palette, which assumes the
 * near-neutral paper of pad.ws (#fafafa / #1a1a1a). Painting the canvas with
 * a theme's raw, often saturated --ap-bg0 (Catppuccin mauve-grey, Nord blue,
 * Gruvbox brown…) makes every pastel fill and coloured stroke clash — the
 * "ewww" effect outside the official theme. So we keep only a whisper of the
 * theme tint: 30% of --ap-bg0 blended into neutral paper. The canvas still
 * belongs to the theme, but drawings keep the contrast they were drawn with.
 */
export function canvasPaperColor(bg0: string, dark: boolean): string {
  return mixHex(dark ? '#16161a' : '#fafafa', bg0, 0.3);
}

/**
 * Adapt a scene's *chrome* to the active app theme: paper colour, Excalidraw
 * light/dark contrast model and default ink for new elements.
 *
 * Existing elements are NEVER recoloured here. Earlier versions "rescued"
 * strokes that were close to the background lightness, but updateScene feeds
 * autosave/collab, so that rescue was silently persisted into the user's
 * drawing — switching themes permanently repainted their work. The paper is
 * now neutralised (canvasPaperColor) so authored colours stay legible, and
 * what the user drew is what stays saved.
 */
// Inks that mean "no explicit user choice": Excalidraw's factory default and
// the fixed paper inks App.tsx uses for opposite-polarity pad overrides.
const DEFAULT_INKS = new Set(['#1e1e1e', '#cdd6f4', '#1f2328']);

/**
 * Default colours for *new* elements, without stomping the user's pick.
 * The stroke only follows the theme when it is unset, still the factory
 * default, or still the previous theme's default ink (`previousInk`, tracked
 * by callers across theme changes). A colour the user chose in the picker —
 * stroke or fill, including a deliberate 'transparent' — is preserved across
 * tab and theme switches.
 */
export function resolveCanvasItemColors(
  appState: { currentItemStrokeColor?: string; currentItemBackgroundColor?: string } | undefined,
  ink: string,
  previousInk?: string,
): { currentItemStrokeColor: string; currentItemBackgroundColor: string } {
  const stroke = appState?.currentItemStrokeColor;
  const followsTheme = !stroke || DEFAULT_INKS.has(stroke) || stroke === previousInk;
  return {
    currentItemStrokeColor: followsTheme ? ink : stroke,
    currentItemBackgroundColor: appState?.currentItemBackgroundColor ?? 'transparent',
  };
}

export function adaptSceneToTheme<T extends object>(
  scene: T & { appState?: unknown }, bg: string, ink: string, dark: boolean, previousInk?: string,
): T & { appState: Partial<AppState> } {
  if (!scene) return scene;
  const previousAppState = scene.appState as Partial<AppState> | undefined;
  const appState: Partial<AppState> = {
    ...(previousAppState ?? {}),
    theme: dark ? 'dark' : 'light',
    viewBackgroundColor: bg,
    ...resolveCanvasItemColors(previousAppState, ink, previousInk),
  };
  return { ...scene, appState };
}

/**
 *
 * @param data The canvas data to normalize
 * @returns Normalized canvas data
 */
export function normalizeCanvasData<T extends object>(
  data: T & { appState?: unknown },
): T & { appState: Partial<AppState> } {
  if (!data) return data;
  const appState: Partial<AppState> = { ...(data.appState as Partial<AppState> | undefined) };
  
  // Remove width and height properties
  if ("width" in appState) {
    delete appState.width;
  }
  if ("height" in appState) {
    delete appState.height;
  }

  // Preserve existing pad settings if they exist, otherwise create new ones
  const existingPad: Partial<AppState['pad']> = appState.pad || {};
  const existingUserSettings = existingPad.userSettings || {};

  // Merge existing pad properties with our updates. The cast only asserts
  // the shape Excalidraw expects; whatever fields the stored scene carried
  // (uniqueId, displayName, …) are preserved verbatim by the spread.
  appState.pad = {
    ...existingPad,
    // Merge existing user settings with default settings
    userSettings: {
      ...DEFAULT_SETTINGS,
      ...existingUserSettings
    }
  } as AppState['pad'];
  
  // Reset collaborators (https://github.com/excalidraw/excalidraw/issues/8637)
  appState.collaborators = new Map();
  
  // Excalidraw expects either null or { matches: [...] } here. A scene with
  // an array (or a missing/legacy value) makes its renderer call
  // `searchMatches.matches.forEach` on undefined and crashes the canvas.
  if (!appState.searchMatches || !Array.isArray(appState.searchMatches.matches)) {
    appState.searchMatches = null;
  }

  return { ...data, appState };
}

/**
 * Scene handed to Excalidraw as `initialData` on first mount, already
 * themed. The fork applies initialData asynchronously (`await
 * this.props.initialData`) AFTER mount, so a static unthemed initial
 * scene (white paper, hardcoded dark theme) clobbers the theme effect
 * App.tsx fires when the imperative API appears: in a dark app theme
 * the canvas painted white until the pad fetch landed, and in a light
 * theme it transiently carried the `theme--dark` class. Theming the
 * initial scene itself (plus the `theme` prop) makes the first paint
 * the final paper; the pad fetch then only swaps in the elements.
 */
export function initialCanvasData(colors: { bg: string; ink: string; dark: boolean }) {
  return adaptSceneToTheme(
    INITIAL_APP_DATA as unknown as { elements: unknown; files: unknown; appState?: unknown },
    colors.bg, colors.ink, colors.dark,
  );
}
