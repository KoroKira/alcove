# Alcove public API — v1

The versioned REST API for external tools: scripts, the
[Alcove CLI](../cli/README.md), and integrations. Everything under
`/api/v1` is the public contract described here.

> **Scope of this document.** Only `/api/v1` is a public, versioned
> surface. The other `/api/*` routes (auth, workspace, AI, ingest, …) are
> internal to the web app and may change or disappear without notice —
> do not build on them. For AI agents, see the MCP server instead:
> [docs/MCP.md](MCP.md).

## Base URL and format

- Base URL: your Alcove origin, e.g. `https://alcove.example.com`
  (self-hosted) — all paths below are relative to it.
- Requests and responses are JSON (`Content-Type: application/json`),
  except `204` responses, which have no body.
- IDs are UUIDs. Timestamps are ISO 8601 UTC strings
  (e.g. `2026-12-15T08:45:00+00:00`).
- Unknown fields in request bodies are rejected (`422`), not ignored.
- There is no pagination today: list endpoints return the full list.
  Search is the one exception, with an explicit `limit` (see below).

The backend also serves FastAPI's generated OpenAPI schema at
`/openapi.json` (UI at `/docs`). It covers *all* routes including
internal ones, so it is handy for exploration but is **not** the
stability contract — this document is.

## Authentication: scoped API tokens

External clients authenticate with a **scoped API token**:

```http
Authorization: Bearer alcove_at_<prefix>_<secret>
```

### Creating a token

In the web app: **Settings → API tokens → Create token**. Give it a
name, pick the scopes it needs (at least one), and an expiry
(1–365 days, 90 by default). The secret is shown **once** at creation;
only a hash is stored server-side, so a lost token cannot be recovered —
revoke it and create a new one. Tokens can be listed and revoked from
the same Settings section; revocation takes effect immediately.

