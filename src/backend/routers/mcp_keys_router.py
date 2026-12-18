"""Browser-only management of the signed-in user's MCP connections."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import FRONTEND_URL
from database.database import get_session
from database.models.mcp_api_key_model import McpApiKey
from database.models.user_model import UserStore
from dependencies import UserSession, require_auth
from application.audit import record_audit
from application.principal import Principal
from services.key_budgets import MAX_DAILY_LIMIT, usage_snapshot, validate_limits
from services.mcp_api_key_service import (
    create_api_key, delegate_api_key, revoke_api_key)

mcp_keys_router = APIRouter(prefix="/api/mcp", tags=["MCP connections"])


class McpKeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    allow_write: bool = Field(default=False, strict=True)
    expires_days: int = Field(default=90, ge=1, le=365, strict=True)
    # #62 strict: bind the key to one workspace. Absent = unbound
    # (legacy behaviour, every readable pad).
    workspace_id: UUID | None = None
    # #262: optional daily ceilings; absent/null = unlimited.
    daily_call_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    daily_write_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    daily_pad_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    # #260: opt-in human approval for write tools.
    require_approval: bool = Field(default=False, strict=True)
    # #275: opt-in delegation (mint bounded delegate keys).
    allow_delegation: bool = Field(default=False, strict=True)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Donnez un nom à cette connexion.")
        return value.strip()


def _safe_key(row: McpApiKey, parent_public_id: str | None = None) -> dict:
    # Deliberately list fields: never serialize the ORM model or its hash.
    return {
        "public_id": row.public_id,
        "name": row.name or "Connexion MCP",
        "scopes": row.scopes,
        "created_at": row.created_at,
        "expires_at": row.expires_at,
        "last_used_at": row.last_used_at,
        "revoked_at": row.revoked_at,
        "workspace_id": str(row.workspace_id) if getattr(row, "workspace_id", None) else None,
        "require_approval": bool(getattr(row, "require_approval", False)),
        # #275: mandate link for the Settings chain view.
        "allow_delegation": bool(getattr(row, "allow_delegation", False)),
        "delegation_depth": int(getattr(row, "delegation_depth", 0) or 0),
        "delegated_from_public_id": parent_public_id,
        # #262: ceilings + today counters for the Settings gauge.
        **usage_snapshot(row),
    }


def _private_json(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@mcp_keys_router.get("/connection")
async def connection_info(request: Request, _: UserSession = Depends(require_auth)):
    from services.mcp_oauth import oauth_connection_info

    origin = (FRONTEND_URL or str(request.base_url)).rstrip("/")
    return _private_json({"endpoint": f"{origin}/mcp", "oauth": oauth_connection_info()})


@mcp_keys_router.get("/keys")
async def list_keys(
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    # Active connections must stay visible and revocable even after many old
    # keys have expired or been revoked. Creation caps active keys at 20.
    active = and_(
        McpApiKey.revoked_at.is_(None),
        or_(McpApiKey.expires_at.is_(None), McpApiKey.expires_at > datetime.now(timezone.utc)),
    )
    rows = (await session.execute(
        select(McpApiKey).where(McpApiKey.owner_id == user.id)
        .order_by(active.desc(), McpApiKey.created_at.desc()).limit(100)
    )).scalars().all()
    parent_ids = {row.delegated_from_id for row in rows
                  if getattr(row, "delegated_from_id", None)}
    parent_public = {}
    if parent_ids:
        for parent in (await session.execute(
            select(McpApiKey).where(McpApiKey.id.in_(parent_ids))
        )).scalars().all():
            parent_public[parent.id] = parent.public_id
    return _private_json({"keys": [
        _safe_key(row, parent_public.get(
            getattr(row, "delegated_from_id", None))) for row in rows]})


@mcp_keys_router.post("/keys")
async def create_key(
    body: McpKeyCreate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    # Serialize creations for an owner so concurrent requests cannot exceed
    # the active-connection limit. Browser session identity is the sole owner.
    owner = (await session.execute(
        select(UserStore.id).where(UserStore.id == user.id).with_for_update()
    )).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status_code=401, detail="Reconnectez-vous à Alcove.")
    now = datetime.now(timezone.utc)
    active = (await session.execute(select(func.count()).select_from(McpApiKey).where(
        McpApiKey.owner_id == user.id,
        McpApiKey.revoked_at.is_(None),
        or_(McpApiKey.expires_at.is_(None), McpApiKey.expires_at > now),
    ))).scalar_one()
    if active >= 20:
        raise HTTPException(status_code=409, detail="Révoquez une connexion inutilisée avant d’en créer une autre (limite : 20).")
    scopes = ["read", "write"] if body.allow_write else ["read"]
    try:
        token, row = await create_api_key(
            session, UUID(str(user.id)), name=body.name,
            expires_at=now + timedelta(days=body.expires_days), scopes=scopes,
            workspace_id=body.workspace_id,
            daily_call_limit=body.daily_call_limit,
            daily_write_limit=body.daily_write_limit,
            daily_pad_limit=body.daily_pad_limit,
            require_approval=body.require_approval,
            allow_delegation=body.allow_delegation,
        )
    except ValueError:
        # Non-member workspace (or viewer asking for write): the same
        # indistinguishable 404 as a workspace that does not exist.
        raise HTTPException(status_code=404, detail="Espace introuvable.") from None
    # #261: key lifecycle belongs in the agent journal (chained).
    await record_audit(
        session, Principal(id=UUID(str(user.id))),
        action="mcp_key.created", resource_type="mcp_api_key",
        resource_id=row.id,
        metadata={"tool": "mcp_key.created", "result": "success", "key_kind": "mcp"},
        mcp_api_key_id=row.id, chain=True,
    )
    await session.commit()
    return _private_json({"key": _safe_key(row), "token": token}, status_code=201)


@mcp_keys_router.post("/keys/{public_id}/revoke")
async def revoke_key(
    public_id: str,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = (await session.execute(select(McpApiKey).where(
        McpApiKey.owner_id == user.id, McpApiKey.public_id == public_id,
    ))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Connexion introuvable.")
    cascade_count = 0
    if row.revoked_at is None:
        from application.agent_delegation import descendants, is_active

        cascade_count = sum(
            1 for child in await descendants(session, McpApiKey, row.id)
            if child.revoked_at is None)
        await revoke_api_key(session, public_id)
        # #261: revocation is effective immediately (verification checks
        # revoked_at on every call) and journaled, chained.
        await record_audit(
            session, Principal(id=UUID(str(user.id))),
            action="mcp_key.revoked", resource_type="mcp_api_key",
            resource_id=row.id,
            metadata={"tool": "mcp_key.revoked", "result": "success", "key_kind": "mcp"},
            mcp_api_key_id=row.id, chain=True,
        )
        await session.commit()
    return _private_json({"revoked": True, "cascade_count": cascade_count})


class McpKeyBudgets(BaseModel):
    # Daily ceilings edit (#262): absent field = unchanged, explicit
    # null = back to unlimited, integer = new ceiling.
    model_config = ConfigDict(extra="forbid")
    daily_call_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    daily_write_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    daily_pad_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)


@mcp_keys_router.patch("/keys/{public_id}/budgets")
async def update_key_budgets(
    public_id: str,
    body: McpKeyBudgets,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    row = (await session.execute(select(McpApiKey).where(
        McpApiKey.owner_id == user.id, McpApiKey.public_id == public_id,
    ).with_for_update())).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Connexion introuvable.")
    if row.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Cette connexion est révoquée.")
    changes = {
        field: validate_limits(**{field: getattr(body, field)})[field]
        for field in body.model_fields_set
    }
    # #275: never narrow a mandant below a live delegate.
    from application.agent_delegation import (
        DelegationError, assert_budget_not_below_delegates)
    try:
        await assert_budget_not_below_delegates(
            session, McpApiKey, row, changes)
    except DelegationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    for field, value in changes.items():
        setattr(row, field, value)
    await record_audit(
        session,
        Principal(id=UUID(str(user.id))),
        action="mcp_key.budgets_updated",
        resource_type="mcp_api_key",
        resource_id=row.id,
        metadata={"tool": "mcp_key.budgets_updated", "result": "success",
                  "key_kind": "mcp"},
        mcp_api_key_id=row.id,
        chain=True,
    )
    await session.commit()
    await session.refresh(row)
    return _private_json({"key": _safe_key(row)})


class McpKeyApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    require_approval: bool = Field(strict=True)


@mcp_keys_router.patch("/keys/{public_id}/approval")
async def update_key_approval(
    public_id: str,
    body: McpKeyApproval,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Toggle proposal mode (#260) on an existing connection."""
    row = (await session.execute(select(McpApiKey).where(
        McpApiKey.owner_id == user.id, McpApiKey.public_id == public_id,
    ).with_for_update())).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Connexion introuvable.")
    if row.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Cette connexion est révoquée.")
    row.require_approval = body.require_approval
    await record_audit(
        session,
        Principal(id=UUID(str(user.id))),
        action="mcp_key.approval_updated",
        resource_type="mcp_api_key",
        resource_id=row.id,
        metadata={"require_approval": body.require_approval},
    )
    await session.commit()
    await session.refresh(row)
    return _private_json({"key": _safe_key(row)})



