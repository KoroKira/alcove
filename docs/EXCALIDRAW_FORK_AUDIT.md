# Excalidraw fork audit

Status: audit only, no code change. Written 2026-12-15 against `main` at
`48fe0f9`. Tracks issue #28 ("Audit the Excalidraw fork (@atyrode) and plan
upstream path"). Related: #34 (lazy-loading study), not treated here.

Method and limits: this audit is based **only on what is in this repository**
(`package.json`, `yarn.lock`, source imports, CSS, docs). The fork's own
source repository, its commit history, and the current upstream
`@excalidraw/excalidraw` release were **not** inspected, so the patch
inventory below is an inventory of the *surface Alcove depends on*, not a
diff of the fork against upstream. Anything not verifiable from the repo is
marked **unknown** rather than asserted.

## 1. What is actually depended on

| Fact | Source |
| --- | --- |
| Dependency is `@atyrode/excalidraw` at `^0.18.0-15` — a personal-scope fork, not `@excalidraw/excalidraw` | `src/frontend/package.json` |
| Lockfile resolves exactly `0.18.0-15` from `registry.yarnpkg.com`, with an integrity hash | `src/frontend/yarn.lock` |
| No local patch mechanism: no `patches/` directory (root or frontend), no `patch-package`, no `patchedDependencies` | repo tree, `package.json` |
| The `-15` suffix is a pre-release-style build number; which upstream commit it is based on is **unknown** from this repo | version string only |
| 26 files under `src/frontend/src` + `index.tsx` reference the package; 44 single-line imports, 38 of them `import type` | `grep -rl` / `grep -rh "^import"` |

So there is no in-repo patch set to inventory: every fork modification lives
inside the published `@atyrode/excalidraw@0.18.0-15` tarball, outside this
repo's history. That is the core finding of this audit — the divergence from
upstream is currently **unauditable from Alcove's own repository**.

### Transitive pins already needed

`resolutions` in `src/frontend/package.json` already carries fork-specific
overrides, which is concrete evidence of the maintenance cost:

- `@atyrode/excalidraw/**/picomatch` → `^2.3.2`
- `@atyrode/excalidraw/@excalidraw/mermaid-to-excalidraw` → `1.1.3`
  (the fork itself asks for `1.1.2` in `yarn.lock`)
- its `mermaid` → `10.9.8`, while the app itself depends on
  `mermaid ^11.16.1` — two major versions of mermaid ship in the bundle
- generic pins that also affect the fork's tree: `nanoid ^5.1.16`
  (fork asks `3.3.3`), `sass ^1.106.1` (fork asks `1.51.0`),
  `dompurify ^3.5.1`, `katex ^0.19.0`, `uuid ^14.0.1`, `undici ^8.10.2`, …

The fork's own dependency list in `yarn.lock` (30 entries) includes old
pins such as `nanoid 3.3.3`, `sass 1.51.0`, `clsx 1.1.1`,
`@radix-ui/react-popover 1.1.6`, `jotai 2.11.0`. Whether any of these carry
known CVEs is **unknown** from the repo alone; the `resolutions` block shows
somebody already had to force-upgrade several of them.

## 2. How it is loaded

- **Eager, in the initial bundle.** `src/frontend/src/App.tsx` statically
  imports `{ Excalidraw, MainMenu }`, and `src/frontend/index.tsx` statically
  imports `@atyrode/excalidraw/index.css`. Unlike the document/kanban/gantt
  pads (all `lazy()` in `App.tsx`), the canvas is not code-split at the
  component level.
- Vite does split it into its own chunk: `manualChunks` in
  `src/frontend/vite.config.mts` returns an `excalidraw` chunk for any
  `@atyrode/excalidraw` module, so it caches independently — but it is still
  module-preloaded on first visit, and the PWA precache
  (`globPatterns: **/*.{css,html,ico,js,png,svg,woff2}`) includes it.
