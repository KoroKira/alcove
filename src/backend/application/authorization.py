"""Centralized authorization decisions for pads (issue #63).

Roles, weakest to strongest: ``viewer`` (read), ``commenter`` (read +
comment), ``editor`` (read + comment + write), ``admin`` (editor + share
management), ``owner`` (admin + delete). The pre-#63 roles keep exactly
their historical rights: viewer read, editor read/write, owner everything;
``comment`` is checked by the comments service (#73): commenting needs
``commenter`` or above, so ``viewer`` is true read-only. Because viewers
could already comment under #73, the #63 migration promotes every
pre-existing viewer grant to ``commenter`` instead of revoking that
right; only grants an owner sets to ``viewer`` afterwards are read-only.
``delete`` stays owner-only, as it was when it was folded into the old
owner-only share check.

Effective role resolution for a pad, in order:

1. the pad owner (``pads.owner_id``) is always ``owner``;
2. a non-expired direct ``pad_members`` row wins — this is the per-pad
   override, it can raise *or lower* the folder grant;
3. a non-expired ``folder_members`` row for ``(pad.owner_id, pad.folder)``
   is inherited by every pad in that folder;
4. the legacy whitelist fallback, only for pads with no durable member
   rows at all (pre-migration compatibility, unchanged);
5. ``sharing_policy == "public"`` grants anonymous read and nothing else
   (unchanged: public pads stay read-only even for members, so a public
   transition can never silently widen write access).

Expired grants (``expires_at`` in the past) grant nothing and fall through
to the next source. Invalid role strings fail closed.

The async ``authorize`` function is the application boundary used by REST
and WebSocket code. The small synchronous helpers remain for pure
legacy/domain call sites; they mirror the old fields only.
"""

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import exists, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore


class PadAction(str, Enum):
    READ = "read"
    COMMENT = "comment"
    WRITE = "write"
    SHARE = "share"
    DELETE = "delete"


class PadRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    COMMENTER = "commenter"
    VIEWER = "viewer"


# Weakest to strongest; the value doubles as the privilege rank.
ROLE_RANK = {
    PadRole.VIEWER: 1,
    PadRole.COMMENTER: 2,
    PadRole.EDITOR: 3,
    PadRole.ADMIN: 4,
    PadRole.OWNER: 5,
}

# Minimum role required per action. This table is the whole matrix:
# viewer=read, commenter=+comment, editor=+write, admin=+share,
# owner=+delete.
ACTION_MIN_ROLE = {
    PadAction.READ: PadRole.VIEWER,
    PadAction.COMMENT: PadRole.COMMENTER,
    PadAction.WRITE: PadRole.EDITOR,
    PadAction.SHARE: PadRole.ADMIN,
    PadAction.DELETE: PadRole.OWNER,
}

# Roles that may be granted to someone other than the owner.
GRANTABLE_ROLES = (PadRole.VIEWER, PadRole.COMMENTER, PadRole.EDITOR, PadRole.ADMIN)
# Roles a guest share link may carry: read, or read + comment. Never write.
LINK_ROLES = (PadRole.VIEWER, PadRole.COMMENTER)


def role_allows(role: Optional[PadRole], action: PadAction) -> bool:
    if role is None:
        return False
    return ROLE_RANK[role] >= ROLE_RANK[ACTION_MIN_ROLE[action]]


def _same_user(left: Any, right: Optional[UUID]) -> bool:
    return right is not None and str(left) == str(right)


def _principal_id(principal: Any) -> Optional[UUID]:
    if principal is None:
        return None
    value = getattr(principal, "id", principal)
    if value is None:
        return None
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _parse_role(value: Any) -> Optional[PadRole]:
    try:
        return PadRole(value)
    except ValueError:
        # Invalid rows must never grant access. The migration constraint
        # should make this impossible, but fail closed on a hand-edited DB.
        return None


def _is_expired(expires_at: Optional[datetime], now: Optional[datetime] = None) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= (now or datetime.now(timezone.utc))


