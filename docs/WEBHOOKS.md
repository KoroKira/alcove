# Webhooks for agents

Alcove can notify external systems (n8n, Hermes, your own scripts) when
pads change, instead of making them poll. Create and manage webhooks in
**Account → Webhooks**, or through the session API below.

## Events

| Event | Fires when |
| --- | --- |
| `pad.created` | A pad is created (UI, API v1, capture, MCP `write_note`, daily note). |
| `pad.updated` | Content or metadata changes (edit, rename, tags, folder, restore). Coalesced: at most one event per webhook + pad per 60 s, because editors autosave. |
| `pad.deleted` | A pad is moved to trash. |
| `pad.shared` | Sharing policy or whitelist changes. |
| `webhook.test` | You press **Send test** (not subscribable). |

Webhooks belong to a user and fire for pads that user owns, whoever made
the change (including agents writing through MCP/API).

## Payload

Metadata only — never pad content. Fetch content through the API/MCP
with your own credentials if the receiver needs it.

```json
{
  "id": "9b2f…",
  "event": "pad.created",
  "created_at": "2026-12-15T16:30:00+00:00",
  "pad": {
    "id": "…",
    "owner_id": "…",
    "display_name": "Cours thermo",
    "pad_type": "document",
    "sharing_policy": "private",
    "created_at": "…",
    "updated_at": "…"
  }
}
```

Headers:

- `X-Alcove-Event`: the event name.
- `X-Alcove-Delivery`: unique delivery id (deduplicate on this).
- `X-Alcove-Timestamp`: Unix seconds at signing time.
- `X-Alcove-Signature`: `sha256=<hex>` — HMAC-SHA256, keyed with your
  webhook secret, over `"<timestamp>.<raw request body>"`.

The secret (`whsec_…`) is shown exactly once, at creation or rotation.
It is stored server-side so Alcove can sign; treat database access as
secret access, and rotate if it leaks.

## Verify the signature (example receiver)

```python
import hashlib, hmac, time
from flask import Flask, request, abort

SECRET = "whsec_…"  # from Alcove, shown once

app = Flask(__name__)

@app.post("/alcove")
def alcove_webhook():
    timestamp = request.headers.get("X-Alcove-Timestamp", "")
    signature = request.headers.get("X-Alcove-Signature", "")
    if abs(time.time() - int(timestamp or 0)) > 300:
        abort(400)  # stale: possible replay
    expected = "sha256=" + hmac.new(
        SECRET.encode(),
        f"{timestamp}.".encode() + request.get_data(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        abort(401)
    event = request.get_json()
    print(event["event"], event["pad"]["display_name"])
    return "", 204
```

Always verify against the **raw** body bytes, before JSON parsing, and
reject timestamps older than a few minutes.

## Delivery semantics

- Answer any `2xx` quickly; do slow work asynchronously.
- Redirects are **not** followed — a `3xx` counts as a failed delivery.
- Failures (network error, timeout after 10 s, `408`, `429`, `5xx`) are
  retried up to 5 attempts total, with backoff 30 s → 2 min → 10 min →
  30 min. Other `4xx` are terminal.
- Deliveries are persisted and resume after a server restart. The last
  50 deliveries per webhook are visible in Account → Webhooks.
- After 20 consecutive terminally-failed deliveries a webhook is
  deactivated automatically; reactivate it manually once fixed.
- At-least-once: deduplicate on `X-Alcove-Delivery`.

## Target URL rules (SSRF)

Targets go through the same hardened fetcher as URL ingest: `http`/`https`
on ports 80/443 only (operator may widen via `PUBLIC_HTTP_EXTRA_PORTS`),
no credentials in the URL, and the hostname must resolve **only** to
public addresses — loopback, LAN, Docker and cloud-metadata targets are
blocked, including via DNS rebinding (the connection is pinned to a
validated IP). A home n8n on `192.168.x.x` therefore cannot be targeted
directly; expose it through a public HTTPS endpoint or tunnel.

Operators can disable the feature entirely with
`ALCOVE_WEBHOOKS_ENABLED=false`. Webhooks never fire in the public
read-only demo.

## Session API

All endpoints require the browser session and only see your own webhooks.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/webhooks` | List (secrets never returned) + subscribable events. |
| `POST` | `/api/webhooks` | `{name, url, events}` → `201 {webhook, secret}` (secret shown once). Max 20 per user. |
| `PATCH` | `/api/webhooks/{id}` | Update `name`, `url`, `events`, `active`. |
| `DELETE` | `/api/webhooks/{id}` | Delete webhook and its delivery log. |
| `POST` | `/api/webhooks/{id}/rotate-secret` | New secret, shown once. |
| `POST` | `/api/webhooks/{id}/test` | Send a signed `webhook.test` now. |
| `GET` | `/api/webhooks/{id}/deliveries` | Last 50 deliveries with status/attempts/error. |