class McpKeyDelegate(BaseModel):
    """Mint a delegate inside this key's mandate (#275).

    Absent scopes/budgets inherit the mandant's; explicit values must
    fit inside the mandate (explicit null budget = unlimited request,
    refused under a capped mandant).
    """
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] | None = Field(default=None, max_length=2)
    expires_days: int | None = Field(default=None, ge=1, le=90, strict=True)
    daily_call_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    daily_write_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    daily_pad_limit: int | None = Field(default=None, ge=1, le=MAX_DAILY_LIMIT, strict=True)
    require_approval: bool | None = Field(default=None, strict=True)
    allow_delegation: bool = Field(default=False, strict=True)

    @field_validator("name")
    @classmethod
    def trim_delegate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Donnez un nom à ce délégué.")
        return value.strip()


@mcp_keys_router.post("/keys/{public_id}/delegate")
async def delegate_key(
    public_id: str,
    body: McpKeyDelegate,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Browser owner mints a delegate for one of their keys (#275).

    Agents mint their own delegates through the MCP ``delegate_key``
    tool; both paths enforce the same mandate and journal alike.
    """
    from application.agent_delegation import DelegationError

    parent = (await session.execute(select(McpApiKey).where(
        McpApiKey.owner_id == user.id, McpApiKey.public_id == public_id,
    ))).scalar_one_or_none()
    if parent is None:
        raise HTTPException(status_code=404, detail="Connexion introuvable.")
    now = datetime.now(timezone.utc)
    if body.expires_days is not None:
        expires_at = now + timedelta(days=body.expires_days)
    elif parent.expires_at is not None:
        expires_at = min(now + timedelta(days=30), parent.expires_at)
    else:
        expires_at = now + timedelta(days=30)
    limits = {
        field: (getattr(body, field) if field in body.model_fields_set
                else getattr(parent, field, None))
        for field in ("daily_call_limit", "daily_write_limit",
                      "daily_pad_limit")
    }
    try:
        token, row = await delegate_api_key(
            session, parent,
            name=body.name,
            scopes=body.scopes if body.scopes is not None
            else list(parent.scopes or []),
            expires_at=expires_at,
            require_approval=body.require_approval,
            allow_delegation=body.allow_delegation,
            **limits,
        )
    except DelegationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _private_json(
        {"key": _safe_key(row, parent.public_id), "token": token},
        status_code=201)


class McpKeyDelegation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_delegation: bool = Field(strict=True)


@mcp_keys_router.patch("/keys/{public_id}/delegation")
async def update_key_delegation(
    public_id: str,
    body: McpKeyDelegation,
    user: UserSession = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
):
    """Toggle the delegation opt-in (#275), browser owner only."""
    row = (await session.execute(select(McpApiKey).where(
        McpApiKey.owner_id == user.id, McpApiKey.public_id == public_id,
    ).with_for_update())).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Connexion introuvable.")
    if row.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Cette connexion est révoquée.")
    row.allow_delegation = body.allow_delegation
    await record_audit(
        session,
        Principal(id=UUID(str(user.id))),
        action="mcp_key.delegation_updated",
        resource_type="mcp_api_key",
        resource_id=row.id,
        metadata={"tool": "mcp_key.delegation_updated",
                  "result": "success", "key_kind": "mcp"},
        mcp_api_key_id=row.id,
        chain=True,
    )
    await session.commit()
    await session.refresh(row)
    return _private_json({"key": _safe_key(row)})
