import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  checkAgainstManifest,
  collectInventory,
  extractJsxProps,
} from '../../../../scripts/check-excalidraw-fork.mjs';
import manifest from '../../../../scripts/excalidraw-fork-manifest.json';
import {
  checkMirror,
  collectMirrorState,
  parseLfsPointer,
} from '../../../../scripts/verify-excalidraw-mirror.mjs';
import mirrorManifest from '../../../../scripts/excalidraw-fork-mirror.json';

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
    expect(inventory.importStatements).toBe(51); // AccountDialog left the fork Dialog for primitives
    expect(inventory.imports['@atyrode/excalidraw']!.runtime).toContain('Excalidraw');
    // Fork-internal chrome primitives: the suspected upstream blockers.
    // (Dialog left this list when AccountDialog moved to the primitives
    // Dialog so it can open outside the canvas.)
    for (const s of ['Stack', 'Button', 'Section', 'Tooltip', 'getTooltipDiv']) {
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

/**
 * Path C mirror guard (issue #28, audit sections 8-9).
 *
 * The exact published fork tarball is mirrored in vendor/excalidraw/ as a
 * Git LFS object, so the build Alcove depends on survives the personal npm
 * scope or the fork GitHub repo disappearing. This suite runs the same
 * check as `node scripts/verify-excalidraw-mirror.mjs` against the real
 * tree: in CI the checkout holds only the LFS pointer, whose oid is the
 * SHA-256 of the mirrored object; locally with the object pulled, the real
 * tarball hashes are verified instead. Negative controls prove checksum,
 * pointer, licence and lockfile drift all fail, on in-memory copies only.
 */
describe('excalidraw fork mirror, Path C (#28)', () => {
  const state = collectMirrorState(ROOT);

  it('matches the pinned mirror manifest on the real tree', () => {
    expect(checkMirror(state)).toEqual([]);
  });

  it('pins the exact mirrored tarball and provenance', () => {
    expect(mirrorManifest.version).toBe('0.18.0-15');
    expect(mirrorManifest.mirror.path).toBe(
      'vendor/excalidraw/atyrode-excalidraw-0.18.0-15.tgz',
    );
    expect(mirrorManifest.mirror.sizeBytes).toBe(31288076);
    expect(mirrorManifest.mirror.sha256).toBe(
      'e323ccefccae53eec83e40b0a7155d2d45e6aad92ab8a7dd5b84dc4a8a74bd00',
    );
    expect(mirrorManifest.mirror.sha512Integrity).toBe(inventory.lockIntegrity);
    expect(mirrorManifest.source.gitHead).toBe(
      '7001c92e1b0b0b22d4da462934b2366842b5f74a',
    );
    expect(mirrorManifest.license.spdx).toBe('MIT');
    // Exactly one form is present: pointer (CI) or materialised tarball.
    expect(state.pointerText === null).not.toBe(state.tarball === null);
  });

  it('parses LFS pointers and rejects non-pointers', () => {
    const pointer = [
      'version https://git-lfs.github.com/spec/v1',
      `oid sha256:${mirrorManifest.mirror.sha256}`,
      `size ${mirrorManifest.mirror.sizeBytes}`,
      '',
    ].join('\n');
    expect(parseLfsPointer(pointer)).toEqual({
      oid: mirrorManifest.mirror.sha256,
      size: mirrorManifest.mirror.sizeBytes,
    });
    expect(parseLfsPointer('not a pointer')).toBeNull();
  });

  // Negative controls: each simulated drift must fail the mirror check.
  it.each([
    ['pinned sha256 drift', (st: typeof state) => { st.manifest.mirror.sha256 = '0'.repeat(64); }],
    ['pinned size drift', (st: typeof state) => { st.manifest.mirror.sizeBytes += 1; }],
    ['lockfile integrity drift', (st: typeof state) => { st.lockIntegrity = 'sha512-tampered'; }],
    ['lockfile version drift', (st: typeof state) => { st.lockVersion = '0.18.0-16'; }],
    ['mirror file missing', (st: typeof state) => { st.pointerText = null; st.tarball = null; }],
    ['LFS pointer oid drift', (st: typeof state) => {
      st.tarball = null;
      st.pointerText = [
        'version https://git-lfs.github.com/spec/v1',
        `oid sha256:${'0'.repeat(64)}`,
        `size ${mirrorManifest.mirror.sizeBytes}`,
        '',
      ].join('\n');
    }],
    ['tarball hash drift', (st: typeof state) => {
      st.pointerText = null;
      st.tarball = {
        size: mirrorManifest.mirror.sizeBytes,
        sha256: '0'.repeat(64),
        sha512Integrity: mirrorManifest.mirror.sha512Integrity,
        sha1: mirrorManifest.mirror.sha1,
      };
    }],
    ['MIT notice stripped', (st: typeof state) => { st.licenseText = 'MIT'; }],
    ['LFS gitattributes rule removed', (st: typeof state) => { st.gitattributesText = ''; }],
  ])('fails on %s', (_label, mutate) => {
    const st = clone(state);
    mutate(st);
    expect(checkMirror(st).length).toBeGreaterThan(0);
  });
});
