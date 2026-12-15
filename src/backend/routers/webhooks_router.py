"""Browser-session management of the signed-in user's webhooks (#60).

The signing secret is returned exactly once (creation / rotation) and
never by list/get. Target URLs are SSRF-validated at write time and
again, pinned, at delivery time (services.public_http).
"""
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.database import get_session
from database.models.user_model import UserStore
from database.models.webhook_model import WebhookDeliveryStore, WebhookStore
from dependencies import UserSession, require_auth
from services.public_http import validate_public_url
from services.webhooks import (
    MAX_WEBHOOKS_PER_USER,
    PAD_EVENTS,
    TEST_EVENT,
    attempt_delivery,
    build_payload,
    generate_secret,
)

webhooks_router = APIRouter(prefix="/api/webhooks", tags=["Webhooks"])


def _validate_events(value: list[str]) -> list[str]:
    events = list(dict.fromkeys(value))
    unknown = [event for event in events if event not in PAD_EVENTS]
    if unknown or not events:
        raise ValueError(
            "Choisissez au moins un événement parmi : " + ", ".join(PAD_EVENTS)
        )
    return events


class WebhookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=2048)
    events: list[str] = Field(min_length=1, max_length=len(PAD_EVENTS))

    @field_validator("name", "url")
    @classmethod
    def trim(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Champ requis.")
        return value.strip()

    @field_validator("events")
    @classmethod
    def check_events(cls, value: list[str]) -> list[str]:
        return _validate_events(value)


class WebhookUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    events: list[str] | None = Field(
        default=None, min_length=1, max_length=len(PAD_EVENTS)
    )
    active: bool | None = None

    @field_validator("events")
    @classmethod
    def check_events(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _validate_events(value)


def _safe_hook(row: WebhookStore) -> dict:
    # Deliberately list fields: never serialise the secret.
    return {
        "id": str(row.id),
        "name": row.name,
        "url": row.url,
        "events": list(row.events or []),
        "active": bool(row.active),
        "consecutive_failures": row.consecutive_failures or 0,
        "last_delivery_at": row.last_delivery_at,
        "last_status": row.last_status,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _safe_delivery(row: WebhookDeliveryStore) -> dict:
    return {
        "id": str(row.id),
        "event": row.event,
        "pad_id": str(row.pad_id) if row.pad_id else None,
        "status": row.status,
        "attempts": row.attempts,
        "response_status": row.response_status,
        "error": row.error,
        "created_at": row.created_at,
        "delivered_at": row.delivered_at,
        "next_attempt_at": row.next_attempt_at,
    }


def _private_json(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body),
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


async def _owned_hook(
    session: AsyncSession, user: UserSession, webhook_id: UUID
) -> WebhookStore:
    row = (
        await session.execute(
            select(WebhookStore).where(
                WebhookStore.id == webhook_id,
                WebhookStore.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook introuvable.")
    return row


@webhooks_router.get("")
async def list_webhooks(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            select(WebhookStore)
            .where(WebhookStore.owner_id == user.id)
            .order_by(WebhookStore.created_at.desc())
            .limit(MAX_WEBHOOKS_PER_USER)
        )
    ).scalars().all()
    return _private_json(
        {"webhooks": [_safe_hook(row) for row in rows], "events": list(PAD_EVENTS)}
    )


@webhooks_router.post("")
async def create_webhook(
    body: WebhookCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    await validate_public_url(body.url)
    # Serialise creations per owner so the cap cannot be raced past.
    owner = (
        await session.execute(
            select(UserStore.id).where(UserStore.id == user.id).with_for_update()
        )
    ).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status_code=401, detail="Reconnectez-vous à Alcove.")
    count = (
        await session.execute(
            select(func.count())
            .select_from(WebhookStore)
            .where(WebhookStore.owner_id == user.id)
        )
    ).scalar_one()
    if count >= MAX_WEBHOOKS_PER_USER:
        raise HTTPException(
            status_code=409,
            detail=f"Limite de {MAX_WEBHOOKS_PER_USER} webhooks atteinte : supprimez-en un d'abord.",
        )
    secret = generate_secret()
    row = WebhookStore(
        id=uuid4(),
        owner_id=UUID(str(user.id)),
        name=body.name,
        url=body.url,
        secret=secret,
        events=body.events,
        active=True,
        consecutive_failures=0,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _private_json(
        {"webhook": _safe_hook(row), "secret": secret}, status_code=201
    )


@webhooks_router.patch("/{webhook_id}")
async def update_webhook(
    webhook_id: UUID,
    body: WebhookUpdate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = await _owned_hook(session, user, webhook_id)
    changes = body.model_dump(exclude_unset=True)
    if "url" in changes and changes["url"] is not None:
        changes["url"] = changes["url"].strip()
        await validate_public_url(changes["url"])
    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(status_code=422, detail="Donnez un nom au webhook.")
    for field, value in changes.items():
        if value is not None:
            setattr(row, field, value)
    if changes.get("active") is True:
        # Manual reactivation clears the auto-disable counter.
        row.consecutive_failures = 0
    await session.commit()
    await session.refresh(row)
    return _private_json({"webhook": _safe_hook(row)})


@webhooks_router.delete("/{webhook_id}")
async def delete_webhook(
    webhook_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = await _owned_hook(session, user, webhook_id)
    await session.delete(row)
    await session.commit()
    return _private_json({"deleted": True})


@webhooks_router.post("/{webhook_id}/rotate-secret")
async def rotate_secret(
    webhook_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = await _owned_hook(session, user, webhook_id)
    row.secret = generate_secret()
    await session.commit()
    await session.refresh(row)
    return _private_json({"webhook": _safe_hook(row), "secret": row.secret})


@webhooks_router.post("/{webhook_id}/test")
async def test_webhook(
    webhook_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Send one signed ``webhook.test`` delivery right now (first attempt)."""
    row = await _owned_hook(session, user, webhook_id)
    from datetime import datetime, timezone

    delivery = WebhookDeliveryStore(
        id=uuid4(),
        webhook_id=row.id,
        event=TEST_EVENT,
        pad_id=None,
        payload=build_payload(TEST_EVENT, None),
        status="pending",
        attempts=0,
        next_attempt_at=datetime.now(timezone.utc),
    )
    session.add(delivery)
    await session.commit()
    await attempt_delivery(session, delivery)
    await session.refresh(delivery)
    return _private_json({"delivery": _safe_delivery(delivery)})


@webhooks_router.get("/{webhook_id}/deliveries")
async def list_deliveries(
    webhook_id: UUID,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = await _owned_hook(session, user, webhook_id)
    rows = (
        await session.execute(
            select(WebhookDeliveryStore)
            .where(WebhookDeliveryStore.webhook_id == row.id)
            .order_by(WebhookDeliveryStore.created_at.desc())
            .limit(50)
        )
    ).scalars().all()
    return _private_json({"deliveries": [_safe_delivery(item) for item in rows]})