def can_read_pad(pad: Any, user_id: Optional[UUID]) -> bool:
    """Legacy synchronous read rule, retained for non-request code."""
    if _same_user(getattr(pad, "owner_id", None), user_id):
        return True
    if getattr(pad, "sharing_policy", None) == "public":
        return True
    if getattr(pad, "sharing_policy", None) == "whitelist":
        return any(_same_user(member_id, user_id) for member_id in (getattr(pad, "whitelist", None) or []))
    return False


def can_write_pad(pad: Any, user_id: Optional[UUID]) -> bool:
    """Legacy synchronous write rule used only before a DB session is present."""
    if _same_user(getattr(pad, "owner_id", None), user_id):
        return True
    return (
        getattr(pad, "sharing_policy", None) == "whitelist"
        and any(_same_user(member_id, user_id) for member_id in (getattr(pad, "whitelist", None) or []))
    )


def _legacy_role(pad: Any, user_id: Optional[UUID]) -> Optional[PadRole]:
    if _same_user(getattr(pad, "owner_id", None), user_id):
        return PadRole.OWNER
    if getattr(pad, "sharing_policy", None) == "whitelist" and any(
        _same_user(member_id, user_id) for member_id in (getattr(pad, "whitelist", None) or [])
    ):
        # The legacy whitelist had one collaboration level. Preserve its
        # historical write behavior while old deployments are being upgraded.
        return PadRole.EDITOR
    return None


async def effective_role(
    session: AsyncSession,
    pad: Any,
    user_id: Optional[UUID],
    *,
    now: Optional[datetime] = None,
) -> Optional[PadRole]:
    """Resolve the role ``user_id`` effectively holds on ``pad``.

    See the module docstring for the resolution order. Returns ``None``
    when the user has no grant (public read is handled by ``authorize``,
    it is not a role).
    """
    if user_id is None:
        return None
    if _same_user(getattr(pad, "owner_id", None), user_id):
        return PadRole.OWNER

    row = (await session.execute(
        select(PadMemberStore.role, PadMemberStore.expires_at).where(
            PadMemberStore.pad_id == getattr(pad, "id"),
            PadMemberStore.user_id == user_id,
        )
    )).first()
    if row is not None and not _is_expired(row[1], now):
        # Direct grant = per-pad override of any folder inheritance.
        return _parse_role(row[0])

    folder = getattr(pad, "folder", None)
    if folder:
        folder_row = (await session.execute(
            select(FolderMemberStore.role, FolderMemberStore.expires_at).where(
                FolderMemberStore.owner_id == getattr(pad, "owner_id"),
                FolderMemberStore.folder == folder,
                FolderMemberStore.user_id == user_id,
            )
        )).first()
        if folder_row is not None and not _is_expired(folder_row[1], now):
            return _parse_role(folder_row[0])

    if row is not None:
        # An expired direct grant still proves the pad is migrated; the
        # legacy whitelist must not resurrect access behind it.
        return None
    # Once a pad has any durable membership row, that table (plus folder
    # grants) is the authority. A stale legacy whitelist must not re-grant
    # access to a user who was removed or downgraded. The fallback exists
    # only for a genuinely pre-migration pad that has not been backfilled.
    has_durable_members = await session.execute(
        select(exists().where(PadMemberStore.pad_id == getattr(pad, "id")))
    )
    if has_durable_members.scalar_one():
        return None
    return _legacy_role(pad, user_id)


