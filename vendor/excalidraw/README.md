# Mirrored Excalidraw fork tarball (Path C, issue #28)

`atyrode-excalidraw-0.18.0-15.tgz` in this directory is a byte-exact mirror
of the published `@atyrode/excalidraw@0.18.0-15` tarball, the canvas engine
Alcove currently depends on. It exists so that exact build stays recoverable
from infrastructure Alcove controls, without depending on the personal
`@atyrode` npm scope (single external publisher, nothing published since
2025-05-14) or on the fork's GitHub repository staying up. Background,
patch inventory and the Path B destination (rebase onto current upstream):
[docs/EXCALIDRAW_FORK_AUDIT.md](../../docs/EXCALIDRAW_FORK_AUDIT.md),
sections 8-9. Decision: Guilhem, 2026-12-16 (Path C mirror first, Path B
later). This mirror changes no runtime behaviour: `src/frontend/package.json`
and `yarn.lock` still resolve the dependency from the registry exactly as
before.

## Provenance (pinned in scripts/excalidraw-fork-mirror.json)

| Fact | Value |
| --- | --- |
| Package | `@atyrode/excalidraw@0.18.0-15` |
| Published | 2025-05-14T23:08:00Z, by `atyrode` (sole npm maintainer) |
| Registry tarball | `https://registry.yarnpkg.com/@atyrode/excalidraw/-/excalidraw-0.18.0-15.tgz` |
| Fork source | `https://github.com/atyrode/excalidraw`, branch `pad.ws`, tip = npm `gitHead` `7001c92e1b0b0b22d4da462934b2366842b5f74a` |
| Upstream base | `0a534f1bc688ad6c71954fef51a69407613efdbc` (excalidraw/excalidraw master, 2025-05-14) |
| Size | 31,288,076 bytes (1,039 files, 47,116,677 bytes unpacked) |
| SHA-256 | `e323ccefccae53eec83e40b0a7155d2d45e6aad92ab8a7dd5b84dc4a8a74bd00` |
| SHA-512 integrity | `sha512-Fn1+oQHgPv1O9wSa6x6DO1zuAQzY59IyhUwgTEOsIzcbwYjpGaztW6XksfmQxvX79SkQrs21YwUVpCHkhgIh7w==` (the `yarn.lock` pin) |
| SHA-1 | `c330633ff8b60473aa30668b4b0c3196f6ad90f3` (the `yarn.lock` resolved-URL fragment) |
| Mirrored | 2026-12-16, checksums verified against `yarn.lock` at mirror time |
| Licence | MIT, `Copyright (c) 2020 Excalidraw`; full notice in [LICENSE](LICENSE) in this directory |

The tarball itself ships only `dist/*` + `package.json` + `README.md`, with
no `LICENSE` file (the upstream tarball has the same omission).
`package.json` declares MIT and the fork repository root `LICENSE` at the
pinned `gitHead` is the MIT text reproduced here, so redistribution of this
mirror (and of Alcove images/demo, which bundle the same code) retains the
copyright and permission notice as MIT requires.

## Why Git LFS, not plain git

31 MB in plain git would more than triple this repository's pack
(13.7 MiB at mirror time; largest tracked file 3.9 MB) and every clone,
CI checkout and Docker build context would pay for it forever. As an LFS
object the tarball lives in the repo host's LFS storage, the history only
carries a pointer whose `oid` is the SHA-256 above, and checkouts that do
not need the canvas tarball never download it. `.dockerignore` excludes
`vendor/` so image builds never see it either. Note for the public GitHub
mirror: pushing this branch there also pushes the LFS object (31 MB of
GitHub LFS storage, downloaded only by clones that run `git lfs pull`).

## Verify

```bash
node scripts/verify-excalidraw-mirror.mjs
```

Fails (exit 1) if the manifest, `yarn.lock`, the fork guard manifest, the
LFS pointer, the materialised tarball or the MIT notice drift apart. The
same check runs in CI through the existing vitest guard suite, where the
checkout holds only the pointer; the pointer `oid` pins the exact bytes.

## Recover the exact tarball

From this repo alone (no npm, no GitHub):

```bash
git lfs pull --include="vendor/excalidraw/atyrode-excalidraw-0.18.0-15.tgz"
node scripts/verify-excalidraw-mirror.mjs   # hashes the real file
```

If the LFS object itself were ever lost while the registry still serves
the package, re-create the mirror from the pinned URL (refuses to write
anything whose checksums differ from the manifest):

```bash
node scripts/verify-excalidraw-mirror.mjs --fetch
```

## Use it if the registry disappears

Point the dependency at the mirrored file instead of the registry, in
`src/frontend/package.json`:

```json
"resolutions": {
  "@atyrode/excalidraw": "file:../../vendor/excalidraw/atyrode-excalidraw-0.18.0-15.tgz"
}
```

then regenerate `yarn.lock` (`yarn install`) and record the change in
`scripts/excalidraw-fork-manifest.json` + the audit doc, as the fork guard
requires. That switch is a deliberate, separately validated step; it is
deliberately not done in the mirror lot, so installs keep behaving exactly
as before while the registry is healthy.

## Updating the mirror

Do not bump the mirrored version here. The next step is Path B (rebase the
fork patch set onto current upstream, publish under an Alcove scope with
CI + changelog), which replaces this mirror with a maintained fork; see
the audit doc section 9. Any change to the files in this directory must
keep `node scripts/verify-excalidraw-mirror.mjs` green and update
`scripts/excalidraw-fork-mirror.json` in the same PR.
