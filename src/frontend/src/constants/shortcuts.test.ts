import { describe, expect, it } from 'vitest';
import { GLOBAL_SHORTCUTS, SHORTCUTS, SHORTCUT_GROUPS, displayShortcutKey } from './shortcuts';
import fr from '../i18n/locales/fr.json';

describe('shortcut registry', () => {
  it('has unique ids and known groups', () => {
    expect(new Set(SHORTCUTS.map(s => s.id)).size).toBe(SHORTCUTS.length);
    for (const s of SHORTCUTS) expect(SHORTCUT_GROUPS).toContain(s.group);
  });

  it('has unique global bindings (key + shift)', () => {
    const seen = GLOBAL_SHORTCUTS.map(s => `${s.shift ? 'shift+' : ''}${s.key}`);
    expect(new Set(seen).size).toBe(seen.length);
  });

  it('documents every global binding in the overlay registry', () => {
    // GLOBAL_SHORTCUTS is derived from SHORTCUTS, so this locks the
    // invariant that no binding exists outside the reference.
    for (const s of GLOBAL_SHORTCUTS) expect(SHORTCUTS).toContain(s);
    expect(GLOBAL_SHORTCUTS.length).toBeGreaterThanOrEqual(14);
  });

  it('documents the contextual kanban card-editor keys without binding them globally', () => {
    const kanban = SHORTCUTS.filter(s => s.group === 'kanban');
    expect(kanban.map(s => s.keys.join('+'))).toEqual(['Esc', 'Tab', '⇧+Tab']);
    for (const s of kanban) expect(s.handler).toBeUndefined();
  });

  it('binds Cmd+Shift+D to the blank drawing page', () => {
    const def = GLOBAL_SHORTCUTS.find(s => s.id === 'new-drawing');
    expect(def?.handler).toBe('onNewDrawing');
    expect(def?.key).toBe('D');
    expect(def?.shift).toBe(true);
  });

  it('shows the modifier as ⌘ on Apple platforms and Ctrl elsewhere', () => {
    expect(displayShortcutKey('⌘', 'MacIntel')).toBe('⌘');
    expect(displayShortcutKey('⌘', 'iPhone')).toBe('⌘');
    expect(displayShortcutKey('⌘', 'Win32')).toBe('Ctrl');
    expect(displayShortcutKey('⌘', 'Linux x86_64')).toBe('Ctrl');
    expect(displayShortcutKey('Tab', 'Win32')).toBe('Tab');
  });

  it('has an i18n description for every shortcut and group', () => {
    const tree = (fr as unknown as Record<string, Record<string, string>>).shortcuts ?? {};
    for (const s of SHORTCUTS) {
      const key = s.descKey.replace('shortcuts.', '');
      expect(tree[key], s.descKey).toBeTruthy();
    }
    for (const g of SHORTCUT_GROUPS) expect(tree[`group_${g}`]).toBeTruthy();
  });
});