- Two dynamic imports exist (`exportToBlob` in `App.tsx` and
  `src/lib/thumbnailSnapshot.ts`), but they resolve to the already-loaded
  chunk; they do not defer anything.
- **Bundle size: not re-measured in this audit.** The worktree has no
  `node_modules` and no `dist`, and a full build was out of scope. Issue #34
  states "~4 MB" for Excalidraw and an initial JS of 303 KB after earlier
  splitting; treat those as the issue's figures, not re-verified here.
  `vite.config.mts` comments put mermaid at ~5.5 MiB and monaco at ~3.3 MB
  for scale.

This is exactly the surface issue #34 studies; nothing here pre-empts it,
except one note: any lazy-loading work and any upstream migration touch the
same import sites, so doing them in the wrong order means doing the import
surgery twice.

## 3. Alcove-side customisation surface

Everything below is Alcove code that assumes fork behaviour. This is the
real "patch inventory" available from this repo: if upstream does not offer
the same surface, each line is work.

### Runtime imports beyond the component itself

Only 6 of the 44 single-line imports are runtime imports, plus one
multi-line one:

| Import | File | Note |
| --- | --- | --- |
| `Excalidraw`, `MainMenu` | `src/App.tsx` | core component |
| `Dialog` | `src/ui/AccountDialog.tsx`, `src/ui/AuthDialog.tsx` | internal UI primitive |
| `Stack`, `Button`, `Section`, `Tooltip` | `src/ui/Tabs.tsx` | internal UI primitives |
| `Tooltip`, `updateTooltipPosition`, `getTooltipDiv` | `src/pad/editors/Editor.tsx` | internal tooltip helpers |
| `viewportCoordsToSceneCoords`, `getSceneVersion`, `reconcileElements`, `restoreElements` | `src/lib/collab/Collab.tsx` | collab reconciliation |
| `@atyrode/excalidraw/index.css` | `index.tsx` | stylesheet entry point |

Whether upstream exports `Dialog`/`Stack`/`Button`/`Section`/`Tooltip` and
the tooltip helpers from its package root is **unknown** from this repo, but
these read as fork-exposed internals rather than a public API: Alcove's own
dialogs and tabs are built out of Excalidraw's chrome. This is the single
most likely hard blocker for a drop-in upstream swap, and the first thing to
check against upstream's export map.

### Type imports

38 type-only imports, all from two subpaths: `@atyrode/excalidraw/types`
(`ExcalidrawImperativeAPI`, `AppState`, `BinaryFiles`, `SocketId`,
`Collaborator`) and `@atyrode/excalidraw/element/types` (`ExcalidrawElement`,
`ExcalidrawEmbeddableElement`, `NonDeleted`, `OrderedExcalidrawElement`).
A package rename touches all 26 files mechanically; whether upstream
publishes the same subpaths is **unknown** from here.

### Non-standard scene state: `appState.pad`

`src/lib/canvas.ts` (`normalizeCanvasData`) reads and writes
`appState.pad.userSettings`, merging `DEFAULT_SETTINGS` into every loaded
scene, and the type comes from the fork's `AppState` (`Partial<AppState['pad']>`).
A `pad` field on `AppState` is a pad.ws-era extension, not something this
repo can prove upstream has. It is persisted inside saved scenes, so it is
also a data-format coupling (see §5).

The same function normalises `searchMatches` to `null` unless it is
`{ matches: [...] }`, with a comment recording that a legacy/array value
crashes the renderer (`searchMatches.matches.forEach`). `audits/alcove-ui-audit-2026-10-22.md`
documents the production crash behind this. Any replacement engine must keep
accepting every historical scene shape this normaliser currently absorbs;
`src/lib/canvas.test.ts` covers the `searchMatches` cases.

### Embeddables are the product

