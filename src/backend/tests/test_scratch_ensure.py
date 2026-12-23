"""Scratch pad get-or-create (quick capture foundation).

Regression context: only the dev login created a Scratch pad, the
Keycloak callback never did, and the creation paths that existed
minted a canvas instead of the markdown document quick capture
appends to. ``POST /api/pad/scratch`` existed but the frontend never
called it and it was not concurrency-safe.

Two layers, like the workspace lots:

* Unit tests (always run): the advisory-lock statement, the login
  helper delegating to the shared service (and swallowing failures
  so sign-in never blocks), and the POST endpoint's response/404.
* Integration tests (real PostgreSQL, ``-m integration``): creation
  shape, idempotence, concurrent ensures minting exactly one pad,
  trashed scratch handling, and zero-loss preservation of existing
  content. ARRAY/JSONB columns cannot bind on SQLite, so the
  behavioural proof lives here, as with PadWriteService.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from application.errors import ResourceNotFoundError
from application.scratch import _is_empty_legacy_canvas, _lock_owner, ensure_scratch_pad


# ── Unit: advisory lock ──────────────────────────────────────────────

async def test_lock_owner_uses_postgres_advisory_xact_lock():
    owner = uuid4()
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=AsyncMock(),
    )
    await _lock_owner(session, owner)
    session.execute.assert_awaited_once()
    statement, params = session.execute.await_args.args
    assert "pg_advisory_xact_lock" in str(statement)
    assert "hashtextextended" in str(statement)
    assert params == {"key": f"alcove:scratch:{owner}"}


async def test_lock_owner_is_noop_off_postgres():
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
        execute=AsyncMock(),
    )
    await _lock_owner(session, uuid4())
    session.execute.assert_not_awaited()


def test_empty_legacy_canvas_detection():
    def pad(pad_type, data):
        return SimpleNamespace(pad_type=pad_type, data=data)

    assert _is_empty_legacy_canvas(pad("canvas", {"elements": [], "files": {}}))
    assert _is_empty_legacy_canvas(pad(None, {}))
    assert not _is_empty_legacy_canvas(pad("canvas", {"elements": [{"id": "a"}]}))
    assert not _is_empty_legacy_canvas(pad("canvas", {"elements": [], "content": "note"}))
    assert not _is_empty_legacy_canvas(pad("document", {"content": ""}))


# ── Unit: login helper + POST endpoint delegation ────────────────────

async def test_login_helper_delegates_and_never_blocks_signin(monkeypatch):
    from routers import auth_router

    owner = uuid4()
    sentinel_session = object()

    @asynccontextmanager
    async def fake_session():
        yield sentinel_session

    monkeypatch.setattr(auth_router, "async_session", fake_session)
    ensure = AsyncMock()
    monkeypatch.setattr("application.scratch.ensure_scratch_pad", ensure)
    await auth_router._ensure_scratch_pad(str(owner))
    ensure.assert_awaited_once_with(sentinel_session, owner, load_data=False)

    # A scratch failure at login is logged, never raised: quick
    # capture re-ensures through POST /api/pad/scratch.
    ensure.side_effect = RuntimeError("db down")
    await auth_router._ensure_scratch_pad(str(owner))


async def test_scratch_endpoint_returns_document_and_schedules_creation(monkeypatch):
    from routers import pad_router

    owner, pad_id, workspace_id = uuid4(), uuid4(), uuid4()
    store = SimpleNamespace(
        id=pad_id, owner_id=owner, display_name="Scratch",
        created_at=None, updated_at=None, sharing_policy="private",
        theme=None, is_scratch=True, pad_type="document", tags=[],
        folder=None, thumbnail_url=None, source_url=None,
        source_type=None, source_author=None, source_transform=None,
        ingested_at=None, workspace_id=workspace_id,
        data={"content": "", "format": "markdown"}, whitelist=[],
    )
    ensure = AsyncMock(return_value=(store, True))
    monkeypatch.setattr("application.scratch.ensure_scratch_pad", ensure)
    redis = SimpleNamespace(delete=AsyncMock())
    monkeypatch.setattr(
        "cache.RedisClient.get_instance", AsyncMock(return_value=redis)
    )
    events = []
    monkeypatch.setattr(
        pad_router, "schedule_pad_event",
        lambda owner_id, event, pad: events.append((owner_id, event, pad)),
    )

    result = await pad_router.get_or_create_scratch_pad(
        user=SimpleNamespace(id=owner), session=object()
    )
    assert result["id"] == str(pad_id)
    assert result["is_scratch"] is True
    assert result["pad_type"] == "document"
    assert result["workspace_id"] == str(workspace_id)
    assert result["data"] == {"content": "", "format": "markdown"}
    redis.delete.assert_awaited_once_with(f"pad:{pad_id}")
    assert events == [(owner, "pad.created", store)]


async def test_scratch_endpoint_unknown_user_is_404(monkeypatch):
    from routers import pad_router

    monkeypatch.setattr(
        "application.scratch.ensure_scratch_pad",
        AsyncMock(side_effect=ResourceNotFoundError("User not found")),
    )
    with pytest.raises(HTTPException) as excinfo:
        await pad_router.get_or_create_scratch_pad(
            user=SimpleNamespace(id=uuid4()), session=object()
        )
    assert excinfo.value.status_code == 404


# ── Integration: real PostgreSQL behaviour ───────────────────────────

async def _make_user(session):
    from database.models import UserStore

    owner = uuid4()
    session.add(UserStore(
        id=owner, username=f"scratch-{owner}", email=f"{owner}@example.test",
    ))
    await session.commit()
    return owner


async def _active_scratch_count(session, owner):
    from database.models import PadStore

    return await session.scalar(
        select(func.count()).select_from(PadStore).where(
            PadStore.owner_id == owner,
            PadStore.is_scratch.is_(True),
            PadStore.deleted_at.is_(None),
        )
    )


@pytest.mark.integration
async def test_ensure_creates_markdown_document_in_default_workspace(integration_session):
    from database.models import PadMemberStore
    from database.models.workspace_model import WorkspaceStore

    owner = await _make_user(integration_session)
    pad, created = await ensure_scratch_pad(integration_session, owner)
    assert created is True
    assert pad.display_name == "Scratch"
    assert pad.is_scratch is True
    # The old bug minted a canvas; quick capture appends markdown.
    assert pad.pad_type == "document"
    assert pad.data["content"] == ""
    assert pad.data["format"] == "markdown"

    default = (await integration_session.execute(
        select(WorkspaceStore).where(
            WorkspaceStore.owner_id == owner,
            WorkspaceStore.is_default.is_(True),
        )
    )).scalar_one()
    assert pad.workspace_id == default.id

    member = (await integration_session.execute(
        select(PadMemberStore).where(
            PadMemberStore.pad_id == pad.id,
            PadMemberStore.user_id == owner,
        )
    )).scalar_one()
    assert member.role == "owner"


@pytest.mark.integration
async def test_ensure_is_idempotent_and_preserves_content(integration_session):
    owner = await _make_user(integration_session)
    pad, created = await ensure_scratch_pad(integration_session, owner)
    assert created is True

    pad.data = {**pad.data, "content": "note déjà capturée"}
    await integration_session.commit()

    again, created_again = await ensure_scratch_pad(integration_session, owner)
    assert created_again is False
    assert again.id == pad.id
    assert again.data["content"] == "note déjà capturée"
    assert await _active_scratch_count(integration_session, owner) == 1


@pytest.mark.integration
async def test_concurrent_ensures_create_exactly_one_scratch(
    integration_session, integration_database_url
):
    owner = await _make_user(integration_session)
    engine = create_async_engine(integration_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async def ensure_once():
            async with factory() as session:
                pad, created = await ensure_scratch_pad(session, owner)
                return pad.id, created

        results = await asyncio.gather(*(ensure_once() for _ in range(8)))
    finally:
        await engine.dispose()

    assert len({pad_id for pad_id, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1
    assert await _active_scratch_count(integration_session, owner) == 1


@pytest.mark.integration
async def test_trashed_scratch_creates_fresh_and_preserves_trash(integration_session):
    from database.models import PadStore

    owner = await _make_user(integration_session)
    pad, _ = await ensure_scratch_pad(integration_session, owner)
    pad.data = {**pad.data, "content": "ancien contenu à conserver"}
    pad.deleted_at = datetime.now(timezone.utc)
    await integration_session.commit()

    fresh, created = await ensure_scratch_pad(integration_session, owner)
    assert created is True
    assert fresh.id != pad.id
    assert fresh.pad_type == "document"
    assert fresh.data["content"] == ""

    trashed = (await integration_session.execute(
        select(PadStore).where(PadStore.id == pad.id)
    )).scalar_one()
    # Zero loss: the trashed pad is neither resurrected nor rewritten.
    assert trashed.deleted_at is not None
    assert trashed.data["content"] == "ancien contenu à conserver"
    assert await _active_scratch_count(integration_session, owner) == 1


@pytest.mark.integration
async def test_legacy_canvas_scratch_repair_never_loses_drawings(integration_session):
    owner = await _make_user(integration_session)
    pad, _ = await ensure_scratch_pad(integration_session, owner)

    # Empty canvas from the old creation bug: converted to document.
    pad.pad_type = "canvas"
    pad.data = {"files": {}, "elements": [], "appState": {}}
    await integration_session.commit()
    repaired, created = await ensure_scratch_pad(integration_session, owner)
    assert created is False
    assert repaired.id == pad.id
    assert repaired.pad_type == "document"
    assert repaired.data["content"] == ""
    assert repaired.data["format"] == "markdown"

    # A canvas with actual drawings is left exactly as it is.
    drawing = {"files": {}, "elements": [{"id": "el-1", "type": "rectangle"}],
               "appState": {}}
    repaired.pad_type = "canvas"
    repaired.data = drawing
    await integration_session.commit()
    untouched, _ = await ensure_scratch_pad(integration_session, owner)
    assert untouched.pad_type == "canvas"
    assert untouched.data == drawing


@pytest.mark.integration
async def test_ensure_unknown_owner_raises_not_found(integration_session):
    with pytest.raises(ResourceNotFoundError):
        await ensure_scratch_pad(integration_session, uuid4())
