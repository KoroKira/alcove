# Alcove Public API (`/api/v1`)

Alcove exposes a versioned REST API under `/api/v1` for external integrations, scripts, and browser clients.

- **OpenAPI 3.1 schema:** [`docs/openapi.v1.json`](openapi.v1.json)
- **Live interactive docs (when running locally):** `http://localhost:8000/docs` and `http://localhost:8000/openapi.json`
- **MCP server guide:** [`docs/MCP.md`](MCP.md)

---

## Versioning & Deprecation Policy

1. **Path-based major versions:** Stable external endpoints live under `/api/v1/...`. Unversioned internal routes (`/api/auth`, `/api/pad`, `/api/ai`, etc.) are reserved for the first-party web frontend and may change without notice.
2. **Backwards-compatible changes within `v1`:** Adding new endpoints, optional request fields, or new response fields is considered non-breaking. Request models use strict validation (`extra="forbid"`), so clients should only send documented request fields.
3. **Breaking changes & deprecation window:**
   - Breaking changes (removing fields, changing field types, altering auth semantics, or removing endpoints) will only ship in a new major prefix (`/api/v2`).
   - Any deprecated `/api/v1` endpoint or major version will be announced in release notes and return standard `Deprecation: true` and `Sunset` HTTP headers for at least **90 days** before removal.

---

## Authentication & Scopes

`/api/v1` accepts two authentication modes (`require_v1_auth` in `src/backend/api/v1/router.py`):

1. **Scoped Bearer API tokens (recommended for external clients):**
   ```http
   Authorization: Bearer <token>
   ```
   Tokens are created from an interactive browser session via `POST /api/v1/tokens`, stored as SHA-256 hashes (`src/backend/application/api_tokens.py`), and expire after `expires_in_days` (default `90`, max `365`).
2. **Browser session cookie (`session_id`):**
   Used by the web app. State-changing cookie requests (`POST`, `PUT`, `PATCH`, `DELETE`) enforce an `Origin` allowlist check (`ALLOWED_ORIGINS`) to prevent CSRF.

### Available Token Scopes

| Scope | Grants access to |
|---|---|
| `me:read` | `GET /api/v1/me` |
| `pads:read` | `GET /api/v1/pads`, `GET /api/v1/pads/{pad_id}`, `GET /api/v1/pads/{pad_id}/content` |
| `pads:write` | `POST /api/v1/pads`, `PATCH /api/v1/pads/{pad_id}`, `PUT /api/v1/pads/{pad_id}/content` |
| `pads:share` | `GET/PUT/DELETE /api/v1/pads/{pad_id}/members*`, `PUT /api/v1/pads/{pad_id}/sharing` |
| `search:read` | `GET /api/v1/search` |

> **Note:** Token management endpoints (`/api/v1/tokens*`) require an interactive browser session (`require_v1_browser_session`) and return `403` (`session_required`) if called with a Bearer API token.

### Error Envelope

Errors return JSON with `code` and `message` (and optional `details` or `required_scope`), for example:

```json
{
  "detail": {
    "code": "insufficient_scope",
    "message": "Scope 'pads:write' is required",
    "required_scope": "pads:write"
  }
}
```

Common error codes: `unauthenticated` (`401`), `insufficient_scope` (`403`), `session_required` (`403`), `not_found` (`404`), `precondition_failed` (`412`), `validation_error` (`422`), `precondition_required` (`428`).

---

## Concurrency & Idempotency

- **Optimistic concurrency (`ETag` / `If-Match`):** `GET /api/v1/pads/{pad_id}`, `GET /api/v1/pads/{pad_id}/content`, `POST /api/v1/pads`, `PATCH /api/v1/pads/{pad_id}`, and `PUT /api/v1/pads/{pad_id}/content` return an `ETag` header containing the quoted ISO-8601 `updated_at` timestamp. Writes (`PATCH` and `PUT .../content`) **require** an `If-Match` header matching the current timestamp (`If-Match: *` is rejected with `422`). Missing `If-Match` returns `428`; stale `If-Match` returns `412`.
- **Idempotent writes (`Idempotency-Key`):** `POST /api/v1/pads`, `PATCH /api/v1/pads/{pad_id}`, and `PUT /api/v1/pads/{pad_id}/content` accept an optional `Idempotency-Key` header so clients can safely retry requests. Replaying `POST /api/v1/pads` with the same key returns `200 OK` instead of `201 Created`.

---

## Rate Limits & Admission Control

