import { readFileSync, writeFileSync } from 'node:fs';

const groups = JSON.parse(readFileSync(new URL('../src/ui/shortcutReference.json', import.meta.url), 'utf8'));
const target = new URL('../../../docs/keyboard-shortcuts.md', import.meta.url);

function chord(keys, modifier) {
  return keys.map(key => key === 'Mod' ? modifier : key.replace('\\', '&#92;')).join('+');
}

const lines = [
  '# Keyboard shortcuts',
  '',
  'Open **Keyboard shortcuts** from the command palette, or press Cmd+/ on macOS',
  'and Ctrl+/ on Windows and Linux. Browser-level shortcuts may take priority',
  'in some browser configurations. Canvas and document editors also expose',
  'their own controls in the editor UI.',
  '',
];
for (const group of groups) {
  lines.push('## ' + group.title, '', '| Action | macOS | Windows and Linux |',
    '| --- | --- | --- |');
  for (const { action, keys } of group.shortcuts) {
    lines.push(`| ${action} | ${chord(keys, 'Cmd')} | ${chord(keys, 'Ctrl')} |`);
  }
  lines.push('');
}
lines.push('<!-- Regenerate from src/frontend with node scripts/generate-shortcuts.mjs. -->', '');

const content = lines.join('\n');
if (process.argv.includes('--check')) {
  if (readFileSync(target, 'utf8') !== content) {
    console.error('Keyboard shortcut documentation is out of date. Regenerate it from src/frontend.');
    process.exitCode = 1;
  }
} else {
  writeFileSync(target, content);
}
