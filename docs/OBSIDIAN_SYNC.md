# Obsidian sync — protocol and plugin (issue #64)

Status: **server API (lot 1) + Obsidian plugin client (lot 2) +
attachments sync (lot 3)**. The plugin lives in
[`integrations/obsidian-plugin/`](../integrations/obsidian-plugin/)
(manual install only, not published to the Obsidian community store;
see its README). The scope stays deliberately bounded: manifest,
pull, push with optimistic concurrency, attachments included, for the
caller's **own Markdown document pads** only.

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
  Markdown bytes (UTF-8) in **canonical server form** (attachments
  embedded as data URIs, see below). No normalization: line endings,
  trailing newline and frontmatter are part of the content. A client
  must canonicalize its vault form before hashing, or a note with
  attachments would never compare equal.
- **`version`** is the pad's `updated_at` (the same value the v1
  `ETag` carries). It changes on metadata edits too, so use
  `content_hash` — not `version` — to decide whether Markdown moved.
- **Content is verbatim.** Wikilinks (`[[Roadmap]]`), embeds and
  frontmatter pass through untouched in both directions. The server
  never rewrites Markdown. The one transformation is at the vault
  boundary, done by the plugin: attachment references (below).
- **Attachments have two forms.** Alcove has no file-storage upload
  endpoint, so a document pad's attachments live inline in the
  Markdown as base64 `data:` URIs (the paste-image path and the vault
  importer embed that way). That inline form is canonical on the
  server. In the vault, the same attachment is a real file plus an
  ordinary link. Pull extracts, push re-embeds; the bytes are the
  same either way.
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
      "size_bytes": 128,
      "attachments": [
        {
          "name": "photo.png",
          "mime": "image/png",
          "size_bytes": 48213,
          "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          "occurrences": 1
        }
      ],
      "attachment_warnings": []
    }
  ]
}
```

Entries are sorted by `path`. Content is never in the manifest, and
neither are attachment bytes: `attachments` is an inventory
(deduplicated by `sha256`, `occurrences` counts embeds of the same
bytes, `name` is a traversal-safe hint from the Markdown label +
MIME). `attachment_warnings` carries machine-readable codes for
embedded data URIs that cannot sync as files (see Attachments).
There is no pagination in this lot; the manifest is one response.

### GET /api/v1/sync/obsidian/pads/{pad_id} — scope `pads:read`

One manifest entry plus `"content": "<markdown verbatim>"` in
canonical form (attachments inline as data URIs).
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
| New attachment unsupported/malformed/oversized | `422 validation_error`, `detail.details.attachment_problems` lists the codes, nothing written. |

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

1. `GET …/manifest`; canonicalize each mapped local file (embed its
   referenced attachment files as data URIs) and hash that. An
   attachment file edited locally therefore counts as a local change,
   and a note whose attachments did not move is a noop.
2. For each manifest entry:
   - local hash == `last_synced_hash` == server `content_hash`:
     in sync, do nothing.
   - local unchanged, server changed: **pull**, extract the server
     attachments to vault files, overwrite the local file with the
     vault form, set `last_synced_hash` to the server hash.
   - local changed, server unchanged
     (`content_hash == last_synced_hash`): **push** with
     `base_hash = last_synced_hash`; on `200`, update
     `last_synced_hash` to the returned `content_hash`.
   - both changed: **conflict**. Do not push. Pull the server
     version aside (`Name (Alcove conflict 2026-12-15).md` in the
     plugin, attachments extracted to hash-named files so they cannot
     collide with the local ones), keep the local file untouched, and
     let the user merge.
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
4. A pad already in sync whose vault file still carries inline data
   URIs (synced before lot 3) is upgraded in place: attachments are
   extracted to files and links rewritten. Canonical content is
   unchanged, so this is not a sync change.

## Attachments (lot 3)

Bounds are explicit and identical in the importer, the backend and
the plugin. Anything past a bound keeps its original link verbatim
and is reported; it is never dropped, truncated or guessed.

| Bound | Value |
| ----- | ----- |
| Decoded size per attachment | 1,400,000 bytes |
| Canonical Markdown the plugin will push | 1,900,000 chars (server hard cap 2,000,000) |
| Embedded attachment occurrences per pad | 100 |
| MIME types | `image/png`, `image/jpeg`, `image/gif`, `image/webp`, `image/avif`, `image/bmp`, `application/pdf`, `audio/mpeg`, `audio/wav`, `audio/ogg`, `video/mp4`, `video/webm` |

The MIME set is exactly what the Markdown sanitizer renders and the
importer embeds. Script-bearing types (`image/svg+xml`, `text/html`)
are excluded. Attachments over the decoded bound need server file
storage, which does not exist yet; they stay inline on the server /
as a vault file + link, with a warning, until that lot lands.

**Pull (extract).** Each supported data URI becomes a file in the
attachment folder (plugin setting, default `attachments/` next to the
note) named `<label-stem>-<sha256[:12]>.<ext-from-MIME>`: the hash
suffix makes extraction idempotent and collision-free, the sanitized
stem + forced extension can never traverse or smuggle a type, and an
existing file with different bytes is never overwritten (a numbered
variant is written and the link rewritten, with a report line).
Identical bytes embedded several times extract to one file.
Unsupported, non-base64, malformed or oversized data URIs stay
verbatim inline in the vault note, with a warning, so pull → push
stays byte-identical.

**Push (embed).** Markdown image/links and Obsidian wikilink
embeds/links (`![[photo.png]]`, `[[doc.pdf|label]]`) referencing a
vault file are embedded as data URIs. Resolution is Obsidian-style:
relative to the note, then vault root, then a unique basename;
`..` may climb inside the vault but never escape it, and an ambiguous
basename is reported instead of guessed. External URLs, anchors and
note links are untouched. A wikilink embed becomes a Markdown
image/link on the server (same normalization as the importer); an
Obsidian display-size label (`![[photo.png|300]]`) becomes the image
label, the size itself is not preserved server-side.

**No silent loss on push.** If a reference cannot be embedded
(missing, ambiguous, oversized, unsupported type, note full), the
plugin blocks that pad's push and reports why, instead of replacing
embedded bytes on the server with a reference Alcove cannot resolve
(the deleted-attachment-file case). The one exception: a reference
already present verbatim in the server content (a pre-existing
broken/oversized link, e.g. from the importer) does not block;
pushing keeps it as-is. The backend mirrors this: newly introduced
unsupported/malformed/oversized data URIs are `422`, pre-existing
ones are grandfathered and surface as `attachment_warnings`
(`unsupported_mime:…`, `unsupported_encoding:…`,
`malformed_data_uri:…`, `oversized_attachment:<name>:<bytes>`,
`too_many_attachments:<count>`).

**Deletions do not propagate**, attachment files included: removing
an embed from a note pushes the note without it, but the vault file
stays (orphaned files are the user's to clean), and deleting a vault
attachment file blocks the push as above rather than deleting the
server bytes.

Polling the manifest is the only change detection in this lot.
Webhooks (`pad.updated`, see [WEBHOOKS.md](WEBHOOKS.md)) exist
server-side but a desktop plugin has no public endpoint to receive
them; a future lot may add a long-poll or SSE change feed.

## Explicitly not in lots 1-3

- Publishing to the Obsidian community store (manual install only),
  and automatic/background sync (the plugin syncs on command).
- Server file storage for attachments over the 1.4 MB inline bound
  (and therefore syncing vault files over that bound).
- Deletions, renames and moves propagating in either direction,
  attachment files included (a rename server-side changes the
  manifest `path` hint only; orphaned vault attachment files are
  kept).
- Creating pads from new vault notes through the sync endpoints.
- Shared-with-me / public pads in the manifest.
- Three-way merge, CRDT, or any server-side auto-resolution.
- Pagination / incremental (`since=`) manifest.

## Tests

The plugin's pure logic
(`integrations/obsidian-plugin/src/sync-core.ts`: path
mapping/sanitization, manifest diff planning, conflict states,
SHA-256, attachment extract/embed, base64, resolution, push-blocking
warnings) is covered by
`integrations/obsidian-plugin/tests/sync-core.test.mjs` (`npm test`,
also run by the `obsidian-plugin` CI job with typecheck and bundle),
including a byte-identical pull → push round-trip. A real Obsidian
install still needs a human pass.

`src/backend/tests/test_obsidian_sync.py` covers hash/path
sanitization (including traversal attempts), manifest sorting and
collision disambiguation, pull verbatim + 404 hiding, push
fast-forward / conflict-without-write / no-op retry / malformed
`base_hash`, HTTP scope enforcement (`pads:read` cannot push), and
the attachment inventory/warnings plus push validation (new
unsupported/malformed/oversized data URIs rejected without a write,
pre-existing ones grandfathered).
