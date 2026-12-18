"""Creation and authentication of scoped external API tokens."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from application.audit import record_audit
from application.principal import ALL_EXTERNAL_SCOPES, Principal
from database.models import ApiTokenStore, UserStore
from services.key_budgets import BudgetExceeded, charge, queue_budget_alerts, validate_limits


class ApiTokenError(ValueError):
    pass


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class ApiTokenService:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def validate_scopes(scopes: Iterable[str]) -> list[str]:
        normalized = sorted({str(scope).strip() for scope in scopes if str(scope).strip()})
        unknown = [scope for scope in normalized if scope not in ALL_EXTERNAL_SCOPES]
        if unknown:
            raise ApiTokenError(f"Unknown API token scope: {unknown[0]}")
        if not normalized:
            raise ApiTokenError("At least one API token scope is required")
        return normalized

    async def create(
        self,
        principal: Principal,
        *,
        name: str,
        scopes: Iterable[str],
        expires_in_days: int,
        workspace_id: UUID | None = None,
        daily_call_limit: int | None = None,
        daily_write_limit: int | None = None,
        daily_pad_limit: int | None = None,
        require_approval: bool = False,
    ) -> tuple[ApiTokenStore, str]:
        name = " ".join(name.strip().split())
        if not 1 <= len(name) <= 120:
            raise ApiTokenError("Token name must contain between 1 and 120 characters")
        if not 1 <= expires_in_days <= 365:
            raise ApiTokenError("Token expiration must be between 1 and 365 days")

        normalized_scopes = self.validate_scopes(scopes)
        # #260: sharing writes are not proposal-gated, so an approval
        # token must never carry pads:share (it would bypass review).
        if require_approval and "pads:share" in normalized_scopes:
            raise ApiTokenError(
                "Approval mode cannot be combined with the pads:share scope")
        # #262: None = unlimited (default); invalid ceilings never mint.
        try:
            limits = validate_limits(
                daily_call_limit, daily_write_limit, daily_pad_limit)
        except ValueError as error:
            raise ApiTokenError(str(error)) from error
        if workspace_id is not None:
            # Same binding contract as MCP keys (#62 strict): member
            # required, editor when any write-ish scope is granted.
            # Non-member = indistinguishable "not found" wording.
            from application.workspaces import ROLE_RANK, get_membership

            found = await get_membership(self.session, workspace_id, principal.id)
            write_scopes = {"pads:write", "pads:share", "capture:write"}
            minimum = "editor" if write_scopes & set(normalized_scopes) else "viewer"
            if found is None or ROLE_RANK[found[1].role] < ROLE_RANK[minimum]:
                raise ApiTokenError("Workspace not found")
        raw_secret = secrets.token_urlsafe(32)
        # The prefix is parsed as the third underscore-delimited component of
        # the credential. Hex avoids the '_' character that token_urlsafe may
        # generate and keeps lookup deterministic.
        prefix = secrets.token_hex(8)
        raw_token = f"alcove_at_{prefix}_{raw_secret}"
        token = ApiTokenStore(
            user_id=principal.id,
            name=name,
            token_prefix=prefix,
            token_hash=_hash_token(raw_token),
            scopes=normalized_scopes,
            expires_at=datetime.now(timezone.utc) + timedelta(days=expires_in_days),
            workspace_id=workspace_id,
            require_approval=bool(require_approval),
            **limits,
        )
        self.session.add(token)
        await self.session.flush()
        await record_audit(
            self.session,
            principal,
            action="api_token.created",
            resource_type="api_token",
            resource_id=token.id,
            metadata={"tool": "api_token.created", "result": "success",
                      "key_kind": "api", "scopes": normalized_scopes,
                      "expires_in_days": expires_in_days,
                      "workspace_id": str(workspace_id) if workspace_id else None,
                      "require_approval": bool(require_approval),
                      **limits},
            chain=True,
        )
        await self.session.commit()
        await self.session.refresh(token)
        return token, raw_token

    async def authenticate(self, raw_token: str, *, writes: int = 0, pads: int = 0, route: str | None = None) -> Principal | None:
        # #262: every authenticated use charges 1 call (plus the
        # write/pad hints the HTTP boundary derived from the request)
        # against the token daily budgets. BudgetExceeded propagates
        # so the boundary can answer an explicit 429, never a 401.
        if not raw_token or len(raw_token) > 512:
            return None
        parts = raw_token.split("_", 3)
        if len(parts) != 4 or parts[0] != "alcove" or parts[1] != "at":
            return None
        prefix = parts[2]
        token = (await self.session.execute(
            select(ApiTokenStore).where(ApiTokenStore.token_prefix == prefix)
        )).scalar_one_or_none()
        if not token or not hmac.compare_digest(token.token_hash, _hash_token(raw_token)):
            return None

        now = datetime.now(timezone.utc)
        if token.revoked_at is not None or token.expires_at <= now:
            return None

        user = await UserStore.get_by_id(self.session, token.user_id)
        if not user:
            return None

        workspace_id = getattr(token, "workspace_id", None)
        scopes = frozenset(token.scopes or [])
        if workspace_id is not None:
            # Bound token (#62 strict): membership re-checked on every
            # use; leaving the workspace kills the token, a viewer
            # downgrade drops write-ish scopes. Never widens.
            from application.workspaces import ROLE_RANK, get_membership

            found = await get_membership(self.session, workspace_id, token.user_id)
            if found is None:
                return None
            if ROLE_RANK[found[1].role] < ROLE_RANK["editor"]:
                scopes = frozenset(
                    s for s in scopes
                    if s not in {"pads:write", "pads:share", "capture:write"}
                )
                if not scopes:
                    return None

        actor = Principal(
            id=user.id,
            auth_type="api_token",
            scopes=scopes,
            token_id=token.id,
            workspace_id=workspace_id,
            require_approval=bool(getattr(token, "require_approval", False)),
            token_name=token.name,
            username=user.username,
            email=user.email,
            roles=tuple(user.roles or []),
        )
        try:
            charged = await charge(
                self.session, ApiTokenStore, token.id,
                calls=1, writes=writes, pads=pads,
            )
        except BudgetExceeded as exceeded:
            await record_audit(
                self.session,
                actor,
                action="api_token.budget_exceeded",
                resource_type="api_token",
                resource_id=token.id,
                metadata={"tool": route or "api_token.used", "result": "denied",
                          "key_kind": "api", **exceeded.as_dict()},
                chain=True,
            )
            await self.session.commit()
            raise
        except KeyError:
            await self.session.rollback()
            return None
        alerts = await queue_budget_alerts(
            self.session,
            owner_id=user.id,
            key_name=token.name,
            key_kind="api",
            alerts=charged.alerts,
        )
        token.last_used_at = now
        await record_audit(
            self.session,
            Principal(
                id=user.id,
                auth_type="api_token",
                scopes=scopes,
                token_id=token.id,
                workspace_id=workspace_id,
                username=user.username,
                email=user.email,
                roles=tuple(user.roles or []),
            ),
            action="api_token.used",
            resource_type="api_token",
            resource_id=token.id,
            metadata={"tool": route or "api_token.used", "result": "success",
                      "key_kind": "api"},
            chain=True,
        )
        await self.session.commit()
        if alerts:
            from application.notifications import publish_many

            await publish_many(alerts)
        return Principal(
            id=user.id,
            auth_type="api_token",
            scopes=scopes,
            token_id=token.id,
            workspace_id=workspace_id,
            require_approval=bool(getattr(token, "require_approval", False)),
            token_name=token.name,
            username=user.username,
            email=user.email,
            email_verified=user.email_verified,
            name=user.name or "",
            given_name=user.given_name or "",
            family_name=user.family_name or "",
            roles=tuple(user.roles or []),
        )

    async def is_active(self, principal: Principal) -> bool:
        """Check revocation/expiry for an already-authenticated connection."""
        if not principal.is_api_token or principal.token_id is None:
            return True
        token = (await self.session.execute(
            select(ApiTokenStore.expires_at, ApiTokenStore.revoked_at).where(
                ApiTokenStore.id == principal.token_id,
                ApiTokenStore.user_id == principal.id,
            )
        )).one_or_none()
        if token is None:
            return False
        expires_at, revoked_at = token
        return revoked_at is None and expires_at > datetime.now(timezone.utc)

    async def list_for_user(self, user_id: UUID) -> list[ApiTokenStore]:
        result = await self.session.execute(
            select(ApiTokenStore)
            .where(ApiTokenStore.user_id == user_id)
            .order_by(ApiTokenStore.created_at.desc())
        )
        return list(result.scalars().all())

    async def revoke(self, principal: Principal, token_id: UUID) -> bool:
        token = (await self.session.execute(
            select(ApiTokenStore).where(
                ApiTokenStore.id == token_id,
                ApiTokenStore.user_id == principal.id,
            )
        )).scalar_one_or_none()
        if not token:
            return False
        if token.revoked_at is None:
            token.revoked_at = datetime.now(timezone.utc)
            # #260: no live proposals behind a revoked token.
            from application.agent_approvals import cancel_for_credential
            await cancel_for_credential(
                self.session, source="api_token", credential_id=token.id)
            await record_audit(
                self.session,
                principal,
                action="api_token.revoked",
                resource_type="api_token",
                resource_id=token.id,
                metadata={"tool": "api_token.revoked", "result": "success",
                          "key_kind": "api"},
                chain=True,
            )
            await self.session.commit()
        return True


    async def update_budgets(
        self, principal: Principal, token_id: UUID, changes: dict,
    ) -> ApiTokenStore | None:
        """Edit daily ceilings (#262). ``changes`` holds only the fields
        the owner sent; an explicit None restores unlimited. Returns
        None when the token is not the principal's, raises
        ApiTokenError for a revoked token or an invalid ceiling."""
        try:
            validated = {
                field: validate_limits(**{field: value})[field]
                for field, value in changes.items()
            }
        except ValueError as error:
            raise ApiTokenError(str(error)) from error
        token = (await self.session.execute(
            select(ApiTokenStore).where(
                ApiTokenStore.id == token_id,
                ApiTokenStore.user_id == principal.id,
            ).with_for_update()
        )).scalar_one_or_none()
        if token is None:
            return None
        if token.revoked_at is not None:
            raise ApiTokenError("Token is revoked")
        for field, value in validated.items():
            setattr(token, field, value)
        await record_audit(
            self.session,
            principal,
            action="api_token.budgets_updated",
            resource_type="api_token",
            resource_id=token.id,
            metadata={"tool": "api_token.budgets_updated", "result": "success",
                      "key_kind": "api"},
            chain=True,
        )
        await self.session.commit()
        await self.session.refresh(token)
        return token


    async def update_approval(
        self, principal: Principal, token_id: UUID, require_approval: bool,
    ) -> ApiTokenStore | None:
        """Toggle proposal mode (#260). None = not the principal's token."""
        token = (await self.session.execute(
            select(ApiTokenStore).where(
                ApiTokenStore.id == token_id,
                ApiTokenStore.user_id == principal.id,
            ).with_for_update()
        )).scalar_one_or_none()
        if token is None:
            return None
        if token.revoked_at is not None:
            raise ApiTokenError("Token is revoked")
        if require_approval and "pads:share" in (token.scopes or []):
            raise ApiTokenError(
                "Approval mode cannot be combined with the pads:share scope; "
                "revoke this token and create one without sharing")
        token.require_approval = bool(require_approval)
        await record_audit(
            self.session,
            principal,
            action="api_token.approval_updated",
            resource_type="api_token",
            resource_id=token.id,
            metadata={"require_approval": bool(require_approval)},
        )
        await self.session.commit()
        await self.session.refresh(token)
        return token
