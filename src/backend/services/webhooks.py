"""Signed outbound webhooks on pad events (issue #60).

Agents can write via MCP/API but could not react without polling. A user
registers webhook endpoints (Settings → Account, or ``/api/webhooks``);
pad created/updated/deleted/shared events are fanned out as signed JSON
POSTs so automations (n8n, Hermes, scripts) can build on Alcove.

Design bounds, all deliberate:

* **Payload is metadata only** — pad id, title, type, sharing policy,
  timestamps. Never pad content: a leaked endpoint or log line must not
  leak notes, and receivers fetch content through the API/MCP with their
  own credentials if they need it.
* **Signature**: ``X-Alcove-Signature: sha256=<hmac>`` over
  ``"<unix-timestamp>.<raw body>"`` with the per-webhook secret, plus
  ``X-Alcove-Timestamp`` / ``X-Alcove-Event`` / ``X-Alcove-Delivery``
  headers. Receivers verify the HMAC and reject stale timestamps.
* **SSRF**: delivery goes through ``services.public_http.post_public_url``
  — same pinned-IP, public-address-only, 80/443-only rules as ingest
  (#109/#130). Private/LAN targets (a home n8n!) are therefore blocked;
  expose the receiver through a public HTTPS endpoint/tunnel instead.
  Redirects are not followed, so a signed payload is never replayed to a
  second host.
* **Retries are bounded and persisted**: at most ``MAX_ATTEMPTS`` tries
  with backoff ``RETRY_DELAYS_SECONDS``, one 10 s timeout per attempt,
  retrying only network errors / 408 / 429 / 5xx. Delivery rows survive
  restarts; a poller in the app lifespan resumes due retries.
* **Spam bounds**: ``pad.updated`` is coalesced per webhook+pad
  (``UPDATED_COALESCE_SECONDS``) because editors autosave; a webhook
  whose deliveries terminally fail ``AUTO_DISABLE_FAILURES`` times in a
  row is deactivated instead of retrying forever.
* **Never blocks or fails the pad write**: emission is fire-and-forget
  after the write commits, and every failure is logged, not raised.
* Demo mode never emits (the demo workspace is fictional and read-only).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PAD_EVENTS = ("pad.created", "pad.updated", "pad.deleted", "pad.shared")
TEST_EVENT = "webhook.test"
MAX_WEBHOOKS_PER_USER = 20
MAX_ATTEMPTS = 5
# Delay before attempt 2, 3, 4, 5 (attempt 1 is immediate).
RETRY_DELAYS_SECONDS = (30, 120, 600, 1800)
ATTEMPT_TIMEOUT_SECONDS = 10.0
UPDATED_COALESCE_SECONDS = 60
AUTO_DISABLE_FAILURES = 20
POLL_INTERVAL_SECONDS = 30.0

_background: set[asyncio.Task] = set()


def webhooks_enabled() -> bool:
    if os.getenv("ALCOVE_WEBHOOKS_ENABLED", "true").strip().lower() == "false":
        return False
    # Import here: config reads env at import time and tests flip it.
    from config import ALCOVE_DEMO_MODE

    return not ALCOVE_DEMO_MODE


def generate_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def sign(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("ascii") + body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def pad_snapshot(pad: Any) -> dict[str, Any]:
    """Metadata-only snapshot from a Pad domain object or PadStore row."""
    updated = getattr(pad, "updated_at", None)
    created = getattr(pad, "created_at", None)
    return {
        "id": str(pad.id),
        "owner_id": str(pad.owner_id),
        "display_name": pad.display_name,
        "pad_type": getattr(pad, "pad_type", None) or "canvas",
        "sharing_policy": getattr(pad, "sharing_policy", None) or "private",
        "created_at": created.isoformat() if created else None,
        "updated_at": updated.isoformat() if updated else None,
    }


def build_payload(event: str, snapshot: Optional[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "event": event,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pad": snapshot,
    }


def _is_retryable_status(status: int) -> bool:
    return status in (408, 429) or status >= 500


async def create_deliveries(
    session: AsyncSession,
    owner_id: UUID,
    event: str,
    snapshot: Optional[dict[str, Any]],
) -> list:
    """Fan one event out to the owner's active, subscribed webhooks.

    Commits the delivery rows. Returns the created deliveries (possibly
    empty — no webhook, unsubscribed, or a coalesced ``pad.updated``).
    """
    from database.models.webhook_model import WebhookDeliveryStore, WebhookStore

    hooks = (
        await session.execute(
            select(WebhookStore).where(
                WebhookStore.owner_id == owner_id,
                WebhookStore.active.is_(True),
            )
        )
    ).scalars().all()
    pad_id = UUID(snapshot["id"]) if snapshot and snapshot.get("id") else None
    subscribed = [hook for hook in hooks if event in (hook.events or [])]
    coalesced: set = set()
    if event == "pad.updated" and pad_id is not None and subscribed:
        # One grouped lookup for every subscribed webhook instead of one
        # COUNT per webhook (autosave hits this every few hundred ms and
        # a user may hold MAX_WEBHOOKS_PER_USER hooks): same coalescing
        # rule, same deliveries, 2 SELECTs however many hooks.
        coalesced = set(
            (
                await session.execute(
                    select(WebhookDeliveryStore.webhook_id)
                    .where(
                        WebhookDeliveryStore.webhook_id.in_(
                            [hook.id for hook in subscribed]
                        ),
                        WebhookDeliveryStore.event == event,
                        WebhookDeliveryStore.pad_id == pad_id,
                        WebhookDeliveryStore.created_at
                        > datetime.now(timezone.utc)
                        - timedelta(seconds=UPDATED_COALESCE_SECONDS),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
    deliveries = []
    for hook in subscribed:
        if hook.id in coalesced:
            continue
        delivery = WebhookDeliveryStore(
            id=uuid4(),
            webhook_id=hook.id,
            event=event,
            pad_id=pad_id,
            payload=build_payload(event, snapshot),
            status="pending",
            attempts=0,
            next_attempt_at=datetime.now(timezone.utc),
        )
        session.add(delivery)
        deliveries.append(delivery)
    await session.commit()
    return deliveries


# Poster seam for tests: (url, body, headers) -> HTTP status.
Poster = Callable[[str, bytes, dict], Awaitable[int]]


async def _default_poster(url: str, body: bytes, headers: dict) -> int:
    from services.public_http import post_public_url

    response = await post_public_url(
        url, body, timeout=ATTEMPT_TIMEOUT_SECONDS, headers=headers
    )
    return response.status_code


async def attempt_delivery(
    session: AsyncSession, delivery: Any, poster: Optional[Poster] = None
) -> Any:
    """Run one delivery attempt and persist its outcome.

    Never raises for receiver/network failures: they become the delivery's
    ``error`` and, when retryable and attempts remain, a rescheduled
    ``next_attempt_at``.
    """
    from database.models.webhook_model import WebhookStore

    hook = await session.get(WebhookStore, delivery.webhook_id)
    if hook is None:
        delivery.status = "failed"
        delivery.error = "webhook deleted"
        delivery.next_attempt_at = None
        await session.commit()
        return delivery

    body = json.dumps(
        delivery.payload, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    timestamp = int(datetime.now(timezone.utc).timestamp())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Alcove-Webhooks/1.0",
        "X-Alcove-Event": delivery.event,
        "X-Alcove-Delivery": str(delivery.id),
        "X-Alcove-Timestamp": str(timestamp),
        "X-Alcove-Signature": sign(hook.secret, timestamp, body),
    }
    delivery.attempts += 1
    status: Optional[int] = None
    error: Optional[str] = None
    try:
        status = await (poster or _default_poster)(hook.url, body, headers)
    except Exception as exc:  # SSRF refusal, DNS, connect, timeout…
        detail = getattr(exc, "detail", None) or str(exc)
        error = f"{type(exc).__name__}: {detail}"[:500]

    now = datetime.now(timezone.utc)
    hook.last_delivery_at = now
    hook.last_status = status
    delivery.response_status = status
    delivery.error = error
    if status is not None and 200 <= status < 300:
        delivery.status = "success"
        delivery.delivered_at = now
        delivery.next_attempt_at = None
        delivery.error = None
        hook.consecutive_failures = 0
    elif (
        delivery.attempts < MAX_ATTEMPTS
        and (status is None or _is_retryable_status(status))
    ):
        delivery.status = "pending"
        delay = RETRY_DELAYS_SECONDS[
            min(delivery.attempts - 1, len(RETRY_DELAYS_SECONDS) - 1)
        ]
        delivery.next_attempt_at = now + timedelta(seconds=delay)
        if status is not None:
            delivery.error = f"HTTP {status}"
    else:
        delivery.status = "failed"
        delivery.next_attempt_at = None
        if status is not None and error is None:
            delivery.error = f"HTTP {status}"
        hook.consecutive_failures = (hook.consecutive_failures or 0) + 1
        if hook.consecutive_failures >= AUTO_DISABLE_FAILURES and hook.active:
            hook.active = False
            logger.warning(
                "Webhook %s auto-disabled after %s consecutive failed deliveries",
                hook.id,
                hook.consecutive_failures,
            )
    await session.commit()
    return delivery


async def deliver_due(session: AsyncSession, poster: Optional[Poster] = None) -> int:
    """Attempt every due pending delivery (bounded batch). Returns count."""
    from database.models.webhook_model import WebhookDeliveryStore

    due = (
        await session.execute(
            select(WebhookDeliveryStore)
            .where(
                WebhookDeliveryStore.status == "pending",
                WebhookDeliveryStore.next_attempt_at
                <= datetime.now(timezone.utc),
            )
            .order_by(WebhookDeliveryStore.next_attempt_at)
            .limit(50)
        )
    ).scalars().all()
    for delivery in due:
        await attempt_delivery(session, delivery, poster)
    return len(due)


async def _emit_and_deliver(
    owner_id: UUID, event: str, snapshot: Optional[dict[str, Any]]
) -> None:
    from database.database import async_session

    try:
        async with async_session() as session:
            deliveries = await create_deliveries(session, owner_id, event, snapshot)
            for delivery in deliveries:
                await attempt_delivery(session, delivery)
    except Exception:
        logger.exception("Webhook emission failed for %s", event)


def schedule_pad_event(owner_id: Any, event: str, pad: Any) -> None:
    """Fire-and-forget emission after a pad write has committed.

    ``pad`` may be a domain Pad, a PadStore row, or a snapshot dict.
    Safe to call from any request handler: no-ops when disabled/in demo,
    and never raises into the caller.
    """
    if event not in PAD_EVENTS or not webhooks_enabled():
        return
    try:
        snapshot = pad if isinstance(pad, dict) else pad_snapshot(pad)
        owner = UUID(str(owner_id))
        task = asyncio.get_running_loop().create_task(
            _emit_and_deliver(owner, event, snapshot)
        )
    except Exception:
        logger.exception("Could not schedule webhook event %s", event)
        return
    _background.add(task)
    task.add_done_callback(_background.discard)


async def run_delivery_poller() -> None:
    """Resume due retries (incl. after a restart) until cancelled."""
    from database.database import async_session

    while True:
        try:
            async with async_session() as session:
                await deliver_due(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Webhook delivery poll failed")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
