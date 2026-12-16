import { ALLOWED_THEME_TOKENS, loadCustomThemes } from './community';

export interface Theme {
  id: string;
  name: string;
  /** Community themes only: free-text credit from the theme file. */
  author?: string;
  description?: string;
  /** Set for locally stored themes (theme builder or imported file). */
  source?: 'builder' | 'imported';
  dark: boolean;
  swatches: [string, string, string, string];
  vars: Record<string, string>;
}

/** Brand identity: the two Alcove themes, shown first in the picker.
 *  Every other preset stays available as a community option. */
export const BRAND_THEME_IDS = ['pad-light', 'pad-dark'] as const;

export function isBrandTheme(theme: Theme): boolean {
  return (BRAND_THEME_IDS as readonly string[]).includes(theme.id);
}

export const THEMES: Theme[] = [
  {
    // Alcove brand dark: neutral surfaces with the original violet logo
    // accent (#534AB7 / #AFA9EC, see public/favicon.svg), lightened for
    // dark surfaces. On-accent ink keeps AA contrast on the light violet.
    id: 'pad-dark',
    name: 'Alcove Sombre',
    dark: true,
    swatches: ['#1a1a1a', '#8b82e8', '#afa9ec', '#eeeeee'],
    vars: {
      '--ap-sidebar-bg': '#111111',
      '--ap-bg0': '#1a1a1a',
      '--ap-bg1': '#141414',
      '--ap-bg2': '#333333',
      '--ap-bg3': '#595959',
      '--ap-bg4': '#666666',
      '--ap-text0': '#fafafa',
      '--ap-text1': '#eeeeee',
      '--ap-text2': '#9c9c9c',
      '--ap-accent': '#8b82e8',
      '--ap-accent-rgb': '139,130,232',
      '--ap-accent2': '#afa9ec',
      '--ap-accent2-rgb': '175,169,236',
      '--ap-on-accent': '#16161a',
      '--ap-green': '#7fb069',
      '--ap-red': '#e56b6f',
      '--ap-red-rgb': '229,107,111',
      '--ap-yellow': '#ffbe0b',
      '--ap-orange': '#ff9747',
      '--ap-overlay0': '#666666',
    },
  },
  {
    // Alcove brand light: original violet logo accent on neutral surfaces.
    id: 'pad-light',
    name: 'Alcove Clair',
    dark: false,
    swatches: ['#fafafa', '#534ab7', '#6c5fd6', '#333333'],
    vars: {
      '--ap-sidebar-bg': '#eeeeee',
      '--ap-bg0': '#fafafa',
      '--ap-bg1': '#f6f6f6',
      '--ap-bg2': '#dddddd',
      '--ap-bg3': '#cccccc',
      '--ap-bg4': '#999999',
      '--ap-text0': '#333333',
      '--ap-text1': '#595959',
      '--ap-text2': '#616161',
      '--ap-accent': '#534ab7',
      '--ap-accent-rgb': '83,74,183',
      '--ap-accent2': '#6c5fd6',
      '--ap-accent2-rgb': '108,95,214',
      '--ap-on-accent': '#ffffff',
      '--ap-green': '#4d8b31',
      '--ap-red': '#d20f39',
      '--ap-red-rgb': '210,15,57',
      '--ap-yellow': '#cc7700',
      '--ap-orange': '#ff7d1a',
      '--ap-overlay0': '#999999',
    },
  },
  {
    id: 'mocha',
    name: 'Catppuccin Mocha',
    dark: true,
    swatches: ['#1e1e2e', '#cba6f7', '#89b4fa', '#a6e3a1'],
    vars: {
      '--ap-sidebar-bg': '#11111b',
      '--ap-bg0': '#1e1e2e',
      '--ap-bg1': '#181825',
      '--ap-bg2': '#313244',
      '--ap-bg3': '#45475a',
      '--ap-bg4': '#585b70',
      '--ap-text0': '#cdd6f4',
      '--ap-text1': '#bac2de',
      '--ap-text2': '#a6adc8',
      '--ap-accent': '#cba6f7',
      '--ap-accent-rgb': '203,166,247',
      '--ap-accent2': '#89b4fa',
      '--ap-accent2-rgb': '137,180,250',
      '--ap-on-accent': '#11111b',
      '--ap-green': '#a6e3a1',
      '--ap-red': '#f38ba8',
      '--ap-red-rgb': '243,139,168',
      '--ap-yellow': '#f9e2af',
      '--ap-orange': '#fab387',
      '--ap-overlay0': '#6c7086',
    },
  },
  {
    id: 'latte',
    name: 'Catppuccin Latte',
    dark: false,
    swatches: ['#eff1f5', '#8839ef', '#1e66f5', '#40a02b'],
    vars: {
      '--ap-sidebar-bg': '#dce0e8',
      '--ap-bg0': '#eff1f5',
      '--ap-bg1': '#e6e9ef',
      '--ap-bg2': '#dce0e8',
      '--ap-bg3': '#ccd0da',
      '--ap-bg4': '#bcc0cc',
      '--ap-text0': '#4c4f69',
      '--ap-text1': '#5c5f77',
      '--ap-text2': '#5e6174',
      '--ap-accent': '#8839ef',
      '--ap-accent-rgb': '136,57,239',
      '--ap-accent2': '#1e66f5',
      '--ap-accent2-rgb': '30,102,245',
      '--ap-on-accent': '#ffffff',
      '--ap-green': '#40a02b',
      '--ap-red': '#d20f39',
      '--ap-red-rgb': '210,15,57',
      '--ap-yellow': '#df8e1d',
      '--ap-orange': '#fe640b',
      '--ap-overlay0': '#9ca0b0',
    },
  },
  {
    id: 'tokyo',
    name: 'Tokyo Night',
    dark: true,
    swatches: ['#1a1b26', '#7aa2f7', '#9d7cd8', '#9ece6a'],
    vars: {
      '--ap-sidebar-bg': '#16161e',
      '--ap-bg0': '#1a1b26',
      '--ap-bg1': '#16161e',
      '--ap-bg2': '#24283b',
      '--ap-bg3': '#414868',
      '--ap-bg4': '#565f89',
      '--ap-text0': '#c0caf5',
      '--ap-text1': '#a9b1d6',
      '--ap-text2': '#898fac',
      '--ap-accent': '#7aa2f7',
      '--ap-accent-rgb': '122,162,247',
      '--ap-accent2': '#9d7cd8',
      '--ap-accent2-rgb': '157,124,216',
      '--ap-on-accent': '#16161e',
      '--ap-green': '#9ece6a',
      '--ap-red': '#f7768e',
      '--ap-red-rgb': '247,118,142',
      '--ap-yellow': '#e0af68',
      '--ap-orange': '#ff9e64',
      '--ap-overlay0': '#565f89',
    },
  },
  {
    id: 'dracula',
    name: 'Dracula',
    dark: true,
    swatches: ['#282a36', '#bd93f9', '#ff79c6', '#50fa7b'],
    vars: {
      '--ap-sidebar-bg': '#21222c',
      '--ap-bg0': '#282a36',
      '--ap-bg1': '#21222c',
      '--ap-bg2': '#373844',
      '--ap-bg3': '#44475a',
      '--ap-bg4': '#6272a4',
      '--ap-text0': '#f8f8f2',
      '--ap-text1': '#e0e0e8',
      '--ap-text2': '#97a2c3',
      '--ap-accent': '#bd93f9',
      '--ap-accent-rgb': '189,147,249',
      '--ap-accent2': '#ff79c6',
      '--ap-accent2-rgb': '255,121,198',
      '--ap-on-accent': '#21222c',
      '--ap-green': '#50fa7b',
      '--ap-red': '#ff5555',
      '--ap-red-rgb': '255,85,85',
      '--ap-yellow': '#f1fa8c',
      '--ap-orange': '#ffb86c',
      '--ap-overlay0': '#6272a4',
    },
  },
  {
    id: 'nord',
    name: 'Nord',
    dark: true,
    swatches: ['#2e3440', '#88c0d0', '#81a1c1', '#a3be8c'],
    vars: {
      '--ap-sidebar-bg': '#242932',
      '--ap-bg0': '#2e3440',
      '--ap-bg1': '#242932',
      '--ap-bg2': '#3b4252',
      '--ap-bg3': '#434c5e',
      '--ap-bg4': '#4c566a',
      '--ap-text0': '#eceff4',
      '--ap-text1': '#e5e9f0',
      '--ap-text2': '#d8dee9',
      '--ap-accent': '#88c0d0',
      '--ap-accent-rgb': '136,192,208',
      '--ap-accent2': '#81a1c1',
      '--ap-accent2-rgb': '129,161,193',
      '--ap-on-accent': '#242932',
      '--ap-green': '#a3be8c',
      '--ap-red': '#bf616a',
      '--ap-red-rgb': '191,97,106',
      '--ap-yellow': '#ebcb8b',
      '--ap-orange': '#d08770',
      '--ap-overlay0': '#616e88',
    },
  },
  {
    id: 'gruvbox',
    name: 'Gruvbox',
    dark: true,
    swatches: ['#282828', '#fabd2f', '#fe8019', '#b8bb26'],
    vars: {
      '--ap-sidebar-bg': '#1d2021',
      '--ap-bg0': '#282828',
      '--ap-bg1': '#1d2021',
      '--ap-bg2': '#3c3836',
      '--ap-bg3': '#504945',
      '--ap-bg4': '#665c54',
      '--ap-text0': '#ebdbb2',
      '--ap-text1': '#d5c4a1',
      '--ap-text2': '#bdae93',
      '--ap-accent': '#fabd2f',
      '--ap-accent-rgb': '250,189,47',
      '--ap-accent2': '#fe8019',
      '--ap-accent2-rgb': '254,128,25',
      '--ap-on-accent': '#1d2021',
      '--ap-green': '#b8bb26',
      '--ap-red': '#fb4934',
      '--ap-red-rgb': '251,73,52',
      '--ap-yellow': '#d79921',
      '--ap-orange': '#fe8019',
      '--ap-overlay0': '#928374',
    },
  },
  {
    id: 'rosepine',
    name: 'Rosé Pine',
    dark: true,
    swatches: ['#191724', '#c4a7e7', '#ebbcba', '#9ccfd8'],
    vars: {
      '--ap-sidebar-bg': '#16141f',
      '--ap-bg0': '#191724',
      '--ap-bg1': '#1f1d2e',
      '--ap-bg2': '#26233a',
      '--ap-bg3': '#403d52',
      '--ap-bg4': '#524f67',
      '--ap-text0': '#e0def4',
      '--ap-text1': '#c9c7e3',
      '--ap-text2': '#908caa',
      '--ap-accent': '#c4a7e7',
      '--ap-accent2': '#ebbcba',
      '--ap-on-accent': '#16141f',
      '--ap-green': '#9ccfd8',
      '--ap-red': '#eb6f92',
      '--ap-yellow': '#f6c177',
      '--ap-orange': '#ea9a97',
      '--ap-overlay0': '#6e6a86',
    },
  },
  {
    id: 'everforest',
    name: 'Everforest',
    dark: true,
    swatches: ['#2d353b', '#a7c080', '#7fbbb3', '#dbbc7f'],
    vars: {
      '--ap-sidebar-bg': '#232a2e',
      '--ap-bg0': '#2d353b',
      '--ap-bg1': '#272e33',
      '--ap-bg2': '#374145',
      '--ap-bg3': '#414b50',
      '--ap-bg4': '#4f585e',
      '--ap-text0': '#d3c6aa',
      '--ap-text1': '#c9bd9e',
      '--ap-text2': '#a5aea8',
      '--ap-accent': '#a7c080',
      '--ap-accent2': '#7fbbb3',
      '--ap-on-accent': '#232a2e',
      '--ap-green': '#a7c080',
      '--ap-red': '#e67e80',
      '--ap-yellow': '#dbbc7f',
      '--ap-orange': '#e69875',
      '--ap-overlay0': '#7a8478',
    },
  },
  {
    id: 'onedark',
    name: 'One Dark',
    dark: true,
    swatches: ['#282c34', '#c678dd', '#61afef', '#98c379'],
    vars: {
      '--ap-sidebar-bg': '#181a1f',
      '--ap-bg0': '#282c34',
      '--ap-bg1': '#21252b',
      '--ap-bg2': '#2c313a',
      '--ap-bg3': '#3e4451',
      '--ap-bg4': '#4b5263',
      '--ap-text0': '#abb2bf',
      '--ap-text1': '#9da5b4',
      '--ap-text2': '#9599a1',
      '--ap-accent': '#c678dd',
      '--ap-accent2': '#61afef',
      '--ap-on-accent': '#181a1f',
      '--ap-green': '#98c379',
      '--ap-red': '#e06c75',
      '--ap-yellow': '#e5c07b',
      '--ap-orange': '#d19a66',
      '--ap-overlay0': '#5c6370',
    },
  },
  {
    id: 'ayu',
    name: 'Ayu Mirage',
    dark: true,
    swatches: ['#1f2430', '#ffcc66', '#5ccfe6', '#bae67e'],
    vars: {
      '--ap-sidebar-bg': '#171b24',
      '--ap-bg0': '#1f2430',
      '--ap-bg1': '#1a1f29',
      '--ap-bg2': '#2a3140',
      '--ap-bg3': '#343f4c',
      '--ap-bg4': '#46536a',
      '--ap-text0': '#cbccc6',
      '--ap-text1': '#b8bab4',
      '--ap-text2': '#929aa8',
      '--ap-accent': '#ffcc66',
      '--ap-accent2': '#5ccfe6',
      '--ap-on-accent': '#171b24',
      '--ap-green': '#bae67e',
      '--ap-red': '#f28779',
      '--ap-yellow': '#ffd580',
      '--ap-orange': '#ffa759',
      '--ap-overlay0': '#5c6773',
    },
  },
  {
    id: 'solarized-light',
    name: 'Solarized Light',
    dark: false,
    swatches: ['#fdf6e3', '#268bd2', '#6c71c4', '#859900'],
    vars: {
      '--ap-sidebar-bg': '#e9e2cb',
      '--ap-bg0': '#fdf6e3',
      '--ap-bg1': '#eee8d5',
      '--ap-bg2': '#e0d9c0',
      '--ap-bg3': '#d3cbb7',
      '--ap-bg4': '#c0b8a2',
      '--ap-text0': '#506167',
      '--ap-text1': '#4d6167',
      '--ap-text2': '#575f5f',
      '--ap-accent': '#268bd2',
      '--ap-accent2': '#6c71c4',
      '--ap-on-accent': '#111111',
      '--ap-green': '#859900',
      '--ap-red': '#dc322f',
      '--ap-yellow': '#b58900',
      '--ap-orange': '#cb4b16',
      '--ap-overlay0': '#93a1a1',
    },
  },
  {
    id: 'github-light',
    name: 'GitHub Light',
    dark: false,
    swatches: ['#ffffff', '#0969da', '#8250df', '#1a7f37'],
    vars: {
      '--ap-sidebar-bg': '#eaeef2',
      '--ap-bg0': '#ffffff',
      '--ap-bg1': '#f6f8fa',
      '--ap-bg2': '#eaeef2',
      '--ap-bg3': '#d0d7de',
      '--ap-bg4': '#afb8c1',
      '--ap-text0': '#1f2328',
      '--ap-text1': '#424a53',
      '--ap-text2': '#646c75',
      '--ap-accent': '#0969da',
      '--ap-accent2': '#8250df',
      '--ap-on-accent': '#ffffff',
      '--ap-green': '#1a7f37',
      '--ap-red': '#cf222e',
      '--ap-yellow': '#9a6700',
      '--ap-orange': '#bc4c00',
      '--ap-overlay0': '#8c959f',
    },
  },
];

