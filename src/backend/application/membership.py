"""Single application service for sharing: pad/folder grants and guest links.

Issue #63: fine-grained roles (viewer/commenter/editor/admin) per pad and
per folder, optional expiry on every grant, expiring guest share links,
and an audit entry for every permission change. The legacy
``sharing_policy``/``whitelist`` fields are kept in sync for compatibility
exactly as before: write-capable members (editor, admin) appear in the
whitelist, read/comment-only members do not.
"""
import logging
import secrets
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import defer
from sqlalchemy.ext.asyncio import AsyncSession

from error_logging import log_best_effort_failure

from application.audit import record_audit
from application.authorization import (
    GRANTABLE_ROLES,
    LINK_ROLES,
    PadAction,
    PadRole,
    authorize,
    effective_role,
    hash_share_token,
)
from application.errors import PermissionDeniedError, ResourceNotFoundError, ValidationError
from application.notifications import notify, publish
from application.principal import Principal
from application.revocation import publish_revocation, revocation_event
from database.models import FolderMemberStore, PadMemberStore, PadStore, ShareLinkStore
from database.models.user_model import UserStore

logger = logging.getLogger(__name__)

VALID_ROLES = {role.value for role in GRANTABLE_ROLES}
VALID_LINK_ROLES = {role.value for role in LINK_ROLES}
VALID_POLICIES = {"private", "whitelist", "public"}
# Roles mirrored into the legacy whitelist (the historical write boundary).
WHITELIST_ROLES = {"editor", "admin"}
MAX_FOLDER_LENGTH = 80


def _validate_role(role: str) -> None:
    if role not in VALID_ROLES:
        raise ValidationError(
            "Role must be one of 'viewer', 'commenter', 'editor', 'admin'"
        )


def _validate_expiry(expires_at: Optional[datetime]) -> Optional[datetime]:
    if expires_at is None:
        return None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        raise ValidationError("expires_at must be in the future")
    return expires_at


def _validate_folder(folder: str) -> str:
    folder = (folder or "").strip()
    if not folder or len(folder) > MAX_FOLDER_LENGTH:
        raise ValidationError("Folder name must be 1-80 characters")
    return folder


