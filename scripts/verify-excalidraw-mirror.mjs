// Verify the Path C mirror of the @atyrode/excalidraw fork (issue #28).
//
// The canvas engine comes from a personal npm scope with a single external
// publisher and nothing published since 2025-05-14 (audit section 8). Path C
// mirrors the exact published tarball into this repo as a Git LFS object
// (vendor/excalidraw/), so the exact build Alcove depends on stays
// recoverable from infrastructure Alcove controls even if the npm scope or
// the fork's GitHub repo disappears. This script is the drift guard for that
// mirror: it fails if the pinned checksums, the yarn.lock provenance, the
// LFS pointer, the real tarball (when pulled) or the MIT notice disagree.
//
// Usage:
//   node scripts/verify-excalidraw-mirror.mjs           # verify (exit 1 on drift)
//   node scripts/verify-excalidraw-mirror.mjs --fetch   # re-download the exact
//                                                       # tarball from the pinned
//                                                       # registry URL, verify its
//                                                       # checksums, then write it
//                                                       # to the vendor path
//   node scripts/verify-excalidraw-mirror.mjs --root <path>
//
// Normal recovery does not need --fetch: `git lfs pull` materialises the
// mirrored object from the repo's own LFS storage. --fetch exists to
// re-create the mirror from the registry while it is still available, and
// it refuses to write anything whose checksums differ from the manifest.
//
// Wired into CI through the existing vitest suite
// (src/frontend/src/lib/excalidrawForkGuard.test.ts), where the checkout has
// no LFS objects: there the pointer file is checked against the manifest,
// which pins the SHA-256 of the object CI would pull. No workflow change,
// no network, no runtime behaviour change.

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PKG = '@atyrode/excalidraw';
const LFS_POINTER_HEADER = 'version https://git-lfs.github.com/spec/v1';

export function parseLfsPointer(text) {
  if (!text || !text.startsWith(LFS_POINTER_HEADER)) return null;
  const oid = (text.match(/^oid sha256:([0-9a-f]{64})$/m) || [])[1] || null;
  const size = (text.match(/^size (\d+)$/m) || [])[1] || null;
  if (!oid || size === null) return null;
  return { oid, size: Number(size) };
}

function hashBuffer(buf) {
  return {
    size: buf.length,
    sha256: crypto.createHash('sha256').update(buf).digest('hex'),
    sha512Integrity:
      'sha512-' + crypto.createHash('sha512').update(buf).digest('base64'),
    sha1: crypto.createHash('sha1').update(buf).digest('hex'),
  };
}

// Pure check over collected state, so the vitest suite can prove each drift
// class fails on mutated in-memory copies. `tarball` is the hash set of the
// real file when it is materialised, `pointerText` when only the LFS
// pointer is present (CI checkout); exactly one of them must be set.
export function checkMirror(state) {
  const errors = [];
  const m = state.manifest;
  const eq = (label, actual, expected) => {
    if (actual !== expected) {
      errors.push(
        `${label}: expected ${JSON.stringify(expected)}, found ${JSON.stringify(actual)}`,
      );
    }
  };

  eq('mirrored package', m.package, PKG);
  eq('mirrored version vs yarn.lock', m.version, state.lockVersion);
  eq('mirrored version vs fork manifest', m.version, state.forkManifestVersion);
  eq('pinned registry URL vs yarn.lock resolved', m.source.lockResolved, state.lockResolved);
  eq('pinned sha512 integrity vs yarn.lock', m.mirror.sha512Integrity, state.lockIntegrity);
  eq('pinned sha512 integrity vs fork manifest', m.mirror.sha512Integrity, state.forkManifestIntegrity);
  if (!/^[0-9a-f]{64}$/.test(m.mirror.sha256)) {
    errors.push(`pinned sha256 is not a SHA-256 hex digest: ${m.mirror.sha256}`);
  }
  if (!/^[0-9a-f]{40}$/.test(m.source.gitHead)) {
    errors.push(`pinned gitHead is not a commit SHA: ${m.source.gitHead}`);
  }
  // The yarn.lock resolved URL fragment is the tarball SHA-1; the manifest
  // must agree with it, tying the mirror to the lockfile pin.
  eq('pinned sha1 vs yarn.lock resolved fragment', m.mirror.sha1, (state.lockResolved || '').split('#')[1] || null);

  if (state.pointerText != null && state.tarball != null) {
    errors.push('mirror state is both an LFS pointer and a real tarball');
  } else if (state.pointerText != null) {
    const pointer = parseLfsPointer(state.pointerText);
    if (!pointer) {
      errors.push(`${m.mirror.path} looks like an LFS pointer but does not parse`);
    } else {
      // The LFS oid is the SHA-256 of the object: the pointer alone pins
      // the exact bytes, which is what CI (no LFS pull) verifies.
      eq('LFS pointer oid vs pinned sha256', pointer.oid, m.mirror.sha256);
      eq('LFS pointer size vs pinned size', pointer.size, m.mirror.sizeBytes);
    }
  } else if (state.tarball != null) {
    eq('tarball size', state.tarball.size, m.mirror.sizeBytes);
    eq('tarball sha256', state.tarball.sha256, m.mirror.sha256);
    eq('tarball sha512 integrity', state.tarball.sha512Integrity, m.mirror.sha512Integrity);
    eq('tarball sha1', state.tarball.sha1, m.mirror.sha1);
  } else {
    errors.push(
      `${m.mirror.path} is missing: the Path C mirror is gone, restore it ` +
        'with `git lfs pull` or `node scripts/verify-excalidraw-mirror.mjs --fetch`',
    );
  }

  if (!state.gitattributesText.includes('vendor/excalidraw/*.tgz filter=lfs')) {
    errors.push(
      '.gitattributes lost the vendor/excalidraw/*.tgz LFS rule: the 31 MB ' +
        'tarball would enter plain git history on the next commit',
    );
  }

  // The tarball ships no LICENSE file; Alcove carries the MIT notice itself.
  const notice = state.licenseText || '';
  for (const required of [
    'MIT License',
    m.license.copyright,
    'The above copyright notice and this permission notice shall be included in all',
  ]) {
    if (!notice.includes(required)) {
      errors.push(`${m.license.noticePath} is missing required MIT notice text: ${JSON.stringify(required)}`);
    }
  }
  eq('mirrored licence', m.license.spdx, 'MIT');

  return errors;
}

