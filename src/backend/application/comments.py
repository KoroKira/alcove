"""Pad comments service (issue #73): threads, mentions, resolution.

Permission model, on the fine-grained roles from #63:

- Reading threads needs pad read access (public pads included).
- Commenting (posting, replying, editing your own comment) needs the
  ``comment`` action: commenter, editor, admin or owner, by direct
  grant or folder inheritance, expiry respected. ``viewer`` is
  read-only; viewers from before #63 were promoted to commenter by
  the migration, since they could already comment under #73. A
  public-pad stranger who only holds read access cannot post.
- Deleting is author-only (a downgraded author may still retract);
  deletion is soft so replies keep their context.
- Resolving/reopening a thread is open to the thread author and to
  anyone who can write the pad (editor, admin, owner).

Mentions only ever target users with pad access (owner, direct and
inherited folder grants, or the legacy whitelist on pre-membership
pads); expired grants are not mentionable. They arrive either as
explicit ids from the UI autocomplete or as ``@username`` tokens in
the body; both are validated against that participant set, unknown
tokens are plain text, unknown explicit ids are rejected.

Notifications reuse the center from #74: ``mention`` for mentioned
users, ``comment`` for thread replies and resolve/reopen events.

Guests (#63) comment through a commenter share link, without an
account: the row carries ``guest_name`` + ``share_link_id`` instead of
``author_id``. A viewer link may read threads but not post. Guests get
no participant list and their ``@tokens`` never notify (no mention
spam from an anonymous link); the pad owner is notified of guest
threads, and a member replying to a guest thread notifies the owner.
Unknown/expired/revoked tokens and pads outside the link all answer
the same 404 as the resolve endpoint.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from application.authorization import (
    PadAction,
    PadRole,
    authorize,
    pad_role,
    resolve_share_link_for_pad,
    role_allows,
)
from application.errors import PermissionDeniedError, ResourceNotFoundError, ValidationError
from application.notifications import notify, publish_many
from database.models.pad_comment_model import PadCommentStore
from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore
from database.models.pad_model import PadStore
from database.models.user_model import UserStore

MAX_BODY_CHARS = 4000
MAX_MENTIONS = 20
MAX_GUEST_NAME_CHARS = 80
# Text-selection anchors (#73): the quote is a snapshot of the selected
# source text; prefix/suffix are the surrounding context used to
# re-locate it after edits, start/end the offsets at creation time.
MAX_ANCHOR_QUOTE_CHARS = 2000
MAX_ANCHOR_CONTEXT_CHARS = 120
# Leading space is reserved: regular comment creation strips anchor ids.
HIGHLIGHT = " alcove:highlight:v1"
TEXT_SELECTION_ANCHOR_ID = "text-selection"
_MENTION_TOKEN = re.compile(r"(?<![\w@])@([A-Za-z0-9][A-Za-z0-9._-]{0,63})")


def _excerpt(body: str) -> str:
    text = " ".join(body.split())
    return text[:117] + "…" if len(text) > 120 else text


class CommentService:
    def __init__(self, session: AsyncSession):
        self.session = session

    # ── Pad / participants ────────────────────────────────────────────

    async def _get_pad(self, pad_id: UUID) -> Any:
        """Metadata projection of the pad, never the full entity.

        Every comment operation (list, create, edit, delete, resolve,
        guest) only needs identity/ownership/sharing fields; loading
        ``PadStore`` detoasted the whole ``data`` JSONB (plus preview
        columns) on each call for a pad whose content is never read
        here. The column row carries exactly the attributes the
        authorization helpers and this service consume (``id``,
        ``owner_id``, ``display_name``, ``sharing_policy``,
        ``whitelist``, ``folder``), so semantics are unchanged.
        """
        pad = (await self.session.execute(
            select(
                PadStore.id,
                PadStore.owner_id,
                PadStore.display_name,
                PadStore.sharing_policy,
                PadStore.whitelist,
                PadStore.folder,
            ).where(PadStore.id == pad_id, PadStore.deleted_at.is_(None))
        )).one_or_none()
        if pad is None:
            raise ResourceNotFoundError("Pad not found")
        return pad

    async def _require_read(self, user: Any, pad: Any) -> None:
        if not await authorize(self.session, user, pad, PadAction.READ):
            # Same answer as a missing pad: never confirm a private pad exists.
            raise ResourceNotFoundError("Pad not found")

    async def _require_commenter(self, user: Any, pad: Any) -> PadRole:
        """The #63 ``comment`` action: commenter and above may post."""
        role = await pad_role(self.session, user, pad)
        if role_allows(role, PadAction.COMMENT):
            return role  # type: ignore[return-value]
        if await authorize(self.session, user, pad, PadAction.READ):
            raise PermissionDeniedError(
                "Only pad commenters, editors, admins and the owner can comment"
            )
        raise ResourceNotFoundError("Pad not found")

    async def participants(self, pad: Any) -> list[dict[str, Any]]:
        """Users who can be mentioned, mirroring effective-role
        resolution in ``application.authorization``: owner, inherited
        folder grants, direct grants overriding them, expired grants
        excluded, legacy whitelist only while the pad has no durable
        membership rows."""
        now = datetime.now(timezone.utc)

        def live(expires_at) -> bool:
            if expires_at is None:
                return True
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            return expires_at > now

        roles: dict[UUID, str] = {pad.owner_id: "owner"}
        if pad.folder:
            folder_rows = (await self.session.execute(
                select(
                    FolderMemberStore.user_id,
                    FolderMemberStore.role,
                    FolderMemberStore.expires_at,
                ).where(
                    FolderMemberStore.owner_id == pad.owner_id,
                    FolderMemberStore.folder == pad.folder,
                )
            )).all()
            for user_id, role, expires_at in folder_rows:
                if live(expires_at) and user_id != pad.owner_id:
                    roles.setdefault(user_id, role)
        member_rows = (await self.session.execute(
            select(
                PadMemberStore.user_id,
                PadMemberStore.role,
                PadMemberStore.expires_at,
            )
            .where(PadMemberStore.pad_id == pad.id)
            .order_by(PadMemberStore.created_at)
        )).all()
        for user_id, role, expires_at in member_rows:
            if live(expires_at) and user_id != pad.owner_id:
                # Direct grant overrides inheritance, up or down. An
                # expired direct grant falls through to the folder one.
                roles[user_id] = role
        if not member_rows and pad.sharing_policy == "whitelist":
            for user_id in pad.whitelist or []:
                try:
                    roles.setdefault(UUID(str(user_id)), "editor")
                except (TypeError, ValueError):
                    continue
        users = (await self.session.execute(
            select(UserStore.id, UserStore.username, UserStore.name)
            .where(UserStore.id.in_(list(roles)))
        )).all()
        by_id = {row.id: row for row in users}
        out = []
        for user_id, role in roles.items():
            row = by_id.get(user_id)
            if row is None:
                continue
            out.append({
                "id": str(user_id),
                "username": row.username,
                "name": row.name or row.username,
                "role": role,
            })
        out.sort(key=lambda p: (p["role"] != "owner", p["name"].lower()))
        return out

    # ── Serialization ─────────────────────────────────────────────────

    async def _author_names(self, author_ids: set) -> dict[UUID, dict[str, str]]:
        author_ids = {a for a in author_ids if a is not None}
        if not author_ids:
            return {}
        rows = (await self.session.execute(
            select(UserStore.id, UserStore.username, UserStore.name)
            .where(UserStore.id.in_(list(author_ids)))
        )).all()
        return {
            row.id: {"username": row.username, "name": row.name or row.username}
            for row in rows
        }

    def _serialize(self, row: PadCommentStore, authors: dict, current_user_id: Optional[UUID]) -> dict[str, Any]:
        guest = row.author_id is None
        if guest:
            author = {
                "id": None,
                "username": "",
                "name": row.guest_name or "",
                "guest": True,
            }
        else:
            author = {
                "id": str(row.author_id),
                **authors.get(row.author_id, {"username": "", "name": ""}),
                "guest": False,
            }
        deleted = row.deleted_at is not None
        return {
            "id": str(row.id),
            "pad_id": str(row.pad_id),
            "parent_id": str(row.parent_id) if row.parent_id else None,
            "author": author,
            "body": "" if deleted else row.body,
            "deleted": deleted,
            "anchor_id": row.anchor_id,
            "anchor_label": row.anchor_label,
            "anchor_quote": row.anchor_quote,
            "anchor_prefix": row.anchor_prefix,
            "anchor_suffix": row.anchor_suffix,
            "anchor_start": row.anchor_start,
            "anchor_end": row.anchor_end,
            "mentioned_user_ids": list(row.mentioned_user_ids or []),
            "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
            "resolved_by": str(row.resolved_by) if row.resolved_by else None,
            "edited_at": row.edited_at.isoformat() if row.edited_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "mine": current_user_id is not None and row.author_id == current_user_id,
            "replies": [],
        }

    async def _threads(
        self, pad: Any, current_user_id: Optional[UUID],
        *, include_resolved: bool = True,
    ) -> list[dict[str, Any]]:
        rows = list((await self.session.execute(
            select(PadCommentStore)
            .where(PadCommentStore.pad_id == pad.id, PadCommentStore.anchor_id.is_distinct_from(HIGHLIGHT))
            .order_by(PadCommentStore.created_at, PadCommentStore.id)
        )).scalars().all())
        authors = await self._author_names({r.author_id for r in rows})
        roots: dict[UUID, dict[str, Any]] = {}
        threads: list[dict[str, Any]] = []
        for row in rows:
            if row.parent_id is None:
                if not include_resolved and row.resolved_at is not None:
                    continue
                item = self._serialize(row, authors, current_user_id)
                roots[row.id] = item
                threads.append(item)
        for row in rows:
            if row.parent_id is not None and row.parent_id in roots:
                roots[row.parent_id]["replies"].append(
                    self._serialize(row, authors, current_user_id)
                )
        return threads

    async def list_threads(
        self, user: Any, pad_id: UUID, *, include_resolved: bool = True
    ) -> dict[str, Any]:
        pad = await self._get_pad(pad_id)
        await self._require_read(user, pad)
        threads = await self._threads(pad, user.id, include_resolved=include_resolved)
        role = await pad_role(self.session, user, pad)
        return {
            "threads": threads,
            "participants": await self.participants(pad),
            "can_comment": role_allows(role, PadAction.COMMENT),
            "role": role.value if role else None,
            "current_user_id": str(user.id),
            "open_count": sum(1 for t in threads if not t["resolved_at"]),
        }

    # ── Mentions ──────────────────────────────────────────────────────

    async def _resolve_mentions(
        self,
        pad: Any,
        body: str,
        explicit_ids: Optional[list[UUID]],
    ) -> list[UUID]:
        people = await self.participants(pad)
        by_id = {UUID(p["id"]): p for p in people}
        by_username = {p["username"].lower(): UUID(p["id"]) for p in people if p["username"]}
        mentioned: list[UUID] = []
        for user_id in explicit_ids or []:
            if user_id not in by_id:
                raise ValidationError("Mentioned user has no access to this pad")
            if user_id not in mentioned:
                mentioned.append(user_id)
        for token in _MENTION_TOKEN.findall(body):
            user_id = by_username.get(token.lower().rstrip("."))
            if user_id is not None and user_id not in mentioned:
                mentioned.append(user_id)
        if len(mentioned) > MAX_MENTIONS:
            raise ValidationError(f"Too many mentions (max {MAX_MENTIONS})")
        return mentioned

    async def _notify_mentions(
        self,
        *,
        pad: Any,
        actor: Any,
        comment: PadCommentStore,
        mentioned: list[UUID],
        already: set[UUID],
    ) -> list:
        rows = []
        for user_id in mentioned:
            if user_id == actor.id or user_id in already:
                continue
            rows.append(await notify(
                self.session,
                user_id=user_id,
                type_="mention",
                actor_user_id=actor.id,
                pad_id=pad.id,
                payload={
                    "pad_name": pad.display_name,
                    "actor_name": getattr(actor, "name", "") or getattr(actor, "username", ""),
                    "comment_id": str(comment.id),
                    "thread_id": str(comment.parent_id or comment.id),
                    "excerpt": _excerpt(comment.body),
                },
            ))
        return rows

    # ── Writes ────────────────────────────────────────────────────────

    @staticmethod
    def _clean_anchor(
        anchor_quote: Optional[str],
        anchor_prefix: Optional[str],
        anchor_suffix: Optional[str],
        anchor_start: Optional[int],
        anchor_end: Optional[int],
    ) -> dict[str, Any]:
        """Validate a text-selection anchor; all-or-nothing.

        Returns the column values to store (all None when no anchor was
        supplied). A partial anchor is rejected rather than stored
        half-broken: the client either sends a full quote + context +
        offsets, or no selection anchor at all.
        """
        empty = {
            "anchor_quote": None, "anchor_prefix": None,
            "anchor_suffix": None, "anchor_start": None, "anchor_end": None,
        }
        if anchor_quote is None and anchor_start is None and anchor_end is None:
            return empty
        quote = (anchor_quote or "").strip()
        if not quote:
            raise ValidationError("Anchor quote is empty")
        if len(quote) > MAX_ANCHOR_QUOTE_CHARS:
            raise ValidationError(
                f"Anchor quote exceeds {MAX_ANCHOR_QUOTE_CHARS} characters"
            )
        if anchor_start is None or anchor_end is None:
            raise ValidationError("Anchor offsets are required with a quote")
        if anchor_start < 0 or anchor_end <= anchor_start:
            raise ValidationError("Anchor offsets are invalid")
        # The span may be a little wider than the quote (markdown markers
        # inside a preview selection, trimmed ends), never wildly so.
        if anchor_end - anchor_start > len(quote) + MAX_ANCHOR_QUOTE_CHARS:
            raise ValidationError("Anchor span is too large for its quote")
        return {
            "anchor_quote": quote,
            "anchor_prefix": (anchor_prefix or "")[-MAX_ANCHOR_CONTEXT_CHARS:] or None,
            "anchor_suffix": (anchor_suffix or "")[:MAX_ANCHOR_CONTEXT_CHARS] or None,
            "anchor_start": anchor_start,
            "anchor_end": anchor_end,
        }

    @staticmethod
    def _clean_body(body: str) -> str:
        cleaned = (body or "").strip()
        if not cleaned:
            raise ValidationError("Comment body is empty")
        if len(cleaned) > MAX_BODY_CHARS:
            raise ValidationError(f"Comment body exceeds {MAX_BODY_CHARS} characters")
        return cleaned

    async def _get_comment(self, pad: Any, comment_id: UUID) -> PadCommentStore:
        row = (await self.session.execute(
            select(PadCommentStore).where(
                PadCommentStore.id == comment_id,
                PadCommentStore.anchor_id.is_distinct_from(HIGHLIGHT),
                PadCommentStore.pad_id == pad.id,
            )
        )).scalar_one_or_none()
        if row is None:
            raise ResourceNotFoundError("Comment not found")
        return row

    async def create(
        self,
        user: Any,
        pad_id: UUID,
        *,
        body: str,
        parent_id: Optional[UUID] = None,
        anchor_id: Optional[str] = None,
        anchor_label: Optional[str] = None,
        anchor_quote: Optional[str] = None,
        anchor_prefix: Optional[str] = None,
        anchor_suffix: Optional[str] = None,
        anchor_start: Optional[int] = None,
        anchor_end: Optional[int] = None,
        mention_user_ids: Optional[list[UUID]] = None,
    ) -> dict[str, Any]:
        pad = await self._get_pad(pad_id)
        await self._require_commenter(user, pad)
        cleaned = self._clean_body(body)
        root: Optional[PadCommentStore] = None
        if parent_id is not None:
            parent = await self._get_comment(pad, parent_id)
            # One level only: replying to a reply joins its thread.
            root = parent if parent.parent_id is None else await self._get_comment(pad, parent.parent_id)
            anchor_id = None
            anchor_label = None
            anchor_quote = anchor_prefix = anchor_suffix = None
            anchor_start = anchor_end = None
        anchor = self._clean_anchor(
            anchor_quote, anchor_prefix, anchor_suffix, anchor_start, anchor_end
        )
        if anchor["anchor_quote"] is not None:
            # Keep the legacy id/label pair meaningful for older clients
            # and the MCP read: the label is the quote snapshot.
            anchor_id = anchor_id or TEXT_SELECTION_ANCHOR_ID
            anchor_label = anchor_label or anchor["anchor_quote"][:200]
        mentioned = await self._resolve_mentions(pad, cleaned, mention_user_ids)
        now = datetime.now(timezone.utc)
        row = PadCommentStore(
            # Explicit microsecond timestamps: thread order must not depend
            # on the database clock resolution (SQLite now() is 1s).
            created_at=now,
            updated_at=now,
            pad_id=pad.id,
            parent_id=root.id if root else None,
            author_id=user.id,
            body=cleaned,
            anchor_id=(anchor_id or None) and anchor_id.strip()[:200],
            anchor_label=(anchor_label or None) and anchor_label.strip()[:200],
            **anchor,
            mentioned_user_ids=[str(u) for u in mentioned],
        )
        self.session.add(row)
        await self.session.flush()
        notifications = await self._notify_mentions(
            pad=pad, actor=user, comment=row, mentioned=mentioned, already=set()
        )
        # Replying to a guest thread notifies the pad owner (the guest
        # has no inbox); replying to a member notifies that member.
        reply_target = root.author_id if root is not None else None
        if root is not None and reply_target is None and pad.owner_id != user.id:
            reply_target = pad.owner_id
        if root is not None and reply_target is not None and reply_target != user.id and reply_target not in mentioned:
            notifications.append(await notify(
                self.session,
                user_id=reply_target,
                type_="comment",
                actor_user_id=user.id,
                pad_id=pad.id,
                payload={
                    "pad_name": pad.display_name,
                    "actor_name": getattr(user, "name", "") or getattr(user, "username", ""),
                    "comment_id": str(row.id),
                    "thread_id": str(root.id),
                    "action": "reply",
                    "excerpt": _excerpt(cleaned),
                },
            ))
        await self.session.commit()
        await self.session.refresh(row)
        await publish_many(notifications)
        authors = await self._author_names({row.author_id})
        return self._serialize(row, authors, user.id)

    async def update(
        self,
        user: Any,
        pad_id: UUID,
        comment_id: UUID,
        *,
        body: str,
        mention_user_ids: Optional[list[UUID]] = None,
    ) -> dict[str, Any]:
        pad = await self._get_pad(pad_id)
        await self._require_commenter(user, pad)
        row = await self._get_comment(pad, comment_id)
        if row.author_id != user.id:
            raise PermissionDeniedError("Only the author can edit this comment")
        if row.deleted_at is not None:
            raise ValidationError("Deleted comments cannot be edited")
        cleaned = self._clean_body(body)
        mentioned = await self._resolve_mentions(pad, cleaned, mention_user_ids)
        already = {UUID(u) for u in (row.mentioned_user_ids or [])}
        row.body = cleaned
        row.mentioned_user_ids = [str(u) for u in mentioned]
        row.edited_at = datetime.now(timezone.utc)
        await self.session.flush()
        notifications = await self._notify_mentions(
            pad=pad, actor=user, comment=row, mentioned=mentioned, already=already
        )
        await self.session.commit()
        await self.session.refresh(row)
        await publish_many(notifications)
        authors = await self._author_names({row.author_id})
        return self._serialize(row, authors, user.id)

    async def delete(self, user: Any, pad_id: UUID, comment_id: UUID) -> dict[str, Any]:
        pad = await self._get_pad(pad_id)
        await self._require_read(user, pad)
        row = await self._get_comment(pad, comment_id)
        if row.author_id != user.id:
            raise PermissionDeniedError("Only the author can delete this comment")
        if row.deleted_at is None:
            row.deleted_at = datetime.now(timezone.utc)
            row.body = ""
            row.mentioned_user_ids = []
            await self.session.commit()
            await self.session.refresh(row)
        authors = await self._author_names({row.author_id})
        return self._serialize(row, authors, user.id)

    async def set_resolved(
        self, user: Any, pad_id: UUID, comment_id: UUID, *, resolved: bool
    ) -> dict[str, Any]:
        pad = await self._get_pad(pad_id)
        await self._require_read(user, pad)
        row = await self._get_comment(pad, comment_id)
        if row.parent_id is not None:
            raise ValidationError("Only a thread root can be resolved")
        if row.author_id != user.id and not await authorize(
            self.session, user, pad, PadAction.WRITE
        ):
            raise PermissionDeniedError(
                "Only the thread author or someone who can edit this pad "
                "can resolve this thread"
            )
        notifications = []
        changed = (row.resolved_at is not None) != resolved
        if changed:
            row.resolved_at = datetime.now(timezone.utc) if resolved else None
            row.resolved_by = user.id if resolved else None
            await self.session.flush()
            resolve_target = row.author_id
            if resolve_target is None and pad.owner_id != user.id:
                resolve_target = pad.owner_id
            if resolve_target is not None and resolve_target != user.id:
                notifications.append(await notify(
                    self.session,
                    user_id=resolve_target,
                    type_="comment",
                    actor_user_id=user.id,
                    pad_id=pad.id,
                    payload={
                        "pad_name": pad.display_name,
                        "actor_name": getattr(user, "name", "") or getattr(user, "username", ""),
                        "comment_id": str(row.id),
                        "thread_id": str(row.id),
                        "action": "resolved" if resolved else "reopened",
                        "excerpt": _excerpt(row.body),
                    },
                ))
        await self.session.commit()
        await self.session.refresh(row)
        await publish_many(notifications)
        authors = await self._author_names({row.author_id})
        return self._serialize(row, authors, user.id)

    # ── Guest comments (#63, share-link token, no account) ──────────

    async def _guest_pad(self, token: str, pad_id: UUID):
        """``(pad, link, role)`` for a share token, else the same 404
        the resolve endpoint answers for unknown/expired/revoked
        tokens and for pads the link does not cover."""
        pad = await self._get_pad(pad_id)
        resolved = await resolve_share_link_for_pad(self.session, token, pad)
        if resolved is None:
            raise ResourceNotFoundError("Share link not found")
        link, role = resolved
        return pad, link, role

    async def guest_list_threads(self, token: str, pad_id: UUID) -> dict[str, Any]:
        pad, _link, role = await self._guest_pad(token, pad_id)
        threads = await self._threads(pad, None)
        return {
            "threads": threads,
            # No participant list for guests: member usernames stay
            # inside the workspace, and guest @tokens never notify.
            "participants": [],
            "can_comment": role_allows(role, PadAction.COMMENT),
            "role": role.value,
            "current_user_id": None,
            "open_count": sum(1 for t in threads if not t["resolved_at"]),
        }

    async def guest_create(
        self,
        token: str,
        pad_id: UUID,
        *,
        body: str,
        guest_name: str,
        parent_id: Optional[UUID] = None,
    ) -> dict[str, Any]:
        pad, link, role = await self._guest_pad(token, pad_id)
        if not role_allows(role, PadAction.COMMENT):
            raise PermissionDeniedError(
                "This guest link is read-only; commenting needs a "
                "commenter link"
            )
        name = " ".join((guest_name or "").split())
        if not name:
            raise ValidationError("A display name is required to comment as a guest")
        if len(name) > MAX_GUEST_NAME_CHARS:
            raise ValidationError(
                f"Guest name exceeds {MAX_GUEST_NAME_CHARS} characters"
            )
        cleaned = self._clean_body(body)
        root: Optional[PadCommentStore] = None
        if parent_id is not None:
            parent = await self._get_comment(pad, parent_id)
            root = parent if parent.parent_id is None else await self._get_comment(pad, parent.parent_id)
        now = datetime.now(timezone.utc)
        row = PadCommentStore(
            created_at=now,
            updated_at=now,
            pad_id=pad.id,
            parent_id=root.id if root else None,
            author_id=None,
            guest_name=name,
            share_link_id=link.id,
            body=cleaned,
            anchor_id=None,
            anchor_label=None,
            mentioned_user_ids=[],
        )
        self.session.add(row)
        await self.session.flush()
        # Notify the thread author, or the pad owner for a new thread
        # (and for replies inside a guest thread). actor_user_id stays
        # NULL: there is no account behind a guest comment.
        target = pad.owner_id
        if root is not None and root.author_id is not None:
            target = root.author_id
        notifications = [await notify(
            self.session,
            user_id=target,
            type_="comment",
            actor_user_id=None,
            actor_type="user",
            pad_id=pad.id,
            payload={
                "pad_name": pad.display_name,
                "actor_name": name,
                "guest": True,
                "comment_id": str(row.id),
                "thread_id": str(root.id if root else row.id),
                "action": "reply" if root else "created",
                "excerpt": _excerpt(cleaned),
            },
        )]
        await self.session.commit()
        await self.session.refresh(row)
        await publish_many(notifications)
        return self._serialize(row, {}, None)

