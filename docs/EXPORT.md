# Full user export

Alcove has an exit door: **Export all (ZIP)** in the main menu (or
`GET /api/pad/export/zip`, authenticated) downloads everything you own in
open formats. The export is owner-scoped only — never another user's data —
and contains no secrets: no API tokens, no MCP keys, no sharing whitelist,
no roles.

## Archive layout

| Path | Contents |
| --- | --- |
| `manifest.json` | Versioned index (`alcove.export/v2`): export date, counts, per-pad metadata and file paths, attachment list. |
| `user.json` | Your profile, folders and workspace settings (`alcove.user-export/v1`). |
| `README.md` | Short description of the archive, inside the archive. |
| `<folder>/<name>--<id>.md` / `.tex` | Document and LaTeX pads, directly editable. |
| `<folder>/<name>--<id>.excalidraw` | Canvas pads, Excalidraw JSON. |
| `<folder>/<name>--<id>.json` | Structured pads (kanban, gantt, database, …) as a versioned envelope. |
| `<folder>/<name>--<id>.pad.json` | Lossless envelope for document/LaTeX/canvas pads: full metadata plus the original pad data, for re-import. |
| `trash/…` | Pads currently in your trash (same layout, `deleted_at` in metadata). Pass `?include_trash=false` to skip them. Pass `?workspace_id=<id>` (issue #62) to export only your pads assigned to that workspace (membership required, non-member 404) and only flashcards sourced from an exported pad. |
| `flashcards.json` | Your FSRS review queue (`alcove.flashcards-export/v1`): question, answer, source-pad provenance and scheduling state per card. |
| `attachments/<pad-id>/…` | Attachments embedded in pad data as `data:` URIs, extracted to real files. Attachments at an external URL are listed in the manifest; the server never fetches them. |

The persisted FSRS review queue is exported as `flashcards.json` (see
above); other structured content lives inside pad data and is covered by
the envelopes. The manifest's per-pad `file` and `envelope_file`
fields point at each pad's two representations.

The archive is built by streaming pads and flashcards in batches to a
temp file on the data volume (`ALCOVE_EXPORT_TMP_DIR`, otherwise
`$SYNC_DIR/.alcove-export-tmp`) and streamed back from disk: neither
the library nor the ZIP is held in RAM, and the entry layout above is
unchanged. One export runs at a time per process; a concurrent export
request gets `429` with `Retry-After`. Restore (preview included) is
likewise single-slot and answers `429` while another restore runs.

## Restore

**Settings → Export and restore** restores an export archive in one click
(`POST /api/pad/restore`, with a dry-run at `POST /api/pad/restore/preview`
that validates the archive and reports counts, folders, errors and name
collisions before anything is written).

Restore is non-destructive by construction:

- Every pad is recreated with a fresh id, owned by the importing user;
  nothing existing is overwritten or deleted, and restoring the same
  archive twice creates copies (the report says so).
- Sharing is never restored: restored pads are private, with an empty
  whitelist, because the export carries no other users' identifiers.
- Trashed pads come back into the trash (opt-out in the preview),
  flashcards are restored with their FSRS state and provenance remapped to
  the new pad ids (duplicates skipped), and folders merge as a union.
- The whole archive is schema-validated before any write and applied in a
  single transaction: a corrupt or partial archive writes nothing.
  Uploads are capped (`RESTORE_MAX_BYTES`, default 100 MiB) and archives
  are rejected on path traversal, duplicate/encrypted entries, or
  zip-bomb expansion.

The envelopes are the restore source of truth: each one carries the pad's
metadata (name, type, folder, tags, timestamps) and its original `data`
verbatim, so embedded `data:` attachments survive the round-trip inside
the pad data; the Markdown/LaTeX/Excalidraw files also open anywhere.
Internal `![[sync:<id>]]` references between restored pads are rewritten
to the fresh ids (built before any pad is written, so order never
matters) so a synced block still resolves after the round-trip; legacy
`[[title]]` wikilinks need no such remap since they resolve by
title/folder, both of which are preserved verbatim.

## Round-trip proof (#505)

`tests/test_export_roundtrip_proof.py` exports a dummy workspace (nested
folder, tags, a title wikilink, a synced block and its host, an embedded
image and a non-image attachment) and diffs every field of the resulting
`RestorePlan` against the source, hash-verifying each attachment's bytes
rather than just checking a file exists. It needs no database and runs on
every targeted test pass. `tests/test_export_roundtrip_db.py`
(`@pytest.mark.integration`, real Postgres, same skip-without-
`TEST_DATABASE_URL` convention as every other integration test here) goes
further: it actually inserts the restored pads under a different owner
and diffs what Postgres holds, plus the cross-workspace / cross-account
non-leak checks for both export and restore.

**Known, undisputed loss**: pad version history (`pad_versions`) is never
part of the whole-user export (only the scoped folder export at
`GET /v1/folders/export.zip?include_versions=true` writes a `versions/`
entry at all) and restore never reads a `versions/` entry even when one
is present — there is no restore path for history today. This is a
documented limitation, not a silent one: the integration test above
asserts the loss explicitly rather than hiding it behind a passing
round-trip.

## Moving a whole instance

This export is per-user and secret-free by design: it does not carry other
accounts, roles, sharing, or Keycloak. To move or take over a complete
self-managed instance (accounts, roles, sharing, contents, configuration,
Keycloak), use the instance migration bundle described in
[`INSTANCE_MIGRATION.md`](INSTANCE_MIGRATION.md)
(`scripts/instance_migration.py`): export, inspect, dry-run import, then
verified import with per-table counts.
