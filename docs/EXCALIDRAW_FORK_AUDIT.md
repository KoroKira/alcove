# Excalidraw fork audit

Status: audit + automated guard, no version change. Written 2026-12-15
against `main` at `48fe0f9`; refreshed 2026-12-16 against `main` at
`41b1472` with the exact inventory below and a drift guard (§7);
§8 (2026-12-16, `main` `678a732`) closes Step 1: fork source found,
real patch inventory, licence verified, recommendation updated.
§9 (2026-12-16) implements Path C at Guilhem's decision (mirror first,
Path B rebase later): the exact tarball is mirrored in-repo as a Git LFS
object with pinned checksums and the MIT notice Alcove now carries. Tracks
issue #28 ("Audit the Excalidraw fork (@atyrode) and plan upstream path").
Related: #34 (lazy-loading) is **done** since the first version of this
audit — the canvas now loads behind `src/ui/CanvasView.tsx` /
`src/ui/GuestCanvasView.tsx` dynamic imports, stylesheet included.

Method and limits (§1–§7): this audit is based **only on what is in this repository**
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
| 26 files under `src/frontend/src` reference the package (25 production + `collabConvergence.test.tsx`); 52 import statements (static, type, dynamic, side-effect CSS), 29 recorded symbols | `node scripts/check-excalidraw-fork.mjs --report` (2026-12-16, `41b1472`) |
| 31 transitive dependencies declared by the fork in `yarn.lock` | same report |
| Build-time patch of the fork: `vite.config.mts` `excalidrawFonts()` rewrites the `ASSETS_FALLBACK_URL` esm.sh font fallback out of the fork's code and copies `node_modules/@atyrode/excalidraw/dist/prod/fonts` into the build; the build fails loudly if that shape changes | `src/frontend/vite.config.mts` |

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

The fork's own dependency list in `yarn.lock` (31 entries) includes old
pins such as `nanoid 3.3.3`, `sass 1.51.0`, `clsx 1.1.1`,
`@radix-ui/react-popover 1.1.6`, `jotai 2.11.0`. Whether any of these carry
known CVEs is **unknown** from the repo alone; the `resolutions` block shows
somebody already had to force-upgrade several of them.

## 2. How it is loaded

- **Lazy, since #34 landed.** `src/frontend/src/ui/CanvasView.tsx` (and
  `GuestCanvasView.tsx` for guest links, #63) statically import
  `{ Excalidraw, MainMenu }` and `@atyrode/excalidraw/index.css`, and both
  modules sit behind dynamic imports, so the fork chunk + stylesheet only
  download when a canvas pad actually opens. `App.tsx` holds only a
  type-only import plus the imperative API handle (null until the chunk
  mounts) and one dynamic `exportToBlob` import.
- Vite splits it into its own chunk (`manualChunks` in
  `src/frontend/vite.config.mts`), so it caches independently.
- Two dynamic imports exist (`exportToBlob` in `App.tsx` and
  `src/lib/thumbnailSnapshot.ts`); they resolve to the already-loaded
  chunk when the canvas has mounted.
- **Bundle size: not re-measured in this audit.** Issue #34 put the fork
  at ~4 MB; treat that as the issue's figure, not re-verified here.
  `vite.config.mts` comments put mermaid at ~5.5 MiB and monaco at ~3.3 MB
  for scale.
- The build also **patches the fork at build time** (fonts, §1) and
  `vitest.config.mts` inlines `@atyrode/*` so Vite transforms its JSON
  imports for the collab convergence suite. Both are coupling points any
  replacement build must re-prove.

The import-surgery ordering concern from the first version of this audit
is resolved: #34 already moved every runtime import behind the two canvas
view modules, so an upstream migration now touches a known, guarded
surface (§3, §7) instead of the whole app shell.

## 3. Alcove-side customisation surface

Everything below is Alcove code that assumes fork behaviour. This is the
real "patch inventory" available from this repo: if upstream does not offer
the same surface, each line is work.

### Runtime imports beyond the component itself

