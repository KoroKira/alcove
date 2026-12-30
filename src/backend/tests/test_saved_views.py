"""Pinned saved views (#541): allowlisted filters, CRUD, caps, owner isolation.

Runs against in-memory SQLite (``pad_ws`` schema attached, same pattern
as test_source_feeds.py / test_graph_pins.py). Only a minimal ``users``
table is needed: a saved view never references a pad.
"""
from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.errors import ResourceNotFoundError, ValidationError
from application.principal import Principal
from application.saved_views import (
    SavedViewCapReachedError,
    _clean_filters,
    create_view,
    delete_view,
    list_views,
    update_view,
)
from database.models.saved_view_model import SAVED_VIEW_MAX_PER_OWNER, SAVED_VIEW_NAME_MAX, SavedViewStore

OWNER = uuid4()
OTHER = uuid4()


# ── Unit: the filter allowlist, no DB ───────────────────────────────────

def test_clean_filters_accepts_a_valid_combination():
    cleaned = _clean_filters({
        "folder": "Cod'Icam", "pad_type": "kanban", "tag": "#en-retard",
        "status": "ready", "verification": "needs_review",
        "title_query": "sprint", "sort": "updated",
    })
    assert cleaned == {
        "folder": "Cod'Icam", "pad_type": "kanban", "tag": "en-retard",
        "status": "ready", "verification": "needs_review",
        "title_query": "sprint", "sort": "updated",
    }


def test_clean_filters_empty_or_none_is_fine():
    assert _clean_filters(None) == {}
    assert _clean_filters({}) == {}


def test_clean_filters_rejects_unknown_key():
    with pytest.raises(ValidationError):
        _clean_filters({"title_query_sql_injection": "' OR 1=1"})


@pytest.mark.parametrize("bad", [
    {"pad_type": "not-a-real-type"},
    {"status": "archived"},
    {"verification": "bogus"},
    {"sort": "random"},
    {"tags_match": "xor"},
    {"workspace_id": "not-a-uuid"},
])
def test_clean_filters_rejects_out_of_vocabulary_values(bad):
    with pytest.raises(ValidationError):
        _clean_filters(bad)


def test_clean_filters_rejects_oversized_filters_container():
    with pytest.raises(ValidationError):
        _clean_filters({"tags": [f"t{i}" for i in range(25)]})
    with pytest.raises(ValidationError):
        _clean_filters({"title_query": "x" * 500})
    with pytest.raises(ValidationError):
        _clean_filters({"folder": "x" * 200})


def test_clean_filters_strips_and_bounds_tags():
    cleaned = _clean_filters({"tags": [" #Alpha ", "#beta", "", "  "], "tags_match": "all"})
    assert cleaned == {"tags": ["Alpha", "beta"], "tags_match": "all"}


def test_clean_filters_is_not_a_dict_rejected():
    with pytest.raises(ValidationError):
        _clean_filters("folder=x")
    with pytest.raises(ValidationError):
        _clean_filters(["folder"])


# ── DB fixture: in-memory SQLite, pad_ws schema ──────────────────────────

