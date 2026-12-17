#!/usr/bin/env node
/**
 * Generate the docs/THEMES.md gallery previews (issue #36):
 * docs/assets/theme-<slug>.svg, one matte miniature of the real
 * interface per brand + bundled community gallery theme, painted
 * with the theme's own tokens parsed from the source of truth
 * (src/frontend/src/themes/index.ts for the brand pair,
 * src/frontend/src/themes/gallery.ts for the community examples).
 * Flat surfaces, one restrained accent, no gradient/glow: what the
 * docs show is what applying the theme looks like. The gallery test
 * suite checks every preview still carries its theme's bg/accent,
 * so a palette change without regenerating fails CI.
 * Run: node scripts/generate-theme-previews.mjs
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const indexTs = readFileSync(join(root, 'src/frontend/src/themes/index.ts'), 'utf8');
const galleryTs = readFileSync(join(root, 'src/frontend/src/themes/gallery.ts'), 'utf8');

function parseTokens(block) {
  const tokens = {};
  for (const m of block.matchAll(/'(--ap-[a-z0-9-]+)':\s*'(#[0-9a-fA-F]{6})'/g)) {
    tokens[m[1]] = m[2].toLowerCase();
  }
  return tokens;
}

function slugify(name) {
  return name.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'theme';
}

const themes = [];
// Brand pair first (Alcove Clair / Sombre), in picker order.
for (const id of ['pad-light', 'pad-dark']) {
  const re = new RegExp(`id: '${id}',\\s*\\n\\s*name: '([^']+)',[\\s\\S]*?vars: \\{([\\s\\S]*?)\\n    \\}`);
  const m = indexTs.match(re);
  if (!m) { console.error(`Brand theme ${id} not parsed`); process.exit(1); }
  themes.push({ name: m[1], tokens: parseTokens(m[2]) });
}
// Community gallery entries, in file order.
for (const m of galleryTs.matchAll(/name: '([^']+)',[\s\S]*?tokens: \{([\s\S]*?)\n    \}/g)) {
  themes.push({ name: m[1], tokens: parseTokens(m[2]) });
}
if (themes.length < 3) { console.error('No gallery themes parsed'); process.exit(1); }

const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/** Miniature of the real UI: sidebar nav, pad title/body, kanban card. */
function previewSvg({ name, tokens: t }) {
  const bg0 = t['--ap-bg0'], bg1 = t['--ap-bg1'] ?? bg0, bg2 = t['--ap-bg2'] ?? bg1;
  const bg3 = t['--ap-bg3'] ?? bg2, sidebar = t['--ap-sidebar-bg'] ?? bg1;
  const text0 = t['--ap-text0'], text1 = t['--ap-text1'] ?? text0;
  const text2 = t['--ap-text2'] ?? text1;
  const accent = t['--ap-accent'], onAccent = t['--ap-on-accent'] ?? '#ffffff';
  const green = t['--ap-green'] ?? accent;
  const font = "font-family=\"-apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif\"";
  const nav = ['Pads', 'Kanban', 'Gantt', 'Révision'].map((label, i) => {
    const y = 92 + i * 34;
    return i === 0
      ? `<rect x="14" y="${y - 17}" width="104" height="26" rx="6" fill="${accent}"/>`
        + `<text x="26" y="${y}" font-size="13" font-weight="600" fill="${onAccent}" ${font}>${label}</text>`
      : `<text x="26" y="${y}" font-size="13" fill="${text1}" ${font}>${label}</text>`;
  }).join('\n  ');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300" viewBox="0 0 480 300" role="img" aria-label="Alcove theme preview: ${esc(name)}">
  <rect width="480" height="300" fill="${bg0}"/>
  <rect width="132" height="300" fill="${sidebar}"/>
  <path d="M26 52 V34 a14 14 0 0 1 28 0 V52" fill="none" stroke="${accent}" stroke-width="5" stroke-linecap="round"/>
  <text x="64" y="48" font-size="16" font-weight="700" fill="${text0}" ${font}>Alcove</text>
  ${nav}
  <text x="26" y="272" font-size="11" fill="${text2}" ${font}>${esc(name)}</text>
  <text x="156" y="52" font-size="19" font-weight="700" fill="${text0}" ${font}>Notes de réunion</text>
  <text x="156" y="74" font-size="11" fill="${text2}" ${font}>Modifié il y a 2 h · #projet</text>
  <text x="156" y="102" font-size="12.5" fill="${text1}" ${font}>Le prototype passe les tests, on garde</text>
  <text x="156" y="122" font-size="12.5" fill="${text1}" ${font}>la palette mate et l'accent discret.</text>
  <rect x="156" y="142" width="300" height="66" rx="8" fill="${bg1}" stroke="${bg3}"/>
  <rect x="170" y="156" width="64" height="18" rx="9" fill="${accent}"/>
  <text x="202" y="169" font-size="10.5" font-weight="600" text-anchor="middle" fill="${onAccent}" ${font}>En cours</text>
  <text x="170" y="196" font-size="13" font-weight="600" fill="${text0}" ${font}>Relire la galerie de thèmes</text>
  <rect x="156" y="224" width="92" height="52" rx="8" fill="${bg2}"/>
  <text x="168" y="246" font-size="11" fill="${text1}" ${font}>À faire</text>
  <circle cx="168" cy="262" r="4" fill="${green}"/>
  <rect x="260" y="224" width="92" height="52" rx="8" fill="${bg2}"/>
  <text x="272" y="246" font-size="11" fill="${text1}" ${font}>En revue</text>
  <circle cx="272" cy="262" r="4" fill="${accent}"/>
  <rect x="364" y="224" width="92" height="52" rx="8" fill="${bg2}"/>
  <text x="376" y="246" font-size="11" fill="${text1}" ${font}>Terminé</text>
  <circle cx="376" cy="262" r="4" fill="${text2}"/>
</svg>
`;
}

for (const theme of themes) {
  const file = join(root, 'docs/assets', `theme-${slugify(theme.name)}.svg`);
  writeFileSync(file, previewSvg(theme));
  console.log(`wrote docs/assets/theme-${slugify(theme.name)}.svg (${theme.name})`);
}