Of the 52 import statements, the runtime surface is 14 symbols from the
package root plus the stylesheet; the rest is type-only:

| Import | File | Note |
| --- | --- | --- |
| `Excalidraw`, `MainMenu` | `src/App.tsx` | core component |
| `Dialog` | `src/ui/AccountDialog.tsx` | internal UI primitive |
| `Stack`, `Button`, `Section`, `Tooltip` | `src/ui/Tabs.tsx` | internal UI primitives |
| `Tooltip`, `updateTooltipPosition`, `getTooltipDiv` | `src/pad/editors/Editor.tsx` | internal tooltip helpers |
| `viewportCoordsToSceneCoords`, `getSceneVersion`, `reconcileElements`, `restoreElements` | `src/lib/collab/Collab.tsx` | collab reconciliation |
| `@atyrode/excalidraw/index.css` | `src/ui/CanvasView.tsx`, `src/ui/GuestCanvasView.tsx` | stylesheet entry point |
| `exportToBlob` (dynamic) | `src/App.tsx`, `src/lib/thumbnailSnapshot.ts` | PNG export / thumbnails |

Whether upstream exports `Dialog`/`Stack`/`Button`/`Section`/`Tooltip` and
the tooltip helpers from its package root is **unknown** from this repo, but
these read as fork-exposed internals rather than a public API: Alcove's own
dialogs and tabs are built out of Excalidraw's chrome. This is the single
most likely hard blocker for a drop-in upstream swap, and the first thing to
check against upstream's export map.

### Type imports

13 type symbols, all from two subpaths: `@atyrode/excalidraw/types`
(`ExcalidrawImperativeAPI`, `AppState`, `BinaryFiles`, `SocketId`,
`Collaborator`) and `@atyrode/excalidraw/element/types` (`ExcalidrawElement`,
`ExcalidrawEmbeddableElement`, `ExcalidrawIframeElement`, `FillStyle`,
`NonDeleted`, `OrderedExcalidrawElement`, `RoundnessType`, `StrokeStyle`),
plus `MainMenu` imported as a type from the root in `src/ui/MainMenu.tsx`.
A package rename touches all 26 files mechanically; whether upstream
publishes the same subpaths is **unknown** from here.

### Component props and imperative API actually used

