"""Synchronized blocks (#464): one source, embedded in N host pads.

Layers, like the scratch lot: pure/SQLite tests always run (resolve
rights + tombstones, edit + version snapshot, search/RAG/export
exclusion shapes); the creation/list/usages behaviour that needs
ARRAY/JSONB binding lives in PostgreSQL integration tests.
"""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.errors import ConflictError, PermissionDeniedError
from application.sync_blocks import (
    parse_sync_block_refs,
    resolve_sync_blocks,
    sync_block_syntax,
    update_sync_block,
)
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore
from database.models.version_model import PadVersion

OWNER, EDITOR, STRANGER, WS, OTHER_WS = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
BLOCK, TRASHED_BLOCK, HOST = uuid4(), uuid4(), uuid4()
SECRET = "contenu-secret-du-bloc"


# ── Pure: syntax, search, RAG, export ────────────────────────────────

def test_parse_refs_dedupes_and_ignores_legacy_transclusion():
    content = (
        f"![[Mon Pad]]\n{sync_block_syntax(BLOCK)}\n"
        f"again {sync_block_syntax(BLOCK)} and {sync_block_syntax(HOST)}"
    )
    assert parse_sync_block_refs(content) == [BLOCK, HOST]
    assert parse_sync_block_refs("![[sync:not-a-uuid]]") == []


def test_search_and_rag_extraction_never_surface_the_source():
    from services.pad_search import match_pad
    from services.rag_indexer import extract_text_from_pad

    data = {"content": SECRET, "format": "markdown"}
    assert match_pad("sync_block", data, "Titre secret", "secret") is None
    assert extract_text_from_pad(
        SimpleNamespace(pad_type="sync_block", data=data)
    ) == ""
    # The host only carries the reference: searching the secret term
    # cannot match the host either.
    host = {"content": f"intro\n{sync_block_syntax(BLOCK)}\n", "format": "markdown"}
    assert match_pad("document", host, "Hôte", SECRET) is None


def test_export_keeps_source_for_owner_but_host_never_expands():
    from application.pad_exports import build_pad_export_files

    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    common = dict(
        folder=None, tags=[], theme=None, is_scratch=False,
        sharing_policy="private", thumbnail_url=None, source_url=None,
        created_at=now, updated_at=now, deleted_at=None,
    )
    host = SimpleNamespace(
        id=str(HOST), display_name="Hôte", pad_type="document",
        data={"content": f"avant\n{sync_block_syntax(BLOCK)}\naprès"},
        **common,
    )
    source = SimpleNamespace(
        id=str(BLOCK), display_name="Bloc", pad_type="sync_block",
        data={"content": SECRET, "format": "markdown",
              "sync_block": {"version": 1}},
        **common,
    )
    host_files = dict(build_pad_export_files([host]))
    assert all(SECRET not in str(body) for body in host_files.values())
    assert any(sync_block_syntax(BLOCK) in str(body) for body in host_files.values())
    source_files = dict(build_pad_export_files([source]))
    assert any(path.endswith(".md") and body == SECRET
               for path, body in source_files.items())


def test_schema_and_initial_data_are_typed():
    from application.pad_writes import VALID_PAD_TYPES, _initial_data
    from domain.pad_schema import enforce_pad_data

    assert "sync_block" in VALID_PAD_TYPES
    initial = _initial_data(OWNER, "sync_block", "bonjour")
    assert initial == {
        "content": "bonjour", "format": "markdown",
        "sync_block": {"version": 1},
    }
    enforce_pad_data("sync_block", initial, source="test")


# ── SQLite harness: resolve rights, tombstones, edit + history ──────

@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            cols = ", ".join(f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({cols})"))
            for model in (PadMemberStore, FolderMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True))
            vcols = ", ".join(f'"{c.name}"' for c in PadVersion.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pad_versions ({vcols})"))
            data = json.dumps({
                "content": SECRET, "format": "markdown",
                "sync_block": {"version": 1},
            })
            for block_id, deleted in ((BLOCK, None), (TRASHED_BLOCK, "2026-12-28 11:00:00+00:00")):
                await conn.execute(text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name, data,"
                    " sharing_policy, pad_type, workspace_id, deleted_at,"
                    " created_at, updated_at) VALUES (:i,:o,'Bloc partagé',:d,"
                    " 'private','sync_block',:w,:del,"
                    " '2026-12-28 10:00:00+00:00','2026-12-28 10:00:00+00:00')"),
                    {"i": block_id.hex, "o": OWNER.hex, "d": data,
                     "w": WS.hex, "del": deleted})
                await conn.execute(text(
                    "INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role)"
                    " VALUES (:i,:p,:u,'owner')"),
                    {"i": uuid4().hex, "p": block_id.hex, "u": OWNER.hex})
            await conn.execute(text(
                "INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role)"
                " VALUES (:i,:p,:u,'editor')"),
                {"i": uuid4().hex, "p": BLOCK.hex, "u": EDITOR.hex})

    asyncio.run(setup())
    return factory


def _run(factory, coro_fn):
    async def go():
        async with factory() as session:
            return await coro_fn(session)
    return asyncio.run(go())


