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
