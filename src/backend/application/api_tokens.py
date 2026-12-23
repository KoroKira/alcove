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
from application.revocation import publish_revocation, revocation_event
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
        allow_delegation: bool = False,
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
            allow_delegation=bool(allow_delegation),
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

        if getattr(token, "delegated_from_id", None) is not None:
            # #275: a delegate lives only inside its mandant chain.
            from application.agent_delegation import chain_is_active

            if not await chain_is_active(self.session, ApiTokenStore, token):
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
            allow_delegation=bool(getattr(token, "allow_delegation", False)),
            delegation_depth=int(getattr(token, "delegation_depth", 0) or 0),
            delegated_from_id=getattr(token, "delegated_from_id", None),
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
            select(ApiTokenStore).where(
                ApiTokenStore.id == principal.token_id,
                ApiTokenStore.user_id == principal.id,
            )
        )).scalar_one_or_none()
        if token is None:
            return False
        if token.revoked_at is not None or \
                token.expires_at <= datetime.now(timezone.utc):
            return False
        if getattr(token, "delegated_from_id", None) is not None:
            # #275: a live connection dies with its mandant chain.
            from application.agent_delegation import chain_is_active

            return await chain_is_active(self.session, ApiTokenStore, token)
        return True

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
            # #275: revoking a mandant revokes its whole subtree.
            cascaded = await self._revoke_delegate_subtree(token)
            await record_audit(
                self.session,
                principal,
                action="api_token.revoked",
                resource_type="api_token",
                resource_id=token.id,
                metadata={"tool": "api_token.revoked", "result": "success",
                          "key_kind": "api", "cascade_count": len(cascaded),
                          "workspace_id": str(token.workspace_id)
                          if token.workspace_id else None},
                chain=True,
            )
            await self.session.commit()
            # Open WebSockets held by this token (and its delegates,
            # whose chain check now fails) close immediately.
            await publish_revocation(revocation_event(
                "agent_revoked", user_id=token.user_id,
                credential_id=token.id, workspace_id=token.workspace_id))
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
        # #275: never narrow a mandant below a live delegate.
        from application.agent_delegation import (
            DelegationError, assert_budget_not_below_delegates)
        try:
            await assert_budget_not_below_delegates(
                self.session, ApiTokenStore, token, validated)
        except DelegationError as error:
            raise ApiTokenError(str(error)) from error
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

    async def _revoke_delegate_subtree(self, token: ApiTokenStore) -> list:
        """Cascade-revoke every live delegate below ``token`` (#275).

        Each cascade revocation cancels pending proposals and lands in
        the chained agent journal with its mandate link. Caller commits.
        """
        from application.agent_approvals import cancel_for_credential
        from application.agent_delegation import (
            mandate_metadata, revoke_descendants)

        revoked = await revoke_descendants(self.session, ApiTokenStore, token)
        by_id = {token.id: token, **{child.id: child for child in revoked}}
        for child in revoked:
            await cancel_for_credential(
                self.session, source="api_token", credential_id=child.id)
            parent = by_id.get(child.delegated_from_id)
            await record_audit(
                self.session,
                Principal(id=token.user_id),
                action="api_token.revoked",
                resource_type="api_token",
                resource_id=child.id,
                metadata={
                    "tool": "api_token.revoked", "result": "success",
                    "key_kind": "api", "revoked_via": "cascade",
                    **mandate_metadata(
                        parent_public_id=str(parent.id) if parent else "",
                        depth=int(child.delegation_depth or 0),
                        scopes=child.scopes or [],
                        expires_at=child.expires_at),
                },
                api_token_id=child.id,
                chain=True,
            )
        return revoked

    async def delegate(
        self,
        actor: Principal,
        parent: ApiTokenStore,
        *,
        name: str,
        scopes: Iterable[str],
        expires_at: datetime | None,
        daily_call_limit: int | None = None,
        daily_write_limit: int | None = None,
        daily_pad_limit: int | None = None,
        require_approval: bool | None = None,
        allow_delegation: bool = False,
    ) -> tuple[ApiTokenStore, str]:
        """Mint a delegate token inside ``parent``'s mandate (#275).

        ``actor`` is the browser-session owner or the parent token
        itself; either way the mandate rules are identical and any
        escalation is journaled as a chained denial before raising
        DelegationError. Workspace binding is inherited exactly.
        Returns (row, raw_token), the raw token shown once.
        """
        from application.agent_delegation import (
            DelegationError, assert_ancestors_allow_delegation,
            assert_delegate_capacity, mandate_metadata, validate_mandate)

        clean_name = " ".join(str(name or "").split())
        requested = list(scopes) if isinstance(
            scopes, (list, tuple, set, frozenset)) else []
        try:
            if not 1 <= len(clean_name) <= 120:
                raise DelegationError(
                    "invalid_name",
                    "Delegate name must contain between 1 and 120 characters")
            try:
                limits = validate_limits(
                    daily_call_limit, daily_write_limit, daily_pad_limit)
            except ValueError as error:
                raise DelegationError("invalid_mandate", str(error)) from error
            mandate = validate_mandate(
                parent, scopes=requested, expires_at=expires_at,
                limits=limits, require_approval=require_approval,
                allow_delegation=allow_delegation)
            if mandate["require_approval"] and "pads:share" in mandate["scopes"]:
                raise DelegationError(
                    "approval_dropped",
                    "Approval mode cannot be combined with the "
                    "pads:share scope")
            await assert_ancestors_allow_delegation(
                self.session, ApiTokenStore, parent)
            await assert_delegate_capacity(
                self.session, ApiTokenStore, parent.id)
        except DelegationError as error:
            await record_audit(
                self.session,
                actor,
                action="api_token.delegation_denied",
                resource_type="api_token",
                resource_id=parent.id,
                metadata={
                    "tool": "api_token.delegation_denied",
                    "result": "denied", "key_kind": "api",
                    "error_code": error.code,
                    **mandate_metadata(
                        parent_public_id=str(parent.id),
                        depth=int(getattr(parent, "delegation_depth", 0) or 0) + 1,
                        scopes=requested, expires_at=expires_at),
                },
                api_token_id=parent.id,
                chain=True,
            )
            await self.session.commit()
            raise

        raw_secret = secrets.token_urlsafe(32)
        prefix = secrets.token_hex(8)
        raw_token = f"alcove_at_{prefix}_{raw_secret}"
        token = ApiTokenStore(
            user_id=parent.user_id,
            name=clean_name,
            token_prefix=prefix,
            token_hash=_hash_token(raw_token),
            scopes=mandate["scopes"],
            expires_at=mandate["expires_at"],
            workspace_id=mandate["workspace_id"],
            require_approval=mandate["require_approval"],
            allow_delegation=mandate["allow_delegation"],
            delegated_from_id=parent.id,
            delegation_depth=mandate["delegation_depth"],
            daily_call_limit=mandate["daily_call_limit"],
            daily_write_limit=mandate["daily_write_limit"],
            daily_pad_limit=mandate["daily_pad_limit"],
        )
        self.session.add(token)
        await self.session.flush()
        await record_audit(
            self.session,
            actor,
            action="api_token.delegated",
            resource_type="api_token",
            resource_id=token.id,
            metadata={
                "tool": "api_token.delegated", "result": "success",
                "key_kind": "api", "delegate_key_id": str(token.id),
                **mandate_metadata(
                    parent_public_id=str(parent.id),
                    depth=mandate["delegation_depth"],
                    scopes=mandate["scopes"],
                    expires_at=mandate["expires_at"]),
            },
            api_token_id=parent.id,
            chain=True,
        )
        await self.session.commit()
        await self.session.refresh(token)
        return token, raw_token

    async def update_delegation(
        self, principal: Principal, token_id: UUID, allow_delegation: bool,
    ) -> ApiTokenStore | None:
        """Toggle the delegation opt-in (#275). Browser owner only;
        the router enforces the session. None = not the principal's."""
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
        token.allow_delegation = bool(allow_delegation)
        await record_audit(
            self.session,
            principal,
            action="api_token.delegation_updated",
            resource_type="api_token",
            resource_id=token.id,
            metadata={"tool": "api_token.delegation_updated",
                      "result": "success", "key_kind": "api"},
            chain=True,
        )
        await self.session.commit()
        await self.session.refresh(token)
        return token
