import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Contrast token guard (issue #33).
 *
 * --ap-overlay0 and the --ap-bg3/--ap-bg4 surface tokens are below WCAG AA
 * (4.5:1) as text colour in every theme (overlay0: 2.1-4.5:1), and
 * alpha-muted text (rgba(var(--ap-text2-rgb), 0.4)) lands around 1.7-2.3:1.
 * Muted text must use --ap-text2, which the theme contrast suite proves at
 * >= 4.5:1 on bg0/bg1/bg2 in all 14 themes. Backgrounds, borders and the
 * dialog scrim may keep the surface tokens; only `color:` is policed.
 */

const SRC = join(__dirname, '..');

function styleFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return styleFiles(path);
    return /\.(scss|tsx)$/.test(entry.name) && !entry.name.includes('.test.')
      ? [path]
      : [];
  });
}

const FORBIDDEN: { label: string; pattern: RegExp }[] = [
  { label: 'color: var(--ap-overlay0)', pattern: /(?<![-\w])color:\s*['"]?var\(--ap-overlay0\)/ },
  { label: 'color: var(--ap-bg3/bg4)', pattern: /(?<![-\w])color:\s*var\(--ap-bg[34]\)/ },
  {
    label: 'alpha-muted text colour',
    pattern: /(?<![-\w])color:\s*rgba\(var\(--ap-text[02]-rgb\),\s*0\.\d+\)/,
  },
];

describe('contrast tokens (#33)', () => {
  it('never uses surface/overlay tokens or alpha muting as text colour', () => {
    const offences: string[] = [];
    for (const file of styleFiles(SRC)) {
      const lines = readFileSync(file, 'utf8').split('\n');
      lines.forEach((line, i) => {
        for (const { label, pattern } of FORBIDDEN) {
          if (pattern.test(line)) {
            offences.push(`${file.slice(SRC.length + 1)}:${i + 1} ${label}: ${line.trim()}`);
          }
        }
      });
    }
    expect(offences, offences.join('\n')).toEqual([]);
  });
});