export function collectMirrorState(root) {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(root, 'scripts/excalidraw-fork-mirror.json'), 'utf8'),
  );
  const forkManifest = JSON.parse(
    fs.readFileSync(path.join(root, 'scripts/excalidraw-fork-manifest.json'), 'utf8'),
  );
  const lock = fs.readFileSync(path.join(root, 'src/frontend/yarn.lock'), 'utf8');
  const lockBlock = lock.match(
    new RegExp(`^"${PKG}@[^"]*":\\n((?:  .*\\n|    .*\\n)+)`, 'm'),
  );
  const block = lockBlock ? lockBlock[1] : '';

  const mirrorFile = path.join(root, manifest.mirror.path);
  let pointerText = null;
  let tarball = null;
  if (fs.existsSync(mirrorFile)) {
    const buf = fs.readFileSync(mirrorFile);
    // An LFS pointer is a few hundred bytes of text; the real tarball is
    // pinned at tens of MB. Only treat small text as a pointer candidate.
    if (buf.length < 1024 && buf.toString('utf8').startsWith(LFS_POINTER_HEADER)) {
      pointerText = buf.toString('utf8');
    } else {
      tarball = hashBuffer(buf);
    }
  }

  const licenseFile = path.join(root, manifest.license.noticePath);
  const gitattributesFile = path.join(root, '.gitattributes');
  return {
    manifest,
    lockVersion: (block.match(/^  version "([^"]+)"/m) || [])[1] || null,
    lockResolved: (block.match(/^  resolved "([^"]+)"/m) || [])[1] || null,
    lockIntegrity: (block.match(/^  integrity (\S+)/m) || [])[1] || null,
    forkManifestVersion: forkManifest.lockVersion,
    forkManifestIntegrity: forkManifest.lockIntegrity,
    pointerText,
    tarball,
    licenseText: fs.existsSync(licenseFile) ? fs.readFileSync(licenseFile, 'utf8') : null,
    gitattributesText: fs.existsSync(gitattributesFile)
      ? fs.readFileSync(gitattributesFile, 'utf8')
      : '',
  };
}

async function fetchMirror(root) {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(root, 'scripts/excalidraw-fork-mirror.json'), 'utf8'),
  );
  const url = manifest.source.tarballUrl;
  const res = await fetch(url);
  if (!res.ok) throw new Error(`GET ${url} -> HTTP ${res.status}`);
  const buf = Buffer.from(await res.arrayBuffer());
  const hashes = hashBuffer(buf);
  const errors = checkMirror({
    ...collectMirrorState(root),
    pointerText: null,
    tarball: hashes,
  });
  if (errors.length) {
    throw new Error(
      'downloaded tarball does not match the pinned mirror, refusing to write it:\n' +
        errors.map((e) => `  - ${e}`).join('\n'),
    );
  }
  const dest = path.join(root, manifest.mirror.path);
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  const tmp = `${dest}.tmp`;
  fs.writeFileSync(tmp, buf);
  fs.renameSync(tmp, dest);
  console.log(
    `Mirrored ${manifest.package}@${manifest.version} -> ${manifest.mirror.path} ` +
      `(${hashes.size} bytes, sha256 ${hashes.sha256})`,
  );
}

async function main() {
  const args = process.argv.slice(2);
  const rootArg = args.indexOf('--root');
  const root = rootArg >= 0
    ? path.resolve(args[rootArg + 1])
    : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
  if (args.includes('--fetch')) {
    await fetchMirror(root);
    return;
  }
  const state = collectMirrorState(root);
  const errors = checkMirror(state);
  if (errors.length) {
    console.error(`Excalidraw mirror check FAILED (${errors.length} drift(s)):`);
    for (const e of errors) console.error(`  - ${e}`);
    console.error('See docs/EXCALIDRAW_FORK_AUDIT.md section 9 and vendor/excalidraw/README.md.');
    process.exit(1);
  }
  const m = state.manifest;
  const form = state.tarball ? 'tarball materialised, hashes verified' : 'LFS pointer verified';
  console.log(
    `Excalidraw mirror OK: ${m.package}@${m.version} at ${m.mirror.path} ` +
      `(${m.mirror.sizeBytes} bytes, sha256 ${m.mirror.sha256.slice(0, 12)}..., ${form}).`,
  );
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((e) => {
    console.error(e.message);
    process.exit(1);
  });
}