async def effective_roles(
    session: AsyncSession,
    pads: list,
    user_id: Optional[UUID],
    *,
    now: Optional[datetime] = None,
) -> list:
    """Batch twin of ``effective_role``: same order, constant queries.

    Resolves every pad with at most three SELECTs whatever the list
    size (direct grants, folder grants, durable-member existence),
    instead of up to three per pad. Semantics are identical, pad by
    pad: owner shortcut, non-expired direct override (raise or lower,
    invalid role fails closed and blocks folder inheritance), then
    non-expired folder grant, then the legacy whitelist only when the
    user has no direct row (an expired one still blocks it) and the
    pad has no durable member rows at all. Expiry is judged against a
    single ``now`` snapshot for the whole batch. The unique
    constraints ``uq_pad_members_pad_user`` and
    ``uq_folder_members_owner_folder_user`` guarantee at most one row
    per lookup key, so indexing rows by key cannot pick a wrong twin.
    """
    results: list = [None] * len(pads)
    if user_id is None:
        return results
    pending = []
    for index, pad in enumerate(pads):
        if _same_user(getattr(pad, "owner_id", None), user_id):
            results[index] = PadRole.OWNER
        else:
            pending.append(index)
    if not pending:
        return results
    now = now or datetime.now(timezone.utc)

    direct_rows = (await session.execute(
        select(
            PadMemberStore.pad_id,
            PadMemberStore.role,
            PadMemberStore.expires_at,
        ).where(
            PadMemberStore.pad_id.in_([getattr(pads[i], "id") for i in pending]),
            PadMemberStore.user_id == user_id,
        )
    )).all()
    direct = {str(row[0]): (row[1], row[2]) for row in direct_rows}

    folder_pairs = {
        (getattr(pads[i], "owner_id"), getattr(pads[i], "folder", None))
        for i in pending
        if getattr(pads[i], "folder", None)
        and (
            str(getattr(pads[i], "id")) not in direct
            or _is_expired(direct[str(getattr(pads[i], "id"))][1], now)
        )
    }
    folder_grants = {}
    if folder_pairs:
        folder_rows = (await session.execute(
            select(
                FolderMemberStore.owner_id,
                FolderMemberStore.folder,
                FolderMemberStore.role,
                FolderMemberStore.expires_at,
            ).where(
                FolderMemberStore.user_id == user_id,
                tuple_(
                    FolderMemberStore.owner_id, FolderMemberStore.folder
                ).in_(sorted(folder_pairs, key=lambda pair: (str(pair[0]), pair[1]))),
            )
        )).all()
        folder_grants = {
            (str(row[0]), row[1]): (row[2], row[3]) for row in folder_rows
        }

    legacy_pending = []
    for index in pending:
        pad = pads[index]
        row = direct.get(str(getattr(pad, "id")))
        if row is not None and not _is_expired(row[1], now):
            # Direct grant = per-pad override of any folder inheritance.
            results[index] = _parse_role(row[0])
            continue
        folder = getattr(pad, "folder", None)
        folder_row = (
            folder_grants.get((str(getattr(pad, "owner_id")), folder))
            if folder else None
        )
        if folder_row is not None and not _is_expired(folder_row[1], now):
            results[index] = _parse_role(folder_row[0])
            continue
        if row is not None:
            # Expired direct grant: migrated pad, legacy stays blocked.
            continue
        legacy_pending.append(index)

    if legacy_pending:
        durable_rows = (await session.execute(
            select(PadMemberStore.pad_id).where(
                PadMemberStore.pad_id.in_(
                    [getattr(pads[i], "id") for i in legacy_pending]
                )
            ).distinct()
        )).all()
        durable = {str(row[0]) for row in durable_rows}
        for index in legacy_pending:
            if str(getattr(pads[index], "id")) not in durable:
                results[index] = _legacy_role(pads[index], user_id)
    return results


async def authorize(
    session: AsyncSession,
    principal: Any,
    resource: Any,
    action: PadAction | str,
) -> bool:
    """Return whether ``principal`` may perform ``action`` on a pad."""
    try:
        action = PadAction(action)
    except ValueError:
        return False

    user_id = _principal_id(principal)
    if action is PadAction.READ and getattr(resource, "sharing_policy", None) == "public":
        return True
    if (
        action in {PadAction.WRITE, PadAction.SHARE, PadAction.DELETE}
        and getattr(resource, "sharing_policy", None) == "public"
        and not _same_user(getattr(resource, "owner_id", None), user_id)
    ):
        # Public sharing is intentionally read-only, even if stale or
        # manually-created membership data exists. (Comment is exempt: a
        # commenter grant on a public pad may still comment.)
        return False
    if user_id is None:
        return False

    role = await effective_role(session, resource, user_id)
    return role_allows(role, action)