def test_resolve_respects_source_rights_and_tombstones(env):
    owner = _run(env, lambda s: resolve_sync_blocks(
        s, OWNER, [BLOCK, TRASHED_BLOCK, uuid4()]))
    assert owner[0]["status"] == "ok"
    assert owner[0]["content"] == SECRET and owner[0]["can_write"] is True
    # Trashed: explicit tombstone for a former reader, no title/content.
    assert owner[1] == {"id": str(TRASHED_BLOCK), "status": "deleted"}
    assert owner[2]["status"] == "unavailable"

    editor = _run(env, lambda s: resolve_sync_blocks(s, EDITOR, [BLOCK]))
    assert editor[0]["status"] == "ok" and editor[0]["can_write"] is True

    # Stranger: forbidden, trashed and missing are indistinguishable —
    # no title, no content, no existence leak.
    stranger = _run(env, lambda s: resolve_sync_blocks(
        s, STRANGER, [BLOCK, TRASHED_BLOCK, uuid4()]))
    assert [r["status"] for r in stranger] == ["unavailable"] * 3
    assert all(set(r) == {"id", "status"} for r in stranger)

    # Workspace scope narrows even the owner (#62 strict).
    scoped = _run(env, lambda s: resolve_sync_blocks(
        s, OWNER, [BLOCK], workspace_id=OTHER_WS))
    assert scoped[0]["status"] == "unavailable"
    in_scope = _run(env, lambda s: resolve_sync_blocks(
        s, OWNER, [BLOCK], workspace_id=WS))
    assert in_scope[0]["status"] == "ok"


def test_update_propagates_and_snapshots_previous_version(env):
    with pytest.raises(PermissionDeniedError):
        _run(env, lambda s: update_sync_block(s, STRANGER, BLOCK, content="pirate"))

    updated = _run(env, lambda s: update_sync_block(
        s, EDITOR, BLOCK, title="Bloc renommé", content="nouveau contenu"))
    assert updated["title"] == "Bloc renommé"
    assert updated["content"] == "nouveau contenu"

    # Every host resolves the same new text (propagation at display).
    resolved = _run(env, lambda s: resolve_sync_blocks(s, OWNER, [BLOCK, BLOCK]))
    assert [r["content"] for r in resolved] == ["nouveau contenu"] * 2

    async def versions(session):
        rows = (await session.execute(select(PadVersion))).scalars().all()
        return [(r.pad_type, r.snapshot_reason, r.data) for r in rows]

    history = _run(env, versions)
    assert len(history) == 1
    pad_type, reason, data = history[0]
    assert (pad_type, reason) == ("sync_block", "sync-block")
    assert data["content"] == SECRET

    # Stale optimistic-concurrency token: conflict, no silent overwrite.
    stale = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
    with pytest.raises(ConflictError):
        _run(env, lambda s: update_sync_block(
            s, OWNER, BLOCK, content="écrasement",
            expected_updated_at=stale))

    # A block cannot embed itself.
    with pytest.raises(Exception):
        _run(env, lambda s: update_sync_block(
            s, OWNER, BLOCK, content=sync_block_syntax(BLOCK)))


# ── PostgreSQL integration: create / list / usages / exclusions ──────

async def _make_user(session):
    from database.models import UserStore

    user_id = uuid4()
    session.add(UserStore(
        id=user_id, username=f"sync-{user_id}", email=f"{user_id}@example.test",
    ))
    await session.commit()
    return user_id


@pytest.mark.integration
async def test_create_list_usages_and_library_exclusions(integration_session):
    from application.pads import PadQueryService
    from application.sync_blocks import (
        create_sync_block,
        get_sync_block_detail,
        list_sync_blocks,
    )
    from database.models import PadStore as Store
    from database.models import PadMemberStore as Member

    owner = await _make_user(integration_session)
    stranger = await _make_user(integration_session)
    block = await create_sync_block(
        integration_session, owner, title="Signature", content=SECRET)
    block_id = UUID(block["id"])
    assert block["content"] == SECRET

    # Two host documents embed the same source.
    for title in ("Hôte A", "Hôte B"):
        host = Store(
            id=uuid4(), owner_id=owner, display_name=title,
            data={"content": f"intro\n{sync_block_syntax(block_id)}\n",
                  "format": "markdown"},
            sharing_policy="private", whitelist=[], pad_type="document",
            tags=[], workspace_id=UUID(block["workspace_id"]),
        )
        integration_session.add(host)
        await integration_session.flush()
        integration_session.add(Member(
            id=uuid4(), pad_id=host.id, user_id=owner, role="owner"))
    await integration_session.commit()

    listed = await list_sync_blocks(integration_session, owner)
    assert [b["id"] for b in listed] == [block["id"]]
    assert "content" not in listed[0]
    assert await list_sync_blocks(integration_session, stranger) == []

    detail = await get_sync_block_detail(integration_session, owner, block_id)
    assert detail["usage_count"] == 2
    assert {u["title"] for u in detail["usages"]} == {"Hôte A", "Hôte B"}

    service = PadQueryService(integration_session)
    # Library index, graph and search never surface the source.
    page = await service.list_pads_page(owner)
    assert block["id"] not in {item["id"] for item in page["items"]}
    graph_rows = await service.list_accessible_graph_rows(owner)
    assert block_id not in {row["id"] for row in graph_rows}
    assert await service.search(owner, SECRET) == []
    assert await service.search(owner, "Signature") == []
