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
| `trash/…` | Pads currently in your trash (same layout, `deleted_at` in metadata). Pass `?include_trash=false` to skip them. |
| `flashcards.json` | Your FSRS review queue (`alcove.flashcards-export/v1`): question, answer, source-pad provenance and scheduling state per card. |
| `attachments/<pad-id>/…` | Attachments embedded in pad data as `data:` URIs, extracted to real files. Attachments at an external URL are listed in the manifest; the server never fetches them. |

The persisted FSRS review queue is exported as `flashcards.json` (see
above); other structured content lives inside pad data and is covered by
the envelopes. The manifest's per-pad `file` and `envelope_file`
fields point at each pad's two representations.

## Restore

The envelopes are the restore source of truth: each one carries the pad's
metadata (name, type, folder, tags, timestamps) and its original `data`
verbatim. A one-click import endpoint is tracked separately; until then the
Markdown/LaTeX/Excalidraw files open anywhere, and the JSON envelopes keep
everything needed to rebuild the workspace without loss.
