import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { compile } from 'sass';

// QA refusal #530 (mobile 390px): the phone drawer (z-index 1100 in
// _responsive.scss, backdrop 1090 in PadSidebar.scss) stayed above the
// library-health panel (overlay z-index 800), so the screen was
// unreadable and closing the drawer closed the panel. The modal panel
// must stack above the drawer.
function zIndexOf(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const block = css.match(new RegExp(`${escaped}\\s*\\{([^}]*)\\}`));
  const z = block?.[1]?.match(/z-index:\s*([^;]+);/);
  if (!z) throw new Error(`no z-index for ${selector}`);
  return (z[1] ?? '').trim();
}

function resolveZ(value: string): number {
  const varMatch = value.match(/^var\((--[\w-]+)(?:\s*,\s*(\d+))?\)$/);
  if (!varMatch) return Number(value);
  const themes = readFileSync('src/css/_themes.scss', 'utf8');
  const token = themes.match(new RegExp(`${varMatch[1]}:\\s*(\\d+)`));
  if (token) return Number(token[1]);
  if (varMatch[2]) return Number(varMatch[2]);
  throw new Error(`unresolved z-index token ${value}`);
}

it('library-health overlay stacks above the mobile drawer and its backdrop', () => {
  const panel = resolveZ(zIndexOf(compile('src/ui/LibraryHealth.scss').css, '.library-health-overlay'));
  const responsive = compile('src/css/_responsive.scss').css;
  const drawer = resolveZ(zIndexOf(responsive, '.pad-sidebar:not(.pad-sidebar--collapsed)'));
  const sidebar = compile('src/ui/PadSidebar.scss').css;
  const backdropBlocks = [...sidebar.matchAll(/\.pad-sidebar-backdrop\s*\{([^}]*)\}/g)]
    .map(m => m[1]?.match(/z-index:\s*([^;]+);/)?.[1])
    .filter((v): v is string => Boolean(v));
  const backdrop = Math.max(...backdropBlocks.map(v => resolveZ(v.trim())));
  expect(panel).toBeGreaterThan(drawer);
  expect(panel).toBeGreaterThan(backdrop);
});