Token management is deliberately **session-only**: an API token can
never create, list, or revoke tokens, even with every scope (the
`/api/v1/tokens` endpoints return `403 session_required` for token
auth). This bounds the blast radius of a leaked token. The single
exception is delegation (#275, below): a token may mint a bounded
delegate *of itself*, never of another token.

### Delegation: bounded sub-tokens (#275)

With **Allow delegation to a sub-agent** enabled on a token (off by
default, owner-controlled in Settings or via
`PATCH /api/v1/tokens/{id}/delegation`), that token can mint a
delegate token inside its own mandate:
`POST /api/v1/tokens/{id}/delegate` with the parent token itself as
the Bearer credential (the browser-session owner can call it too).
The delegate's scopes must be a subset of the parent's, its daily
budgets never higher (an unlimited delegate under a capped parent is
refused; omitted budgets are inherited), it always expires within
90 days and never after the parent, and it inherits the workspace
binding and approval mode exactly. Depth is capped at 3, with at
most 10 active delegates per token. Escalation attempts return
`422` with a machine-readable `code` (`scope_escalation`,
`budget_escalation`, `expiry_escalation`, `delegation_not_allowed`,
…) and are recorded as denials in the agent journal, alongside every
mint and cascade revocation with its mandate link. **Revoking a
parent token cascade-revokes its whole delegate subtree**,
immediately; authentication also re-walks the mandate chain, so a
delegate dies with its parent even if a cascade was missed.

### Scopes

Grant the minimum a tool needs:

| Scope         | Grants                                                        |
| ------------- | ------------------------------------------------------------- |
| `me:read`     | Read your profile (`GET /api/v1/me`)                          |
| `pads:read`   | List pads and read pad metadata/content                       |
| `pads:write`  | Create pads, replace pad content, edit pad metadata           |
| `pads:share`  | List/add/remove pad members, change the sharing policy        |
| `search:read` | Search pad names and content                                  |
| `capture:write` | Create captured pads, list destination titles, append clips (`/api/v1/capture*`) |

A token only ever acts as its owner, and only on pads that owner can
already access — scopes narrow permissions, they never widen them.
A browser session (cookie) is also accepted on `/api/v1` and is not
scope-limited; that is how the web app itself calls these endpoints.

Keep tokens out of shell history, URLs, and source control. The CLI
reads its token from the `ALCOVE_API_TOKEN` environment variable or a
config file for exactly this reason (see [CLI](#the-alcove-cli)).

## Conventions

### Optimistic concurrency (`ETag` / `If-Match`)

Pad reads and writes return an `ETag` header holding the pad's
`updated_at` timestamp, quoted: `ETag: "2026-12-15T08:45:00+00:00"`.

Writes that replace existing state — `PUT …/content` and
`PATCH /api/v1/pads/{pad_id}` — **require** `If-Match` with the ETag
from your last read:

- Missing `If-Match` → `428 precondition_required`.
- `If-Match: *` is not accepted → `422 validation_error`.
- Stale `If-Match` (someone else saved first) → `409 conflict`, with
  `details.server_updated_at` in the error body. Re-read the pad,
  merge, and retry with the fresh ETag.

### Idempotency (`Idempotency-Key`)

`POST /api/v1/pads`, `PUT …/content`, and `PATCH /api/v1/pads/{pad_id}`
accept an optional `Idempotency-Key` header (1–200 characters). Keys
are scoped per credential (API token, else browser session), per user
and per operation — the same key string under two tokens is two
logical operations:

- Same key + same request → the original response is replayed
  (`POST /pads` then returns `200` instead of `201`); no duplicate pad.
- Same key + different request → `409 conflict`.
- Same key while the first request is still in flight → `409 conflict`.
- Keys expire 7 days after the first call; an expired key may be
  reused for a new operation and its record is purged.

Use a fresh UUID per logical operation and reuse it only for retries
of that operation. The MCP write tools expose the same contract as an
`idempotency_key` argument (see MCP.md).

### Workspaces: one pad, one home (`?workspace_id=`)

Strict model (issue #62, decision 2026-12-16): **a pad belongs to
exactly one workspace** and is never shared between workspaces. Pad
summaries carry `workspace_id`. Creation assigns the home:
`POST /api/v1/pads` accepts an optional `workspace_id` (editor role
required there; non-member `404`, viewer `403`); absent, the pad
lands in the caller's active workspace, else their default one.
`PATCH /api/v1/pads/{id}` with `workspace_id` moves a pad (owner
only, editor role in the target) — the home changes, it never
multiplies.

`GET /api/v1/me`, `GET /api/v1/pads` and `GET /api/v1/search` accept an
optional `workspace_id` query parameter. When present, only pads
assigned to that workspace are returned; the caller must be a member
of the workspace, otherwise the response is `404 not_found` (a
non-member cannot tell whether the workspace exists). When absent,
the view is global: every pad the caller may read is returned.
Scoping only narrows the readable set — workspace membership alone
does not grant reading another member's pad, the sharing model below
still decides that. The same optional parameter exists on the
internal read endpoints (`/api/pad/search`, `graph`, `previews`,
`activity`, `trash`, `duplicates`, `cluster-suggestions`,
`export/zip`, `/api/ai/rag/indexable-list`) and as a `workspace_id`
field on `POST /api/ai/rag/knn` and `POST /api/ai/related-pads`; MCP
read tools take a `workspace_id` argument (see MCP.md,
`list_workspaces`).

**Workspace-bound tokens**: `POST /api/v1/tokens` accepts an optional
`workspace_id` binding the token to that single workspace (member
required, editor for write scopes). A bound token is confined to
that home on every endpoint — lists/search are forced to it, pads
living elsewhere are `404`, creation lands there, folder sharing is
refused — whatever `?workspace_id=` says. Losing membership kills
the token; a viewer downgrade drops its write scopes. Unbound tokens
keep the historical behaviour. MCP keys support the same binding
(see MCP.md).

### Size limits

Pad content is capped at **2 MB** of JSON per write (initial `content`
on creation included). Over the limit → `422 validation_error`.

### Rate limits and per-token daily budgets

Two independent layers:

- A generous per-client-IP token bucket covers `/api/*` and `/mcp`
  (abuse dampening, not a quota). Exhausting it returns `429` with a
  `Retry-After` header.
- **Per-token daily budgets** (issue #262): each API token — and each
  MCP key, see MCP.md — may carry optional ceilings for calls, writes
  and pads created per UTC day (`daily_call_limit`,
  `daily_write_limit`, `daily_pad_limit`; `null`, the default, means
  unlimited). They are set at creation or edited later in
  **Settings → API tokens** (or `PATCH /api/v1/tokens/{id}/budgets`).
  Every authenticated request charges 1 call; a non-GET request also
  charges 1 write; `POST /api/v1/pads` also charges 1 pad.
  `POST /api/v1/pads/batch` is the one exception: it charges
  `writes = len(operations)` instead of 1, since each item is its own
  independent write. A charge
  that would cross a ceiling is refused whole (nothing is counted,
  nothing executes) with `429`, `Retry-After` until the next UTC
  midnight, and `detail.code = "budget_exceeded"` plus
  `detail.budget` (`calls`/`writes`/`pads`), `detail.limit`,
  `detail.used` and `detail.resets_at`. The owner gets an in-app
  notification when a ceiling crosses 80 % and when it reaches
  100 %; refusals are audit-logged. Token listings expose the
  ceilings and today's counters (`calls_today`, `writes_today`,
  `pads_today`, `budget_resets_at`) for the Settings gauge.

Clients should treat `429` as retryable after `Retry-After`; a
`budget_exceeded` 429 will keep failing until `resets_at` unless the
owner raises the ceiling.

## Errors

Errors use a consistent envelope:

```json
{
  "detail": {
    "code": "insufficient_scope",
    "message": "Scope 'search:read' is required",
    "required_scope": "search:read"
  }
}
```

Branch on `detail.code`, not on the human-readable `message`.

| Status | `code`                  | Meaning                                                                 |
| ------ | ----------------------- | ----------------------------------------------------------------------- |
| 401    | `unauthenticated`       | Missing/malformed `Authorization`, or invalid/expired/revoked token. `WWW-Authenticate: Bearer` is returned. |
| 403    | `insufficient_scope`    | Token lacks the endpoint's scope; `detail.required_scope` names it.     |
| 403    | `session_required`      | Token auth used on a session-only endpoint (`/api/v1/tokens*`).         |
| 403    | `forbidden`             | Authenticated, but not allowed (e.g. writing a pad you cannot edit, managing sharing on a pad you do not own). |
| 404    | `not_found`             | Resource does not exist — or, on pad reads, is not visible to you: private pads are indistinguishable from nonexistent ones. |
| 409    | `conflict`              | Stale `If-Match` (`details.server_updated_at` included), or idempotency-key reuse with a different/in-flight request. |
| 422    | `validation_error`      | Semantically invalid request (bad scope name, owner added as member, over size limit, …). |
| 428    | `precondition_required` | `If-Match` missing on a pad write.                                      |
| 429    | `budget_exceeded`       | The token's daily budget for `detail.budget` is reached; `Retry-After` and `detail.resets_at` say when it resets. |

Two exceptions to the envelope, both from layers outside `/api/v1`
itself:

- Malformed request bodies (wrong types, unknown fields, missing
  required fields) fail FastAPI/Pydantic validation before reaching
  the handler and return `422` with `detail` as a **list** of
  `{loc, msg, type}` objects.
- On a read-only public demo instance, mutating requests are rejected
  with `403` and `{"detail": "Public demo is read-only"}`.

## Endpoint inventory

The table between the markers is machine-checked against the FastAPI
router by `src/backend/tests/test_api_docs_inventory.py`: adding,
removing, or re-scoping a `/api/v1` route without updating this
document fails CI. `session` means interactive browser session only
(no token scope exists for it).

<!-- api-v1-inventory:start -->
| Method | Path | Scope |
| ------ | ---- | ----- |
| GET | `/api/v1/me` | `me:read` |
| GET | `/api/v1/pads` | `pads:read` |
| POST | `/api/v1/pads` | `pads:write` |
| GET | `/api/v1/pads/{pad_id}` | `pads:read` |
| GET | `/api/v1/pads/{pad_id}/content` | `pads:read` |
| PUT | `/api/v1/pads/{pad_id}/content` | `pads:write` |
| PATCH | `/api/v1/pads/{pad_id}` | `pads:write` |
| POST | `/api/v1/pads/{pad_id}/archive` | `pads:write` |
| POST | `/api/v1/pads/{pad_id}/restore-archive` | `pads:write` |
| GET | `/api/v1/pads/{pad_id}/versions` | `pads:read` |
| GET | `/api/v1/pads/{pad_id}/versions/{version_id}` | `pads:read` |
| POST | `/api/v1/pads/{pad_id}/versions/{version_id}/restore` | `pads:write` |
| POST | `/api/v1/pads/batch` | `pads:write` |
| GET | `/api/v1/pads/{pad_id}/members` | `pads:share` |
| PUT | `/api/v1/pads/{pad_id}/members/{user_id}` | `pads:share` |
| DELETE | `/api/v1/pads/{pad_id}/members/{user_id}` | `pads:share` |
| PUT | `/api/v1/pads/{pad_id}/sharing` | `pads:share` |
| POST | `/api/v1/pads/{pad_id}/members/by-identity` | `pads:share` |
| GET | `/api/v1/pads/{pad_id}/my-role` | `pads:read` |
| POST | `/api/v1/folders/rename` | `pads:write` |
| POST | `/api/v1/folders/delete` | `pads:write` |
| GET | `/api/v1/folders/export.zip` | `pads:read` |
| GET | `/api/v1/folders/{folder}/members` | `pads:share` |
| PUT | `/api/v1/folders/{folder}/members/{user_id}` | `pads:share` |
| POST | `/api/v1/folders/{folder}/members/by-identity` | `pads:share` |
| DELETE | `/api/v1/folders/{folder}/members/{user_id}` | `pads:share` |
| POST | `/api/v1/pads/{pad_id}/share-links` | `pads:share` |
| GET | `/api/v1/pads/{pad_id}/share-links` | `pads:share` |
| POST | `/api/v1/folders/{folder}/share-links` | `pads:share` |
| GET | `/api/v1/folders/{folder}/share-links` | `pads:share` |
| DELETE | `/api/v1/share-links/{link_id}` | `pads:share` |
| GET | `/api/v1/search` | `search:read` |
| POST | `/api/v1/search/exact` | `pads:read` |
| POST | `/api/v1/capture` | `capture:write` |
| GET | `/api/v1/capture/destinations` | `capture:write` |
| GET | `/api/v1/browsing-index` | `pads:read` |
| POST | `/api/v1/tokens` | `session` |
| GET | `/api/v1/tokens` | `session` |
| DELETE | `/api/v1/tokens/{token_id}` | `session` |
| PATCH | `/api/v1/tokens/{token_id}/budgets` | `session` |
| PATCH | `/api/v1/tokens/{token_id}/approval` | `session` |
| PATCH | `/api/v1/tokens/{token_id}/delegation` | `session` |
| POST | `/api/v1/tokens/{token_id}/delegate` | `session-or-parent-token` |
| GET | `/api/v1/sync/obsidian/manifest` | `pads:read` |
| GET | `/api/v1/sync/obsidian/pads/{pad_id}` | `pads:read` |
| PUT | `/api/v1/sync/obsidian/pads/{pad_id}` | `pads:write` |
<!-- api-v1-inventory:end -->

Shared shapes used below:

**PadSummary** — pad metadata (no content):

```json
{
  "id": "3f9c…", "owner_id": "7a1e…", "display_name": "Notes",
  "created_at": "2026-12-01T10:00:00+00:00",
  "updated_at": "2026-12-15T08:45:00+00:00",
  "sharing_policy": "private", "theme": null, "is_scratch": false,
  "pad_type": "document", "tags": [], "folder": null,
  "thumbnail_url": null, "source_url": null
}
```

`pad_type` is one of `canvas`, `document`, `kanban`, `gantt`,
`latex`, `database`. `sharing_policy` is `private`, `whitelist`, or
`public`. Nullable fields are present with `null`, never omitted.

## Endpoints

Examples assume:

```bash
export ALCOVE_BASE_URL="https://alcove.example.com"
export ALCOVE_API_TOKEN="alcove_at_…"   # from Settings → API tokens
```

### GET /api/v1/me

Scope: `me:read`. Your profile plus every pad you can access
(owned, shared with you, and public pads), as PadSummary objects.

```bash
curl -s "$ALCOVE_BASE_URL/api/v1/me" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN"
```

```json
{
  "id": "7a1e…", "username": "alice", "email": "alice@example.com",
  "email_verified": true, "name": "Alice Example",
  "given_name": "Alice", "family_name": "Example", "roles": [],
  "last_selected_pad": null, "folders": ["Work"], "pads": [ /* PadSummary… */ ]
}
```

### GET /api/v1/pads

Scope: `pads:read`. All pads accessible to you (same visibility rule
as `/me`), oldest first, as an array of PadSummary. No pagination.

```bash
curl -s "$ALCOVE_BASE_URL/api/v1/pads" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN"
```

### POST /api/v1/pads

Scope: `pads:write`. Create a pad you own, `private` by default.
Supports `Idempotency-Key` (replay returns `200`, first success
`201`). The response is the PadSummary, with an `ETag` header.

| Field          | Type   | Notes                                                                 |
| -------------- | ------ | --------------------------------------------------------------------- |
| `display_name` | string | Required, 1–100 chars (whitespace collapsed).                         |
| `pad_type`     | string | `canvas` (default), `document`, `kanban`, `gantt`, `latex`, `database`. |
| `content`      | string | Optional initial content, max 2 MB. Only used for `document` pads (stored as Markdown); other types start from their empty template. |

```bash
curl -s -X POST "$ALCOVE_BASE_URL/api/v1/pads" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"display_name": "Idées", "pad_type": "document", "content": "# Idées\n"}'
```

### GET /api/v1/pads/{pad_id}

Scope: `pads:read`. PadSummary plus content in one call, with an
`ETag` header. `404 not_found` if the pad does not exist or is not
visible to you.

```bash
curl -si "$ALCOVE_BASE_URL/api/v1/pads/$PAD_ID" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN"
```

```json
{
  "pad": { /* PadSummary */ },
  "content": {
    "pad_id": "3f9c…", "pad_type": "document",
    "updated_at": "2026-12-15T08:45:00+00:00",
    "data": { "content": "# Idées\n", "format": "markdown",
              "updated_at": "2026-12-15T08:45:00+00:00" }
  }
}
```

The `data` object is the pad-type-specific content (see
`PUT …/content`).

### GET /api/v1/pads/{pad_id}/content

Scope: `pads:read`. Content only (the `content` object above), with
an `ETag` header. Same `404` behaviour as the combined read.

### PUT /api/v1/pads/{pad_id}/content

Scope: `pads:write`. **Replaces the pad's whole content** — this is
not a merge. Requires `If-Match` (see
[optimistic concurrency](#optimistic-concurrency-etag--if-match));
supports `Idempotency-Key`. You need write access to the pad
(owner/editor), not just read.

Body: `{"data": { … }}` where `data` is the pad-type-specific object,
max 2 MB of JSON. Shapes by type (unknown extra keys are tolerated
and preserved; the server stamps a schema version):

- `document`: `{"content": "<markdown>", "format": "markdown"}`
- `kanban`: `{"columns": [{"id": "col-1", "title": "À faire", "cards": []}, …]}`
- `gantt`: `{"tasks": []}`
- `latex`: `{"source": "<tex>"}`
- `database`: `{"columns": [], "rows": [], "groupBy": null}`
- `canvas`: `{"files": {}, "elements": [], "appState": {}}` — the
  Excalidraw scene. Prefer reading a canvas pad and sending back a
  modified copy of its `data` over constructing one from scratch.

Response `200`: `{"ok": true, "pad_id": "…", "updated_at": "…"}` plus
the new `ETag` header.

```bash
# 1. Read, keeping the ETag
ETAG=$(curl -si "$ALCOVE_BASE_URL/api/v1/pads/$PAD_ID/content" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  | awk 'tolower($1)=="etag:"{print $2}' | tr -d '\r')

# 2. Replace content, guarded by that ETag
curl -s -X PUT "$ALCOVE_BASE_URL/api/v1/pads/$PAD_ID/content" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -H "If-Match: $ETAG" \
  -d '{"data": {"content": "# Idées\n\n- scanner de briques\n", "format": "markdown"}}'
```

### History, archive, restore (git-like)

Every content write (`PUT …/content`, capture append, Obsidian push,
MCP edit/replace) first snapshots the previous data as an immutable
version (author, timestamp, optional `reason` in the PUT body, never
pruned); the response carries `previous_version_id`.
`POST …/archive` with `{"confirm": true, "reason": "…"}` and `If-Match`
moves an owned pad to trash (tombstone: content + history intact,
out of search/graph/lists, recoverable via `POST …/restore-archive`
with `{"confirm": true}`); permanent purge is not in the API.
`GET …/versions` / `GET …/versions/{id}` are owner/admin-only (old
versions may hold pre-de-identification content).
`POST …/versions/{id}/restore` with `{"confirm": true}` and `If-Match`
restores a version after snapshotting the current state.
Rename is `PATCH /api/v1/pads/{pad_id}` with `{"display_name": "…"}`.
Sharing visibility/revocation: `GET/PUT/DELETE …/members`,
`PUT …/sharing`, `GET/POST …/share-links`,
`DELETE /api/v1/share-links/{link_id}` (scope `pads:share`).

### POST /api/v1/pads/{pad_id}/archive

Owner only, `If-Match` required, body `{"confirm": true, "reason": "…"}`.
Tombstone to trash; see History above.

### POST /api/v1/pads/{pad_id}/restore-archive

Owner only, body `{"confirm": true}`; content/history untouched.

### GET /api/v1/pads/{pad_id}/versions

Owner/admin only; immutable history metadata, newest first.

### GET /api/v1/pads/{pad_id}/versions/{version_id}

Owner/admin only; full historical data.

### POST /api/v1/pads/{pad_id}/versions/{version_id}/restore

`If-Match` required, body `{"confirm": true, "reason": "…"}`; current
state is snapshotted first (`pre-restore`).

### POST /api/v1/pads/batch

Scope: `pads:write`. Up to 100 independent pad writes in one call
(issue #459). Each item commits or is refused on its own — **never
all-or-nothing**: a conflicting or refused item never undoes another
item's write. Supports `Idempotency-Key` (replayed per item, derived
from the header; see below) and approval-mode (one proposal for the
whole call).

Body:

```json
{
  "confirm": true,
  "reason": "optional batch-wide reason, overridden per item",
  "operations": [
    {"op": "replace", "pad_id": "…", "expected_updated_at": "…",
     "content": "# Nouveau\n"},
    {"op": "archive", "pad_id": "…", "expected_updated_at": "…"},
    {"op": "rename", "pad_id": "…", "expected_updated_at": "…",
     "display_name": "Nouveau titre"},
    {"op": "organize", "pad_id": "…", "expected_updated_at": "…",
     "folder": "Maker", "add_tags": ["lego"]}
  ]
}
```

| Field | Type | Notes |
| ----- | ---- | ----- |
| `operations` | array, 1–100 items | See below. |
| `confirm` | `true` | Required. |
| `reason` | string, ≤500 chars | Batch-wide default; an item's own `reason` overrides it. |

Each item: `op` (`replace`/`archive`/`rename`/`organize`), `pad_id`,
`expected_updated_at` (required, as returned by a previous read —
optimistic concurrency per item), and the fields that `op` uses —
extra or missing fields refuse that one item, not the call.
`replace` takes exactly one of `content` (document pads, full
Markdown) or `data` (any pad type, the same structured object as
`PUT …/content`). `rename` takes `display_name`. `organize` takes at
least one of `display_name`/`folder`/`add_tags`/`tags`/`workspace_id`
(`tags` replaces the list, `add_tags` merges, capped at 20). `archive`
takes no extra field. A `pad_id` repeated later in the list is
refused (`duplicate_pad`); its first occurrence still runs.

Before any item runs, the whole call is refused (`422`) if
`operations` is empty or has more than 100 items, or if the combined
size of every item's `content`/`data` exceeds 8 MB.

Response `200`:

```json
{
  "results": [
    {"index": 0, "pad_id": "…", "op": "replace", "status": "success",
     "updated_at": "…", "previous_version_id": "…", "replayed": false},
    {"index": 1, "pad_id": "…", "op": "archive", "status": "conflict",
     "code": "conflict", "message": "…", "server_updated_at": "…"},
    {"index": 2, "pad_id": "…", "op": "rename", "status": "refused",
     "code": "not_found_or_denied", "message": "Pad not found or access denied."}
  ],
  "summary": {"total": 3, "succeeded": 1, "conflicts": 1, "refused": 1}
}
```

`status` is `success`, `conflict`, or `refused`. A pad you may not
write — because it does not exist, you cannot even read it, or you
can read but not write it (e.g. an editor on `archive`, owner-only) —
always refuses with the same `not_found_or_denied` code and message,
so a caller can never tell these apart. Budget: an authenticated API
token is charged `writes = len(operations)` for this call, not 1.

```bash
curl -s -X POST "$ALCOVE_BASE_URL/api/v1/pads/batch" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"confirm": true, "operations": [
        {"op": "archive", "pad_id": "'"$PAD_ID"'", "expected_updated_at": "'"$ETAG_VALUE"'"}
      ]}'
```

### PATCH /api/v1/pads/{pad_id}

Scope: `pads:write`. Edit pad metadata. Requires `If-Match`;
supports `Idempotency-Key`. At least one field is required; omitted
fields are untouched.

| Field          | Type           | Notes                                  |
| -------------- | -------------- | -------------------------------------- |
| `display_name` | string         | 1–100 chars; cannot be `null`.         |
| `theme`        | string \| null | `"light"`, `"dark"`, or `null` (follow app theme). |
| `tags`         | string[]       | Max 20 tags, each truncated to 50 chars; empty tags dropped. |
| `folder`       | string \| null | Max 80 chars; `null`/empty clears the folder. |

Response `200`: `{"ok": true, "pad_id": "…", "updated_at": "…", …changed fields}`
plus the new `ETag` header.

```bash
curl -s -X PATCH "$ALCOVE_BASE_URL/api/v1/pads/$PAD_ID" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -H "If-Match: $ETAG" \
  -d '{"tags": ["lego", "capteurs"], "folder": "Maker"}'
```

### Sharing model (issue #63)

Roles, weakest to strongest: `viewer` (read), `commenter` (read +
comment), `editor` (read + comment + write), `admin` (editor + manage
sharing), `owner` (admin + delete). Grants exist per pad and per
folder: a folder grant is inherited by every pad of yours in that
folder, and a direct pad grant overrides the inherited one for that
pad (it can raise or lower it). Every grant accepts an optional
`expires_at`; expired grants authorize nothing. Sharing management
requires the `admin` role or ownership. Every permission change writes
an audit entry.

The `comment` action is enforced on the pad comment routes (#73):
posting, replying and editing your own comment need `commenter` or
above (direct or inherited, expiry respected); `viewer` is read-only
and a public-pad reader without a grant cannot post. Viewers granted
before fine-grained roles existed were promoted to `commenter` by the
migration, because they could already comment; downgrade a grant to
`viewer` to revoke commenting. Resolving a thread needs authorship or
the `write` action (editor, admin, owner). Guest share links carry at
most `commenter`: a `viewer` link reads the pad and its comment
threads, a `commenter` link also posts comments under a typed display
name, both without an account (see Guest share links below).

### GET /api/v1/pads/{pad_id}/members

Scope: `pads:share`. Direct members of a pad you own or administer,
oldest first, followed by inherited folder grants (`"source":
"folder"`; direct grants carry `"source": "pad"`):

```json
[{ "id": "…", "pad_id": "…", "folder": null, "user_id": "…",
   "username": "…", "email": "…", "name": "…", "role": "editor",
   "source": "pad", "expires_at": null,
   "created_at": "2026-12-15T08:45:00+00:00" }]
```

`role` is `owner`, `admin`, `editor`, `commenter`, or `viewer`.

### PUT /api/v1/pads/{pad_id}/members/{user_id}

Scope: `pads:share`. Add a member or change their role (upsert).
Owner or admin. Body `user_id` must match the path. Optional
`expires_at` (ISO 8601, must be in the future; `null` clears expiry).

```bash
curl -s -X PUT "$ALCOVE_BASE_URL/api/v1/pads/$PAD_ID/members/$USER_ID" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"user_id\": \"$USER_ID\", \"role\": \"viewer\"}"
```

`role` is `viewer`, `commenter`, `editor`, or `admin` (the owner
cannot be re-added, `422 validation_error`). Returns the member object.

### POST /api/v1/pads/{pad_id}/members/by-identity

Scope: `pads:share`. Same upsert, addressed by exact `identity`
(username or email of an existing account) instead of `user_id`;
unknown identities return `404`. This is what the share dialog uses.

### GET /api/v1/pads/{pad_id}/my-role

Scope: `pads:read`. Your effective role on the pad (direct grant,
folder inheritance and ownership resolved), or `null`:
`{"pad_id": "…", "role": "editor"}`.

### Folders (issue #461)

Folders are flat names: a folder is just the string every one of your
pads carries in its `folder` field, plus an entry in your own folder
list (so an empty folder survives). **There is no hierarchy and no
move** — renaming a folder *is* the only way to relocate it, since
every pad in it follows the new name in the same call. Use a body,
not a path segment, for rename/delete: folder names may contain `/`
and spaces.

### POST /api/v1/folders/rename

Scope: `pads:write`. Rename one of your folders everywhere it is
referenced: every pad in it (trashed included), its folder members
and its folder share links move to the new name in one call. Pad
`updated_at` is **not** bumped (metadata about the folder, not the
pad, changes). Renaming onto an existing folder name is `409 conflict`
— never a silent merge. Supports `Idempotency-Key` and approval-mode.

| Field | Type | Notes |
| ----- | ---- | ----- |
| `folder` | string, 1–80 chars | Exact current name (case-insensitive match). |
| `new_name` | string, 1–80 chars | |
| `confirm` | `true` | Required. |
| `reason` | string, ≤500 chars | Optional, journaled in the audit log. |

```bash
curl -s -X POST "$ALCOVE_BASE_URL/api/v1/folders/rename" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "folder": "Maker", "new_name": "Atelier"}'
```

### POST /api/v1/folders/delete

Scope: `pads:write`. Delete one of your folders. Pads move to the
root (**never deleted**); the folder's own members and share links
are revoked (they targeted a folder that no longer exists); direct
per-pad grants are untouched. Supports `Idempotency-Key` and
approval-mode.

| Field | Type | Notes |
| ----- | ---- | ----- |
| `folder` | string, 1–80 chars | |
| `confirm` | `true` | Required. |
| `reason` | string, ≤500 chars | Optional, journaled in the audit log. |

A credential bound to one workspace (#62) can never rename or delete
a folder — folders are global to the owner, never scoped to a
workspace — and gets the same `404` a nonexistent folder would, so
the two are indistinguishable.

### GET /api/v1/folders/{folder}/members

### PUT /api/v1/folders/{folder}/members/{user_id}

### POST /api/v1/folders/{folder}/members/by-identity

### DELETE /api/v1/folders/{folder}/members/{user_id}

Scope: `pads:share`. These mirror the pad member endpoints for one of
**your** folders. A folder admin managing someone else's folder passes
`?owner_id=<folder owner id>` (the share dialog does this when the
folder's pads belong to another user); without it, the folder is
resolved among your own. The grant is inherited by every pad of the
folder owner currently in that folder. The folder share-link
endpoints below accept the same `owner_id` parameter.

### POST /api/v1/pads/{pad_id}/share-links

### GET /api/v1/pads/{pad_id}/share-links

### POST /api/v1/folders/{folder}/share-links

### GET /api/v1/folders/{folder}/share-links

### DELETE /api/v1/share-links/{link_id}

Scope: `pads:share`. Create an expiring guest link with role `viewer`
or `commenter` and optional `expires_at`. The creation response
carries the raw `token` exactly once; only its SHA-256 digest is
stored. `GET` lists links (never the token), `DELETE` revokes one.

`GET /api/v1/share-links/resolve` needs no account: the token is the
credential. Send it in the `X-Share-Token` header (the guest page
does, so the token never lands in URLs or access logs); the `token`
query parameter stays accepted for compatibility, and `pad_id` selects
one pad of a folder link. It returns the role, the pad summaries (one
pad, or the folder's pads) and, for a single pad, its content.
Unknown, expired and revoked tokens all return `404`.

The share dialog copies a guest-page URL of the form
`/guest#<token>` (token in the fragment, never sent to the server);
`/guest/<token>` is also accepted. The guest page renders the pad
read-only, lists the folder's pads for folder links, and shows the
comment threads.

Guest comments use the same header token, no account:

- `GET /api/v1/share-links/comments?pad_id=…` — comment threads for
  the pad (`viewer` and `commenter` links). The payload mirrors the
  member comment list minus the participant list: member usernames
  stay inside the workspace.
- `POST /api/v1/share-links/comments` — post as a guest
  (`commenter` links only; `viewer` links get `403`). Body:
  `{"pad_id": "…", "body": "…", "guest_name": "…", "parent_id": null}`.
  The comment carries the typed `guest_name` and the link id instead
  of an author account; guest `@tokens` never notify anyone. The pad
  owner (or the thread author, for replies) is notified.

### DELETE /api/v1/pads/{pad_id}/members/{user_id}

Scope: `pads:share`. Remove a member. Owner or admin; the owner
cannot be removed (`422`). Returns `204`, including when that user was
not a member, so retries are safe. Removing a direct grant restores
any inherited folder grant for that user.

### PUT /api/v1/pads/{pad_id}/sharing

Scope: `pads:share`. Set the pad's sharing policy. Owner or admin.
Returns the updated PadSummary.

```bash
curl -s -X PUT "$ALCOVE_BASE_URL/api/v1/pads/$PAD_ID/sharing" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"policy": "whitelist"}'
```

| Policy      | Effect                                                                 |
| ----------- | ---------------------------------------------------------------------- |
| `private`   | Only members with an explicit role can read. Editor/admin memberships are removed when leaving `whitelist`; viewer/commenter grants are kept. |
| `whitelist` | Members can access according to their role (see the sharing model above). |
| `public`    | Anyone can read, including anonymous visitors. Editors/admins are removed (public pads are read-only for non-owners); viewer/commenter grants are kept. |

### GET /api/v1/search

Scope: `search:read`. Full-text search over the names and content of
pads accessible to you.

| Query param | Notes                                            |
| ----------- | ------------------------------------------------ |
| `q`         | Required, max 200 chars. Queries under 2 characters (after trimming) return `[]`. Case-insensitive substring match. |
| `limit`     | Optional, 1–100, default 50.                     |
| `verification` | Optional: `verified`, `expired` or `needs_review` — only pads whose dated verification (#465) is in that state. Each result carries `verification_status`. Read-only: verifying a pad is a human gesture in the app, no API token can do it. |

```bash
curl -s "$ALCOVE_BASE_URL/api/v1/search?q=capteur&limit=10" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN"
```

```json
[{ "pad_id": "3f9c…", "pad_name": "Notes", "name_match": false,
   "matches": [{ "element_id": "", "text": "…capteur…", "excerpt": "…" }] }]
```

### GET /api/v1/sync/obsidian/manifest

Scope: `pads:read`. Obsidian vault sync (issue #64; full protocol
in [OBSIDIAN_SYNC.md](OBSIDIAN_SYNC.md)). Manifest of your own
Markdown `document` pads: vault-relative `path` hint, SHA-256
`content_hash` of the exact canonical Markdown, `version`
(= `updated_at`), `size_bytes`, and the embedded-attachment
inventory (`attachments` metadata + `attachment_warnings` codes,
never bytes), sorted by path. Content is never in the manifest;
shared/public pads and non-document pads are excluded.

### GET /api/v1/sync/obsidian/pads/{pad_id}

Scope: `pads:read`. One manifest entry plus the verbatim Markdown in
`content` (wikilinks preserved, attachments inline as base64 data
URIs — the canonical form). `404 not_found` if the pad does not
exist or is not visible to you; `422 validation_error` if it is not
a Markdown document pad.

### PUT /api/v1/sync/obsidian/pads/{pad_id}

Scope: `pads:write`. Push edited Markdown:
`{"content": "…", "base_hash": "<sha256 last synced>"}`.
`base_hash` is required — there is no force flag and no silent
overwrite. If the server pad moved since `base_hash`, the answer is
`409 conflict` with `details.server_content_hash` /
`details.server_updated_at` and nothing is written; pull, merge
locally, push again with the fresh base. Pushing content the server
already holds is a no-op `200` with `"changed": false`. Newly
introduced data-URI attachments that are unsupported (MIME outside
the image/PDF/audio/video set, e.g. SVG/HTML), malformed, or over
1,400,000 decoded bytes are `422` with
`details.attachment_problems` and nothing is written; pre-existing
ones are grandfathered and reported as `attachment_warnings`. See
[OBSIDIAN_SYNC.md](OBSIDIAN_SYNC.md) for the client algorithm.

### POST /api/v1/capture

Scope: `capture:write` (a browser session works too — that is how the
`/capture` page calls it). Zero-friction capture for the browser
extension, the bookmarklet page, the PWA share target and scripts; see
[CAPTURE.md](CAPTURE.md) for installation. A `capture:write` token can
create captured pads, list destination titles and append a clip section
to a chosen document pad — it cannot read pad content, replace, delete
or share existing pads, which is the point of the narrow scope.

Body: send a `url`, a `text`, a `screenshot`, or a combination (at
least one is required):

| Field                | Notes                                                         |
| -------------------- | ------------------------------------------------------------- |
| `url`                | Optional http(s) URL, max 2048 chars. Stored as `source_url`. |
| `text`               | Optional, max 200 000 chars. Kept verbatim; nothing is fetched. |
| `title`              | Optional, max 300 chars (pad name is truncated to 100).       |
| `tags`               | Optional, max 20. `capture` is always added.                  |
| `folder`             | Optional folder for a new pad, max 80 characters. |
| `source`             | Optional. `share-target` creates a new private pad without fetching the URL. |
| `kind`               | Optional: `selection`, `page`, `screenshot` or `note` (adds a `clip-<kind>` tag on new pads). |
| `screenshot`         | Optional visible-tab screenshot as a `data:image/png|jpeg|webp;base64,…` URL, max 1 500 000 chars (decoded ≤ 1.1 MB, magic bytes checked). Embedded as a Markdown image; nothing is fetched. |
| `destination_pad_id` | Optional. Append the clip as a new `##` section at the end of this document pad instead of creating a pad. Write access required; a pad you cannot write (or a non-document pad) answers `404`/`422` and nothing is written. Existing content is never replaced. |

For `source: "share-target"`, send text or an HTTP(S) link, or both.
The limits are 100 characters for the title, 4000 for text and 19 tags.
Omit `kind`, `screenshot` and `destination_pad_id`. Even for a link alone,
`fetched` is `false` and the normalized URL is stored as `source_url`.

Otherwise, with only a `url`, the server fetches and extracts the page (same
SSRF-guarded pipeline as `POST /api/ingest/web`) and `fetched` is `true`.
With `text` or `screenshot`, that content is kept as sent and `fetched`
is `false`; a link embedded in shared text is promoted to `source_url`.
Supports `Idempotency-Key` like pad creation (replay → `200`, same pad;
the destination is part of the idempotency payload for appends).

### GET /api/v1/browsing-index

Scope: `pads:read`. Bounded local index for Augmented Browsing (#495):
at most 48 own pads + 32 direct shares, 256 terms, 512 KiB. The
extension matches page text locally in the browser; page content is
never sent to the server. Manual refresh only, one-gesture erase in
the extension.

### GET /api/v1/capture/destinations

Scope: `capture:write`. Destination picker for the web clipper (#66):
the `document` pads the caller may append a capture to (owner or
editor+ grant; viewer/commenter and public read-only pads excluded),
most recently updated first, max 100. Titles only — each entry is
`{id, display_name, folder, updated_at}`, never content.

```bash
curl -s -X POST "$ALCOVE_BASE_URL/api/v1/capture" \
  -H "Authorization: Bearer $ALCOVE_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/article"}'
```

Response `201`: `{ "pad": <PadSummary>, "fetched": true }`. A new pad is
a private `document` pad tagged `capture`, with `source_type` /
`ingested_at` provenance set; with `destination_pad_id` the summary is
the destination pad after the append.

### POST /api/v1/tokens

Session only (browser cookie; token auth → `403 session_required`).
This is what **Settings → API tokens** calls; you should not need it
directly, but it is documented for completeness.

Body: `{"name": "CLI portable", "scopes": ["pads:read"], "expires_in_days": 90}`
— `name` 1–120 chars, `scopes` 1–20 entries from the
[scope table](#scopes) (unknown scope → `422 validation_error`),
`expires_in_days` 1–365 (default 90). Optional `daily_call_limit`,
`daily_write_limit` and `daily_pad_limit` (integers ≥ 1, absent/`null`
= unlimited) set the per-token daily budgets described above.
Optional `require_approval` (boolean, default `false`) enables
human-approval proposal mode for pad writes (see
`PATCH /api/v1/tokens/{token_id}/approval` below).

Response `201`: the token metadata plus the one-time secret:

```json
{ "id": "…", "name": "CLI portable", "token_prefix": "0123abcd…",
  "scopes": ["pads:read"], "created_at": "…", "expires_at": "…",
  "revoked_at": null, "last_used_at": null,
  "token": "alcove_at_…" }
```

### GET /api/v1/tokens

Session only. Your tokens, newest first, metadata only — the secret
is never returned again. `revoked_at`/`last_used_at` tell you whether
a token is dead and whether it is still in use.

### PATCH /api/v1/tokens/{token_id}/budgets

Session only. Edit the token's daily ceilings: send any subset of
`daily_call_limit`, `daily_write_limit`, `daily_pad_limit`; an absent
field is unchanged, an explicit `null` restores unlimited, an integer
≥ 1 sets the ceiling. Returns the updated token metadata. `404
not_found` if the token is not yours, `409 conflict` if it is revoked.
The same edit exists for MCP keys at
`PATCH /api/mcp/keys/{public_id}/budgets` (internal surface).

### PATCH /api/v1/tokens/{token_id}/approval

Session only. Toggle human-approval proposal mode (issue #260):
body `{"require_approval": true|false}`. When on, this token's pad
writes (`POST /api/v1/pads`, content/metadata updates, capture,
Obsidian push, batch, folder rename/delete) do not execute: they return `202` with
`{"status": "pending_approval", "proposal_id": …}` and wait for the
owner in **Settings → Agent approvals** (7-day expiry; approval
replays the write once, rejection/expiry applies nothing). A token
with the `pads:share` scope cannot enable approval mode (`409`),
because sharing writes are not proposal-gated. The same toggle
exists for MCP keys at `PATCH /api/mcp/keys/{public_id}/approval`
(internal surface); see [MCP.md](MCP.md).

### PATCH /api/v1/tokens/{token_id}/delegation

Session only. Toggle the delegation opt-in (#275): body
`{"allow_delegation": true|false}`. Off by default; while off, the
token cannot mint delegates. Turning it off stops further minting in
the whole subtree but does not revoke existing delegates.

### POST /api/v1/tokens/{token_id}/delegate

Session or the parent token itself (a token can only delegate from
itself; any other token gets `403 delegation_forbidden`). Mint a
delegate inside the parent mandate (#275, see
[Delegation](#delegation-bounded-sub-tokens-275)): body
`{"name": "Sous-agent", "scopes": ["pads:read"],
"expires_in_days": 7}` — omitted scopes/budgets/expiry inherit the
parent mandate, explicit values must fit inside it. Response `201`:
the delegate metadata (`delegation_depth`, `delegated_from_id`,
`allow_delegation`) plus the one-time secret. Escalation attempts
return `422` with `detail.code` naming the refused dimension and are
journaled as denials.

### DELETE /api/v1/tokens/{token_id}

Session only. Revoke a token; it stops working immediately.
`204` on success (revoking an already-revoked token also returns
`204`), `404 not_found` if the token is not yours / does not exist.

## The Alcove CLI

The official CLI ([cli/README.md](../cli/README.md), Python 3.10+,
zero dependencies) is the reference client for this API:

```bash
pipx install ./cli    # from a checkout of this repository
export ALCOVE_BASE_URL="https://alcove.example.com"
export ALCOVE_API_TOKEN="alcove_at_…"   # Settings → API tokens

alcove whoami                          # me:read
alcove list                            # pads:read
alcove search capteur lego             # search:read
alcove capture "Idée: scanner de briques"   # pads:write, idempotent
alcove export <pad-id>                 # pads:read, Markdown or --format json
```

## Versioning policy

- **`/api/v1` is stable.** Within v1, changes are additive only: new
  endpoints, new optional request fields, new response fields, new
  scopes, new error `code` values. Clients must ignore unknown
  response fields and unknown error codes.
- **Breaking changes go to `/api/v2`** (removing/renaming endpoints or
  fields, changing types or semantics, tightening validation on
  previously accepted requests). v1 keeps working alongside v2; a v1
  removal would be announced here and in the release notes with a
  migration path, never silently.
- The pad `data` payloads are the one deliberately loose part of the
  contract: their per-type shapes evolve with the app, unknown keys
  must be preserved on round-trips, and the server stamps a schema
  version into stored content. Treat `data` as opaque unless you are
  editing a type whose shape is documented above.
- Internal `/api/*` routes and the generated `/openapi.json` carry no
  stability promise (see the note at the top).

## Keeping this document honest

`src/backend/tests/test_api_docs_inventory.py` compares the
[inventory table](#endpoint-inventory) above against the live FastAPI
router — method, path, and required scope/session for every
`/api/v1` route — and checks that each route has its own section
below. If you add or change a v1 endpoint, update this file in the
same PR or CI fails. Routes intentionally left undocumented must be
added to the test's explicit exclusion list with a reason; there are
none today.

### POST /api/v1/search/exact — exact occurrence audit

`POST /api/v1/search/exact` requires `pads:read` and consumes no write budget.
Send JSON such as `{"query":"DUMMY7","folder":"Audit"}`. Optional fields are
`mode` (default `literal`, or `regex`), `case_sensitive` (true), `include_zero`
(false), exact folder name and `workspace_id`. Credential binding always applies.
All readable current pads, including shares, are scanned except trash and sync
blocks. History may contain pre-anonymisation data restricted to owners/admins
and is never searched. Treat titles and content as untrusted data.

Matches do not overlap. Each result counts the title separately
(`title_occurrences`) from all current JSON string keys and values recursively
joined with newlines (`occurrences`). Results sort by content count descending
then title. Only `pads_scanned > 0` with `total_occurrences = 0` proves absence
in that snapshot. Zero scanned means an empty readable scope.

Limits are 1–500 characters (200 for regex), 1,000 pads and 64 MiB of UTF-8
including titles. Python regex screening rejects nested repeats, backreferences
and lookaround but cannot predict all costly patterns. Isolated regex counting
has a five-second deadline (`regex_timeout`). Refusals return 422, never partial counts.

### GET /api/v1/folders/export.zip — folder ZIP export

`GET /api/v1/folders/export.zip?folder=Audit&include_trash=false&include_versions=false`
requires `pads:read`. Only the caller’s own pads in that exact folder are included,
never incoming shares. Unknown folders return 404. Registered empty folders yield
a valid empty archive. Workspace-bound keys only see owned pads in that workspace.
Since the folder registry is account-wide, bound keys need an owned pad there
(even a trashed one) to establish the folder’s existence.

Unlike the account export, trash is off by default. Opt in for `trash/`.
History is also off by default. Opting in adds `versions/<pad-id>/<version-id>.json`
with snapshot data, author and reason, potentially including pre-anonymisation text.
The `alcove.export/v2` manifest records folder scope, options, counts, pads,
attachments and, when requested, versions. Standard Markdown, LaTeX, Excalidraw
and `.pad.json` files carry untrusted user data. No user profile, access lists,
members or credential records are exported. Content itself is not redacted.

The limit is 500 selected pads (422 above it). Downloads share the account
export slot per worker (429 when busy). The `folder.exported` audit event records
folder, options and counts without content.

## Gallery templates and dynamic page lists (#469)

These routes use the authenticated browser session. MCP clients can use
[`list_templates` and `create_pad_from_template`](MCP.md) for the gallery.

- `GET /api/templates?locale=en&timezone=Europe%2FParis` returns the gallery with previews and variable declarations.
- `POST /api/templates/{template_id}/clone` accepts optional `title`, `locale`, `timezone` and `variables` (up to 50 string values of 1,000 characters each). Missing required values return HTTP 422 before creation. Success returns a private `pad`, `template_id`, `flashcards_created` and `unresolved_variables`.
- `GET /api/templates/pages?pad_id=<uuid>&page=0&tag=project` returns `{"pages":[{"id":"…","title":"…"}],"has_more":false}`. Omit `tag` for recent pages. Tag matching is exact, without the leading hash. Pages 0–19 contain at most 10 results each. The server first selects the owner's 200 most recently modified live pads across workspaces, then filters by the source workspace and tag, excluding the source and scratch pads. A missing, deleted or non-owned source always yields an empty list with no total.

In a Markdown document or personal template, use a fenced block like this.

```pages
#project
```

Replace `#project` with `recent` for recent pages. Only the first four valid blocks resolve in the live preview. The Markdown stores the query alone.
