"""Dated pad verification (#465): derived status, configurable expiry,
edit-after-verify -> needs_review with verified snapshot reference,
search filter, strict read/write rights, MCP read-only.

SQLite harness (same loose-table pattern as test_comments): the
PostgreSQL staleness trigger cannot run here, so the stale stamp is
applied the way the trigger would and the derivation/filter logic
is exercised on real rows. Trigger SQL itself is pinned by
test_migration_f465 below and the integration suite on PostgreSQL.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.pad_verification import (
    clear_verification,
    resolve_expiry,
    verification_condition,
    verification_dict,
    verification_diff,
    verification_status,
    verify_pad,
)
from database.models.pad_member_model import PadMemberStore
from database.models.pad_model import PadStore
from database.models.sharing_model import FolderMemberStore
from database.models.version_model import PadVersion

NOW = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
OWNER, EDITOR, VIEWER, STRANGER = uuid4(), uuid4(), uuid4(), uuid4()
PAD_ID, PRIVATE_ID = uuid4(), uuid4()


def facts(**over):
    base = dict(
        verified_by_name=None, verified_at=None,
        verification_expires_at=None, verified_version_id=None,
        verification_stale_at=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_status_derivation():
    assert verification_status(facts(), NOW) == "unverified"
    assert verification_dict(facts(), NOW) is None
    ok = facts(verified_at=NOW - timedelta(days=1),
               verification_expires_at=NOW + timedelta(days=89))
    assert verification_status(ok, NOW) == "verified"
    assert verification_dict(ok, NOW)["status"] == "verified"
    expired = facts(verified_at=NOW - timedelta(days=91),
                    verification_expires_at=NOW - timedelta(days=1))
    assert verification_status(expired, NOW) == "expired"
    # No expiry configured: never expires.
    forever = facts(verified_at=NOW - timedelta(days=3000))
    assert verification_status(forever, NOW) == "verified"
    # Edited after verification wins over expiry: content changed.
    stale = facts(verified_at=NOW - timedelta(days=91),
                  verification_expires_at=NOW - timedelta(days=1),
                  verification_stale_at=NOW - timedelta(hours=1))
    assert verification_status(stale, NOW) == "needs_review"
    # A stale stamp older than the (re-)verification is history.
    reverified = facts(verified_at=NOW,
                       verification_stale_at=NOW - timedelta(hours=1))
    assert verification_status(reverified, NOW) == "verified"


def test_resolve_expiry_configurable_and_bounded():
    assert resolve_expiry(now=NOW) is None
    assert resolve_expiry(expires_in_days=90, now=NOW) == NOW + timedelta(days=90)
    assert resolve_expiry(expires_at=NOW + timedelta(days=7), now=NOW) \
        == NOW + timedelta(days=7)
    with pytest.raises(ValueError):
        resolve_expiry(expires_in_days=0, now=NOW)
    with pytest.raises(ValueError):
        resolve_expiry(expires_in_days=3651, now=NOW)
    with pytest.raises(ValueError):
        resolve_expiry(expires_at=NOW - timedelta(days=1), now=NOW)
    with pytest.raises(ValueError):
        resolve_expiry(expires_in_days=30,
                       expires_at=NOW + timedelta(days=30), now=NOW)


def test_diff_bounded_text_and_structured():
    diff = verification_diff(
        {"content": "ligne 1\nligne 2 modifiée\n"},
        {"content": "ligne 1\nligne 2\n"},
    )
    assert diff["kind"] == "text" and diff["changed"] is True
    assert "-ligne 2" in diff["diff"] and "+ligne 2 modifiée" in diff["diff"]
    big = verification_diff(
        {"content": "\n".join(f"nouveau {i}" for i in range(500))},
        {"content": "\n".join(f"ancien {i}" for i in range(500))},
    )
    assert big["truncated"] is True and len(big["diff"]) <= 20_000
    structured = verification_diff(
        {"columns": [1], "title": "x"}, {"columns": [2], "title": "x"}
    )
    assert structured == {"kind": "structured", "changed": True,
                          "changed_keys": ["columns"], "truncated": False}
    same = verification_diff({"content": "a"}, {"content": "a"})
    assert same["changed"] is False


@pytest.fixture()
def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
            pad_cols = ", ".join(
                f'"{c.name}"' for c in PadStore.__table__.columns)
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({pad_cols})"))
            version_cols = ", ".join(
                f'"{c.name}"' for c in PadVersion.__table__.columns)
            await conn.execute(text(
                f"CREATE TABLE pad_ws.pad_versions ({version_cols})"))
            for model in (PadMemberStore, FolderMemberStore):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(
                        sync, checkfirst=True))
            for pad_id, name in ((PAD_ID, "Procédure"), (PRIVATE_ID, "Secret")):
                await conn.execute(text(
                    "INSERT INTO pad_ws.pads (id, owner_id, display_name,"
                    " sharing_policy, pad_type, data, created_at, updated_at)"
                    " VALUES (:id, :o, :n, 'private', 'document',"
                    " '{\"content\": \"v1\"}', :now, :now)"),
                    {"id": pad_id.hex, "o": OWNER.hex, "n": name,
                     "now": NOW.isoformat()})
            for user_id, role in ((OWNER, "owner"), (EDITOR, "editor"),
                                  (VIEWER, "viewer")):
                await conn.execute(text(
                    "INSERT INTO pad_ws.pad_members (id, pad_id, user_id, role)"
                    " VALUES (:id, :p, :u, :r)"),
                    {"id": uuid4().hex, "p": PAD_ID.hex,
                     "u": user_id.hex, "r": role})

    asyncio.run(setup())
    return maker


async def _statuses(session):
    rows = (await session.execute(select(
        PadStore.id, PadStore.verified_at,
        PadStore.verification_expires_at, PadStore.verification_stale_at,
    ))).all()
    return {row.id: verification_status(row) for row in rows}


async def test_verify_edit_reverify_clear_cycle(factory):
    async with factory() as session:
        store = await verify_pad(
            session, PAD_ID, user_id=EDITOR, user_name="Bob Editor",
            expires_at=NOW + timedelta(days=90), now=NOW)
        assert verification_status(store, NOW) == "verified"
        assert store.verified_by_name == "Bob Editor"
        assert store.verified_version_id is not None
        snapshot = (await session.execute(select(PadVersion).where(
            PadVersion.id == store.verified_version_id))).scalar_one()
        assert snapshot.snapshot_reason == "verification"
        assert snapshot.data == {"content": "v1"}

        # Content edit: the PG trigger stamps stale_at; simulate it.
        await session.execute(update(PadStore).where(PadStore.id == PAD_ID)
                              .values(data={"content": "v2"},
                                      verification_stale_at=NOW + timedelta(hours=1)))
        await session.commit()
        assert (await _statuses(session))[PAD_ID] == "needs_review"
        # Filter condition agrees with the derivation, in SQL.
        for status in ("verified", "expired", "needs_review"):
            ids = (await session.execute(select(PadStore.id).where(
                verification_condition(status, NOW + timedelta(hours=2))
            ))).scalars().all()
            assert (PAD_ID in ids) is (status == "needs_review"), status

        # Re-verify: new snapshot (content moved), stale cleared.
        store = await verify_pad(
            session, PAD_ID, user_id=OWNER, user_name="Ada Owner",
            expires_at=None, now=NOW + timedelta(days=1))
        assert verification_status(store, NOW + timedelta(days=1)) == "verified"
        assert store.verification_stale_at is None
        versions = (await session.execute(select(PadVersion).where(
            PadVersion.pad_id == PAD_ID))).scalars().all()
        assert len(versions) == 2
        # Re-verifying unchanged content reuses the snapshot.
        await verify_pad(session, PAD_ID, user_id=OWNER, user_name="Ada Owner",
                         expires_at=None, now=NOW + timedelta(days=2))
        versions = (await session.execute(select(PadVersion).where(
            PadVersion.pad_id == PAD_ID))).scalars().all()
        assert len(versions) == 2

        store = await clear_verification(session, PAD_ID)
        assert verification_status(store, NOW) == "unverified"
        assert store.verified_version_id is None


async def test_endpoint_rights_read_vs_write(factory, monkeypatch):
    """Viewer reads status, cannot verify; stranger gets nothing;
    editor verifies. Session-only route: no token surface exists."""
    from cache import RedisClient
    from dependencies import PadAccess
    from application.authorization import PadAction
    from domain.pad import Pad
    import routers.pad_router as pad_router

    monkeypatch.setattr(RedisClient, "get_instance", AsyncMock(return_value=None))
    monkeypatch.setattr(Pad, "cache", AsyncMock())
    monkeypatch.setattr(Pad, "invalidate_cache", AsyncMock())
    monkeypatch.setattr(pad_router, "schedule_pad_event", lambda *a: None)

    def user(uid, name):
        return SimpleNamespace(id=uid, name=name, username=name)

    async with factory() as session:
        read = PadAccess()
        write = PadAccess(PadAction.WRITE)
        # Viewer: read ok, write denied (403), stranger: read denied.
        pad, viewer = await read(PAD_ID, user(VIEWER, "vera"), session)
        payload = await pad_router.get_verification(PAD_ID, (pad, viewer), session)
        assert payload["status"] == "unverified"
        with pytest.raises(Exception) as denied:
            await write(PAD_ID, user(VIEWER, "vera"), session)
        assert denied.value.status_code == 403
        with pytest.raises(Exception) as denied:
            await read(PAD_ID, user(STRANGER, "dan"), session)
        assert denied.value.status_code == 403
        # Private pad of the owner: editor of the other pad gets nothing.
        with pytest.raises(Exception) as denied:
            await read(PRIVATE_ID, user(EDITOR, "bob"), session)
        assert denied.value.status_code == 403

        pad, editor = await write(PAD_ID, user(EDITOR, "Bob Editor"), session)
        payload = await pad_router.put_verification(
            PAD_ID, pad_router.VerificationRequest(expires_in_days=30),
            (pad, editor), session)
        assert payload["status"] == "verified"
        assert payload["verification"]["verified_by_name"] == "Bob Editor"
        assert payload["verification"]["expires_at"] is not None
        assert payload["diff"]["changed"] is False

        # Edit after verification -> needs_review + diff vs snapshot.
        await session.execute(update(PadStore).where(PadStore.id == PAD_ID)
                              .values(data={"content": "v2"},
                                      verification_stale_at=datetime.now(timezone.utc) + timedelta(seconds=1)))
        await session.commit()
        payload = await pad_router.get_verification(PAD_ID, (pad, viewer), session)
        assert payload["status"] == "needs_review"
        assert payload["diff"]["changed"] is True
        assert "+v2" in payload["diff"]["diff"]


def test_mcp_reads_status_but_cannot_verify():
    from routers import mcp_router

    names = [tool["name"] for tool in mcp_router._TOOLS]
    assert not any("verif" in name for name in names)
    assert mcp_router._valid_tool_arguments(
        "search_pads", {"query": "procédure", "verification": "expired"})
    assert not mcp_router._valid_tool_arguments(
        "search_pads", {"query": "procédure", "verification": "unverified"})
    assert not mcp_router._valid_tool_arguments(
        "search_pads", {"query": "procédure", "verify": True})
    row = SimpleNamespace(
        id=PAD_ID, display_name="Procédure", pad_type="document",
        folder=None, tags=[], source_url=None, updated_at=NOW,
        workspace_id=None, verified_by_name="Bob Editor",
        verified_at=NOW - timedelta(days=1),
        verification_expires_at=NOW + timedelta(days=89),
        verified_version_id=uuid4(), verification_stale_at=None)
    summary = mcp_router._pad_summary(row)
    assert summary["verification"]["status"] == "verified"
    assert summary["verification"]["verified_by_name"] == "Bob Editor"
    # The search filter is a SQL condition, not a Python post-filter.
    conditions = mcp_router._search_filters({"verification": "expired"})
    assert any("verification_expires_at" in str(c) for c in conditions)


def test_migration_f465_chain_and_frozen_trigger():
    import importlib.util
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    path = backend / "migrations/versions/f465c0ffee021_pad_verification.py"
    spec = importlib.util.spec_from_file_location("mig_f465", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "f465c0ffee021"
    assert mig.down_revision == "f98c0ffee021"
    from database.models.pad_model import _VERIFICATION_STALE_FUNCTION_SQL
    normalize = lambda sql: " ".join(sql.split())
    assert normalize(mig._FUNCTION_SQL) == normalize(
        _VERIFICATION_STALE_FUNCTION_SQL)
    source = path.read_text()
    assert "def downgrade" in source and "drop_column" in source
    assert "DROP TRIGGER IF EXISTS pads_verification_stale" in source