- **`/api/v1` CRUD endpoints:** No fixed per-route application rate limiter is enforced in the `/api/v1` router itself; production deployments should apply rate limiting at the reverse proxy / ingress layer.
- **AI inference endpoints (`/api/ai/*`):** Protected by Redis-backed distributed admission control (`src/backend/services/ai_admission.py`). Exceeding limits returns `429 Too Many Requests` with a `Retry-After` header (in seconds). Default environment settings:
  - `AI_RATE_PER_MINUTE=12` (per-user 60-second window)
  - `AI_DAILY_QUOTA=200` (per-user 24-hour window)
  - `AI_GLOBAL_CONCURRENCY=2`
  - `AI_USER_CONCURRENCY=1`
  - `AI_QUEUE_TIMEOUT_SECONDS=20`
  - `AI_LEASE_SECONDS=360`

---

## Runnable Examples

Set your base URL and token first:

```bash
export ALCOVE_URL="http://localhost:8000"
export ALCOVE_TOKEN="alc_your_token_here"
```

### 1. Tokens (requires browser session cookie)

Create a scoped API token (`POST /api/v1/tokens`), list tokens (`GET /api/v1/tokens`), and revoke one (`DELETE /api/v1/tokens/{token_id}`):

```bash
# Using an existing browser session cookie exported from your logged-in session
curl -sS -X POST "$ALCOVE_URL/api/v1/tokens" \
  -H "Content-Type: application/json" \
  -H "Origin: $ALCOVE_URL" \
  -b "session_id=<your-session-cookie>" \
  -d '{
    "name": "cli-automation",
    "scopes": ["me:read", "pads:read", "pads:write", "pads:share", "search:read"],
    "expires_in_days": 90
  }'

curl -sS "$ALCOVE_URL/api/v1/tokens" \
  -b "session_id=<your-session-cookie>"

curl -sS -X DELETE "$ALCOVE_URL/api/v1/tokens/<token-uuid>" \
  -H "Origin: $ALCOVE_URL" \
  -b "session_id=<your-session-cookie>"
```

### 2. Identity

```bash
curl -sS "$ALCOVE_URL/api/v1/me" \
  -H "Authorization: Bearer $ALCOVE_TOKEN"
```

### 3. Pads (List, Create, Read, Update Metadata & Content)

```bash
# List pads
curl -sS "$ALCOVE_URL/api/v1/pads" \
  -H "Authorization: Bearer $ALCOVE_TOKEN"

# Create a document pad (capture ETag from response headers)
curl -i -sS -X POST "$ALCOVE_URL/api/v1/pads" \
  -H "Authorization: Bearer $ALCOVE_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: create-notes-001" \
  -d '{
    "display_name": "Architecture Notes",
    "pad_type": "document",
    "content": "# Architecture\nInitial draft."
  }'

# Read pad metadata + content (note the ETag header)
curl -i -sS "$ALCOVE_URL/api/v1/pads/<pad-uuid>" \
  -H "Authorization: Bearer $ALCOVE_TOKEN"

# Update metadata with optimistic concurrency
curl -sS -X PATCH "$ALCOVE_URL/api/v1/pads/<pad-uuid>" \
  -H "Authorization: Bearer $ALCOVE_TOKEN" \
  -H "Content-Type: application/json" \
  -H 'If-Match: "2026-12-14T12:00:00+00:00"' \
  -d '{
    "display_name": "Architecture Notes v2",
    "tags": ["architecture", "api"]
  }'

# Replace pad content with optimistic concurrency
curl -sS -X PUT "$ALCOVE_URL/api/v1/pads/<pad-uuid>/content" \
  -H "Authorization: Bearer $ALCOVE_TOKEN" \
  -H "Content-Type: application/json" \
  -H 'If-Match: "2026-12-14T12:01:00+00:00"' \
  -d '{
    "data": {
      "markdown": "# Architecture\nUpdated content."
    }
  }'
```

### 4. Sharing & Members

```bash
# List members
curl -sS "$ALCOVE_URL/api/v1/pads/<pad-uuid>/members" \
  -H "Authorization: Bearer $ALCOVE_TOKEN"

# Add or update a member role ("editor" or "viewer")
curl -sS -X PUT "$ALCOVE_URL/api/v1/pads/<pad-uuid>/members/<user-uuid>" \
  -H "Authorization: Bearer $ALCOVE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "<user-uuid>",
    "role": "editor"
  }'

# Update pad sharing policy ("private", "whitelist", or "public")
curl -sS -X PUT "$ALCOVE_URL/api/v1/pads/<pad-uuid>/sharing" \
  -H "Authorization: Bearer $ALCOVE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"policy": "whitelist"}'

# Remove a member
curl -sS -X DELETE "$ALCOVE_URL/api/v1/pads/<pad-uuid>/members/<user-uuid>" \
  -H "Authorization: Bearer $ALCOVE_TOKEN"
```

### 5. Search

```bash
curl -sS "$ALCOVE_URL/api/v1/search?q=architecture&limit=20" \
  -H "Authorization: Bearer $ALCOVE_TOKEN"
```
