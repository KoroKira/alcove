# Obsidian sync — protocol and plugin (issue #64)

Status: **server API (lot 1) + Obsidian plugin client (lot 2)**. The
plugin lives in [`integrations/obsidian-plugin/`](../integrations/obsidian-plugin/)
(manual install only, not published to the Obsidian community store;
see its README). The scope stays deliberately bounded: manifest,
pull, push with optimistic concurrency, for the caller's **own
Markdown document pads** only.

The existing one-shot vault importer (create document pads from a
vault folder, idempotent per note) is unchanged; this API is the
continuous two-way counterpart.

## Authentication

Create a scoped API token in **Settings → API tokens** with scopes
`pads:read` + `pads:write` (see [API.md](API.md#authentication-scoped-api-tokens)).
Send it as `Authorization: Bearer <token>` on every call. A browser
session also works, but a plugin must use a token: it is revocable,
expiring, and cannot manage tokens or sharing.

## Concepts

- **Identity is `pad_id`** (UUID). The vault-relative `path` in the
  manifest is a hint derived from the pad's `folder` + `display_name`
  (`Projects/Launch/Launch notes.md`), sanitized so it can never
  contain `..` or escape the vault, and disambiguated with a short
  pad-id suffix when two pads would map to the same path. A plugin
  must key its local state by `pad_id` and treat `path` as a
  suggestion it may re-map.
- **`content_hash`** is the lowercase hex SHA-256 of the exact
  Markdown bytes (UTF-8). No normalization: line endings, trailing
  newline and frontmatter are part of the content.
- **`version`** is the pad's `updated_at` (the same value the v1
  `ETag` carries). It changes on metadata edits too, so use
  `content_hash` — not `version` — to decide whether Markdown moved.
- **Content is verbatim.** Wikilinks (`[[Roadmap]]`), embeds and
  frontmatter pass through untouched in both directions. The server
  never rewrites Markdown.
- **Scope of sync:** only pads the token owner owns, only
  `document` pads stored as Markdown, never trashed pads. Canvas,
  kanban, gantt, latex and database pads have no faithful Markdown
  form and are excluded rather than lossy-exported. Pads shared with
  you (including public pads) are not in the manifest in this lot.

## Endpoints

Base: `/api/v1/sync/obsidian`. Errors use the standard v1 envelope
(`detail.code` / `detail.message`, plus `detail.details` on
conflicts) — see [API.md](API.md#errors).

### GET /api/v1/sync/obsidian/manifest — scope `pads:read`

```json
{
  "generated_at": "2026-12-15T22:40:00+00:00",
  "count": 1,
  "pads": [
    {
      "pad_id": "3f9c…",
      "path": "Projects/Launch/Launch notes.md",
      "display_name": "Launch notes",
      "folder": "Projects/Launch",
      "tags": ["launch"],
      "content_hash": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      "version": "2026-12-15T08:45:00+00:00",
      "updated_at": "2026-12-15T08:45:00+00:00",
      "size_bytes": 128
    }
  ]
}
```

Entries are sorted by `path`. Content is never in the manifest.
There is no pagination in this lot; the manifest is one response.

### GET /api/v1/sync/obsidian/pads/{pad_id} — scope `pads:read`

One manifest entry plus `"content": "<markdown verbatim>"`.
`404 not_found` when the pad does not exist or is not readable by
the caller (indistinguishable, as everywhere in v1).
`422 validation_error` when the pad exists but is not a Markdown
document pad.

### PUT /api/v1/sync/obsidian/pads/{pad_id} — scope `pads:write`

```json
{ "content": "# Launch\n\nEdited in Obsidian. See [[Roadmap]].",
  "base_hash": "<content_hash last synced for this pad>" }
```

`base_hash` is **required** and must be a lowercase hex SHA-256
(`422` otherwise). It is the whole conflict strategy:

| Server state                              | Result |
| ----------------------------------------- | ------ |
| Server hash == `base_hash`                | Write applied. `200`, manifest entry + `"changed": true`, new `content_hash`/`version`. |
| Server content already == `content`       | No-op success (safe retry after a lost response). `200`, `"changed": false`. |
| Server hash != `base_hash`, content differs | **`409 conflict`**, nothing written. `detail.details` carries `server_content_hash`, `server_updated_at` and `path`. |
| Pad not readable / nonexistent            | `404 not_found`. |
| Readable but not writable (viewer share)  | `403 forbidden`. |
| Not a Markdown document pad               | `422 validation_error`. |
| Content over 2 MB                         | `422 validation_error`. |

There is **no force flag and no silent overwrite**: a push either
fast-forwards from the exact base the client synced, is already
applied, or conflicts. A write landing between the server's read and
its update also conflicts (the update is conditioned on the pad's
`updated_at`), so the guarantee holds under concurrency, not just
sequentially. Successful pushes inherit the normal pad-write side
effects: audit event, agent-write notification, webhook
`pad.updated`, cache invalidation and search reindexing. Unrelated
keys in the pad's stored data are preserved.

## Client sync algorithm (implemented by the plugin)

Per pad, the plugin stores `pad_id`, local `path`, and
`last_synced_hash`. On each sync:

1. `GET …/manifest`; hash each mapped local file.
2. For each manifest entry:
   - local hash == `last_synced_hash` == server `content_hash`:
     in sync, do nothing.
   - local unchanged, server changed: **pull**, overwrite the local
     file, set `last_synced_hash` to the server hash.
   - local changed, server unchanged
     (`content_hash == last_synced_hash`): **push** with
     `base_hash = last_synced_hash`; on `200`, update
     `last_synced_hash` to the returned `content_hash`.
   - both changed: **conflict**. Do not push. Pull the server
     version aside (`Name (Alcove conflict 2026-12-15).md` in the
     plugin), keep the local file untouched, and let the user merge.
     After merging, the plugin's explicit resolve command pushes
     with `base_hash` = the current server hash (confirmation
     required; a further server move still 409s). One conflict copy
     per server hash: the plugin records the pending server hash so
     repeated syncs do not pile up copies.
   - `409` on push (server moved between manifest and push): treat
     exactly like both-changed; re-read the manifest entry first.
3. Entries present locally but absent from the manifest (pad
   deleted/trashed server-side, or a brand-new local note) are
   **not** deleted or created automatically in this lot. Surface
   them to the user. Creating a pad from a new note is possible
   today via `POST /api/v1/pads` (`pad_type: "document"`), after
   which the pad appears in the manifest; wiring that into the
   plugin is a later lot.

Polling the manifest is the only change detection in this lot.
Webhooks (`pad.updated`, see [WEBHOOKS.md](WEBHOOKS.md)) exist
server-side but a desktop plugin has no public endpoint to receive
them; a future lot may add a long-poll or SSE change feed.

## Explicitly not in lots 1-2

- Publishing to the Obsidian community store (manual install only),
  and automatic/background sync (the plugin syncs on command).
- Attachments / embedded files sync.
- Deletions, renames and moves propagating in either direction
  (a rename server-side changes the manifest `path` hint only).
- Creating pads from new vault notes through the sync endpoints.
- Shared-with-me / public pads in the manifest.
- Three-way merge, CRDT, or any server-side auto-resolution.
- Pagination / incremental (`since=`) manifest.

## Tests

The plugin's pure logic
(`integrations/obsidian-plugin/src/sync-core.ts`: path
mapping/sanitization, manifest diff planning, conflict states,
SHA-256) is covered by
`integrations/obsidian-plugin/tests/sync-core.test.mjs` (`npm test`,
also run by the `obsidian-plugin` CI job with typecheck and bundle).
A real Obsidian install still needs a human pass.

`src/backend/tests/test_obsidian_sync.py` covers hash/path
sanitization (including traversal attempts), manifest sorting and
collision disambiguation, pull verbatim + 404 hiding, push
fast-forward / conflict-without-write / no-op retry / malformed
`base_hash`, and HTTP scope enforcement (`pads:read` cannot push).