Alcove's pads *are* Excalidraw embeddable/iframe elements:
`src/lib/elementFactory.ts` (237 lines) constructs `type: "embeddable"`
elements with `link` values like `!markdown` / `!terminal-local` and
`customData`, plus `type: "iframe"` elements; `App.tsx` passes
`validateEmbeddable={true}` and a custom `renderEmbeddable`
(`src/CustomEmbeddableRenderer.tsx`). Collab (`src/lib/collab/Collab.tsx`)
depends on `reconcileElements`/`restoreElements`/`getSceneVersion`
semantics. These behaviours — embeddable validation, custom rendering,
reconciliation — must be re-verified element-by-element on any other build;
they are where a silent behavioural difference would corrupt user scenes
rather than merely break the build.

### CSS overrides

`src/frontend/src/css/_excalidraw-overrides.scss` (135 lines, imported third
in `index.scss`) re-skins the fork's chrome:

- 42 CSS custom-property assignments mapping Excalidraw variables onto
  Alcove's `--ap-*` tokens (45 `--ap-*` references), including 18 lines
  touching `--color-*` variables (`--color-primary`, `--color-surface-*`,
  `--color-on-surface*`, `--color-success/danger/warning`, …);
- 61 `!important` declarations, deliberately: the file's own comment
  explains that `.excalidraw.theme--dark` (specificity 0-2-0) would
  otherwise clobber the tokens and re-apply `--theme-filter`
  (`invert(93%) hue-rotate(180deg)`) to the canvas. Alcove keeps
  `appState.theme` at `"light"` and drives the palette itself;
- structural overrides of internal class names: `.dropdown-menu-group-title`,
  `.Modal__content/__background`, `&__embeddable-container/__inner`,
  `&__embeddable__outer`, `&__embeddable-hint` (hidden),
  `.default-sidebar-trigger`/`.sidebar-trigger` (hidden),
  `.App-menu_top__left`, `.layer-ui__wrapper__footer-left`.

Every one of these selectors and variable names is an undocumented internal
of the fork build. An upstream bump can rename any of them without a
breaking-change note that Alcove would ever see, and the failure mode is
visual (wrong palette, inverted canvas, covered hamburger), not a build
error — i.e. it needs screenshot-level regression checks, not just CI.

## 4. Risks

**Security / supply chain.** The canvas engine — the largest, most
input-exposed part of the app (it parses user scenes, embeddable links,
collab payloads) — comes from a personal npm scope (`@atyrode`) at a
pre-release-style version, with no source, changelog, or provenance in this
repo. The lockfile integrity hash pins the tarball, which protects against
silent replacement, but nothing here records who can publish to that scope,
how the tarball was built, or how fast a CVE in it (or in its 30 pinned
transitive deps) would be patched. The `resolutions` block shows the
mitigation so far has been manual force-pinning from the Alcove side.
Update lag versus upstream is **unknown** and unknowable from this repo:
`0.18.0-15` suggests a 0.18.0 base, but neither its date nor its distance
from current upstream is recorded anywhere in the tree.

**Maintenance.** One person (whoever controls `@atyrode`) is the release
pipeline for Alcove's core surface. React is pinned at exactly `19.0.0` in
`package.json` — whether the fork constrains that is **unknown**, but it is
the kind of pin a fork imposes. The dual-mermaid situation (10.9.8 for the
fork, ^11.16.1 for the app) is a standing bundle-size and audit-noise cost.

**Licence.** Alcove itself is MIT (`LICENSE`, pad.ws + Guilhem). Excalidraw
upstream is credited in `README.md`. The fork tarball's own licence file is
**not in this repo** and could not be checked; if the fork is a modified
Excalidraw, its licence terms and attribution travel with the tarball, and
redistributing Alcove (self-host images, public demo) redistributes it.
Verifying the tarball's `LICENSE`/`package.json` is a five-minute check that
should happen before any public launch, and its result should be recorded
here.

## 5. Data-format constraint (acceptance criterion)

User drawings must survive any path chosen. What is coupled today:

