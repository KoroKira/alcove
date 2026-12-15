"""Notification emission, preferences and realtime delivery (issue #74).

Emitters call :func:`notify` inside their own transaction (the row commits
or rolls back with the action that caused it), then :func:`publish` after
commit for the realtime push. Publishing is best-effort over Redis pub/sub:
the database row is the source of truth and the frontend also polls, so a
lost push only delays the badge, never the notification itself.

Agent writes collapse: while an ``agent_write`` notification for the same
pad is still unread, further writes bump its payload ``count`` and refresh
its timestamp instead of stacking one row per MCP call.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.notification_model import (
    NOTIFICATION_TYPES,
    NotificationPreferenceStore,
    NotificationStore,
)

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "notifications:user:"


def channel_for(user_id: UUID) -> str:
    return f"{CHANNEL_PREFIX}{user_id}"


def serialize(row: NotificationStore) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "type": row.type,
        "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
        "actor_type": row.actor_type,
        "pad_id": str(row.pad_id) if row.pad_id else None,
        "payload": row.payload or {},
        "read_at": row.read_at.isoformat() if row.read_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def is_enabled(session: AsyncSession, user_id: UUID, type_: str) -> bool:
    pref = (await session.execute(
        select(NotificationPreferenceStore).where(
            NotificationPreferenceStore.user_id == user_id,
            NotificationPreferenceStore.type == type_,
        )
    )).scalar_one_or_none()
    return True if pref is None else bool(pref.enabled)


async def notify(
    session: AsyncSession,
    *,
    user_id: UUID,
    type_: str,
    actor_user_id: Optional[UUID] = None,
    actor_type: str = "user",
    pad_id: Optional[UUID] = None,
    payload: Optional[dict[str, Any]] = None,
) -> Optional[NotificationStore]:
    """Queue a notification in the caller's transaction.

    Returns ``None`` when the recipient disabled this type. The caller owns
    the commit and should call :func:`publish` afterwards.
    """
    if type_ not in NOTIFICATION_TYPES:
        raise ValueError(f"Unknown notification type: {type_}")
    if not await is_enabled(session, user_id, type_):
        return None

    if type_ == "agent_write" and pad_id is not None:
        existing = (await session.execute(
            select(NotificationStore)
            .where(
                NotificationStore.user_id == user_id,
                NotificationStore.type == "agent_write",
                NotificationStore.pad_id == pad_id,
                NotificationStore.read_at.is_(None),
            )
            .order_by(NotificationStore.created_at.desc())
            .limit(1)
        )).scalar_one_or_none()
        if existing is not None:
            merged = dict(existing.payload or {})
            merged.update(payload or {})
            merged["count"] = int(merged.get("count") or 1) + 1
            existing.payload = merged
            existing.created_at = datetime.now(timezone.utc)
            await session.flush()
            return existing

    row = NotificationStore(
        user_id=user_id,
        type=type_,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        pad_id=pad_id,
        payload=dict(payload or {}),
    )
    session.add(row)
    await session.flush()
    return row


async def publish(row: Optional[NotificationStore]) -> None:
    """Best-effort realtime push to the recipient's WebSocket channel."""
    if row is None:
        return
    try:
        from cache import RedisClient

        redis = await RedisClient.get_instance()
        await redis.publish(
            channel_for(row.user_id),
            json.dumps({"type": "notification", "notification": serialize(row)}),
        )
    except Exception:
        logger.warning("Notification realtime publish failed for %s", row.user_id, exc_info=True)


async def publish_many(rows: list[Optional[NotificationStore]]) -> None:
    for row in rows:
        await publish(row)