class MembershipService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _invalidate_cache(self, pad_id: UUID) -> None:
        # Membership and policy changes affect the legacy Pad cache too. The
        # durable membership query is authoritative, but stale policy fields
        # could otherwise keep a public/private transition invisible.
        try:
            from cache import RedisClient
            redis = await RedisClient.get_instance()
            await redis.delete(f"pad:{pad_id}")
        except Exception:
            # Cache invalidation is best-effort; PostgreSQL remains the source
            # of truth and the next read will repopulate the cache.
            log_best_effort_failure(logger, "membership_cache_invalidate", pad_id=pad_id)
            return

    async def _get_pad(self, pad_id: UUID) -> PadStore:
        pad = (await self.session.execute(
            select(PadStore).where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        )).scalar_one_or_none()
        if not pad:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def _require_share(self, principal: Principal, pad: PadStore) -> None:
        # Bound credential (#62 strict): sharing management only for
        # pads whose single home is the bound workspace.
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found")
        if not await authorize(self.session, principal, pad, PadAction.SHARE):
            raise PermissionDeniedError(
                "Only the pad owner or an admin can manage sharing"
            )

    async def _resolve_user(self, identity: str) -> UserStore:
        """Resolve an exact username or email to a user (share dialog add)."""
        identity = (identity or "").strip()
        if not identity:
            raise ValidationError("identity is required")
        user = (await self.session.execute(
            select(UserStore).where(
                or_(
                    func.lower(UserStore.email) == identity.lower(),
                    func.lower(UserStore.username) == identity.lower(),
                )
            )
        )).scalars().first()
        if user is None:
            raise ResourceNotFoundError("No user with that username or email")
        return user

    @staticmethod
    def _member_dict(member: Any, user: Optional[UserStore], *, source: str) -> dict[str, Any]:
        return {
            "id": member.id,
            "pad_id": getattr(member, "pad_id", None),
            "folder": getattr(member, "folder", None),
            "user_id": member.user_id,
            "username": user.username if user else None,
            "email": user.email if user else None,
            "name": user.name if user else None,
            "role": member.role,
            "source": source,
            "expires_at": member.expires_at,
            "created_at": member.created_at,
        }

    async def _users_by_id(self, user_ids: list[UUID]) -> dict[UUID, UserStore]:
        if not user_ids:
            return {}
        rows = (await self.session.execute(
            select(UserStore).where(UserStore.id.in_(user_ids))
        )).scalars().all()
        return {row.id: row for row in rows}

    async def ensure_owner(self, pad_id: UUID, owner_id: UUID) -> PadMemberStore:
        existing = (await self.session.execute(
            select(PadMemberStore).where(
                PadMemberStore.pad_id == pad_id,
                PadMemberStore.user_id == owner_id,
            )
        )).scalar_one_or_none()
        if existing:
            if existing.role != "owner":
                existing.role = "owner"
            if existing.expires_at is not None:
                existing.expires_at = None
            return existing
        member = PadMemberStore(pad_id=pad_id, user_id=owner_id, role="owner")
        self.session.add(member)
        await self.session.flush()
        return member

    async def set_policy(self, principal: Principal, pad_id: UUID, policy: str) -> PadStore:
        if policy not in VALID_POLICIES:
            raise ValidationError("Invalid sharing policy")
        pad = await self._get_pad(pad_id)
        await self._require_share(principal, pad)

        updated_at = datetime.now(timezone.utc)
        values: dict[str, Any] = {
            "sharing_policy": policy,
            "updated_at": updated_at,
        }
        if policy != "whitelist":
            # Public/private pads are read-only for non-owners: drop the
            # write/share-capable grants (editor, admin). Viewer and
            # commenter grants stay valid durable memberships, as explicit
            # viewers did before #63. Folder grants are untouched: they are
            # managed at folder level, and authorize() already refuses
            # write/share on public pads for non-owners.
            await self.session.execute(delete(PadMemberStore).where(
                PadMemberStore.pad_id == pad.id,
                PadMemberStore.user_id != pad.owner_id,
                PadMemberStore.role.in_(["editor", "admin"]),
            ))
        elif pad.whitelist:
            # Preserve legacy whitelist entries if an old deployment had them
            # without a corresponding row yet.
            for user_id in pad.whitelist:
                if user_id == pad.owner_id:
                    continue
                existing = (await self.session.execute(
                    select(PadMemberStore).where(
                        PadMemberStore.pad_id == pad.id,
                        PadMemberStore.user_id == user_id,
                    )
                )).scalar_one_or_none()
                if existing is None:
                    self.session.add(PadMemberStore(
                        pad_id=pad.id, user_id=user_id, role="editor"
                    ))

        await self.session.execute(
            update(PadStore).where(PadStore.id == pad.id).values(**values)
        )
        await record_audit(
            self.session,
            principal,
            action="pad.sharing_policy.updated",
            resource_type="pad",
            resource_id=pad.id,
            metadata={"policy": policy},
        )
        await self.session.commit()
        pad.sharing_policy = policy
        pad.updated_at = updated_at
        await self._invalidate_cache(pad.id)
        return pad

    async def add_member(
        self,
        principal: Principal,
        pad_id: UUID,
        user_id: UUID,
        role: str,
        expires_at: Optional[datetime] = None,
    ) -> PadMemberStore:
        _validate_role(role)
        expires_at = _validate_expiry(expires_at)
        pad = await self._get_pad(pad_id)
        await self._require_share(principal, pad)
        if user_id == pad.owner_id:
            raise ValidationError("The pad owner already has the owner role")

        member = (await self.session.execute(
            select(PadMemberStore).where(
                PadMemberStore.pad_id == pad.id,
                PadMemberStore.user_id == user_id,
            )
        )).scalar_one_or_none()
        if member is None:
            member = PadMemberStore(
                pad_id=pad.id, user_id=user_id, role=role, expires_at=expires_at
            )
            self.session.add(member)
        else:
            member.role = role
            member.expires_at = expires_at

        whitelist = list(pad.whitelist or [])
        if role in WHITELIST_ROLES and user_id not in whitelist:
            whitelist.append(user_id)
        if role not in WHITELIST_ROLES and user_id in whitelist:
            whitelist.remove(user_id)
        if whitelist != list(pad.whitelist or []):
            pad.whitelist = whitelist
            updated_at = datetime.now(timezone.utc)
            await self.session.execute(
                update(PadStore).where(PadStore.id == pad.id).values(
                    whitelist=whitelist,
                    updated_at=updated_at,
                )
            )
            pad.updated_at = updated_at

        await self.session.flush()

        await record_audit(
            self.session,
            principal,
            action="pad.member.upserted",
            resource_type="pad_member",
            resource_id=member.id,
            metadata={
                "pad_id": str(pad.id),
                "user_id": str(user_id),
                "role": role,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        notification = None
        if user_id != principal.id:
            notification = await notify(
                self.session,
                user_id=user_id,
                type_="pad_shared",
                actor_user_id=principal.id,
                actor_type="agent" if principal.is_api_token else "user",
                pad_id=pad.id,
                payload={
                    "pad_name": pad.display_name,
                    "role": role,
                    "actor_name": principal.name or principal.username,
                },
            )
        await self.session.commit()
        await publish(notification)
        await self._invalidate_cache(pad.id)
        return member

    async def add_member_by_identity(
        self,
        principal: Principal,
        pad_id: UUID,
        identity: str,
        role: str,
        expires_at: Optional[datetime] = None,
    ) -> PadMemberStore:
        user = await self._resolve_user(identity)
        return await self.add_member(principal, pad_id, user.id, role, expires_at)

    async def remove_member(self, principal: Principal, pad_id: UUID, user_id: UUID) -> bool:
        pad = await self._get_pad(pad_id)
        await self._require_share(principal, pad)
        if user_id == pad.owner_id:
            raise ValidationError("The pad owner cannot be removed")

        result = await self.session.execute(
            delete(PadMemberStore).where(
                PadMemberStore.pad_id == pad.id,
                PadMemberStore.user_id == user_id,
            )
        )
        whitelist = [uid for uid in (pad.whitelist or []) if uid != user_id]
        if whitelist != list(pad.whitelist or []):
            updated_at = datetime.now(timezone.utc)
            await self.session.execute(
                update(PadStore).where(PadStore.id == pad.id).values(
                    whitelist=whitelist,
                    updated_at=updated_at,
                )
            )
            pad.updated_at = updated_at
        notification = None
        if result.rowcount:
            await record_audit(
                self.session,
                principal,
                action="pad.member.removed",
                resource_type="pad",
                resource_id=pad.id,
                metadata={
                    "user_id": str(user_id),
                    "workspace_id": str(pad.workspace_id)
                    if pad.workspace_id else None,
                },
            )
            if user_id != principal.id:
                notification = await notify(
                    self.session,
                    user_id=user_id,
                    type_="pad_share_removed",
                    actor_user_id=principal.id,
                    actor_type="agent" if principal.is_api_token else "user",
                    pad_id=pad.id,
                    payload={
                        "pad_name": pad.display_name,
                        "actor_name": principal.name or principal.username,
                    },
                )
        await self.session.commit()
        await publish(notification)
        await self._invalidate_cache(pad.id)
        if result.rowcount:
            # Open WebSockets of the removed member close now, not at
            # the 30 s periodic check (collaboration lot 2).
            await publish_revocation(revocation_event(
                "pad_member_removed", user_id=user_id, pad_id=pad.id,
                workspace_id=pad.workspace_id))
        return bool(result.rowcount)

    async def list_members(
        self, principal: Principal, pad_id: UUID
    ) -> list[dict[str, Any]]:
        """Direct grants plus inherited folder grants, with user identity.

        Inherited rows carry ``source="folder"`` and are read-only from the
        pad dialog: they change at folder level, or by adding a direct
        per-pad override for the same user.
        """
        pad = await self._get_pad(pad_id)
        await self._require_share(principal, pad)
        direct = list((await self.session.execute(
            select(PadMemberStore)
            .where(PadMemberStore.pad_id == pad.id)
            .order_by(PadMemberStore.created_at)
        )).scalars().all())
        inherited: list[FolderMemberStore] = []
        if pad.folder:
            inherited = list((await self.session.execute(
                select(FolderMemberStore)
                .where(
                    FolderMemberStore.owner_id == pad.owner_id,
                    FolderMemberStore.folder == pad.folder,
                )
                .order_by(FolderMemberStore.created_at)
            )).scalars().all())
        users = await self._users_by_id(
            [m.user_id for m in direct] + [m.user_id for m in inherited]
        )
        return (
            [self._member_dict(m, users.get(m.user_id), source="pad") for m in direct]
            + [self._member_dict(m, users.get(m.user_id), source="folder") for m in inherited]
        )

    async def my_role(self, principal: Principal, pad_id: UUID) -> Optional[PadRole]:
        pad = await self._get_pad(pad_id)
        if principal.workspace_id is not None and pad.workspace_id != principal.workspace_id:
            raise ResourceNotFoundError("Pad not found")
        return await effective_role(self.session, pad, principal.id)

    # -- Folder grants ---------------------------------------------------
    # A folder belongs to its owner; the owner and folder admins manage it.

    async def _require_folder_share(
        self, principal: Principal, owner_id: UUID, folder: str
    ) -> None:
        if principal.workspace_id is not None:
            # Folders span workspaces; a bound credential must not
            # manage folder grants/links that reach other homes.
            raise ResourceNotFoundError("Folder not found")
        if principal.id == owner_id:
            return
        row = (await self.session.execute(
            select(FolderMemberStore.role, FolderMemberStore.expires_at).where(
                FolderMemberStore.owner_id == owner_id,
                FolderMemberStore.folder == folder,
                FolderMemberStore.user_id == principal.id,
            )
        )).first()
        role = None
        if row is not None:
            try:
                role = PadRole(row[0])
            except ValueError:
                role = None
            if row[1] is not None:
                expires_at = row[1]
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at <= datetime.now(timezone.utc):
                    role = None
        if role is not PadRole.ADMIN:
            raise PermissionDeniedError(
                "Only the folder owner or a folder admin can manage sharing"
            )

    async def list_folder_members(
        self, principal: Principal, folder: str, owner_id: Optional[UUID] = None
    ) -> list[dict[str, Any]]:
        folder = _validate_folder(folder)
        owner_id = owner_id or principal.id
        await self._require_folder_share(principal, owner_id, folder)
        rows = list((await self.session.execute(
            select(FolderMemberStore)
            .where(
                FolderMemberStore.owner_id == owner_id,
                FolderMemberStore.folder == folder,
            )
            .order_by(FolderMemberStore.created_at)
        )).scalars().all())
        users = await self._users_by_id([m.user_id for m in rows])
        return [self._member_dict(m, users.get(m.user_id), source="folder") for m in rows]

    async def add_folder_member(
        self,
        principal: Principal,
        folder: str,
        user_id: UUID,
        role: str,
        expires_at: Optional[datetime] = None,
        owner_id: Optional[UUID] = None,
    ) -> FolderMemberStore:
        _validate_role(role)
        expires_at = _validate_expiry(expires_at)
        folder = _validate_folder(folder)
        owner_id = owner_id or principal.id
        await self._require_folder_share(principal, owner_id, folder)
        if user_id == owner_id:
            raise ValidationError("The folder owner already has full access")

        member = (await self.session.execute(
            select(FolderMemberStore).where(
                FolderMemberStore.owner_id == owner_id,
                FolderMemberStore.folder == folder,
                FolderMemberStore.user_id == user_id,
            )
        )).scalar_one_or_none()
        if member is None:
            member = FolderMemberStore(
                owner_id=owner_id,
                folder=folder,
                user_id=user_id,
                role=role,
                expires_at=expires_at,
            )
            self.session.add(member)
        else:
            member.role = role
            member.expires_at = expires_at
        await self.session.flush()
        await record_audit(
            self.session,
            principal,
            action="folder.member.upserted",
            resource_type="folder_member",
            resource_id=member.id,
            metadata={
                "owner_id": str(owner_id),
                "folder": folder,
                "user_id": str(user_id),
                "role": role,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        notification = None
        if user_id != principal.id:
            notification = await notify(
                self.session,
                user_id=user_id,
                type_="pad_shared",
                actor_user_id=principal.id,
                actor_type="agent" if principal.is_api_token else "user",
                payload={
                    "pad_name": folder,
                    "role": role,
                    "actor_name": principal.name or principal.username,
                },
            )
        await self.session.commit()
        await publish(notification)
        return member

    async def add_folder_member_by_identity(
        self,
        principal: Principal,
        folder: str,
        identity: str,
        role: str,
        expires_at: Optional[datetime] = None,
        owner_id: Optional[UUID] = None,
    ) -> FolderMemberStore:
        user = await self._resolve_user(identity)
        return await self.add_folder_member(
            principal, folder, user.id, role, expires_at, owner_id
        )

    async def remove_folder_member(
        self,
        principal: Principal,
        folder: str,
        user_id: UUID,
        owner_id: Optional[UUID] = None,
    ) -> bool:
        folder = _validate_folder(folder)
        owner_id = owner_id or principal.id
        await self._require_folder_share(principal, owner_id, folder)
        result = await self.session.execute(
            delete(FolderMemberStore).where(
                FolderMemberStore.owner_id == owner_id,
                FolderMemberStore.folder == folder,
                FolderMemberStore.user_id == user_id,
            )
        )
        if result.rowcount:
            await record_audit(
                self.session,
                principal,
                action="folder.member.removed",
                resource_type="folder",
                resource_id=None,
                metadata={
                    "owner_id": str(owner_id),
                    "folder": folder,
                    "user_id": str(user_id),
                },
            )
        await self.session.commit()
        if result.rowcount:
            await publish_revocation(revocation_event(
                "folder_member_removed", user_id=user_id))
        return bool(result.rowcount)

    # -- Guest share links ------------------------------------------------

    async def create_share_link(
        self,
        principal: Principal,
        *,
        pad_id: Optional[UUID] = None,
        folder: Optional[str] = None,
        role: str = "viewer",
        expires_at: Optional[datetime] = None,
        owner_id: Optional[UUID] = None,
    ) -> tuple[ShareLinkStore, str]:
        """Create a guest link; returns the row and the one-time raw token."""
        if role not in VALID_LINK_ROLES:
            raise ValidationError("Share link role must be 'viewer' or 'commenter'")
        expires_at = _validate_expiry(expires_at)
        if (pad_id is None) == (folder is None):
            raise ValidationError("A share link targets exactly one pad or folder")
        if pad_id is not None:
            pad = await self._get_pad(pad_id)
            await self._require_share(principal, pad)
            owner_id = pad.owner_id
        else:
            folder = _validate_folder(folder or "")
            # A folder admin manages links on the owner's folder; the
            # caller names that owner explicitly (default: their own).
            owner_id = owner_id or principal.id
            await self._require_folder_share(principal, owner_id, folder)

        token = secrets.token_urlsafe(32)
        link = ShareLinkStore(
            owner_id=owner_id,
            pad_id=pad_id,
            folder=folder,
            token_hash=hash_share_token(token),
            role=role,
            expires_at=expires_at,
            created_by=principal.id,
        )
        self.session.add(link)
        await self.session.flush()
        await record_audit(
            self.session,
            principal,
            action="share_link.created",
            resource_type="share_link",
            resource_id=link.id,
            metadata={
                "pad_id": str(pad_id) if pad_id else None,
                "folder": folder,
                "role": role,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        await self.session.commit()
        return link, token

    async def list_share_links(
        self,
        principal: Principal,
        *,
        pad_id: Optional[UUID] = None,
        folder: Optional[str] = None,
        owner_id: Optional[UUID] = None,
    ) -> list[ShareLinkStore]:
        if (pad_id is None) == (folder is None):
            raise ValidationError("List links for exactly one pad or folder")
        if pad_id is not None:
            pad = await self._get_pad(pad_id)
            await self._require_share(principal, pad)
            stmt = select(ShareLinkStore).where(ShareLinkStore.pad_id == pad_id)
        else:
            folder = _validate_folder(folder or "")
            owner_id = owner_id or principal.id
            await self._require_folder_share(principal, owner_id, folder)
            stmt = select(ShareLinkStore).where(
                ShareLinkStore.owner_id == owner_id,
                ShareLinkStore.folder == folder,
            )
        rows = (await self.session.execute(
            stmt.order_by(ShareLinkStore.created_at)
        )).scalars().all()
        return list(rows)

    async def revoke_share_link(self, principal: Principal, link_id: UUID) -> bool:
        link = (await self.session.execute(
            select(ShareLinkStore).where(ShareLinkStore.id == link_id)
        )).scalar_one_or_none()
        if link is None:
            raise ResourceNotFoundError("Share link not found")
        if link.pad_id is not None:
            pad = await self._get_pad(link.pad_id)
            await self._require_share(principal, pad)
        else:
            await self._require_folder_share(
                principal, link.owner_id, link.folder or ""
            )
        if link.revoked_at is not None:
            return False
        link.revoked_at = datetime.now(timezone.utc)
        workspace_id = pad.workspace_id if link.pad_id is not None else None
        await record_audit(
            self.session,
            principal,
            action="share_link.revoked",
            resource_type="share_link",
            resource_id=link.id,
            metadata={
                "pad_id": str(link.pad_id) if link.pad_id else None,
                "folder": link.folder,
                "workspace_id": str(workspace_id) if workspace_id else None,
            },
        )
        await self.session.commit()
        # Guests hold no WebSocket (next HTTP request 404s); the bus
        # event keeps the gesture visible to live clients/journal.
        await publish_revocation(revocation_event(
            "share_link_revoked", pad_id=link.pad_id,
            workspace_id=workspace_id))
        return True

    async def resolve_share_link(
        self, token: str, pad_id: Optional[UUID] = None
    ) -> dict[str, Any]:
        """Resolve a guest token to its target, without any account.

        Pad link: that pad. Folder link: the folder's pads, or one pad of
        the folder when ``pad_id`` is given. Expired/revoked/unknown tokens
        all fail the same way (404), so the endpoint is not an oracle.
        """
        from application.authorization import share_link_role

        link = (await self.session.execute(
            select(ShareLinkStore).where(
                ShareLinkStore.token_hash == hash_share_token(token or "")
            )
        )).scalar_one_or_none()
        if link is None or link.revoked_at is not None:
            raise ResourceNotFoundError("Share link not found")
        if link.expires_at is not None:
            expires_at = link.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                raise ResourceNotFoundError("Share link not found")

        if link.pad_id is not None:
            if pad_id is not None and pad_id != link.pad_id:
                raise ResourceNotFoundError("Share link not found")
            pad = await self._get_pad(link.pad_id)
            role = await share_link_role(self.session, token, pad)
            if role is None:
                raise ResourceNotFoundError("Share link not found")
            return {"role": role.value, "folder": None, "pads": [pad]}

        # Summary projection for the folder listing (2026-12-19
        # robustness lot): a guest folder link used to load the
        # full `data` of every pad in the folder to render their
        # summaries. Only the single pad whose content the guest
        # page actually shows (explicit pad_id) is loaded whole;
        # a one-pad folder's content is fetched by the router for
        # that pad alone.
        folder_filter = (
            PadStore.owner_id == link.owner_id,
            PadStore.folder == link.folder,
            PadStore.deleted_at.is_(None),
        )
        if pad_id is not None:
            pads = list((await self.session.execute(
                select(PadStore).where(
                    *folder_filter, PadStore.id == pad_id
                )
            )).scalars().all())
            if not pads:
                raise ResourceNotFoundError("Share link not found")
            role = await share_link_role(self.session, token, pads[0])
            if role is None:
                raise ResourceNotFoundError("Share link not found")
            return {"role": link.role, "folder": link.folder, "pads": pads}
        pads = list((await self.session.execute(
            select(PadStore)
            .options(
                defer(PadStore.data),
                defer(PadStore.whitelist),
                defer(PadStore.preview_prefix),
                defer(PadStore.preview_image_md),
                defer(PadStore.preview_image_html),
                defer(PadStore.wikilinks),
            )
            .where(*folder_filter)
            .order_by(PadStore.display_name)
        )).scalars().all())
        return {"role": link.role, "folder": link.folder, "pads": pads}
