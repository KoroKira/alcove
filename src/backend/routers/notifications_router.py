"""Notifications center API (issue #74): list, read state, preferences."""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from application.notifications import serialize
from database.database import get_session
from database.models.notification_model import (
    NOTIFICATION_TYPES,
    NotificationPreferenceStore,
    NotificationStore,
)
from dependencies import UserSession, require_auth

notifications_router = APIRouter()


class PreferencesIn(BaseModel):
    preferences: dict[str, bool] = Field(default_factory=dict)


@notifications_router.get("")
async def list_notifications(
    limit: int = Query(default=50, ge=1, le=100),
    unread_only: bool = False,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    query = select(NotificationStore).where(NotificationStore.user_id == user.id)
    if unread_only:
        query = query.where(NotificationStore.read_at.is_(None))
    rows = (await session.execute(
        query.order_by(NotificationStore.created_at.desc()).limit(limit)
    )).scalars().all()
    unread = await session.scalar(
        select(func.count()).select_from(NotificationStore).where(
            NotificationStore.user_id == user.id,
            NotificationStore.read_at.is_(None),
        )
    )
    return {"notifications": [serialize(r) for r in rows], "unread_count": unread or 0}


@notifications_router.get("/unread-count")
async def unread_count(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    unread = await session.scalar(
        select(func.count()).select_from(NotificationStore).where(
            NotificationStore.user_id == user.id,
            NotificationStore.read_at.is_(None),
        )
    )
    return {"unread_count": unread or 0}


@notifications_router.post("/{notification_id}/read")
async def mark_read(
    notification_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = (await session.execute(
        select(NotificationStore).where(
            NotificationStore.id == notification_id,
            NotificationStore.user_id == user.id,
        )
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Notification not found")
    if row.read_at is None:
        row.read_at = datetime.now(timezone.utc)
        await session.commit()
    return serialize(row)


@notifications_router.post("/read-all")
async def mark_all_read(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        update(NotificationStore)
        .where(
            NotificationStore.user_id == user.id,
            NotificationStore.read_at.is_(None),
        )
        .values(read_at=datetime.now(timezone.utc))
    )
    await session.commit()
    return {"marked_read": result.rowcount or 0}


@notifications_router.get("/preferences")
async def get_preferences(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    rows = (await session.execute(
        select(NotificationPreferenceStore).where(
            NotificationPreferenceStore.user_id == user.id
        )
    )).scalars().all()
    stored = {r.type: bool(r.enabled) for r in rows}
    return {"preferences": {t: stored.get(t, True) for t in NOTIFICATION_TYPES}}


@notifications_router.put("/preferences")
async def put_preferences(
    payload: PreferencesIn,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    unknown = set(payload.preferences) - set(NOTIFICATION_TYPES)
    if unknown:
        raise HTTPException(422, f"Unknown notification types: {sorted(unknown)}")
    rows = (await session.execute(
        select(NotificationPreferenceStore).where(
            NotificationPreferenceStore.user_id == user.id
        )
    )).scalars().all()
    by_type = {r.type: r for r in rows}
    for type_, enabled in payload.preferences.items():
        row = by_type.get(type_)
        if row is None:
            session.add(NotificationPreferenceStore(
                user_id=user.id, type=type_, enabled=enabled
            ))
        else:
            row.enabled = enabled
    await session.commit()
    return await get_preferences(user=user, session=session)
