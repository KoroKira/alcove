import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  checkAgainstManifest,
  collectInventory,
  extractJsxProps,
} from '../../../../scripts/check-excalidraw-fork.mjs';
import manifest from '../../../../scripts/excalidraw-fork-manifest.json';

/**
 * Excalidraw fork guard (issue #28).
 *
 * Alcove's canvas engine is the personal-scope fork @atyrode/excalidraw
 * with no in-repo patch set: the divergence from upstream lives entirely
 * in the published tarball (docs/EXCALIDRAW_FORK_AUDIT.md). This suite is
 * the automated half of the audit: it runs the same check as
 * `node scripts/check-excalidraw-fork.mjs` against the real tree, so any
 * version/provenance drift or new fork-API usage fails CI (existing
 * `yarn test` job, no dedicated workflow) until it is recorded in
 * scripts/excalidraw-fork-manifest.json + the audit doc. The negative
 * controls below prove the guard actually bites, on mutated in-memory
 * copies only — the tree is never touched.
 */

const ROOT = join(__dirname, '..', '..', '..', '..');
const inventory = collectInventory(ROOT);
const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

describe('excalidraw fork guard (#28)', () => {
  it('matches the recorded manifest on the real tree', () => {
    expect(checkAgainstManifest(inventory, manifest)).toEqual([]);
  });

  it('pins the exact fork provenance', () => {
    expect(inventory.declaredRange).toBe('^0.18.0-15');
    expect(inventory.lockVersion).toBe('0.18.0-15');
    expect(inventory.lockResolved).toContain('registry.yarnpkg.com/@atyrode/excalidraw/');
    expect(inventory.lockIntegrity).toMatch(/^sha512-/);
    expect(inventory.upstreamDirectDep).toBeNull();
    expect(Object.keys(inventory.transitiveDeps)).toHaveLength(31);
    expect(inventory.patchMechanism).toEqual({
      patchDirs: [],
      patchPackage: false,
      patchedDependencies: false,
    });
  });

  it('records the full API surface Alcove uses', () => {
    expect(inventory.filesReferencing).toHaveLength(26);
    expect(inventory.importStatements).toBe(52);
    expect(inventory.imports['@atyrode/excalidraw']!.runtime).toContain('Excalidraw');
    // Fork-internal chrome primitives: the suspected upstream blockers.
    for (const s of ['Dialog', 'Stack', 'Button', 'Section', 'Tooltip', 'getTooltipDiv']) {
      expect(inventory.imports['@atyrode/excalidraw']!.runtime).toContain(s);
    }
    const props = new Set(Object.values(inventory.excalidrawProps).flat());
    expect(props).toEqual(new Set(manifest.allowedExcalidrawProps));
    expect(inventory.padTouchpoints).toEqual(manifest.padTouchpoints);
  });

  it('extractJsxProps ignores generics and nested UIOptions', () => {
    const src = [
      'const api = useRef<ExcalidrawImperativeAPI | null>(null);',
      '<Excalidraw theme="dark" initialData={d} UIOptions={{ hiddenElements: { toolbar: true } }} viewModeEnabled />',
    ].join('\n');
    expect(extractJsxProps(src, 'Excalidraw').sort()).toEqual([
      'UIOptions',
      'initialData',
      'theme',
      'viewModeEnabled',
    ]);
  });

  // Negative controls: each simulated drift must fail the guard.
  it.each([
    ['version drift', (inv: typeof inventory) => { inv.lockVersion = '0.18.0-16'; }],
    ['declared range drift', (inv: typeof inventory) => { inv.declaredRange = '^0.19.0'; }],
    ['integrity drift', (inv: typeof inventory) => { inv.lockIntegrity = 'sha512-tampered'; }],
    ['registry drift', (inv: typeof inventory) => { inv.lockResolved = 'https://example.invalid/x.tgz'; }],
    ['transitive dep drift', (inv: typeof inventory) => { inv.transitiveDeps.nanoid = '3.3.8'; }],
    ['resolution drift', (inv: typeof inventory) => { inv.resolutions['@atyrode/excalidraw/**/picomatch'] = '^4.0.0'; }],
    ['upstream dep appears', (inv: typeof inventory) => { inv.upstreamDirectDep = '^0.18.0'; }],
    ['patch mechanism appears', (inv: typeof inventory) => { inv.patchMechanism.patchDirs = ['patches']; }],
    ['new runtime symbol', (inv: typeof inventory) => { inv.imports['@atyrode/excalidraw']!.runtime.push('NewForkOnlyThing'); }],
    ['new type symbol', (inv: typeof inventory) => { inv.imports['@atyrode/excalidraw/types']!.type.push('NewForkType'); }],
    ['new subpath', (inv: typeof inventory) => {
      inv.imports['@atyrode/excalidraw/secret'] = { runtime: ['x'], type: [], files: ['src/x.ts'] };
    }],
    ['new <Excalidraw> prop', (inv: typeof inventory) => {
      inv.excalidrawProps['src/frontend/src/ui/CanvasView.tsx']!.push('forkOnlyProp');
    }],
    ['new appState.pad touchpoint', (inv: typeof inventory) => { inv.padTouchpoints.push('src/frontend/src/App.tsx'); }],
    ['CSS override growth', (inv: typeof inventory) => { inv.cssOverrides.importantCount += 1; }],
  ])('fails on %s', (_label, mutate) => {
    const inv = clone(inventory);
    mutate(inv);
    expect(checkAgainstManifest(inv, manifest).length).toBeGreaterThan(0);
  });
});