@pytest.fixture()
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
        await conn.execute(text("PRAGMA foreign_keys=ON"))
        await conn.execute(text("CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
        await conn.run_sync(lambda sync: SavedViewStore.__table__.create(sync, checkfirst=True))
        for user_id in (OWNER, OTHER):
            await conn.execute(
                text("INSERT INTO pad_ws.users (id) VALUES (:id)"), {"id": user_id.hex},
            )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db
    await engine.dispose()


# ── CRUD, ordering, caps ─────────────────────────────────────────────────

async def test_create_view_persists_cleaned_filters_and_defaults_pinned(session):
    view = await create_view(
        session, Principal(id=OWNER), name="  Cod'Icam en retard  ",
        filters={"folder": "Cod'Icam", "status": "ready", "pad_type": "kanban"},
    )
    assert view["name"] == "Cod'Icam en retard"
    assert view["pinned"] is True
    assert view["filters"] == {"folder": "Cod'Icam", "status": "ready", "pad_type": "kanban"}
    assert view["position"] == 0

    listed = await list_views(session, Principal(id=OWNER))
    assert [v["id"] for v in listed] == [view["id"]]


async def test_create_view_rejects_empty_or_oversized_name(session):
    with pytest.raises(ValidationError):
        await create_view(session, Principal(id=OWNER), name="   ", filters={})
    with pytest.raises(ValidationError):
        await create_view(session, Principal(id=OWNER), name="x" * (SAVED_VIEW_NAME_MAX + 1), filters={})


async def test_create_view_rejects_bad_filters_before_writing_anything(session):
    with pytest.raises(ValidationError):
        await create_view(session, Principal(id=OWNER), name="Bad view", filters={"status": "nope"})
    assert await list_views(session, Principal(id=OWNER)) == []


async def test_views_are_ordered_by_creation_and_pinned_first_tie_breaks_on_position(session):
    first = await create_view(session, Principal(id=OWNER), name="First", filters={})
    second = await create_view(session, Principal(id=OWNER), name="Second", filters={})
    third = await create_view(session, Principal(id=OWNER), name="Third", filters={})
    listed = await list_views(session, Principal(id=OWNER))
    assert [v["id"] for v in listed] == [first["id"], second["id"], third["id"]]
    assert [v["position"] for v in listed] == [0, 1, 2]


async def test_create_view_enforces_cap_per_owner(session):
    for i in range(SAVED_VIEW_MAX_PER_OWNER):
        await create_view(session, Principal(id=OWNER), name=f"View {i}", filters={})
    with pytest.raises(SavedViewCapReachedError):
        await create_view(session, Principal(id=OWNER), name="One too many", filters={})
    assert len(await list_views(session, Principal(id=OWNER))) == SAVED_VIEW_MAX_PER_OWNER

    # The cap is per owner: a different owner is unaffected.
    other_view = await create_view(session, Principal(id=OTHER), name="Other's view", filters={})
    assert other_view["name"] == "Other's view"


async def test_update_view_renames_changes_filters_and_toggles_pinned(session):
    created = await create_view(
        session, Principal(id=OWNER), name="Draft", filters={"status": "empty"},
    )
    view_id = UUID(created["id"])

    renamed = await update_view(session, Principal(id=OWNER), view_id, name="Renamed")
    assert renamed["name"] == "Renamed"
    assert renamed["filters"] == {"status": "empty"}  # untouched

    refiltered = await update_view(
        session, Principal(id=OWNER), view_id, filters={"status": "ready", "tag": "urgent"},
    )
    assert refiltered["filters"] == {"status": "ready", "tag": "urgent"}

    unpinned = await update_view(session, Principal(id=OWNER), view_id, pinned=False)
    assert unpinned["pinned"] is False
    repinned = await update_view(session, Principal(id=OWNER), view_id, pinned=True)
    assert repinned["pinned"] is True


async def test_update_view_rejects_bad_filters_without_mutating_the_row(session):
    created = await create_view(session, Principal(id=OWNER), name="Keep me", filters={"status": "ready"})
    view_id = UUID(created["id"])
    with pytest.raises(ValidationError):
        await update_view(session, Principal(id=OWNER), view_id, filters={"status": "nope"})
    row = (await session.execute(
        select(SavedViewStore).where(SavedViewStore.id == view_id)
    )).scalar_one()
    assert row.filters == {"status": "ready"}


async def test_delete_view_removes_it(session):
    created = await create_view(session, Principal(id=OWNER), name="Gone soon", filters={})
    await delete_view(session, Principal(id=OWNER), UUID(created["id"]))
    assert await list_views(session, Principal(id=OWNER)) == []


# ── Owner isolation: a stranger gets the same 404 as a bad id ───────────

async def test_stranger_cannot_see_update_or_delete_someone_elses_view(session):
    created = await create_view(
        session, Principal(id=OWNER), name="Private view", filters={"folder": "Secret"},
    )
    view_id = UUID(created["id"])

    assert await list_views(session, Principal(id=OTHER)) == []
    with pytest.raises(ResourceNotFoundError):
        await update_view(session, Principal(id=OTHER), view_id, name="Hijacked")
    with pytest.raises(ResourceNotFoundError):
        await delete_view(session, Principal(id=OTHER), view_id)

    # Nothing leaked or changed for the real owner.
    listed = await list_views(session, Principal(id=OWNER))
    assert listed[0]["name"] == "Private view"


async def test_deleting_a_nonexistent_view_id_is_a_404_not_a_500(session):
    with pytest.raises(ResourceNotFoundError):
        await delete_view(session, Principal(id=OTHER), uuid4())
