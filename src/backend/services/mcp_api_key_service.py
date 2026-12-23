"""Machine-to-machine authentication for MCP tool calls in production.

Fully separate from the Keycloak/OIDC web login (routers/auth_router.py):
MCP clients (hub-bot, agents) don't do a browser OAuth dance, they hold a
static Bearer API key. This module owns that key's whole lifecycle —
generation, verification, revocation, rotation — and is the only code
allowed to read or write McpApiKey.secret_hash.

Token shape: "amk_<public_id>_<secret>"
  · public_id (16 hex chars) is stored in cleartext and indexed — it's how
    verification finds the one candidate row in O(1) instead of scanning
    every hash in the table.
  · secret (32 random bytes, base64-urlsafe) is never stored, only
    sha256(secret) is. Losing the DB doesn't hand out usable keys: the
    secret's 256 bits of entropy make offline brute force infeasible against
    the bare hash even without a pepper — the same threat model GitHub/AWS
    use for API tokens (unlike user passwords, which need a slow KDF because
    humans pick low-entropy secrets; these are machine-generated).
  · Comparison is constant-time (hmac.compare_digest) so response timing
    can't be used to guess the hash byte by byte.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Tuple
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from application.revocation import publish_revocation, revocation_event
from database.models.mcp_api_key_model import McpApiKey
from services.key_budgets import validate_limits

_TOKEN_PREFIX = "amk"
_PUBLIC_ID_BYTES = 8  # -> 16 hex chars
_SECRET_BYTES = 32  # -> 256 bits of entropy
API_KEY_SCOPES = frozenset({"read", "write"})


@dataclass(frozen=True)
class McpPrincipal:
    owner_id: UUID
    scopes: frozenset[str]
    # #62 strict: single-workspace binding of the key, None = unbound
    # (legacy keys and OAuth principals).
    workspace_id: Optional[UUID] = None
    # #262: set only for API-key principals (OAuth/dev have no key row
    # to budget); key_name snapshots the label for budget alerts.
    key_id: Optional[UUID] = None
    key_name: str = ""
    # #260: True = write tools become human-approved proposals.
    require_approval: bool = False
    # #275: delegation mandate of this key (depth 0 = owner-minted
    # root). allow_delegation is the owner opt-in to mint delegates.
    allow_delegation: bool = False
    delegation_depth: int = 0
    delegated_from_id: Optional[UUID] = None


def normalize_scopes(scopes) -> list[str]:
    if not isinstance(scopes, (list, tuple, set, frozenset)) or not scopes:
        raise ValueError("MCP API keys require explicit read and/or write scopes")
    if any(not isinstance(scope, str) or scope not in API_KEY_SCOPES for scope in scopes):
        raise ValueError("MCP API key scopes must be read and/or write")
    return sorted(set(scopes))


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _split_token(token: str) -> Optional[Tuple[str, str]]:
    """Parse "amk_<public_id>_<secret>". None if malformed."""
    parts = token.split("_", 2)
    if len(parts) != 3 or parts[0] != _TOKEN_PREFIX:
        return None
    _, public_id, secret = parts
    if not public_id or not secret:
        return None
    return public_id, secret


def _generate_key_material() -> Tuple[str, str, str]:
    """Fresh (public_id, plaintext secret, secret_hash) triple. Pure/no I/O
    so create_api_key and rotate_api_key can share it without either one
    forcing an extra commit on the other."""
    public_id = secrets.token_hex(_PUBLIC_ID_BYTES)
    secret = secrets.token_urlsafe(_SECRET_BYTES)
    return public_id, secret, _hash_secret(secret)


async def create_api_key(
    session: AsyncSession,
    owner_id: UUID,
    name: Optional[str] = None,
    expires_at: Optional[datetime] = None,
    scopes=("read",),
    workspace_id: Optional[UUID] = None,
    daily_call_limit: Optional[int] = None,
    daily_write_limit: Optional[int] = None,
    daily_pad_limit: Optional[int] = None,
    require_approval: bool = False,
    allow_delegation: bool = False,
) -> Tuple[str, McpApiKey]:
    """Mint a new MCP API key bound to owner_id.

    Returns (plaintext_token, row). The plaintext token is shown exactly
    once here — it is never persisted and cannot be recovered later, only
    rotated (see rotate_api_key).
    """
    scopes = normalize_scopes(scopes)
    # #262: None = unlimited (default); invalid ceilings never mint.
    limits = validate_limits(daily_call_limit, daily_write_limit, daily_pad_limit)
    if workspace_id is not None:
        # Binding requires membership; a write key requires the editor
        # role. Non-member and insufficient role both raise ValueError
        # here — the router maps it to the indistinguishable 404.
        from application.workspaces import ROLE_RANK, get_membership

        found = await get_membership(session, workspace_id, owner_id)
        minimum = "editor" if "write" in scopes else "viewer"
        if found is None or ROLE_RANK[found[1].role] < ROLE_RANK[minimum]:
            raise ValueError("workspace not found or access denied")
    public_id, secret, secret_hash = _generate_key_material()
    row = McpApiKey(
        owner_id=owner_id,
        public_id=public_id,
        secret_hash=secret_hash,
        name=name,
        expires_at=expires_at,
        scopes=scopes,
        workspace_id=workspace_id,
        require_approval=bool(require_approval),
        allow_delegation=bool(allow_delegation),
        **limits,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    token = f"{_TOKEN_PREFIX}_{public_id}_{secret}"
    return token, row


async def verify_api_key(session: AsyncSession, token: Optional[str]) -> Optional[UUID]:
    """Return the owner_id for a valid, non-revoked, non-expired token.

    This compatibility API resolves identity only. Tool authorization must use
    verify_api_key_principal and check its scopes, as the MCP router does.

    Returns None on any failure (missing, malformed, unknown, revoked,
    expired, or wrong secret) — callers should not distinguish these cases
    to avoid leaking which part of the token was wrong.
    """
    principal = await verify_api_key_principal(session, token)
    return principal.owner_id if principal is not None else None


async def verify_api_key_principal(session: AsyncSession, token: Optional[str]) -> Optional[McpPrincipal]:
    """Authenticate a key and return its immutable identity and scope bound."""
    if not token:
        return None
    parsed = _split_token(token.strip())
    if parsed is None:
        return None
    public_id, secret = parsed

    stmt = select(McpApiKey).where(McpApiKey.public_id == public_id)
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        return None
    if row.revoked_at is not None:
        return None
    if row.expires_at is not None and row.expires_at <= datetime.now(timezone.utc):
        return None
    if not hmac.compare_digest(row.secret_hash, _hash_secret(secret)):
        return None
    try:
        scopes = frozenset(normalize_scopes(row.scopes))
    except ValueError:
        return None

    workspace_id = getattr(row, "workspace_id", None)
    if workspace_id is not None:
        # Bound key (#62 strict): membership is re-checked on every
        # use, so leaving/being removed from the workspace (or its
        # deletion) kills the key instead of widening it. A downgrade
        # to viewer drops the write scope, never the read confinement.
        from application.workspaces import ROLE_RANK, get_membership

        found = await get_membership(session, workspace_id, row.owner_id)
        if found is None:
            return None
        if ROLE_RANK[found[1].role] < ROLE_RANK["editor"]:
            scopes = frozenset(s for s in scopes if s != "write")
            if not scopes:
                return None
    if getattr(row, "delegated_from_id", None) is not None:
        # #275: a delegate lives only inside its mandant chain. A
        # revoked/expired/narrowed ancestor kills it here even if the
        # revocation cascade was somehow missed.
        from application.agent_delegation import chain_is_active

        if not await chain_is_active(session, McpApiKey, row):
            return None
    row.last_used_at = datetime.now(timezone.utc)
    await session.commit()
    return McpPrincipal(
        row.owner_id, scopes, workspace_id,
        key_id=row.id, key_name=row.name or "",
        require_approval=bool(getattr(row, "require_approval", False)),
        allow_delegation=bool(getattr(row, "allow_delegation", False)),
        delegation_depth=int(getattr(row, "delegation_depth", 0) or 0),
        delegated_from_id=getattr(row, "delegated_from_id", None))


async def revoke_api_key(session: AsyncSession, public_id: str) -> bool:
    """Revoke a key by its public_id. Returns False if unknown or already revoked."""
    stmt = select(McpApiKey).where(McpApiKey.public_id == public_id)
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.now(timezone.utc)
    # #260: a revoked key must not leave live proposals behind.
    from application.agent_approvals import cancel_for_credential
    await cancel_for_credential(session, source="mcp", credential_id=row.id)
    # #275: revoking a mandant revokes its whole delegate subtree.
    await _revoke_delegate_subtree(session, row, revoked_via="cascade")
    await session.commit()
    await publish_revocation(revocation_event(
        "agent_revoked", user_id=row.owner_id, credential_id=row.id,
        workspace_id=row.workspace_id))
    return True


async def rotate_api_key(
    session: AsyncSession, public_id: str,
) -> Optional[Tuple[str, McpApiKey]]:
    """Revoke the given key and mint a fresh one for the same owner/name/expiry,
    in a single commit — the old key never ends up revoked without a
    replacement (or vice versa) even if the process dies right after.

    None if the key is unknown or already revoked — callers should mint a
    brand-new key with create_api_key in that case instead of rotating.
    """
    stmt = select(McpApiKey).where(McpApiKey.public_id == public_id)
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        return None
    scopes = normalize_scopes(row.scopes)
    row.revoked_at = datetime.now(timezone.utc)
    from application.agent_approvals import cancel_for_credential
    await cancel_for_credential(session, source="mcp", credential_id=row.id)
    # #275: rotation is a revocation for delegates: the subtree is
    # cascade-revoked rather than silently transferred to the new
    # secret (rotation often means the old one leaked).
    await _revoke_delegate_subtree(session, row, revoked_via="rotation")

    new_public_id, new_secret, new_secret_hash = _generate_key_material()
    new_row = McpApiKey(
        owner_id=row.owner_id,
        public_id=new_public_id,
        secret_hash=new_secret_hash,
        name=row.name,
        expires_at=row.expires_at,
        scopes=scopes,
        workspace_id=getattr(row, "workspace_id", None),
        daily_call_limit=getattr(row, "daily_call_limit", None),
        daily_write_limit=getattr(row, "daily_write_limit", None),
        daily_pad_limit=getattr(row, "daily_pad_limit", None),
        require_approval=bool(getattr(row, "require_approval", False)),
        # The replacement keeps the same mandate link and opt-in; it
        # is a sibling of the revoked key, not a new root.
        allow_delegation=bool(getattr(row, "allow_delegation", False)),
        delegated_from_id=getattr(row, "delegated_from_id", None),
        delegation_depth=int(getattr(row, "delegation_depth", 0) or 0),
    )
    session.add(new_row)
    await session.commit()
    await publish_revocation(revocation_event(
        "agent_revoked", user_id=row.owner_id, credential_id=row.id,
        workspace_id=row.workspace_id))
    await session.refresh(new_row)
    token = f"{_TOKEN_PREFIX}_{new_public_id}_{new_secret}"
    return token, new_row



async def _revoke_delegate_subtree(
    session: AsyncSession, row: McpApiKey, *, revoked_via: str,
) -> list:
    """Cascade-revoke every live delegate below ``row`` (#275).

    Each cascade revocation cancels the delegate's pending proposals
    and lands in the chained agent journal with its mandate link, so
    the owner can reconstruct why a sub-key died. Caller commits.
    """
    from application.agent_approvals import cancel_for_credential
    from application.agent_delegation import mandate_metadata, revoke_descendants
    from application.audit import record_audit
    from application.principal import Principal

    revoked = await revoke_descendants(session, McpApiKey, row)
    by_id = {row.id: row, **{child.id: child for child in revoked}}
    for child in revoked:
        await cancel_for_credential(session, source="mcp", credential_id=child.id)
        parent = by_id.get(child.delegated_from_id)
        await record_audit(
            session, Principal(id=row.owner_id),
            action="mcp_key.revoked", resource_type="mcp_api_key",
            resource_id=child.id,
            metadata={
                "tool": "mcp_key.revoked", "result": "success",
                "key_kind": "mcp", "revoked_via": revoked_via,
                **mandate_metadata(
                    parent_public_id=parent.public_id if parent else "",
                    depth=int(child.delegation_depth or 0),
                    scopes=child.scopes or [],
                    expires_at=child.expires_at),
            },
            mcp_api_key_id=child.id, chain=True,
        )
    return revoked


async def delegate_api_key(
    session: AsyncSession,
    parent: McpApiKey,
    *,
    name: str,
    scopes,
    expires_at: Optional[datetime],
    daily_call_limit: Optional[int] = None,
    daily_write_limit: Optional[int] = None,
    daily_pad_limit: Optional[int] = None,
    require_approval: Optional[bool] = None,
    allow_delegation: bool = False,
) -> Tuple[str, McpApiKey]:
    """Mint a delegate key inside ``parent``'s mandate (#275).

    The mandate rules live in application.agent_delegation; any
    escalation (scope, budget, expiry, dropped approval, delegation
    not opted in, depth/capacity) is journaled as a chained denial
    and raised as DelegationError. The workspace binding is inherited
    exactly. Returns (plaintext_token, row), shown once.
    """
    from application.agent_delegation import (
        DelegationError, assert_ancestors_allow_delegation,
        assert_delegate_capacity, mandate_metadata, validate_mandate,
    )
    from application.audit import record_audit
    from application.principal import Principal

    clean_name = " ".join(str(name or "").split())
    requested = list(scopes) if isinstance(scopes, (list, tuple, set)) else []
    try:
        if not 1 <= len(clean_name) <= 120:
            raise DelegationError(
                "invalid_name",
                "Delegate name must contain between 1 and 120 characters")
        limits = validate_limits(
            daily_call_limit, daily_write_limit, daily_pad_limit)
        mandate = validate_mandate(
            parent, scopes=requested, expires_at=expires_at,
            limits=limits, require_approval=require_approval,
            allow_delegation=allow_delegation)
        await assert_ancestors_allow_delegation(session, McpApiKey, parent)
        await assert_delegate_capacity(session, McpApiKey, parent.id)
        now = datetime.now(timezone.utc)
        active = (await session.execute(
            select(func.count()).select_from(McpApiKey).where(
                McpApiKey.owner_id == parent.owner_id,
                McpApiKey.revoked_at.is_(None),
                or_(McpApiKey.expires_at.is_(None),
                    McpApiKey.expires_at > now),
            ))).scalar_one()
        if active >= 20:
            raise DelegationError(
                "key_limit",
                "Revoke an unused connection before creating another "
                "(limit: 20)")
    except DelegationError as error:
        await record_audit(
            session, Principal(id=parent.owner_id),
            action="mcp_key.delegation_denied",
            resource_type="mcp_api_key", resource_id=parent.id,
            metadata={
                "tool": "mcp_key.delegation_denied", "result": "denied",
                "key_kind": "mcp", "error_code": error.code,
                **mandate_metadata(
                    parent_public_id=parent.public_id,
                    depth=int(getattr(parent, "delegation_depth", 0) or 0) + 1,
                    scopes=requested, expires_at=expires_at),
            },
            mcp_api_key_id=parent.id, chain=True,
        )
        await session.commit()
        raise
    except ValueError as error:
        raise DelegationError("invalid_mandate", str(error)) from error

    public_id, secret, secret_hash = _generate_key_material()
    row = McpApiKey(
        owner_id=parent.owner_id,
        public_id=public_id,
        secret_hash=secret_hash,
        name=clean_name,
        expires_at=mandate["expires_at"],
        scopes=mandate["scopes"],
        workspace_id=mandate["workspace_id"],
        require_approval=mandate["require_approval"],
        allow_delegation=mandate["allow_delegation"],
        delegated_from_id=parent.id,
        delegation_depth=mandate["delegation_depth"],
        daily_call_limit=mandate["daily_call_limit"],
        daily_write_limit=mandate["daily_write_limit"],
        daily_pad_limit=mandate["daily_pad_limit"],
    )
    session.add(row)
    await session.flush()
    await record_audit(
        session, Principal(id=parent.owner_id),
        action="mcp_key.delegated", resource_type="mcp_api_key",
        resource_id=row.id,
        metadata={
            "tool": "mcp_key.delegated", "result": "success",
            "key_kind": "mcp", "delegate_key_id": row.public_id,
            **mandate_metadata(
                parent_public_id=parent.public_id,
                depth=mandate["delegation_depth"],
                scopes=mandate["scopes"],
                expires_at=mandate["expires_at"]),
        },
        mcp_api_key_id=parent.id, chain=True,
    )
    await session.commit()
    await session.refresh(row)
    return f"{_TOKEN_PREFIX}_{public_id}_{secret}", row
