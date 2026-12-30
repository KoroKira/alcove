# Changelog

All notable changes to Alcove are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> **Versioning note.** The `v1.0.0` tag already exists and points at an older
> commit (`fffd082`, "brand: fix hero image path and drop AI-generation
> mention"). It is documented below as-is; it has not been moved. Everything
> merged since — including the large 14–15 December 2026 upgrade — lives under
> **[Unreleased]** until the next release is cut (see
> [docs/RELEASE.md](docs/RELEASE.md)). The frontend package is at `1.1.0`;
> the CLI (`0.1.0`) and the MCP server (`1.1.0`) version on their own cycles
> and are not bumped in lockstep with the app.

## [Unreleased]

### Added

- **Sourced Cmd+K answers** (#467): asking a question in the command
  palette shows an extractive answer composed only of passages from
  pads you can read and their PDF/DOCX attachments, each with a
  clickable citation (page/section for attachments). No LLM runs
  server-side and nothing is written; when no passage covers at
  least half the question terms, the palette says sources are
  insufficient instead of guessing.

- **Dated pad verification** (#465): an editor can attest a pad is
  current, with a configurable expiry (30/90/180/365 days or none).
  The status -- verified, expired, or needs review -- is derived
  from the stored facts, so expiry needs no job; any content edit
  (including through MCP) flips a verified pad to needs review,
  with a bounded diff against the snapshot taken at verification
  time. Dashboard cards carry a matte violet badge and the library
  can be filtered by verification state; MCP and the v1 API read
  the status but can never verify -- that gesture is human-only.
- **Attachment search** (#466): the command palette now searches
  inside PDF/DOCX attachments embedded in pads and shows each hit
  with its citation (PDF page, DOCX section) and parent pad.
  Extraction is local and bounded; a hit is visible exactly when
  its parent pad is. See docs/ATTACHMENT_SEARCH.md.

- **Graph positions inside a theme** (#343): dragging a note in a
  theme view now keeps its place there -- on reload and on another
  device -- exactly like the whole-library graph already did. Each
  theme keeps its own map (its layout only spans that theme's
  notes), pinned notes show the same violet ring, and unpin/reset
  work in the theme view without touching the main graph's pins.

- **Pinned graph themes** (#343): in the themes-first graph level, a
  theme can be pinned (panel or theme view) so it keeps its place at
  the top of the themes list, in pin order, across reloads and
  devices -- even if it falls out of the ranked top themes. At most
  24 pins per user and graph scope, stored server-side; a pinned
  theme that fades below three notes stays visible as unavailable
  until unpinned, instead of silently disappearing.

### Fixed

- **Template `{{heure}}`/`{{date}}` in the user's local time** (#469):
  cloning a starter template stamped the container's UTC clock (05:21
  on a pad cloned at 06:21 Paris). The browser now sends its IANA
  timezone with the gallery listing and the clone, and the built-ins
  (including `{{today±Nd}}` and the gallery preview) read in that
  timezone; callers that send none fall back to Europe/Paris, never
  UTC.

### Security

- **Total revocation, proven** (collaboration tranche 0): removing a
  workspace member now cuts pad/folder grants reaching into the
  workspace, guest links they created there, workspace-bound agents
  with their descendant mandates and pending proposals, in one
  transaction journalised in the workspace journal, with the exact
  effect counts announced before confirmation
  (`GET /api/workspaces/{id}/members/{user_id}/revocation-preview`).
  Every revocation gesture (member, guest link, agent) publishes on
  a Redis bus so open WebSockets close in well under five seconds
  instead of at the 30 s periodic check, and a revoked API token
  can no longer write through an already-open socket.

### Changed

- **pgvector is the only embedding storage** (#26): indexing writes
  each chunk vector once, to `embedding_vec`; `/rag/knn` always asks
  pgvector first and, if that query fails, degrades to an exact
  streamed ranking over the same column (as `/related-pads` already
  did) instead of returning an error. A chunk whose vector has the
  wrong dimension keeps its text with no vector (skipped by search,
  re-embedded on the next indexing pass), as before.

### Removed

- **Legacy JSONB `pad_embeddings.embedding` column** (#26, migration
  `f97c0ffee020`): the upgrade first backfills `embedding_vec` from it
  where still missing (768-dimension arrays only), reports the rows
  left without a vector, then drops it. The downgrade re-adds the
  column from `embedding_vec`; wrong-dimension JSONB vectors (0 in
  production on 2026-12-27) are not recoverable. `chunk_text` is
  untouched.
- **`RAG_PGVECTOR` flag**: no longer read; remove it from `.env`
  files at leisure (an existing value is ignored).
- **`scripts/backfill-pgvector.py`**: the migration does the backfill.

## [1.1.0] - 2026-12-23

Alcove now works end to end in French, English and Spanish: sign-in,
home, documents, kanban, settings, assistant, default kanban and
database columns, starter template content, error messages and the
landing page all follow the chosen language. Each of the fr, en and
es locales carries 2,278 keys, verified in production with a dummy
account in all three languages. Spanish still awaits a native
review pass; German and Simplified Chinese ship their interface
translations without the same end to end verification.

The 14–15 December 2026 upgrade: two days of hardening, design-system work,
internationalisation and agent tooling, merged PR by PR with green CI.

### Security

- **SBOM, security.txt and sellable security policy** (roadmap P0 #5):
  `scripts/generate_sbom.py` (stdlib only) generates deterministic
  CycloneDX 1.5 SBOMs from the lockfiles — backend (81 components),
  frontend (858) and pinned image references (13) — with fixture tests
  and a CI reproducibility diff; the CI image-scan job also emits Trivy
  CycloneDX inventories of the built pad/LaTeX image layers.
  `/.well-known/security.txt` (RFC 9116, expires 2027-06-17) is served
  by the app and the landing site. SECURITY.md now states the supported
  versions (latest release + `main`, no backports) and the deployment
  model (self-managed, installation/infogérance on client
  infrastructure, never a public SaaS); new docs/SUPPLY_CHAIN.md and
  docs/INCIDENT_RESPONSE.md record the vulnerability/incident procedure
  (acknowledgement 3 business days, triage 7 days, best-effort fix, no
  promised date) and state honestly that releases/images are **not
  signed yet** — no signing key exists today.
- **SSRF ingest hardening** (#109): user-supplied URLs are resolved once,
  every DNS answer must be globally routable, and the connection is pinned
  to a validated IP (TLS SNI/Host keep the original hostname) — no DNS
  rebinding window. Outbound ports restricted to 80/443 by default
  (`PUBLIC_HTTP_EXTRA_PORTS` to widen), redirects re-validated per hop, and
  response bodies streamed under a hard cap (`PUBLIC_HTTP_MAX_BYTES`,
  default 16 MiB; remote PDFs use the upload cap) including decompressed
  size. Uploads (`/api/ingest/pdf`, `/file`, `/media/transcribe`) are capped
  while streaming in, before Starlette finishes spooling them to disk.

### Added

- **Supported versions and security notifications** (#271): Settings →
  About shows the running version and build id (baked from the package
  SemVer and `ALCOVE_BUILD_ID`; `/api/ops/health` reports the same build
  instead of `unknown`). Stable channel, dated support window (at
  least 12 months per release, 90 days after the successor; `1.0.0`
  until at least 2027-07-06) and notification channels are defined in
  docs/VERSIONS_SUPPORT.md with machine-readable `support.json`
  (validated in CI) and a dated docs/SECURITY_JOURNAL.md. No backport
  promise, no 24/7 on-call, no in-app phone-home. `install.sh` gains a
  tested `upgrade` command (verified backup first, health gate,
  automatic rollback on failure) and `status` prints the pinned image
  and running version.

- **Per-key daily budgets** (#262): MCP keys and API tokens accept
  optional daily ceilings for calls, writes and pads created (UTC day,
  unset = unlimited, existing keys untouched), set at creation or
  edited in Settings with a usage gauge per key. Charges are atomic
  and all-or-nothing; crossing a ceiling is an explicit, documented
  `429 budget_exceeded` (JSON-RPC `-32029` over MCP) with
  `Retry-After`, an audit event, and owner notifications at 80 % and
  100 %.

- **Multi-workspace scoped reads** (#62 lot 2): pad list, search, RAG
  (KNN, related pads, indexable list), graph/previews/activity/trash/
  duplicates/cluster suggestions and the ZIP export accept an optional
  `workspace_id` (`?workspace_id=` query parameter, or a `workspace_id`
  field on the RAG POST bodies); MCP read tools (`search_pads`,
  `list_pads`, `list_recent`, `workspace_overview`, `similar_pads`)
  accept the same optional argument, with a new read-only
  `list_workspaces` tool to discover the ids. Membership is checked
  first (non-member = 404 / indistinguishable MCP error), scoping only
  narrows the existing readable set, and omitting the parameter keeps
  the previous unscoped behaviour bit for bit. The web UI does not pass
  a workspace yet.

- **Ingest suggestions (lot B)**: the AddFromLink preview (and the capture
  page, on demand after the zero-friction save) now proposes suggested
  questions with per-card keep/discard into the FSRS queue, auto-tags as
  accept/drop chips, and a folder when a nearby cluster already exists
  (`POST /api/ingest/suggestions`, read-only, #127 centroids with a
  labelled lexical fallback). Suggestions only: nothing is applied
  without explicit validation, and the batch queue applies none silently.

- **Persisted FSRS review queue** (#119/#120): flashcards now live
  server-side per user (pad provenance, dedupe, FSRS-5 state, activity
  log) instead of browser localStorage, with a keep/discard step after
  extraction/generation, quiz errors feeding the queue, dashboard stats
  from the server, a read-only MCP `review_queue` tool and cards in the
  full user export. Existing localStorage schedules migrate on first save.
- **Internationalisation**: 1,331 keys × 5 locales (fr, en, de, es, zh-CN),
  browser-language detection with French fallback.
- **CLI** (`0.1.0`, #92): `search`, `capture`, `list`, `export`, `whoami` —
  Python standard library only, authenticated with scoped API tokens.
- **Scoped API tokens** (#96): creation/management UI in Settings, used by the
  CLI; tokens are scope-limited rather than all-or-nothing.
- **Full user export**: complete export of a user's data (see
  [docs/EXPORT.md](docs/EXPORT.md)).
- **Read-only public demo mode**: seeded fictional workspace, writes rejected
  server-side with `403`, rate-limited (see
  [docs/PUBLIC_DEMO.md](docs/PUBLIC_DEMO.md)).
- **Landing page** and public deployment: `alcove.codicam.fr` (landing),
  `app-alcove.codicam.fr` (app), `demo-alcove.codicam.fr` (demo),
  `auth-alcove.codicam.fr` (Keycloak).
- **Obsidian/Notion vault import** (lot 1).
- **Keyboard shortcuts overlay and templates** (see
  [docs/SHORTCUTS.md](docs/SHORTCUTS.md)).
- **MCP documentation and examples** (see [docs/MCP.md](docs/MCP.md) and
  [docs/MCP_EXAMPLES.md](docs/MCP_EXAMPLES.md)); MCP server at `1.1.0`.
- **RAG evaluation harness** (#94): synthetic fixture (47 pads, 50 queries),
  hybrid recall@5 of 0.913, advisory CI job (see
  [docs/RAG_EVAL.md](docs/RAG_EVAL.md)).
- **Collaboration convergence tests** (#97), which surfaced and fixed two real
  bugs: element restore inflating version/nonce (divergence) and scene init on
  reconnect overwriting offline edits.
- Design-system primitives (Button, Input, Dialog, Toast, EmptyState,
  Skeleton, Kbd, Badge, Select, Menu, ConfirmProvider) with a `/dev/design`
  page; native `alert()`/`confirm()` eliminated.
- Accessibility pass: AA contrast on the violet palette, full keyboard
  support, 44 px touch targets on mobile.

### Changed

- **Brand identity restored to violet** (`#534AB7` / `#AFA9EC`); the orange
  inherited from pad.ws is gone.
- **pgvector activated in production** for RAG embeddings: 33,940 vectors
  backfilled, HNSW index, KNN ≈ 0.58 ms, behind the `RAG_PGVECTOR` flag with
  JSONB fallback kept during the observation window.
- Single navigation (rail removed), unified ⌘K palette for search + commands.
- **Initial bundle reduced by 72 %** (code splitting, lazy routes).
- Type safety: TypeScript `any` 68 → 0 (strict, file by file); backend
  `Dict[str, Any]` 107 → 0 across the whole repo, with a versioned pad-content
  schema (Pydantic per pad type).
- Single Postgres driver (asyncpg), backend timeouts everywhere and no more
  silent broad `except` blocks (10 → 0).
- API client unified on TanStack Query / `apiFetch` (direct `fetch` calls
  migrated lot by lot).
- Canvas: neutral theme-tinted paper, Excalidraw elements never recoloured,
  UI variables mapped onto the `--ap-*` tokens.
- Keycloak realigned to 26.8.2 (pinned by digest) with healthcheck.
- Operations: releases pruned to the last 5, `.env` centralised outside
  releases, redundant backup sidecar removed, healthchecks everywhere,
  compose file aligned with the hardened production setup.

### Fixed

- Fixed a session expiry bug that could sign users out after about five
  minutes of inactivity following login, even with a valid refresh token.
- LaTeX rendering made asynchronous (subprocess with 30 s timeout + kill) so
  it no longer blocks the event loop.
- Gitea CI brought to green for the first time in the repo's history
  (backend, database integration, frontend, secret scan).
- Frontend dependency vulnerabilities from the initial audit.
- `typing.TypedDict` import that crashed the app on Python 3.11 in production
  while CI ran 3.12 — now `typing_extensions` everywhere, with a boot smoke
  test and an AST guard (#99).
- CI flake from full-module mocks leaking between Vitest workers
  (`isolate: false`): partial mocks via `importOriginal` (#91).

### Known limitations

- **Excalidraw fork** (#28): the canvas uses a forked `@atyrode` build
  (0.18.0-15, frozen since 2025-05-14) whose patch set is now inventoried
  and whose exact tarball is mirrored in-repo as a Git LFS object with
  pinned checksums (Path C), so it survives the personal npm scope
  disappearing; the destination is Path B, rebasing the patches onto
  current upstream under an Alcove scope (see
  [docs/EXCALIDRAW_FORK_AUDIT.md](docs/EXCALIDRAW_FORK_AUDIT.md)).
- **JSONB embeddings** (#26): the legacy JSONB embedding column is kept as a
  fallback during the pgvector observation window and is scheduled for
  removal at J+14.
- The CLI has not yet been exercised end-to-end against a real server (#61).
- `build-and-push` (GHCR image) is non-blocking in Gitea CI; the published
  image still comes from GitHub. `dependency-audit` is advisory.

## [1.0.0] - 2026-07-06

First tagged release (`v1.0.0`, commit `fffd082`). Alcove is a visual personal
workspace — a hardened fork of pad.ws — combining pads, kanban, Gantt, LaTeX,
FSRS flashcards, RAG search and a native MCP server so AI agents can work in
the same workspace as their human.

### Added

- Pads, kanban boards, Gantt charts, LaTeX documents and FSRS flashcards in
  one workspace.
- RAG search over workspace content.
- Native MCP server exposing the workspace to AI agents.
- Self-hosting via Docker Compose with Keycloak (OIDC) authentication.
- Violet brand identity (`#534AB7`).

[Unreleased]: https://github.com/KoroKira/alcove/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/KoroKira/alcove/releases/tag/v1.0.0
