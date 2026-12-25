#!/usr/bin/env node
/**
 * Garde-fou mobile / anti-slop (étape CI « Mobile guardrail »).
 * Règles sur les styles du frontend (tests exclus) :
 *  - backdrop-filter : interdit (glassmorphism), budget 0.
 *  - border-radius: 999px (pilules) : interdit ; utiliser --ap-radius-*.
 *  - transition: all : interdit ; cibler les propriétés animées.
 * Code 1 avec les lignes fautives si une règle est enfreinte.
 * Lancer : node scripts/check-mobile-guardrail.mjs
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(fileURLToPath(new URL('.', import.meta.url)), '..');
const src = join(root, 'src', 'frontend', 'src');
const RULES = [
  [/backdrop-filter\s*:/, 'backdrop-filter interdit (glassmorphism)'],
  [/border-radius\s*:\s*(999|9999)px/, 'pilule 999px interdite : utiliser --ap-radius-*'],
  [/transition\s*:\s*all\b/, 'transition: all interdit : cibler les propriétés'],
];
const bad = [];
const walk = (d) => {
  for (const n of readdirSync(d)) {
    const p = join(d, n);
    if (statSync(p).isDirectory()) walk(p);
    else if (/\.(s?css|tsx?)$/.test(n) && !/\.test\./.test(n)) {
      readFileSync(p, 'utf8').split('\n').forEach((line, i) => {
        for (const [rx, why] of RULES) if (rx.test(line)) bad.push(`${relative(root, p)}:${i + 1}: ${why}`);
      });
    }
  }
};
walk(src);
if (bad.length) {
  console.error(bad.join('\n'));
  process.exit(1);
}
console.log('mobile guardrail: ok');
