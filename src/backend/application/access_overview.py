"""Workspace access overview, read-only (collaboration lot 1, tranche 0).

Answers "who can access what, until when" for one workspace without
changing any right and without leaking anything the caller could not
already see:

- the caller must be a workspace member (the router answers 404 to
  non-members, existence is never leaked);
- pads listed are only the workspace pads the caller may read, through
  the same ``readable_filter`` boundary as every scoped read, paginated
  with a hard cap — a pad that is not shared with the caller never
  appears, and no count of hidden pads is returned;
- for a pad the caller may share (effective admin/owner, the exact
  ``authorize(..., SHARE)`` boundary of the share dialog), the
  effective access of every grantee is spelled out: role, source
  (owner / direct grant / folder inheritance / public read), expiry,
  and who granted it when the audit journal recorded it;
- for a pad the caller may only read, only the caller's own access is
  explained — other grantees and guest links stay behind the share
  boundary, exactly as in ``MembershipService.list_members``;
- guest links are the active ones (unrevoked, unexpired) on shareable
  pads and on folders the caller manages; token material (hash,
  prefix, public id) is never returned, for links or for agents;
- agents are the active credentials bound to this workspace. A
  workspace admin/owner sees their governance metadata (name, owner,
  scopes, expiry, approval, mandate); a plain member sees only their
  own. Unbound credentials are not workspace access and stay out.

Effective roles mirror ``application.authorization`` resolution order:
pad owner, then a non-expired direct grant (it overrides folder
inheritance, including to lower it), then a non-expired folder grant,
then the legacy whitelist only when the pad has no durable member
rows at all. Expired grants grant nothing and are reported inactive.
Public pads are read-only for non-owners whatever stale grants say.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import and_, exists, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from application.authorization import PadRole, effective_roles
from application.pads import PadQueryService
from database.models.api_token_model import ApiTokenStore
from database.models.audit_event_model import AuditEventStore
from database.models.mcp_api_key_model import McpApiKey
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore, ShareLinkStore
from database.models.user_model import UserStore
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore

MAX_PADS_PAGE = 200
MAX_MEMBERS = 500
MAX_AGENTS = 500


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _expired(expires_at: Optional[datetime], now: datetime) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= now


def _parse_role(value: Any) -> Optional[PadRole]:
    try:
        return PadRole(value)
    except (ValueError, TypeError):
        return None


def _user_dict(user: Optional[UserStore], user_id: Any) -> dict[str, Any]:
    return {
        "user_id": str(user_id),
        "username": user.username if user else None,
        "name": user.name if user else None,
        "email": user.email if user else None,
    }


async def _users_by_id(
    session: AsyncSession, user_ids: set[UUID]
) -> dict[str, UserStore]:
    ids = [uid for uid in user_ids if uid is not None]
    if not ids:
        return {}
    rows = (await session.execute(
        select(UserStore).where(UserStore.id.in_(ids))
    )).scalars().all()
    return {str(row.id): row for row in rows}


async def _granted_by(
    session: AsyncSession, resource_type: str, resource_ids: list[UUID]
) -> dict[str, UUID]:
    """Latest audit actor per grant row, when the journal recorded it.

    ``pad.member.upserted`` / ``folder.member.upserted`` carry the grant
    row id as resource_id. Grants that predate the journal (or were
    backfilled) simply have no entry: the overview says so honestly
    instead of inventing a granter.
    """
    if not resource_ids:
        return {}
    action = f"{resource_type}.member.upserted"
    rows = (await session.execute(
        select(
            AuditEventStore.resource_id,
            AuditEventStore.actor_user_id,
            AuditEventStore.created_at,
        )
        .where(
            AuditEventStore.action == action,
            AuditEventStore.resource_id.in_(resource_ids),
            AuditEventStore.actor_user_id.is_not(None),
        )
        .order_by(AuditEventStore.created_at)
    )).all()
    granted: dict[str, UUID] = {}
    for resource_id, actor_id, _created in rows:
        granted[str(resource_id)] = actor_id  # latest wins (ordered asc)
    return granted


def _effective_entry(
    pad: PadStore,
    user_id: UUID,
    direct: Optional[PadMemberStore],
    folder_grant: Optional[FolderMemberStore],
    has_durable_members: bool,
    granted_by: dict[str, UUID],
    users: dict[str, UserStore],
    now: datetime,
) -> Optional[dict[str, Any]]:
    """One person's effective access on one pad, or None for no access.

    Same resolution order as ``authorization.effective_role``; the
    entry additionally names the source so the page can explain the
    inheritance instead of just printing a role.
    """
    if str(pad.owner_id) == str(user_id):
        return {
            **_user_dict(users.get(str(user_id)), user_id),
            "role": PadRole.OWNER.value,
            "source": "owner",
            "folder": None,
            "expires_at": None,
            "granted_by": None,
            "active": True,
        }
    if direct is not None and not _expired(direct.expires_at, now):
        role = _parse_role(direct.role)
        if role is None:
            return None  # invalid rows fail closed, as in authorize()
        return {
            **_user_dict(users.get(str(user_id)), user_id),
            "role": role.value,
            "source": "pad",
            "folder": None,
            "expires_at": _iso(direct.expires_at),
            "granted_by": (
                _user_dict(users.get(str(granted_by[str(direct.id)])),
                           granted_by[str(direct.id)])
                if str(direct.id) in granted_by else None
            ),
            "active": True,
        }
    if folder_grant is not None and not _expired(folder_grant.expires_at, now):
        role = _parse_role(folder_grant.role)
        if role is None:
            return None
        return {
            **_user_dict(users.get(str(user_id)), user_id),
            "role": role.value,
            "source": "folder",
            "folder": pad.folder,
            "expires_at": _iso(folder_grant.expires_at),
            "granted_by": (
                _user_dict(users.get(str(granted_by[str(folder_grant.id)])),
                           granted_by[str(folder_grant.id)])
                if str(folder_grant.id) in granted_by else None
            ),
            "active": True,
        }
    if direct is not None or has_durable_members:
        return None
    if pad.sharing_policy == "whitelist" and any(
        str(member_id) == str(user_id) for member_id in (pad.whitelist or [])
    ):
        return {
            **_user_dict(users.get(str(user_id)), user_id),
            "role": PadRole.EDITOR.value,
            "source": "legacy_whitelist",
            "folder": None,
            "expires_at": None,
            "granted_by": None,
            "active": True,
        }
    return None


def _cap_public(pad: PadStore, entry: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Public pads are read-only for non-owners (authorize()): an
    editor/admin grant there effectively allows read + comment only.
    The overview reports that capped reality, flagged, instead of the
    raw grant role."""
    if entry is None or pad.sharing_policy != "public":
        return entry
    if entry["source"] == "owner":
        return entry
    if entry["role"] in (PadRole.EDITOR.value, PadRole.ADMIN.value):
        return {**entry, "role": PadRole.COMMENTER.value,
                "capped_by_public": True}
    return entry


