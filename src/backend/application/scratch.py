"""The per-owner Scratch pad: get-or-create, exactly once.

Quick capture appends to the owner's Scratch pad, so every account
needs exactly one active scratch and every entry point (Keycloak
callback, dev login, ``POST /api/pad/scratch`` from the frontend when
no scratch tab is known) must agree on which pad that is. Before this
service each caller rolled its own check-then-create: the Keycloak
callback never created one at all, the dev login and the POST endpoint
created a *canvas* (the ``Pad.create`` default) instead of the
markdown document quick capture writes to, and two concurrent POSTs
could mint two scratches.

Contract of :func:`ensure_scratch_pad`:

* Idempotent and concurrency-safe on PostgreSQL: a transaction-scoped
  advisory lock keyed by owner serialises concurrent ensures, so the
  loser of the race observes the winner's committed pad instead of
  creating a duplicate. The service owns its transaction and commits
  before returning, which is also what releases the lock.
* A newly created scratch is a markdown ``document`` homed in the
  owner's default workspace (#62 strict: exactly one home), with the
  durable owner membership row every other creation path writes.
* Zero data loss on legacy state: an existing active scratch is
  returned as-is (only a missing workspace home is repaired, and an
  *empty* legacy canvas scratch is converted to the document it was
  always meant to be; a canvas with drawn elements is left alone).
  Duplicate active scratches from the old race are never deleted or
  merged: the oldest is the canonical one. A trashed scratch stays in
  the trash untouched and a fresh active scratch is created, so
  capture works again without resurrecting or destroying anything.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from application.audit import record_audit
from application.errors import ResourceNotFoundError
from application.membership import MembershipService
from application.principal import Principal
from application.workspaces import ensure_default_workspace
from database.models.pad_model import PadStore
from database.models.user_model import UserStore
from domain.pad_schema import stamp_schema_version

SCRATCH_DISPLAY_NAME = "Scratch"

# Columns that duplicate or carry the pad content. The login path
# (``load_data=False``) discards the returned pad, so it must never
# detoast them: the Scratch content grows with every quick capture
# and the old full select + full refresh paid that detoast twice on
# every sign-in (measured 2026-12-23 on a synthetic 8 MB Scratch:
# ~74 ms median for a result nobody read, ~4 ms after).
_HEAVY_COLUMNS = (
    "data",
    "whitelist",
    "preview_prefix",
    "preview_image_md",
    "preview_image_html",
    "wikilinks",
    "content_terms",
    "search_text",
)
# Everything else, for the targeted post-commit refresh on the
# login path (server defaults, workspace repair) without reloading
# the heavy columns above.
_METADATA_ATTRS = [
    column.key
    for column in PadStore.__table__.columns
    if column.key not in _HEAVY_COLUMNS
]


async def _lock_owner(session: AsyncSession, owner_id: UUID) -> None:
    """Serialise ensures for one owner until this transaction commits.

    PostgreSQL only: the SQLite test harnesses run a single connection,
    so there is no cross-session race to guard there. The key is
    namespaced so it can never collide with the migration lock or a
    future per-owner lock for another purpose.
    """
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock("
            "hashtextextended(:key, 0))"
        ),
        {"key": f"alcove:scratch:{owner_id}"},
    )


def _is_empty_legacy_canvas(pad: PadStore) -> bool:
    """True for a scratch minted by the old canvas-default bug with
    nothing drawn and no captured text: converting it loses nothing."""
    if (pad.pad_type or "canvas") == "document":
        return False
    data = pad.data if isinstance(pad.data, dict) else {}
    if data.get("content"):
        return False
    elements = data.get("elements")
    return not elements


async def ensure_scratch_pad(
    session: AsyncSession, owner_id: UUID, *, load_data: bool = True
) -> tuple[PadStore, bool]:
    """Return ``(scratch pad, created)`` for ``owner_id``.

    Commits the session (releasing the advisory lock) before
    returning; callers must not hold other pending writes in the same
    session. Raises ``ResourceNotFoundError`` when the owner has no
    local user row yet: inventing a pad for a ghost account would
    fail the owner foreign key anyway, and the login paths create the
    user row before calling this.

    ``load_data=False`` is the login path: the caller discards the
    pad, so the content columns are deferred and the post-commit
    refresh is metadata-only; the returned pad's ``data`` (and the
    other heavy columns) must not be read. The one exception is a
    legacy non-document scratch, whose ``data`` is loaded explicitly
    to decide the empty-canvas conversion exactly as before.
    ``POST /api/pad/scratch`` keeps the default: its response carries
    the full data, loaded and refreshed exactly as before.
    """
    await _lock_owner(session, owner_id)

    owner = await UserStore.get_by_id(session, owner_id)
    if owner is None:
        await session.rollback()
        raise ResourceNotFoundError("User not found")

    # Oldest first: if the pre-lock race already minted duplicates,
    # every caller deterministically agrees on the same canonical pad
    # and the extras stay untouched (never deleted, never merged).
    stmt = (
        select(PadStore)
        .where(
            PadStore.owner_id == owner_id,
            PadStore.is_scratch.is_(True),
            PadStore.deleted_at.is_(None),
        )
        .order_by(PadStore.created_at, PadStore.id)
    )
    if not load_data:
        stmt = stmt.options(
            *(defer(getattr(PadStore, name)) for name in _HEAVY_COLUMNS)
        )
    existing = (await session.execute(stmt)).scalars().first()

    if existing is not None:
        if existing.workspace_id is None:
            # Strict repair (#62): scratch lives in the default
            # workspace. Assignment only, content untouched.
            existing.workspace_id = (
                await ensure_default_workspace(session, owner)
            ).id
        if (existing.pad_type or "canvas") != "document":
            # Legacy shape: the empty-canvas decision reads data, so
            # load it explicitly (only this rare path pays for it)
            # and keep the conversion semantics byte-identical.
            if not load_data:
                await session.refresh(existing, ["data"])
            is_empty_legacy = _is_empty_legacy_canvas(existing)
        else:
            is_empty_legacy = False
        if is_empty_legacy:
            existing.pad_type = "document"
            existing.data = stamp_schema_version(
                {"content": "", "format": "markdown"}
            )
        await MembershipService(session).ensure_owner(existing.id, owner_id)
        await session.commit()
        if load_data:
            await session.refresh(existing)
        else:
            await session.refresh(existing, _METADATA_ATTRS)
        return existing, False

    default_workspace = await ensure_default_workspace(session, owner)
    pad = PadStore(
        id=uuid4(),
        owner_id=owner_id,
        display_name=SCRATCH_DISPLAY_NAME,
        data=stamp_schema_version({"content": "", "format": "markdown"}),
        sharing_policy="private",
        whitelist=[],
        is_scratch=True,
        pad_type="document",
        tags=[],
        workspace_id=default_workspace.id,
    )
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner_id)
    await record_audit(
        session,
        Principal(id=owner_id),
        action="pad.created",
        resource_type="pad",
        resource_id=pad.id,
        metadata={
            "pad_type": "document",
            "workspace_id": str(default_workspace.id),
            "scratch": True,
        },
    )
    await session.commit()
    if load_data:
        await session.refresh(pad)
    else:
        await session.refresh(pad, _METADATA_ATTRS)
    return pad, True