async def authorize_many(
    session: AsyncSession,
    principal: Any,
    resources: list,
    action: PadAction | str,
) -> list:
    """Batch twin of ``authorize`` over a candidate list.

    Returns one boolean per resource, in order, with the exact same
    decisions: public read for anyone, public write/share/delete
    refused to non-owners before any grant lookup, then the effective
    role (see ``effective_roles``) against the action matrix. The
    grant lookups are batched, so the SELECT count stays constant
    however many candidates are checked.
    """
    try:
        action = PadAction(action)
    except ValueError:
        return [False] * len(resources)
    user_id = _principal_id(principal)
    results: list = [False] * len(resources)
    pending = []
    for index, resource in enumerate(resources):
        if action is PadAction.READ and getattr(resource, "sharing_policy", None) == "public":
            results[index] = True
        elif (
            action in {PadAction.WRITE, PadAction.SHARE, PadAction.DELETE}
            and getattr(resource, "sharing_policy", None) == "public"
            and not _same_user(getattr(resource, "owner_id", None), user_id)
        ):
            results[index] = False
        elif user_id is None:
            results[index] = False
        else:
            pending.append(index)
    if pending:
        roles = await effective_roles(
            session, [resources[i] for i in pending], user_id
        )
        for index, role in zip(pending, roles):
            results[index] = role_allows(role, action)
    return results


async def authorize_read(session: AsyncSession, principal: Any, resource: Any) -> bool:
    return await authorize(session, principal, resource, PadAction.READ)


async def authorize_write(session: AsyncSession, principal: Any, resource: Any) -> bool:
    return await authorize(session, principal, resource, PadAction.WRITE)


async def authorize_share(session: AsyncSession, principal: Any, resource: Any) -> bool:
    return await authorize(session, principal, resource, PadAction.SHARE)


async def authorize_comment(session: AsyncSession, principal: Any, resource: Any) -> bool:
    return await authorize(session, principal, resource, PadAction.COMMENT)


async def pad_role(session: AsyncSession, principal: Any, resource: Any) -> Optional[PadRole]:
    """Effective role of principal on a pad, or None for non-members.

    Public-pad readers who hold no grant get None: they may read, but
    features reserved to collaborators (commenting, mentions) key off
    this instead of the read check. Folder inheritance and grant expiry
    apply, exactly as in ``authorize``.
    """
    user_id = _principal_id(principal)
    if user_id is None:
        return None
    return await effective_role(session, resource, user_id)


def hash_share_token(token: str) -> str:
    """Share-link tokens are stored only as SHA-256 digests."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def resolve_share_link_for_pad(
    session: AsyncSession,
    token: str,
    pad: Any,
    *,
    now: Optional[datetime] = None,
) -> Optional[tuple[ShareLinkStore, PadRole]]:
    """``(link, role)`` a guest share-link token grants on ``pad``, or None.

    The link must target this pad directly, or the folder this pad lives
    in (same owner), be unrevoked and unexpired. Link roles are capped at
    commenter by construction (see ``LINK_ROLES`` and the DB constraint).
    Guest comments record the link id, hence returning the row too.
    """
    if not token:
        return None
    link = (await session.execute(
        select(ShareLinkStore).where(
            ShareLinkStore.token_hash == hash_share_token(token)
        )
    )).scalar_one_or_none()
    if link is None or link.revoked_at is not None or _is_expired(link.expires_at, now):
        return None
    if link.pad_id is not None:
        if str(link.pad_id) != str(getattr(pad, "id", None)):
            return None
    elif link.folder:
        if (
            str(link.owner_id) != str(getattr(pad, "owner_id", None))
            or link.folder != getattr(pad, "folder", None)
        ):
            return None
    else:
        return None
    role = _parse_role(link.role)
    return (link, role) if role in LINK_ROLES else None


async def share_link_role(
    session: AsyncSession,
    token: str,
    pad: Any,
    *,
    now: Optional[datetime] = None,
) -> Optional[PadRole]:
    """Role a guest share-link token grants on ``pad``, or ``None``."""
    resolved = await resolve_share_link_for_pad(session, token, pad, now=now)
    return resolved[1] if resolved else None
