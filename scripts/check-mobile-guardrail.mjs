#!/usr/bin/env node
/**
 * Mobile / anti-slop guardrail (issue #117, anti-slop lot 15).
 *
 * Static ratchet over the frontend styles: the visual rules the
 * 390/360px audits kept re-fixing by hand, checked in milliseconds
 * with no browser and no dependency. It does not replace the real
 * screenshot audit (procedure in docs/MOBILE_GUARDRAIL.md); it stops
 * the known regressions from coming back between audits.
 *
 * Rules (frontend src + index.scss, tests excluded):
 *  - backdrop-filter: banned (glassmorphism), budget 0.
 *  - border-radius: 999px pills: banned, budget 0. Tool radius
 *    tokens (--ap-radius-*) instead; at the 44px mobile touch height
 *    a pill balloons into an oval.
 *  - gradients: only functional ones, allowlisted by file below
 *    (tab fade mask, slider fill, table scroll shadows). Decorative
 *    pastel/hero gradients stay out.
 *  - transition: all: banned, budget 0 (paid down lot 16). Target
 *    the properties that actually animate instead.
 *  - phone text fields (#117 keyboard lot): the global 16px
 *    anti-iOS-zoom rule must keep covering input/textarea/select AND
 *    contenteditable, fields must keep their keyboard scroll-margin,
 *    the command palette height must stay budgeted on the visible
 *    slice (--ap-vv-height), Monaco must not go back to a bare
 *    sub-16px fontSize, and the viewport meta must never disable
 *    pinch zoom (maximum-scale / user-scalable=no).
 *
 * Exit 1 with the offending lines when a rule is broken.
 * Run: node scripts/check-mobile-guardrail.mjs
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = join(fileURLToPath(new URL('.', import.meta.url)), '..');
const frontend = join(repoRoot, 'src', 'frontend');

const GRADIENT_ALLOWLIST = new Map([
  ['src/ui/Tabs.scss', 'tab overflow fade mask'],
  ['src/ui/Range.scss', 'slider fill up to the thumb'],
  ['src/ui/GuestPage.scss', 'wide-table scroll shadows'],
]);
const TRANSITION_ALL_BUDGET = 0; // 2026-12-16, lot 16 (was 21 at lot 15)

function styleFiles(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (name !== 'node_modules') out.push(...styleFiles(path));
    } else if (/\.(scss|css)$/.test(name) && !/\.test\./.test(name)) {
      out.push(path);
    }
  }
  return out;
}

const files = [join(frontend, 'index.scss'), ...styleFiles(join(frontend, 'src'))];
const violations = [];
let transitionAll = 0;
let gradients = 0;

for (const file of files) {
  const rel = relative(frontend, file);
  const lines = readFileSync(file, 'utf8').split('\n');
  lines.forEach((line, i) => {
    const at = `${rel}:${i + 1}`;
    if (/backdrop-filter\s*:/.test(line)) {
      violations.push(`${at} backdrop-filter (glassmorphism is banned): ${line.trim()}`);
    }
    if (/border-radius\s*:\s*999px/.test(line)) {
      violations.push(`${at} 999px pill radius (use --ap-radius-*): ${line.trim()}`);
    }
    if (/(linear|radial|conic)-gradient\s*\(/.test(line)) {
      gradients += 1;
      if (!GRADIENT_ALLOWLIST.has(rel)) {
        violations.push(`${at} gradient outside the functional allowlist: ${line.trim()}`);
      }
    }
    if (/transition\s*:\s*all\b/.test(line)) transitionAll += 1;
  });
}

if (transitionAll > TRANSITION_ALL_BUDGET) {
  violations.push(
    `transition: all x${transitionAll} exceeds the ratchet budget ${TRANSITION_ALL_BUDGET} ` +
    '(target the animated properties instead)',
  );
}

// ── Phone text fields / virtual keyboard (#117) ──────────────────────
const responsive = readFileSync(join(frontend, 'src/css/_responsive.scss'), 'utf8');
for (const [needle, why] of [
  ['body input[class]', 'global 16px anti-iOS-zoom rule for inputs'],
  ['body textarea[class]:not(.monaco-editor textarea)', 'global 16px rule for textareas'],
  ['body select[class]', 'global 16px rule for selects'],
  ['[contenteditable="true"]', '16px rule must cover contenteditable'],
  ['scroll-margin-bottom: calc(var(--ap-kb-inset', 'focused fields must clear the keyboard'],
  ['html.ap-keyboard-open', 'keyboard-open layout (bottom nav / reserves)'],
  ['var(--ap-vv-height, 100dvh)', 'dialogs budgeted on the visible slice'],
]) {
  if (!responsive.includes(needle)) {
    violations.push(`src/css/_responsive.scss: missing ${why} (${needle})`);
  }
}
const palette = readFileSync(join(frontend, 'src/ui/CommandPalette.scss'), 'utf8');
if (!palette.includes('var(--ap-vv-height, 100dvh)')) {
  violations.push('src/ui/CommandPalette.scss: palette height must use --ap-vv-height (visible slice), not bare 100dvh');
}
// Monaco's textarea is excluded from the CSS 16px rule, so its JS
// fontSize is the only anti-zoom guard: no bare sub-16px literal in
// the editor hosts (editorFontSize() raises it to 16px on phones).
for (const host of ['src/pad/DocumentPad.tsx', 'src/pad/LatexPad.tsx', 'src/pad/editors/Editor.tsx']) {
  const src = readFileSync(join(frontend, host), 'utf8');
  for (const m of src.matchAll(/fontSize:\s*(\d+(?:\.\d+)?)\s*[,}]/g)) {
    if (parseFloat(m[1]) < 16) {
      violations.push(`${host}: bare Monaco fontSize ${m[1]} (<16px zooms iOS on phones; use editorFontSize())`);
    }
  }
}
// Card preview + graph header (#117 audit 2026-12-25): the clamped
// 4th preview line must not peek under the ellipsis on phones
// (border-box height, no bottom padding), and the graph title/stats
// must stay stacked one line each instead of wrapping ragged.
const dashboardScss = readFileSync(join(frontend, 'src/ui/Dashboard.scss'), 'utf8');
if (!dashboardScss.includes('max-height: calc(3 * 1.45em + 7px)')) {
  violations.push('src/ui/Dashboard.scss: phone mini preview must keep the border-box 3-line height (4th line peek, #117)');
}
const graphScss = readFileSync(join(frontend, 'src/ui/GraphView.scss'), 'utf8');
if (!graphScss.includes('.graph-header__title small')) {
  violations.push('src/ui/GraphView.scss: phone graph title/stats must stay stacked with ellipsized stats (#117)');
}
// Onboarding step (#30 zh-CN audit 2026-12-25): width:100% plus 24px
// side padding overflowed 390px phones by 48px (content-box), text
// flush to both edges in every language.
const onboardingScss = readFileSync(join(frontend, 'src/ui/Onboarding.scss'), 'utf8');
if (!/\.onboarding__step \{[^}]*box-sizing: border-box/.test(onboardingScss)) {
  violations.push('src/ui/Onboarding.scss: .onboarding__step must keep box-sizing: border-box (390px overflow, #30)');
}
// Touch targets (#117 audit 2026-12-25): the dashboard card tag chip
// (22px) and the agent-journal "open the pad" link in settings (24px)
// were the last sub-44px targets on phones. The chip must not regain a
// compact-height override, and the journal link keeps its 44px rule.
if (/dashboard__card-tag \{[^}]*min-height: 22px/.test(dashboardScss)) {
  violations.push('src/ui/Dashboard.scss: phone card tag chip must keep the 44px touch height, no 22px override (#117)');
}
const agentJournalScss = readFileSync(join(frontend, 'src/ui/AgentJournal.scss'), 'utf8');
if (!/&__entry \{[\s\S]*?a \{[\s\S]*?min-height: 44px/.test(agentJournalScss)) {
  violations.push('src/ui/AgentJournal.scss: phone journal pad link must keep min-height: 44px (#117)');
}
// Task-list checkbox (#117 audit 2026-12-25, second sweep): the
// markdown checkbox in the document preview measured 13x13px on
// phones and tapping the task text did not toggle it. The phone
// 44x44px hit-area rule in _responsive.scss must stay.
if (!responsive.includes('.document-pad__preview input[type="checkbox"]')) {
  violations.push('src/css/_responsive.scss: phone document-preview task checkbox must keep its 44px hit area (#117)');
}
const indexHtml = readFileSync(join(frontend, 'index.html'), 'utf8');
if (/maximum-scale|user-scalable\s*=\s*no/.test(indexHtml)) {
  violations.push('index.html: viewport must not disable pinch zoom (maximum-scale / user-scalable=no)');
}

console.log(
  `mobile guardrail: ${files.length} style files, backdrop-filter 0 allowed, ` +
  `999px pills 0 allowed, gradients ${gradients} (allowlisted files only), ` +
  `transition: all ${transitionAll}/${TRANSITION_ALL_BUDGET}`,
);
if (violations.length) {
  console.error(`\n${violations.length} violation(s):`);
  for (const v of violations) console.error(`  ${v}`);
  process.exit(1);
}
console.log('mobile guardrail: OK');