15 distinct `<Excalidraw>` props across the two canvas views (guard-
recorded, §7): `excalidrawAPI`, `initialData`, `theme`, `langCode`,
`UIOptions`, `validateEmbeddable`, `renderEmbeddable`, `renderTopRightUI`,
`onScrollChange` (authenticated canvas) and `viewModeEnabled`,
`renderScrollbars`, `gridModeEnabled`, `handleKeyboardGlobally`,
`autoFocus`, `onLinkOpen` (guest canvas). Two behaviours are load-bearing
and documented in code: the fork applies `initialData` **asynchronously
after mount** (`CanvasView.tsx` captures mount-time paper/ink so the
async scene cannot flash the wrong theme — any replacement must be
checked for the same ordering), and it does **not** render
`renderTopRightUI` in view mode (`GuestCanvasView.tsx` renders its fit
button outside the component). `theme` is controlled (`"dark"`/`"light"`
from Alcove's own theme system); canvas elements themselves are never
recoloured by Alcove.

10 imperative-API methods are called: `updateScene` (26 call sites),
`getSceneElementsIncludingDeleted` (16), `getAppState` (14),
`getSceneElements` (8), `scrollToContent` (6), `onChange` (3, collab),
`setActiveTool` (2), `getFiles` (2), `onPointerDown`/`onPointerUp` (1
each, collab). All read as public Excalidraw API by name, but none is
verified against a current upstream release from this repo.

### Non-standard scene state: `appState.pad`

`src/lib/canvas.ts` (`normalizeCanvasData`) reads and writes
`appState.pad.userSettings`, merging `DEFAULT_SETTINGS` into every loaded
scene, and the type comes from the fork's `AppState` (`Partial<AppState['pad']>`);
`src/ui/SettingsDialog.tsx` also spreads `appState.pad`. Those are the
only two touchpoints (guard-enforced, §7).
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
how the tarball was built, or how fast a CVE in it (or in its 31 pinned
transitive deps) would be patched. The `resolutions` block shows the
mitigation so far has been manual force-pinning from the Alcove side.
Update lag versus upstream is **unknown** and unknowable from this repo:
`0.18.0-15` suggests a 0.18.0 base, but neither its date nor its distance
from current upstream is recorded anywhere in the tree.

**Maintenance.** One person (whoever controls `@atyrode`) is the release
pipeline for Alcove's core surface. React has since moved to `19.3.1` in
`package.json` with the fork unchanged, so the exact `19.0.0` pin noted in
the first version of this audit was not fork-imposed. The dual-mermaid
situation (10.9.8 for the fork, ^11.16.1 for the app) is a standing
bundle-size and audit-noise cost.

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

## 6. Upstream plan, costed (2026-12-16)

Effort figures are engineer-days for one person who knows this codebase,
including tests and screenshot regression where stated; they are planning
estimates, not commitments. Nothing here changes the Excalidraw version:
that stays a deliberate, separately validated step.

### Step 0 — done in this lot: freeze the surface

The guard (§7) makes the dependency auditable from the repo: exact
version/provenance/integrity, 31 transitive pins, 4 fork resolutions, 29
imported symbols classified (7 assumed-upstream, 7 fork-internal-
suspected, 14 unknown-subpath), 15 props, 2 `appState.pad` touchpoints,
build-time font patch, CSS override ceiling. Any growth of the coupling
now fails CI until recorded here. Cost: this lot. Risk: none (no runtime
change).

### Step 1 — close the unknowns (gates everything else)

| Task | Effort | Output |
| --- | --- | --- |
| Locate the `@atyrode` fork source; record base upstream commit/version, patch list vs that base, licence, publish process, who can publish | 0.5 d | The real patch inventory issue #28 asks for |
| Check current upstream `@excalidraw/excalidraw` export map for the 7 fork-internal-suspected symbols, the `/types` + `/element/types` subpaths, `index.css` path, and the 15 props / 10 imperative methods | 0.5 d | Rename-vs-rewrite verdict per symbol |
| Read the published tarball's `LICENSE`/`package.json` (provenance, licence, engines) | 0.1 d | Licence risk closed or escalated |

If the fork source cannot be found, that fact itself decides: options B
and C below become the only honest paths, and vendoring (C) becomes
urgent rather than optional.

### Step 2 — shrink coupling on the current fork (each step shippable alone)

| Task | Effort | Risk |
| --- | --- | --- |
| Replace `Dialog`/`Stack`/`Button`/`Section`/`Tooltip` + tooltip helpers with Alcove primitives (`AccountDialog`, `Tabs`, `Editor`) | 1–2 d | Visual drift in dialogs/tabs; screenshot check |
| Move `appState.pad.userSettings` to Alcove-owned storage, read-fallback for old scenes, never drop on resave | 1 d | Scene-format; covered by `canvas.test.ts` + corpus |
| Reduce CSS internal-selector overrides where Alcove tokens suffice (61 `!important` ceiling only ratchets down) | 0.5–1 d | Visual only; screenshot check |

### Step 3 — choose one path (decision: Guilhem, criteria below)

**Path A — return to upstream `@excalidraw/excalidraw`.**
Mechanical rename across 26 files (0.5 d) + behavioural verification:
embeddable/iframe pads, collab reconciliation, `initialData` async
ordering, `theme` control, CSS variables/selectors with screenshots,
scene-corpus load-and-resave losslessness, guest view mode (2–5 d).
Total **3–6 d**. Ongoing cost: near zero (upstream releases, security
fixes arrive). Risk: a fork patch turns out load-bearing (embeddable or
`appState.pad` behaviour upstream lacks) and the verification pass is
where that surfaces — before prod, on the corpus, or not at all.
Right if Step 1 shows the export surface exists or Step 2 removed the
need for it, and the fork patch list is empty/small/upstreamable.

**Path B — own fork, properly published.**
Rebase the fork patches onto current upstream, publish under an Alcove
scope (or keep `@atyrode` if Guilhem controls it), documented release
process, changelog per release, CI on the fork itself. Initial
**2–5 d** (unknown until Step 1's patch list; more if the base is far
behind), then **0.5–1 d per upstream release** Alcove wants to absorb,
forever. Risk: Alcove becomes the maintenance bottleneck for its largest
dependency; security lag becomes Guilhem's response time. Right only if
the patches are load-bearing *and* not upstreamable (e.g. embeddable
semantics upstream rejects).

**Path C — vendor the exact tarball.**
Mirror `0.18.0-15` (integrity already pinned) into infrastructure Alcove
controls — private registry or vendored tarball in the repo/image build —
so installs stop depending on a personal scope's availability.
**0.5–1 d**. Risk: freezes the security lag permanently; licence of the
tarball must allow redistribution (Step 1). Right as an immediate
supply-chain hedge if the fork source/owner is unreachable, or as a
bridge while A/B is executed. It is not a destination.

**Path D — replace the canvas engine.** Not recommended, unchanged from
the first audit: embeddable pads are the product and §5 makes any
replacement a data migration. Listed only for completeness; no estimate.

### Decision criteria for Guilhem

1. **Fork source found?** No → C now (hedge), then A. Yes → read the
   patch list before choosing.
2. **Patch list size/nature?** Empty or cosmetic → A. Load-bearing and
   upstreamable → A + contribute back. Load-bearing and rejected
   upstream → B.
3. **Appetite for perpetual fork maintenance** (0.5–1 d per absorbed
   upstream release, CVE response on Alcove)? No → A even if it costs
   the Step 2 decoupling first.
4. **Licence/provenance clean?** No → C is blocked too; A becomes the
   only path and its priority jumps.
5. **Timing:** A/B both need a scene-corpus regression pass and a
   screenshot pass; neither should ride along with a launch or a data
   migration. The guard (§7) holds the line safely until then, so there
   is no deadline pressure from drift — only from upstream security lag,
   which Step 1 quantifies.

Recommendation, unchanged in direction, now costed: Step 1 (1.1 d) →
Step 2 (2.5–4 d, independently shippable) → Path A (3–6 d) unless Step 1
proves the patches load-bearing and non-upstreamable, in which case B
with eyes open about the recurring cost. C only as a hedge.

## 7. The guard (this lot)

- `scripts/excalidraw-fork-manifest.json` — the recorded surface (§6
  Step 0), with per-symbol classification.
- `scripts/check-excalidraw-fork.mjs` — dependency-free Node check;
  `--report` prints the full inventory JSON, default mode exits 1 on any
  drift (version, range, registry URL, integrity, transitive pins,
  resolutions, new patch mechanism, direct upstream dep appearing, new
  imported symbol/subpath, new `<Excalidraw>` prop, new `appState.pad`
  touchpoint, build-time font patch disappearing, CSS `!important`
  growth past 61).
- `src/frontend/src/lib/excalidrawForkGuard.test.ts` — runs the same check
  in the existing vitest suite (so existing CI enforces it; no workflow
  change) plus 14 negative controls proving each drift class fails, on
  in-memory mutated copies.

Updating the manifest is the deliberate act that records a change: same
PR must update this document with the reason. Removing coupling (fewer
symbols/props/touchpoints) never fails the guard — only growth does.

## 8. Step 1 done: fork source found, patch inventory (2026-12-16)

Reproducible with `node scripts/excalidraw-fork-inventory.mjs` (read-only:
npm registry JSON, GitHub REST API, upstream `index.d.ts` as plain text; the
tarball is never downloaded or executed). Everything in §1–§6 that was
marked **unknown** about the fork itself is resolved below; the §6 costings
are updated at the end of this section.

### Source and provenance

| Fact | Evidence |
| --- | --- |
| Source is public: `github.com/atyrode/excalidraw`, a GitHub fork of `excalidraw/excalidraw`, created 2025-04-22, not archived | GitHub API |
| Two branches: `master` (mirror of upstream) and `pad.ws` (all customisations); process documented in the fork's `FORK.md` (rebase `pad.ws` on `master`, manual `yarn build:esm` + `npm publish --access public`) | `FORK.md` on `pad.ws` |
| Published `0.18.0-15` (2025-05-14T23:08Z) has npm `gitHead` `7001c92e…`, which is exactly the current `pad.ws` branch tip — the tarball is traceable to source | npm metadata + GitHub branches |
| 16 versions published 2025-04-22 → 2025-05-14 (`0.18.0`, then `-1`…`-15`); `latest` = `0.18.0-15`; **nothing published since** (≈19 months at 2026-12-16), `master` mirror also frozen at the 2025-05-14 upstream commit | npm `time`/`dist-tags`, GitHub API |
| Single npm maintainer/publisher: `atyrode` (the pad.ws author, not Guilhem). No npm provenance attestation; registry signature only. Lockfile integrity (manifest §7) remains the pin | npm metadata |
| Base is **not** the `0.18.0` release (2025-03-10, gitHead `52b50607…`): merge base of `pad.ws` vs `master` is upstream master `0a534f1b…` (2025-05-14, "never show snap lines when lasso tool active (#9523)"), whose `package.json` still said `0.18.0` — hence the version scheme | GitHub compare API |
| Upstream has moved on: latest release `@excalidraw/excalidraw@0.18.1` (2026-04-20), upstream `master` 463 commits ahead of the fork base (checked 2026-12-16) | npm metadata, GitHub compare API |

### Patch inventory vs upstream base `0a534f1b`

47 commits on `pad.ws`: 8 upstream merges, 15 version bumps, **24
substantive**, all by the fork author, 2025-04-22 → 2025-05-14. Net diff:
**13 files, +398/−40**; excluding `FORK.md` (+76) and `yarn.lock` (+169),
**11 code files, +153/−40**. Patches are marked `/* atyrode */` in source.
Grouped:

1. **Extra root exports** (`packages/excalidraw/index.tsx`, +37/−2, plus
   `ContextMenuProps` made exportable): `Dialog`/`DialogProps`/`DialogSize`,
   `Range`, `Stack`, `Section`, `ContextMenu` (+types), `Tooltip`/
   `getTooltipDiv`/`updateTooltipPosition`, `RadioGroup`, `ErrorDialog`,
   `Island`, `Bounds`, `AbortError`, `t`, `withBatchedUpdates`,
   `trackEvent`, `compressData`, encryption helpers, `getDefaultAppState`,
   assorted `@excalidraw/common`/`element` utils and constants. Alcove uses
   6 of these: `Dialog`, `Stack`, `Section`, `Tooltip`, `getTooltipDiv`,
   `updateTooltipPosition` — exactly the §3 "fork-internal-suspected" set
   minus `Button`, which upstream does export.
2. **`appState.pad`** (`types.ts`, `appState.ts`, `StaticCanvas.tsx`):
   `{ userSettings, uniqueId, displayName }`, defaulted in
   `getDefaultAppState`, storage config `browser/export/server: false`.
   Alcove depends on `pad.userSettings` (§3).
3. **`UIOptions.hiddenElements`** (`types.ts`, `LayerUI.tsx`,
   `footer/Footer.tsx`): `{ toolbar, zoomControls, undoRedo, helpButton,
   mainMenu, sidebar }`. Alcove hides `sidebar` on the authenticated canvas
   (`HIDDEN_UI_ELEMENTS`) and all six in the guest view.
4. **Embeddable `customData` behaviours** (`components/App.tsx` +36/−7,
   `renderer/staticScene.ts`): `showClickableHint: false` (no hint, no
   pointer cursor), `showHyperlinkIcon: false` (no link icon/tooltip/
   redirect), `borderOffsets {left,right,top,bottom}` (inset embeddable
   container with transparent borders). Alcove's `elementFactory.ts` sets
   all three on **every** embeddable pad (`borderOffsets` 10/10/40/10).
5. **Branding/packaging**: `APP_NAME = "pad.ws"`, package renamed to
   `@atyrode/excalidraw`, repository/homepage/bugs URLs, `FORK.md`,
   `yarn.lock`.

So the patches are small and well isolated, but groups 1–4 are all
load-bearing for Alcove today. There is no hidden patch beyond these:
the diff above is the complete divergence from the upstream base.

### Tarball vs upstream `@excalidraw/excalidraw@0.18.0`

File-list comparison (jsDelivr flat listing, no extraction): fork 1 039
files / 47 116 677 B unpacked, upstream 1 029 files / 46 802 737 B.
Differences are mostly the Mar→May 2025 upstream monorepo restructure
(fork ships `dist/types/{common,element,math,utils}/src/*.d.ts` trees and
hashed chunk names differ; 132 common files differ in size, nearly all
`.d.ts`). Export map: fork adds type-only subpaths `./common/*`,
`./element/*`, `./math/*`, `./utils/*`; upstream (0.18.0 and 0.18.1) has
only `.`, `./*`, `./index.css`. Alcove's two type subpaths still resolve
upstream via `./*` (`/types` → `dist/types/excalidraw/types.d.ts`,
`/element/types` → `dist/types/excalidraw/element/types.d.ts`) and all 13
type symbols Alcove imports are present in upstream 0.18.1's declarations
(verified by text scan); `index.css` exists upstream. The 7
"assumed-upstream" root symbols plus `Button` are all exported by upstream
0.18.1; the 6 fork-only symbols in group 1 are not. Dependencies: same 31;
only `@radix-ui/react-tabs` differs vs 0.18.0 (fork 1.1.3, upstream 1.0.2);
vs 0.18.1 also `@excalidraw/mermaid-to-excalidraw` (fork 1.1.2, upstream
2.2.2). Upstream `UIOptions` has no `hiddenElements` and upstream
`AppState` has no `pad` (0.18.1 declarations).

### Licence

MIT, closed: npm metadata and `packages/excalidraw/package.json` declare
`MIT`; repo-root `LICENSE` is MIT, © 2020 Excalidraw. Caveat: the tarball
ships only `dist/*` + `package.json` + `README.md` — **no `LICENSE` file**
(upstream's tarball has the same omission). MIT redistribution (self-host
images, public demo) is fine provided the copyright/permission notice is
retained; Alcove should carry that notice itself (e.g. third-party notices
in the image/docs) instead of relying on the tarball. Vendoring (Path C) is
licence-clean on the same condition.

### Updated recommendation (supersedes §6 Step 3 costing)

Step 1 verdict per §6 criteria: source found, licence clean, but the patch
list is load-bearing and there is no sign the fork will be maintained
(nothing since 2025-05-14; single external publisher). Pure Path A now has
quantified blockers: 6 missing root symbols, `hiddenElements`,
`appState.pad`, and the embeddable `customData` behaviours, for which
upstream has no equivalent — A means Alcove-side replacements plus
accepting or CSS-hacking the embeddable chrome behaviour.

1. **Path C hedge now (0.5 d)**: mirror the exact `0.18.0-15` tarball
   (integrity already pinned) into infrastructure Alcove controls, with
   the MIT notice attached. Removes the personal-scope availability risk
   regardless of the destination chosen.
2. **Path B as destination (2–4 d initial)**: rebase the +153/−40 patch
   set onto current upstream (0.18.1 or master), publish under an Alcove
   scope with CI + changelog. Cheaper than §6 feared because the source
   and exact base are now known; main rebase risk is `index.tsx` exports
   and `App.tsx`/`LayerUI.tsx` drift over 463 upstream commits. Then
   0.5–1 d per absorbed upstream release, as §6 said.
3. **Path A only if Guilhem accepts the regressions (5.5–10 d total)**:
   §6 Step 2 decoupling (2.5–4 d) + rename/verification (3–6 d), with
   `borderOffsets`/hint/icon behaviour dropped or re-implemented
   Alcove-side and `hiddenElements` replaced by CSS hiding. Zero ongoing
   fork cost is the payoff.

No version change in this lot; the guard (§7) still holds the surface.
Decision needed from Guilhem: C now + B, or C now + A with accepted
embeddable-chrome regressions.

## 9. Path C done: exact tarball mirrored in-repo (2026-12-16)

Decision (Guilhem, 2026-12-16): Path C mirror first, then Path B (rebase
upstream) as the destination. This lot implements Path C only; no version
change, no runtime behaviour change, installs still resolve
`@atyrode/excalidraw@0.18.0-15` from the registry exactly as before.

- **Mirror**: `vendor/excalidraw/atyrode-excalidraw-0.18.0-15.tgz`, the
  byte-exact published tarball (31,288,076 bytes, 1,039 files), stored as a
  **Git LFS object**. Plain git was rejected on size: 31 MB would more
  than triple the repository pack (13.7 MiB at mirror time, largest
  tracked file 3.9 MB) and tax every clone, CI checkout and Docker build
  context forever. With LFS the history carries only a pointer whose
  `oid` is the tarball SHA-256, checkouts that do not need the tarball
  never download it, and `.dockerignore` excludes `vendor/` from image
  builds. Consequence to know: pushing to the public GitHub mirror also
  pushes the 31 MB LFS object there (downloaded only by clones that run
  `git lfs pull`).
- **Checksums, verified at mirror time against `yarn.lock`** and pinned in
  `scripts/excalidraw-fork-mirror.json` with full provenance (registry URL,
  publish date 2025-05-14T23:08:00Z, publisher, fork repo/branch,
  `gitHead 7001c92e1b0b0b22d4da462934b2366842b5f74a`, upstream base
  `0a534f1b…`): SHA-256
  `e323ccefccae53eec83e40b0a7155d2d45e6aad92ab8a7dd5b84dc4a8a74bd00`,
  SHA-512 integrity identical to the lockfile pin, SHA-1
  `c330633ff8b60473aa30668b4b0c3196f6ad90f3` identical to the lockfile
  resolved-URL fragment.
- **Licence notice**: the tarball ships no `LICENSE` file (§8), so Alcove
  now carries the complete MIT notice itself —
  `vendor/excalidraw/LICENSE` next to the mirror and
  `docs/THIRD_PARTY_NOTICES.md` — `Copyright (c) 2020 Excalidraw`, text
  taken from the fork repository root `LICENSE` at the pinned `gitHead`.
- **Guard**: `scripts/verify-excalidraw-mirror.mjs` fails on any drift
  between the mirror manifest, `yarn.lock`, the fork guard manifest, the
  LFS pointer (or the materialised tarball hashes, when pulled), the
  `.gitattributes` LFS rule and the MIT notice. It runs in CI through the
  existing vitest guard suite (pointer-only checkout; the pointer `oid`
  pins the exact bytes), with negative controls per drift class.
  `--fetch` re-creates the mirror from the pinned registry URL and refuses
  to write anything whose checksums differ.
- **Recovery**: `git lfs pull --include="vendor/excalidraw/atyrode-excalidraw-0.18.0-15.tgz"`
  materialises the exact build from infrastructure Alcove controls, no
  npm or GitHub involved; `vendor/excalidraw/README.md` documents
  provenance, verification, and the `file:` resolution switch to make
  installs use the mirror if the registry ever disappears. That switch is
  deliberately **not** flipped in this lot.

What this protects: the exact canvas build Alcove depends on can no
longer vanish with the personal npm scope or the fork repository, and any
silent replacement is caught by the pinned checksums. What it does not
do: it freezes the 2025-05-14 build (security lag unchanged) and does not
make installs registry-independent until the documented `file:` switch is
flipped. Destination remains **Path B** (2–4 d initial, §8): rebase the
+153/−40 patch set onto current upstream, publish under an Alcove scope
with CI + changelog, then retire this mirror.