// Alcove grew out of pad.ws: the first-run experience should keep its quiet
// paper greys and warm orange signature instead of dropping users into an
// unrelated editor palette.
export const DEFAULT_THEME_ID = 'pad-light';

/** Preset, locally stored custom theme, or the brand default. */
export function resolveTheme(id: string): Theme {
  return THEMES.find(t => t.id === id)
    ?? loadCustomThemes().find(t => t.id === id)
    ?? getTheme(DEFAULT_THEME_ID);
}

export function getTheme(id: string): Theme {
  const theme = THEMES.find(t => t.id === id) ?? THEMES[0];
  if (!theme) throw new Error('No themes defined');
  return theme;
}

function hexToRgb(hex: string): string | null {
  const m = hex.match(/^#([0-9a-f]{6})$/i);
  if (!m) return null;
  const n = parseInt(m[1] ?? '', 16);
  return `${(n >> 16) & 255},${(n >> 8) & 255},${n & 255}`;
}

const HEX_VALUE_RE = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  // Defense in depth for community themes: only whitelisted tokens with
  // literal hex values are ever written to the DOM, and tokens a custom
  // theme omits fall back to the brand base instead of leaking values
  // from the previously applied theme.
  const brandBase = getTheme(theme.dark ? 'pad-dark' : 'pad-light');
  for (const token of ALLOWED_THEME_TOKENS) {
    const own = theme.vars[token];
    const value = own && HEX_VALUE_RE.test(own) ? own : brandBase.vars[token];
    if (!value) continue;
    root.style.setProperty(token, value);
    // Derive an "-rgb" companion for every hex var so SCSS can do rgba(var(--x-rgb), a)
    // without each theme having to declare the triplets by hand
    const rgb = hexToRgb(value.length === 4
      ? `#${value[1]}${value[1]}${value[2]}${value[2]}${value[3]}${value[3]}`
      : value);
    if (rgb) root.style.setProperty(`${token}-rgb`, rgb);
  }
  root.setAttribute('data-theme', theme.id);
  root.setAttribute('data-dark', theme.dark ? '1' : '0');
  localStorage.setItem('alcove-theme', theme.id);
}

export function loadSavedTheme(): Theme {
  const saved = localStorage.getItem('alcove-theme');
  // One-time migration from the former implicit default. Explicit choices made
  // after this migration are preserved, including choosing Mocha again.
  if ((!saved || saved === 'mocha') && !localStorage.getItem('alcove-theme-v2')) {
    localStorage.setItem('alcove-theme-v2', '1');
    return getTheme(DEFAULT_THEME_ID);
  }
  if (saved) {
    const preset = THEMES.find(t => t.id === saved);
    if (preset) return preset;
    // Custom themes persist locally; a stored entry that no longer
    // validates (or was deleted) falls back to the brand theme instead
    // of breaking the UI.
    const custom = loadCustomThemes().find(t => t.id === saved);
    if (custom) return custom;
  }
  return getTheme(DEFAULT_THEME_ID);
}
