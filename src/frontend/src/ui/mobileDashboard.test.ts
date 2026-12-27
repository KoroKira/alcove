import { expect, it } from 'vitest';
import { compile } from 'sass';

function mobile(name: string) {
  return compile(`src/ui/${name}.scss`).css.split('@media (max-width: 768px)').slice(1).join('');
}

it('reserves a full row for folder names and wraps tags', () => {
  const css = mobile('PadSidebar');
  expect(css).toMatch(/__folder-toggle\s*\{[^}]*flex-basis: 100%/);
  expect(css).toMatch(/__tags\s*\{[^}]*flex-wrap: wrap/);
});

it('reserves the zoom toolbar height above themes and enlarges pins', () => {
  const css = mobile('GraphView');
  expect(css).toMatch(/\.graph-themes\s*\{[^}]*top: 64px/);
  expect(css).toMatch(/__pin\s*\{[^}]*min-width: 40px/);
});

it('stacks the endpoint and permits wrapping long URLs', () => {
  const css = mobile('McpConnections');
  expect(css).toMatch(/__endpoint\s*\{[^}]*flex-direction: column/);
  expect(css).toContain('overflow-wrap: anywhere');
});
