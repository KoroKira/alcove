"""Login-path Scratch projection (audit 2026-12-23).

Every sign-in ensured the Scratch pad and discarded the result, yet
``ensure_scratch_pad`` loaded the full ``PadStore`` and then refreshed
it in full: two detoasts of a content column that grows with every
quick capture (synthetic 8 MB Scratch: ~74 ms median before, ~4 ms
after). ``load_data=False`` (login) defers the content columns and
refreshes metadata only; the default (``POST /api/pad/scratch``) is
unchanged because its response carries the data.

Integration tests (real PostgreSQL): equivalence of the login path,
the SQL guard (no content column requested), legacy-canvas repair
through the login path, and creation through the login path.
"""

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import event, select

from application.scratch import ensure_scratch_pad

HEAVY = (
    "data", "whitelist", "preview_prefix", "preview_image_md",
    "preview_image_html", "wikilinks", "content_terms", "search_text",
)


async def _make_user(session):
    from database.models import UserStore

    owner = uuid4()
    session.add(UserStore(
        id=owner, username=f"scratch-login-{owner}",
        email=f"{owner}@example.test",
    ))
    await session.commit()
    return owner


def _capture_pads_selects(engine):
    statements = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") \
                and "pad_ws.pads" in statement:
            statements.append(statement)

    return statements, _capture


def _assert_no_heavy_columns(statements):
    assert statements, "expected at least one SELECT on pads"
    for statement in statements:
        for column in HEAVY:
            assert not re.search(rf"pads\.{column}(?![\w])", statement), (
                f"login path requested pads.{column}: {statement[:200]}"
            )


async def test_scratch_endpoint_keeps_default_full_load(monkeypatch):
    """POST /scratch must keep the exact same response, data included:
    it calls the service with the default (full) load."""
    from routers import pad_router

    owner, pad_id, workspace_id = uuid4(), uuid4(), uuid4()
    store = SimpleNamespace(
        id=pad_id, owner_id=owner, display_name="Scratch",
        created_at=None, updated_at=None, sharing_policy="private",
        theme=None, is_scratch=True, pad_type="document", tags=[],
        folder=None, thumbnail_url=None, source_url=None,
        source_type=None, source_author=None, source_transform=None,
        ingested_at=None, created_via=None, workspace_id=workspace_id,
        data={"content": "capturé", "format": "markdown"}, whitelist=[],
    )
    ensure = AsyncMock(return_value=(store, False))
    monkeypatch.setattr("application.scratch.ensure_scratch_pad", ensure)
    redis = SimpleNamespace(delete=AsyncMock())
    monkeypatch.setattr(
        "cache.RedisClient.get_instance", AsyncMock(return_value=redis)
    )
    session = object()
    result = await pad_router.get_or_create_scratch_pad(
        user=SimpleNamespace(id=owner), session=session
    )
    ensure.assert_awaited_once_with(session, owner)
    assert result["data"] == {"content": "capturé", "format": "markdown"}


@pytest.mark.integration
async def test_login_ensure_never_loads_scratch_content(
    integration_session, integration_engine
):
    from database.models import PadStore

    owner = await _make_user(integration_session)
    pad, created = await ensure_scratch_pad(integration_session, owner)
    assert created is True
    pad.data = {"content": "capture " * 50_000, "format": "markdown"}
    await integration_session.commit()
    pad_id, workspace_id = pad.id, pad.workspace_id

    # Fresh identity state, like a login request's own session.
    integration_session.expire_all()
    statements, capture = _capture_pads_selects(integration_engine)
    try:
        again, created_again = await ensure_scratch_pad(
            integration_session, owner, load_data=False
        )
    finally:
        event.remove(integration_engine.sync_engine,
                     "before_cursor_execute", capture)
    assert created_again is False
    assert again.id == pad_id
    assert again.pad_type == "document"
    assert again.workspace_id == workspace_id
    assert again.display_name == "Scratch"
    _assert_no_heavy_columns(statements)

    # Content untouched, and the full-load path still returns it.
    integration_session.expire_all()
    full, _ = await ensure_scratch_pad(integration_session, owner)
    assert full.data["content"] == "capture " * 50_000
    stored = (await integration_session.execute(
        select(PadStore.data).where(PadStore.id == pad_id)
    )).scalar_one()
    assert stored["content"] == "capture " * 50_000


@pytest.mark.integration
async def test_login_ensure_creates_scratch_without_loading_content(
    integration_session, integration_engine
):
    owner = await _make_user(integration_session)
    statements, capture = _capture_pads_selects(integration_engine)
    try:
        pad, created = await ensure_scratch_pad(
            integration_session, owner, load_data=False
        )
    finally:
        event.remove(integration_engine.sync_engine,
                     "before_cursor_execute", capture)
    assert created is True
    assert pad.pad_type == "document"
    assert pad.workspace_id is not None
    assert pad.created_at is not None
    _assert_no_heavy_columns(statements)

    integration_session.expire_all()
    full, created_again = await ensure_scratch_pad(integration_session, owner)
    assert created_again is False
    assert full.id == pad.id
    assert full.data["content"] == ""
    assert full.data["format"] == "markdown"


@pytest.mark.integration
async def test_login_ensure_legacy_canvas_repair_unchanged(
    integration_session,
):
    owner = await _make_user(integration_session)
    pad, _ = await ensure_scratch_pad(integration_session, owner)

    # Empty legacy canvas: converted to document via the login path.
    pad.pad_type = "canvas"
    pad.data = {"files": {}, "elements": [], "appState": {}}
    await integration_session.commit()
    integration_session.expire_all()
    repaired, created = await ensure_scratch_pad(
        integration_session, owner, load_data=False
    )
    assert created is False
    assert repaired.id == pad.id
    assert repaired.pad_type == "document"
    integration_session.expire_all()
    full, _ = await ensure_scratch_pad(integration_session, owner)
    assert full.data["content"] == ""
    assert full.data["format"] == "markdown"

    # Canvas with drawings: left exactly as it is, zero loss.
    drawing = {"files": {}, "elements": [{"id": "el-1", "type": "rectangle"}],
               "appState": {}}
    full.pad_type = "canvas"
    full.data = drawing
    await integration_session.commit()
    integration_session.expire_all()
    untouched, created = await ensure_scratch_pad(
        integration_session, owner, load_data=False
    )
    assert created is False
    assert untouched.pad_type == "canvas"
    integration_session.expire_all()
    full, _ = await ensure_scratch_pad(integration_session, owner)
    assert full.data == drawing