- scenes persist `elements` + `appState`, including the fork-specific
  `appState.pad.userSettings` and historical shapes `normalizeCanvasData`
  absorbs (`searchMatches` variants, stray `width`/`height`, collaborators);
- pads are embeddable/iframe elements whose `link`/`customData` encode
  Alcove pad types — a renderer that drops or rewrites unknown embeddables
  would destroy pads, not just drawings;
- export already writes standard `.excalidraw` JSON per canvas pad
  (`docs/EXPORT.md`), plus a lossless `.pad.json` envelope — that exit door
  is the safety net and should be exercised on a real workspace before any
  engine swap.

Rule for any migration: load-and-resave must be proven lossless on a corpus
of real scenes (including embeddable pads and pre-normalisation legacy
scenes) **before** the new engine writes anything in production, and
`appState.pad` must either be preserved verbatim or migrated explicitly —
never silently dropped by a stricter `restoreElements`.

## 6. Recommendation

**Short term (now): assume the fork, but make it auditable.** The fork works
and the surface above is deep (internal UI primitives, `appState.pad`,
embeddable semantics, 135 lines of internal-selector CSS). A blind swap to
upstream is the riskiest option on the table. Instead, close the unknowns
this audit could not, in order:

1. Locate the fork source (the `@atyrode` repo), record here: base upstream
   commit/version, full patch list vs that base, licence file, publish
   process. *Effort: ~0.5 day, mostly archaeology.* This alone satisfies
   issue #28's "patch inventory" criterion, which this document cannot.
2. Check upstream's current export map for `Dialog`/`Stack`/`Button`/
   `Section`/`Tooltip`/tooltip helpers and the `/types` + `/element/types`
   subpaths. *Effort: ~1 hour.* This decides whether upstream is a rename
   or a rewrite of Alcove's chrome.
3. Vendor-or-mirror decision: if the fork source cannot be found or is
   unmaintained, vendor the exact `0.18.0-15` tarball (or rebuild it from
   source) into infrastructure Alcove controls, so the supply chain stops
   depending on a personal scope's availability. *Effort: ~0.5–1 day.*

**Medium term: shrink the coupling before swapping anything.**
Replace Alcove's use of fork-internal UI primitives (`Dialog`, `Stack`,
`Button`, `Section`, `Tooltip`) with Alcove's own primitives, and move
`appState.pad.userSettings` out of the scene into Alcove-owned storage
(keeping a read-fallback for old scenes). Each step is independently
shippable on the current fork and directly reduces the swap cost.
*Effort: ~2–4 days total, guess-level.*

**Then, and only then, choose:**

- **Path A — rebase the fork onto current upstream** and keep publishing
  `@atyrode/excalidraw` (or an Alcove scope), with the patch list from step 1
  as the rebase checklist and a documented release process. Right if the
  patches turn out to be load-bearing (e.g. embeddable or `appState.pad`
  behaviour upstream lacks). *Effort: unknown until step 1; budget 2–5 days
  plus a scene-corpus regression pass.*
- **Path B — migrate to upstream `@excalidraw/excalidraw`**, contributing
  back anything generally useful. Right if step 2 shows the export surface
  exists or the medium-term decoupling removed the need for it.
  *Effort: 1 day mechanical (26 files) + 2–5 days behavioural verification
  (embeddables, collab reconciliation, CSS variable/selector re-check with
  screenshots, scene corpus load/resave).* Sequence it with issue #34 so
  the import surgery happens once.
- **Path C — replace the canvas engine.** Not recommended: embeddable pads
  are the product, and §5 makes any replacement a data migration. Listed
  only for completeness.

**Unknowns that gate the decision** (none resolvable from this repo):
fork source location and patch list; base upstream version/date and thus
real security lag; upstream's current exports/subpaths; fork tarball
licence; who can publish to `@atyrode`; whether React `19.0.0` exact pin is
fork-imposed; measured bundle size of the `excalidraw` chunk on current
`main`.