def _inactive_grants(
    direct_rows: list[PadMemberStore],
    folder_rows: list[FolderMemberStore],
    pad: PadStore,
    users: dict[str, UserStore],
    now: datetime,
) -> list[dict[str, Any]]:
    """Expired grants on a shareable pad: they grant nothing, and the
    page says so instead of silently dropping them."""
    out = []
    for row in direct_rows:
        if _expired(row.expires_at, now):
            out.append({
                **_user_dict(users.get(str(row.user_id)), row.user_id),
                "role": row.role,
                "source": "pad",
                "folder": None,
                "expires_at": _iso(row.expires_at),
                "granted_by": None,
                "active": False,
            })
    for row in folder_rows:
        if _expired(row.expires_at, now):
            out.append({
                **_user_dict(users.get(str(row.user_id)), row.user_id),
                "role": row.role,
                "source": "folder",
                "folder": pad.folder,
                "expires_at": _iso(row.expires_at),
                "granted_by": None,
                "active": False,
            })
    return out


async def workspace_access_overview(
    session: AsyncSession,
    workspace: WorkspaceStore,
    caller_member: WorkspaceMemberStore,
    caller_id: UUID,
    *,
    pads_limit: int = 100,
    pads_offset: int = 0,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    pads_limit = max(1, min(pads_limit, MAX_PADS_PAGE))
    pads_offset = max(0, pads_offset)
    can_govern = caller_member.role in ("owner", "admin")

    # ── Members ──────────────────────────────────────────────────────
    member_rows = (await session.execute(
        select(WorkspaceMemberStore, UserStore)
        .join(UserStore, UserStore.id == WorkspaceMemberStore.user_id)
        .where(WorkspaceMemberStore.workspace_id == workspace.id)
        .order_by(WorkspaceMemberStore.created_at)
        .limit(MAX_MEMBERS + 1)
    )).all()
    members_truncated = len(member_rows) > MAX_MEMBERS
    members = [
        {
            **_user_dict(user, member.user_id),
            "role": member.role,
            "since": _iso(member.created_at),
        }
        for member, user in member_rows[:MAX_MEMBERS]
    ]

    # ── Pads the caller may read in this workspace (bounded page) ───
    # PostgreSQL (production) uses the shared readable_filter boundary
    # verbatim. Its legacy-whitelist branch is the PG-only ``= ANY``
    # operator, so other dialects (the SQLite unit harness) spell the
    # same boundary out and resolve the legacy branch in Python.
    pad_options = (
        defer(PadStore.data),
        defer(PadStore.preview_prefix),
        defer(PadStore.preview_image_md),
        defer(PadStore.preview_image_html),
        defer(PadStore.wikilinks),
        defer(PadStore.content_terms),
        defer(PadStore.search_text),
    )
    try:
        dialect = session.get_bind().dialect.name
    except Exception:
        dialect = "postgresql"
    if dialect == "postgresql":
        pad_rows = (await session.execute(
            select(PadStore)
            .options(*pad_options)
            .where(PadQueryService.readable_filter(caller_id, workspace.id))
            .order_by(PadStore.display_name, PadStore.id)
            .offset(pads_offset)
            .limit(pads_limit + 1)
        )).scalars().all()
        pads_has_more = len(pad_rows) > pads_limit
        pads = list(pad_rows[:pads_limit])
    else:
        not_expired = lambda column: or_(  # noqa: E731
            column.is_(None), column > now)
        readable = and_(
            PadStore.deleted_at.is_(None),
            PadStore.workspace_id == workspace.id,
            or_(
                PadStore.sharing_policy == "public",
                PadStore.owner_id == caller_id,
                exists().where(
                    PadMemberStore.pad_id == PadStore.id,
                    PadMemberStore.user_id == caller_id,
                    PadMemberStore.role.in_(
                        ["owner", "admin", "editor", "commenter", "viewer"]),
                    not_expired(PadMemberStore.expires_at),
                ),
                exists().where(
                    FolderMemberStore.owner_id == PadStore.owner_id,
                    FolderMemberStore.folder == PadStore.folder,
                    FolderMemberStore.user_id == caller_id,
                    not_expired(FolderMemberStore.expires_at),
                ),
            ),
        )
        rows = list((await session.execute(
            select(PadStore).options(*pad_options).where(readable)
        )).scalars().all())
        legacy = list((await session.execute(
            select(PadStore).options(*pad_options).where(
                PadStore.deleted_at.is_(None),
                PadStore.workspace_id == workspace.id,
                PadStore.sharing_policy == "whitelist",
                ~exists().where(PadMemberStore.pad_id == PadStore.id),
            )
        )).scalars().all())
        seen = {str(pad.id) for pad in rows}
        rows.extend(
            pad for pad in legacy
            if str(pad.id) not in seen
            and any(str(m) == str(caller_id) for m in (pad.whitelist or []))
        )
        rows.sort(key=lambda pad: (pad.display_name, str(pad.id)))
        pads_has_more = len(rows) > pads_offset + pads_limit
        pads = rows[pads_offset:pads_offset + pads_limit]
    my_roles = await effective_roles(session, pads, caller_id, now=now)

    def _can_share(pad: PadStore, my_role: Optional[PadRole]) -> bool:
        # Exact authorize(SHARE) boundary: admin+, and public pads are
        # read-only for non-owners even with a stale admin grant.
        if my_role not in (PadRole.ADMIN, PadRole.OWNER):
            return False
        if pad.sharing_policy == "public" and str(pad.owner_id) != str(caller_id):
            return False
        return True

    shareable_ids = {
        str(pad.id) for pad, role in zip(pads, my_roles) if _can_share(pad, role)
    }

    # Grants for the visible page only: direct rows of shareable pads,
    # the caller's own direct rows elsewhere, folder rows reaching the
    # visible pads (all grantees only where the caller can share).
    direct_rows: list[PadMemberStore] = []
    if pads:
        direct_rows = list((await session.execute(
            select(PadMemberStore).where(
                PadMemberStore.pad_id.in_([pad.id for pad in pads]),
                or_(
                    PadMemberStore.pad_id.in_(
                        [pad.id for pad in pads if str(pad.id) in shareable_ids]
                    ) if shareable_ids else PadMemberStore.pad_id.is_(None),
                    PadMemberStore.user_id == caller_id,
                ),
            )
        )).scalars().all())
    folder_pairs = {
        (pad.owner_id, pad.folder) for pad in pads if pad.folder
    }
    folder_rows: list[FolderMemberStore] = []
    if folder_pairs:
        folder_rows = list((await session.execute(
            select(FolderMemberStore).where(
                tuple_(
                    FolderMemberStore.owner_id, FolderMemberStore.folder
                ).in_(sorted(folder_pairs, key=lambda p: (str(p[0]), p[1])))
            )
        )).scalars().all())
    # Durable-member existence per pad decides the legacy fallback; it
    # must consider every row, not only the ones visible above.
    durable_pad_ids: set[str] = set()
    if pads:
        durable_pad_ids = {
            str(row[0]) for row in (await session.execute(
                select(PadMemberStore.pad_id)
                .where(PadMemberStore.pad_id.in_([pad.id for pad in pads]))
                .distinct()
            )).all()
        }

    direct_by_pad: dict[str, list[PadMemberStore]] = {}
    for row in direct_rows:
        direct_by_pad.setdefault(str(row.pad_id), []).append(row)
    folder_by_pair: dict[tuple[str, str], list[FolderMemberStore]] = {}
    for row in folder_rows:
        folder_by_pair.setdefault((str(row.owner_id), row.folder), []).append(row)

    granted_by = {}
    granted_by.update(await _granted_by(
        session, "pad", [row.id for row in direct_rows]))
    granted_by.update(await _granted_by(
        session, "folder", [row.id for row in folder_rows]))

    # Active guest links: shareable pads, plus folders the caller
    # manages (folder owner or non-expired folder admin) that hold a
    # visible shareable pad.
    managed_folders: set[tuple[UUID, str]] = set()
    for pad in pads:
        if str(pad.id) not in shareable_ids or not pad.folder:
            continue
        if str(pad.owner_id) == str(caller_id):
            managed_folders.add((pad.owner_id, pad.folder))
            continue
        for row in folder_by_pair.get((str(pad.owner_id), pad.folder), []):
            if (
                str(row.user_id) == str(caller_id)
                and _parse_role(row.role) is PadRole.ADMIN
                and not _expired(row.expires_at, now)
            ):
                managed_folders.add((pad.owner_id, pad.folder))
    link_rows: list[ShareLinkStore] = []
    if shareable_ids or managed_folders:
        conditions = []
        if shareable_ids:
            conditions.append(ShareLinkStore.pad_id.in_(
                [pad.id for pad in pads if str(pad.id) in shareable_ids]))
        if managed_folders:
            conditions.append(tuple_(
                ShareLinkStore.owner_id, ShareLinkStore.folder
            ).in_(sorted(managed_folders, key=lambda p: (str(p[0]), p[1]))))
        link_rows = list((await session.execute(
            select(ShareLinkStore).where(
                or_(*conditions),
                ShareLinkStore.revoked_at.is_(None),
                or_(ShareLinkStore.expires_at.is_(None),
                    ShareLinkStore.expires_at > now),
            ).order_by(ShareLinkStore.created_at)
        )).scalars().all())

    # ── Agents bound to this workspace ───────────────────────────────
    agents: list[dict[str, Any]] = []
    agent_owner_ids: set[UUID] = set()
    for kind, model, owner_column in (
        ("mcp", McpApiKey, McpApiKey.owner_id),
        ("api", ApiTokenStore, ApiTokenStore.user_id),
    ):
        stmt = select(model).where(
            model.workspace_id == workspace.id,
            model.revoked_at.is_(None),
            or_(model.expires_at.is_(None), model.expires_at > now),
        )
        if not can_govern:
            stmt = stmt.where(owner_column == caller_id)
        rows = list((await session.execute(
            stmt.order_by(model.created_at).limit(MAX_AGENTS + 1)
        )).scalars().all())
        for row in rows[:MAX_AGENTS]:
            owner_id = row.owner_id if kind == "mcp" else row.user_id
            agent_owner_ids.add(owner_id)
            agents.append({
                "kind": kind,
                "name": row.name,
                "owner_id": str(owner_id),
                "scopes": list(row.scopes or []),
                "expires_at": _iso(row.expires_at),
                "require_approval": bool(row.require_approval),
                "delegation_depth": int(row.delegation_depth or 0),
                "delegated": row.delegated_from_id is not None,
                "daily_call_limit": row.daily_call_limit,
                "daily_write_limit": row.daily_write_limit,
                "daily_pad_limit": row.daily_pad_limit,
            })

    # ── Identities, one batched lookup ───────────────────────────────
    user_ids: set[UUID] = {caller_id, workspace.owner_id} | agent_owner_ids
    for pad in pads:
        user_ids.add(pad.owner_id)
    for row in direct_rows:
        user_ids.add(row.user_id)
    for row in folder_rows:
        user_ids.add(row.user_id)
    for row in link_rows:
        if row.created_by is not None:
            user_ids.add(row.created_by)
        user_ids.add(row.owner_id)
    user_ids.update(granted_by.values())
    users = await _users_by_id(session, {uid for uid in user_ids if uid})

    pad_titles = {str(pad.id): pad.display_name for pad in pads}
    links_out = [
        {
            "role": link.role,
            "target": (
                {"kind": "pad", "pad_id": str(link.pad_id),
                 "title": pad_titles.get(str(link.pad_id))}
                if link.pad_id is not None
                else {"kind": "folder", "folder": link.folder,
                      "owner": _user_dict(users.get(str(link.owner_id)),
                                          link.owner_id)}
            ),
            "expires_at": _iso(link.expires_at),
            "created_by": (
                _user_dict(users.get(str(link.created_by)), link.created_by)
                if link.created_by is not None else None
            ),
            "created_at": _iso(link.created_at),
        }
        for link in link_rows
    ]
    links_by_pad: dict[str, list[dict[str, Any]]] = {}
    for link, out in zip(link_rows, links_out):
        if link.pad_id is not None:
            links_by_pad.setdefault(str(link.pad_id), []).append(out)

    pads_out = []
    for pad, my_role in zip(pads, my_roles):
        shareable = str(pad.id) in shareable_ids
        pad_direct = direct_by_pad.get(str(pad.id), [])
        pad_folder = (
            folder_by_pair.get((str(pad.owner_id), pad.folder), [])
            if pad.folder else []
        )
        has_durable = str(pad.id) in durable_pad_ids
        entry: dict[str, Any] = {
            "pad_id": str(pad.id),
            "title": pad.display_name,
            "pad_type": pad.pad_type,
            "folder": pad.folder,
            "sharing_policy": pad.sharing_policy,
            "owner": _user_dict(users.get(str(pad.owner_id)), pad.owner_id),
            "can_share": shareable,
            "my_access": _cap_public(pad, _effective_entry(
                pad, caller_id,
                next((r for r in pad_direct
                      if str(r.user_id) == str(caller_id)), None),
                next((r for r in pad_folder
                      if str(r.user_id) == str(caller_id)), None),
                has_durable, granted_by, users, now,
            )) or (
                {
                    **_user_dict(users.get(str(caller_id)), caller_id),
                    "role": PadRole.VIEWER.value,
                    "source": "public",
                    "folder": None,
                    "expires_at": None,
                    "granted_by": None,
                    "active": True,
                }
                if pad.sharing_policy == "public" else None
            ),
            "access": None,
            "inactive_grants": None,
            "links": None,
        }
        if shareable:
            grantee_ids: set[UUID] = {pad.owner_id}
            grantee_ids.update(row.user_id for row in pad_direct)
            grantee_ids.update(row.user_id for row in pad_folder)
            if not has_durable and pad.sharing_policy == "whitelist":
                grantee_ids.update(pad.whitelist or [])
            access = []
            for grantee_id in grantee_ids:
                resolved = _effective_entry(
                    pad, grantee_id,
                    next((r for r in pad_direct
                          if str(r.user_id) == str(grantee_id)), None),
                    next((r for r in pad_folder
                          if str(r.user_id) == str(grantee_id)), None),
                    has_durable, granted_by, users, now,
                )
                if resolved is not None:
                    access.append(_cap_public(pad, resolved))
            if pad.sharing_policy == "public":
                access.append({
                    "user_id": None,
                    "username": None,
                    "name": None,
                    "email": None,
                    "role": PadRole.VIEWER.value,
                    "source": "public",
                    "folder": None,
                    "expires_at": None,
                    "granted_by": None,
                    "active": True,
                })
            access.sort(key=lambda item: (
                {"owner": 0, "admin": 1, "editor": 2,
                 "commenter": 3, "viewer": 4}.get(item["role"], 5),
                (item["name"] or item["username"] or ""),
            ))
            entry["access"] = access
            entry["inactive_grants"] = _inactive_grants(
                pad_direct, pad_folder, pad, users, now)
            entry["links"] = links_by_pad.get(str(pad.id), [])
        pads_out.append(entry)

    for agent in agents:
        owner_id = agent.pop("owner_id")
        agent["owner"] = _user_dict(users.get(owner_id), owner_id)
    return {
        "workspace": {
            "id": str(workspace.id),
            "name": workspace.name,
            "my_role": caller_member.role,
            "can_govern": can_govern,
        },
        "current_user_id": str(caller_id),
        "members": members,
        "members_truncated": members_truncated,
        "pads": pads_out,
        "pads_limit": pads_limit,
        "pads_offset": pads_offset,
        "pads_has_more": pads_has_more,
        "folder_links": [
            out for link, out in zip(link_rows, links_out)
            if link.pad_id is None
        ],
        "agents": agents,
    }
