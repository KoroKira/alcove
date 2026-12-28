# Attachment search (#466)

Search inside PDF/DOCX attachments embedded in pads, with citations.

## What is indexed

Alcove has no file-storage upload endpoint: attachments live inline
in pad data as base64 `data:` URIs. Those bytes -- document Markdown
attachments and kanban/gantt card attachments -- are extracted
locally (pypdf per PDF page, standard-library DOCX parsing per
heading section) into `pad_attachment_chunks`, tied to the parent
pad. Indexing runs debounced after pad writes, off the event loop,
one pad at a time, independent of Ollama.

Deliberately not indexed:

- external attachment URLs (never fetched: no SSRF surface);
- the owner-only persisted ingest PDF (`/api/ingest/pdf-file/...`):
  pad readers may read the extracted note, not the owner's original
  file, so indexing it under the pad would widen access;
- version history: only current pad content is indexed, and
  removing an attachment removes its text on re-index.

## Rights

A chunk is visible exactly when its parent pad is: search joins
pads and applies the pad read boundary (owner, direct/folder
grants, legacy whitelist, public, workspace scope). Trashed pads
never match; purging a pad or erasing an account deletes its
chunks. Results carry the citation anchor (PDF page / DOCX
section), a short excerpt and the parent pad as source; the
attachment bytes are never shipped in search results.

Endpoint: `GET /api/pad/search/attachments?q=&limit=&workspace_id=`
(session auth, limit capped at 50). The command palette queries it
alongside pad search.

## Bounds

Per attachment: 2.5 MB decoded, 200 PDF pages / 20,000 DOCX
paragraphs, 200,000 characters, 160 chunks of 1,800 characters;
20 attachments per pad; DOCX zip-expansion guards. Scanned PDFs
without a text layer extract nothing (no OCR).

## Backfill

Existing pads are indexed by operator-run bounded batches
(idempotent, resumable by pad-id cursor):

    python3 scripts/backfill-attachment-search.py --dry-run
    python3 scripts/backfill-attachment-search.py --batch 50 --max-batches 20

Candidates are pads whose materialized `search_text` contains a
PDF/DOCX data-URI marker; pads without materialized search text
are indexed on their next write. Disable indexing with
`ATTACHMENT_SEARCH_INDEXING=false`.
