import { describe, expect, it } from 'vitest';
import { GLOBAL_SHORTCUTS, SHORTCUTS, SHORTCUT_GROUPS } from './shortcuts';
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

  it('has an i18n description for every shortcut and group', () => {
    const tree = (fr as unknown as Record<string, Record<string, string>>).shortcuts ?? {};
    for (const s of SHORTCUTS) {
      const key = s.descKey.replace('shortcuts.', '');
      expect(tree[key], s.descKey).toBeTruthy();
    }
    for (const g of SHORTCUT_GROUPS) expect(tree[`group_${g}`]).toBeTruthy();
  });
});
