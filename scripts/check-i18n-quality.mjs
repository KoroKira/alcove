#!/usr/bin/env node
/**
 * Standalone runner for the i18n quality gate (issues #29/#30).
 * Usage: node scripts/check-i18n-quality.mjs [--json]
 * Exit code 1 when any issue is found. The same checks run in the
 * frontend vitest suite (src/frontend/src/i18n/localeQuality.test.ts).
 * This is a mechanical guard, not a native-speaker review.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { LOCALE_CODES, checkLocales, flatten } from '../src/frontend/src/i18n/localeQuality.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const localesDir = join(root, 'src/frontend/src/i18n/locales');
const flatByLocale = {};
for (const code of LOCALE_CODES) {
  flatByLocale[code] = flatten(JSON.parse(readFileSync(join(localesDir, `${code}.json`), 'utf8')));
}

const issues = checkLocales(flatByLocale);
if (process.argv.includes('--json')) {
  console.log(JSON.stringify({ keysPerLocale: Object.keys(flatByLocale.en).length, issues }, null, 2));
} else {
  const counts = LOCALE_CODES.map((c) => `${c}=${Object.keys(flatByLocale[c]).length}`).join(' ');
  console.log(`i18n quality gate — keys per locale: ${counts}`);
  for (const issue of issues) {
    console.log(`${issue.locale} ${issue.key} [${issue.rule}] ${issue.detail}`);
  }
  console.log(issues.length === 0
    ? 'OK: no issue found (mechanical gate only, not a native review).'
    : `FAIL: ${issues.length} issue(s).`);
}
process.exit(issues.length === 0 ? 0 : 1);
