<div align="center">

# Alcove

### The visual workspace your AI agents can actually work in.

Canvas, Markdown docs, kanban, Gantt, LaTeX and FSRS flashcards — self-hosted,
with local AI via Ollama and a **native MCP server** so Claude, Codex or your
own agents can search, read, write and organize your notes. With scoped keys,
an audit trail, and deliberately **no delete tool**.

[![CI](https://github.com/KoroKira/alcove/actions/workflows/ci.yml/badge.svg)](https://github.com/KoroKira/alcove/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/KoroKira/alcove?style=flat)](https://github.com/KoroKira/alcove/stargazers)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-support-ff5e5b?logo=ko-fi&logoColor=white)](https://ko-fi.com/guilhemdl)

**[🌐 Website](https://alcove.codicam.fr)** ·
**[▶ Live demo](https://demo-alcove.codicam.fr)** ·
**[Open the app](https://app-alcove.codicam.fr)**

[Quick start](#quick-start) ·
[Agents & MCP](#agents-first-native-mcp) · [Comparison](#how-it-compares) ·
[Keyboard shortcuts](docs/SHORTCUTS.md) ·
[Setup guide](SETUP.md) · [API](docs/API.md) ([OpenAPI](docs/openapi.v1.json)) · [Benchmark](docs/BENCHMARK.md) ·
[Community themes](docs/THEMES.md) · [Français](README.fr.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dashboard-dark.png">
  <img alt="Alcove dashboard" src="docs/assets/dashboard-light.png" width="100%">
</picture>

</div>

## Why Alcove

- **Agents first.** A native [MCP](https://modelcontextprotocol.io) server
  (Streamable HTTP) lets your agents work *in* your workspace, not just chat
  about it. Scoped, revocable keys, OAuth for hosted clients, optimistic
  locking, versioned edits, full audit — and no way for an agent to delete or
  overwrite your content.
- **Visual and typed.** Pads are typed: Excalidraw canvas, Markdown document
  with `[[wikilinks]]`, kanban, Gantt, database, LaTeX, dashboard. Folders,
  tags, favorites, daily note, command palette (`Cmd/Ctrl+K`), graph view.
- **Local AI.** Chat, summaries, flashcards, quizzes and hybrid RAG search run
  through [Ollama](https://ollama.com) on your own machine. Your notes and
  your prompts stay on your server.
- **Capture and review.** A web clipper and browser extension (not in the
  stores yet) file pages with their provenance, duplicates are detected at
  ingest, suggested tags wait for your validation, and a morning digest
  resurfaces due FSRS cards and dormant folders. See
  [docs/CAPTURE.md](docs/CAPTURE.md).
- **Self-hosted, MIT.** One Docker command to try it locally with no account;
  Keycloak OIDC, HTTPS and private accounts for a real server. Backups,
  restore checks and rollback are documented, not an afterthought.

Alcove started as a hardened fork of [pad.ws](https://github.com/coderamp-labs/pad.ws)
and keeps its history and attribution; the MCP agent layer, local-AI stack,
design system and production hardening are Alcove's own.

<div align="center">
  <img alt="An AI agent writing a note in Alcove through MCP" src="docs/assets/mcp-agent.gif" width="100%">
  <br><em>An agent files a note through the MCP server — it appears in the workspace, audited, with no delete tool.</em>
</div>

## Quick start

> **Try it now:** the hosted demo is live at
> [demo-alcove.codicam.fr](https://demo-alcove.codicam.fr) — a seeded,
> read-only workspace (server-side write rejection, fictional data, periodic
> reset), no account needed. The project site is
> [alcove.codicam.fr](https://alcove.codicam.fr) and the production app runs
> at [app-alcove.codicam.fr](https://app-alcove.codicam.fr). The hosted app
> is invite-only: registration is closed and you can request an invitation
> on the project site. The demo and self-hosting need no invitation.
> [docs/PUBLIC_DEMO.md](docs/PUBLIC_DEMO.md) documents how the demo is
> operated and how to run the same stack yourself.

You need Docker (Desktop, or Engine with Compose v2 on Linux). Then:

```sh
git clone https://github.com/KoroKira/alcove.git && cd alcove && docker compose -f docker-compose.friends.yml up -d --build
```

Open [http://localhost:8000](http://localhost:8000) — local sign-in is
automatic. App, PostgreSQL, Redis and Ollama run as containers; pads are
usable while the first AI model downloads in the background. On macOS and
Windows, `scripts/start-for-friends.command` / `.bat` run the same flow.

> Local mode bypasses authentication and is meant for your own computer only.
> For a public URL or several users, follow the
> [server guide](SETUP.md) (HTTPS + Keycloak accounts).

Pull the AI models when you're ready (chat works without embeddings; RAG
needs them):

```sh
docker compose -f docker-compose.friends.yml exec ollama ollama pull llama3.2
docker compose -f docker-compose.friends.yml exec ollama ollama pull nomic-embed-text
```

## Agents first: native MCP

Create a personal key in **Account & connections → Connect an assistant**
(read-only first, one key per agent, each revocable separately), then point
any MCP client at your instance:

```json
{
  "mcpServers": {
    "alcove": {
      "url": "https://YOUR-ALCOVE/mcp",
      "headers": { "Authorization": "Bearer ${ALCOVE_MCP_TOKEN}" }
    }
  }
}
```

Nine tools, least-privilege by design:

| Tool | What it does | Permission |
|---|---|---|
| `workspace_overview` | Pad types, folders, tags — the shape of your workspace | Read |
| `search_pads` | Hybrid search (semantic + exact terms), one result per pad, folder/tag filters | Read |
| `read_pad` | Read any pad type, wikilinks resolved | Read |
| `list_pads` / `list_recent` | Browse by folder, tag, type; recent pads | Read |
| `write_note` | Create a document, optional folder and tags | Write, opt-in |
| `append_to_pad` | Append to a document, guarded by `updated_at` (conflict = re-read) | Write, opt-in |
| `edit_pad` | Exact, unique replacements with `confirm: true`; previous version kept | Write, opt-in |
| `organize_pad` | File a pad: folder and/or added tags, metadata only, never removes | Write, opt-in |

There is **no delete or rewrite tool**, on purpose. A key only ever sees its
owner's pads (plus shared ones, at the owner's rights), can be scoped to a
single workspace, and trash is invisible.
Notes written by agents are indexed server-side for semantic search. Full
guide: [docs/MCP.md](docs/MCP.md); copy-paste examples for Claude Code, Codex and Hermes: [docs/MCP_EXAMPLES.md](docs/MCP_EXAMPLES.md).

## Screenshots

| Command palette (`Cmd/Ctrl+K`) | Canvas, themed per workspace theme |
|---|---|
| ![Command palette](docs/assets/command-palette.png) | ![Canvas themes](docs/assets/canvas-themes.png) |

| Kanban | Mobile |
|---|---|
| ![Kanban pad](docs/assets/kanban.png) | ![Alcove on mobile](docs/assets/mobile-dashboard.png) |

## How it compares

Honest version — the others win where they win:

Measured Alcove numbers, weaknesses included, are in [docs/BENCHMARK.md](docs/BENCHMARK.md); competitor figures are not invented there.

|  | Alcove | Notion | Obsidian | Recall | pad.ws |
|---|---|---|---|---|---|
| Self-hosted / your data | ✅ MIT, Docker | ❌ SaaS | ⚠️ local files, sync is paid | ❌ SaaS | ✅ |
| Native MCP for agents | ✅ write, scoped, audited, no delete | ⚠️ hosted integrations | ⚠️ community plugins | ⚠️ read-only, 8 tools (`kb:read`) | ❌ |
| AI capture & summaries | ⚠️ web clipper and extension (not in stores yet), provenance, duplicate detection, morning digest; summaries via local Ollama | ✅ cloud AI | ⚠️ plugins | ✅ polished extension / mobile / podcast capture | ❌ |
| Automatic tags & graph | ⚠️ suggested tags you validate, never applied silently; graph view | ⚠️ | ⚠️ graph built in, tags manual / plugins | ✅ automatic tags + graph | ❌ |
| Visual canvas | ✅ Excalidraw | ⚠️ whiteboard add-ons | ⚠️ plugin | ❌ | ✅ |
| Kanban / Gantt / database | ✅ typed pads | ✅ | ⚠️ plugins | ❌ | ⚠️ partial |
| LaTeX + FSRS flashcards | ✅ built in | ❌ | ⚠️ plugins | ⚠️ review loop, no LaTeX | ❌ |
| Local AI (Ollama) + RAG | ✅ | ❌ cloud AI | ⚠️ plugins | ❌ frontier cloud models | ❌ |
| Plugin ecosystem | ❌ young | ✅ | ✅ huge | ⚠️ integrations, no plugins | ❌ |
| Real-time collaboration | ⚠️ canvas reconciliation, comments and fine-grained permissions, younger | ✅ mature | ⚠️ limited | ❌ personal workspace | ⚠️ |
| Price | ✅ free, MIT (your server) | ⚠️ free tier, paid plans | ⚠️ free, sync is paid | Plus $10/mo, Max $38/mo (annual billing) | — |

[Recall](https://recall.it) deserves a specific credit: its
capture → summary → connection → review loop is part of what inspired
Alcove's AI side, and it is still ahead on polished capture (extension in
the stores, mobile, podcasts), Augmented Browsing, and frontier
models with zero server to run. Alcove makes the opposite trade:
self-hosted, local AI through Ollama, typed pads (canvas, kanban, Gantt,
LaTeX), a lossless export of everything, and an MCP server agents can
*write* through — scoped, audited, no delete — where Recall's MCP is
read-only (8 tools, `kb:read`, per [docs.recall.it](https://docs.recall.it),
checked 2026-12-15). If you want capture that just works, use Recall; if you
want the workspace itself on your own machine, that's Alcove. Recall pricing
checked 2026-12-15 on [recall.it/pricing](https://recall.it/pricing).

## Features

| Area | What's in |
|---|---|
| Pads | Excalidraw canvas, Markdown + preview, kanban, Gantt, database, LaTeX, dashboard |
| Organization | Folders, tags, favorites, tabs, daily note, trash, revision history |
| Knowledge | `[[wikilinks]]`, `![[transclusion]]`, graph view, hybrid search (lexical + pgvector) |
| Writing | Callouts, KaTeX, images, table of contents, templates, sandboxed LaTeX compilation |
| Capture & review | Web clipper, browser extension, audio capture, provenance, duplicate detection and clusters, ingest suggestions, morning digest, server-persisted FSRS queue |
| Workspaces & sharing | Strict one-pad-one-workspace model, members and roles, fine-grained pad/folder permissions, guest links, anchored comments, notifications, webhooks |
| Integrations | Obsidian import and two-way [sync plugin](integrations/obsidian-plugin), Notion import with attachments, Recall Markdown import, [CLI](cli), versioned [API](docs/API.md), full export with one-click restore |
| AI | Contextual chat with citations and rendered Markdown, summaries, suggested tags/links, flashcards, quizzes, RAG |
| Interface | Command palette, [keyboard shortcuts](docs/SHORTCUTS.md) (`Cmd/Ctrl+/` in the app), 14 themes (Alcove Clair/Sombre first) plus a [community theme gallery](docs/THEMES.md#gallery) with import/export, installable PWA with offline reading, touch kanban controls, Tauri desktop shell (first builds, not yet released) |

## Architecture

React 19 + TypeScript (strict) frontend with an in-house design system;
FastAPI + SQLAlchemy async backend; PostgreSQL 16 with pgvector-backed RAG
(running in production), Redis, Keycloak OIDC for hosted installs. CI runs
backend tests, database integration with backup-restore verification,
frontend typecheck/tests/build, dependency, image and secret scanning, and
benchmark guardrails on every change.
The canvas engine is a fork of Excalidraw: the exact fork tarball is mirrored
in-repo under `vendor/excalidraw` with a pinned checksum and its MIT notice,
and the audit plus the upstream rebase path are in [docs/EXCALIDRAW_FORK_AUDIT.md](docs/EXCALIDRAW_FORK_AUDIT.md).
Alcove is maintained in production by its author — a personal workspace and
a small team of agents run on it daily.

## Roadmap

- Capture extension published in the browser stores, native mobile capture
- Excalidraw fork rebased onto upstream
- Desktop app release (the Tauri shell builds and its login flow is being
  validated on real operating systems)
- pgvector JSONB column removed after the production soak, RAG on by
  default for new installs
- More MCP clients tested and documented, MCP registry listings
- Native-speaker review of the es, de and zh-CN locales

## Contributing & security

See [CONTRIBUTING.md](CONTRIBUTING.md), [SETUP.md](SETUP.md),
[SECURITY.md](SECURITY.md), the [threat model](docs/THREAT_MODEL.md),
the [supply-chain state](docs/SUPPLY_CHAIN.md) (CycloneDX SBOMs from the
lockfiles, image inventory, unsigned-artefact status), the
[vulnerability and incident procedure](docs/INCIDENT_RESPONSE.md),
the [CHANGELOG](CHANGELOG.md) and the
[release checklist](docs/RELEASE.md). Never commit passwords, `.env` files or MCP keys.
For organizations evaluating Alcove, the dated
[trust pack](docs/trust/README.md) states what is aligned, what is ready to
prove, and what is not claimed (no GDPR/AI Act/CRA compliance or
SecNumCloud claim), with the export/exit matrix, sub-processor types, a
draft article 28 DPA, a GDPR client kit and AI Act article 50 transparency
notes, all drafts pending legal/DPO review.
Alcove is a single-maintainer project: issues and honest feedback are very
welcome, response times are human. Security reports go through GitHub
private vulnerability reporting, with an acknowledgement target of 3
business days, triage within 7 days, and best-effort remediation with no
promised fix date (see [SECURITY.md](SECURITY.md)).

## Credits

- [pad.ws](https://github.com/coderamp-labs/pad.ws) — the original project
- [Excalidraw](https://github.com/excalidraw/excalidraw) — canvas engine
- [Ollama](https://ollama.com) — local inference
- [Alexandrie](https://github.com/Smaug6739/Alexandrie) — inspiration

MIT licensed. If Alcove is useful to you, a star helps other agent-keepers
find it.
