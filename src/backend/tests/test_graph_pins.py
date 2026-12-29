"""Graph pins (#343 tranche 2): own positions only, bounded, scoped.

A pin is the place a user gave a pad by dragging it on the graph. It
must come back for that user (reload, another device), never leak to
another user, never be storable for a pad the caller cannot read in
that scope, and stay bounded (batch, per-scope cap, finite coords).
"""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from database.database import get_session
from database.models.graph_pin_model import GraphPinStore
from database.models.pad_member_model import PadMemberStore
from database.models.sharing_model import FolderMemberStore
from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
from dependencies import require_auth
from routers.pad_router import pad_router

ALICE, BOB = uuid4(), uuid4()
WS, WS_OTHER = uuid4(), uuid4()
PAD_ALICE, PAD_BOB_PRIVATE, PAD_SHARED, PAD_TRASHED, PAD_ELSEWHERE = (
    uuid4() for _ in range(5)
)
NOW = datetime.now(timezone.utc).isoformat()

USER_COLS = (
    "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
    "username VARCHAR, email VARCHAR, email_verified BOOLEAN, name VARCHAR, "
    "given_name VARCHAR, family_name VARCHAR, roles JSON, folders JSON, "
    "open_pads JSON, last_selected_pad CHAR(32), active_workspace_id CHAR(32)"
)
PAD_COLS = (
    "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
    "owner_id CHAR(32), display_name VARCHAR, data JSON, sharing_policy VARCHAR, "
    "whitelist JSON, theme VARCHAR, is_scratch BOOLEAN, pad_type VARCHAR, "
    "tags JSON, folder VARCHAR, thumbnail_url TEXT, source_url TEXT, "
    "source_type VARCHAR, source_author VARCHAR, source_transform VARCHAR, "
    "ingested_at DATETIME, created_via VARCHAR(20), preview_prefix TEXT, "
    "preview_image_md TEXT, preview_image_html TEXT, preview_computed BOOLEAN, "
    "wikilinks TEXT, wikilinks_computed BOOLEAN, content_terms TEXT, "
    "content_terms_computed BOOLEAN, deleted_at DATETIME, workspace_id CHAR(32), verified_by_id CHAR(32), verified_by_name VARCHAR, verified_at DATETIME, verification_expires_at DATETIME, verified_version_id CHAR(32), verification_stale_at DATETIME, inbox_captured BOOLEAN, inbox_triaged_at DATETIME, inbox_proposal_id CHAR(32)"
)


async def _insert(conn, table, **values):
    cols = ", ".join(values)
    binds = ", ".join(f":{c}" for c in values)
    await conn.execute(
        text(f"INSERT INTO pad_ws.{table} ({cols}) VALUES ({binds})"), values)


@pytest.fixture()
def env():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(f"CREATE TABLE pad_ws.users ({USER_COLS})"))
            await conn.execute(text(f"CREATE TABLE pad_ws.pads ({PAD_COLS})"))
            for model in (WorkspaceStore, WorkspaceMemberStore, PadMemberStore,
                          FolderMemberStore, GraphPinStore):
                cols = ", ".join(f'"{c.name}"' for c in model.__table__.columns)
                await conn.execute(text(
                    f"CREATE TABLE pad_ws.{model.__tablename__} ({cols})"))
            for uid, name in [(ALICE, "alice"), (BOB, "bob")]:
                await _insert(
                    conn, "users", id=uid.hex, username=name,
                    email=f"{name}@example.test", email_verified=1, name=name,
                    roles="[]", folders="[]", open_pads="[]",
                    created_at=NOW, updated_at=NOW)
            for ws, owner in [(WS, ALICE), (WS_OTHER, BOB)]:
                await _insert(conn, "workspaces", id=ws.hex, name="Team",
                              description=None, owner_id=owner.hex,
                              is_default=0, created_at=NOW, updated_at=NOW)
                await _insert(conn, "workspace_members", id=uuid4().hex,
                              workspace_id=ws.hex, user_id=owner.hex,
                              role="owner", created_at=NOW, updated_at=NOW)
            pads = [
                (PAD_ALICE, ALICE, "Alice note", "private", WS, None),
                (PAD_BOB_PRIVATE, BOB, "Bob secret", "private", WS_OTHER, None),
                (PAD_SHARED, BOB, "Shared with Alice", "whitelist", WS, None),
                (PAD_TRASHED, ALICE, "Trashed", "private", WS, NOW),
                (PAD_ELSEWHERE, ALICE, "Other scope", "private", WS_OTHER, None),
            ]
            for pid, owner, title, policy, ws, deleted in pads:
                await _insert(
                    conn, "pads", id=pid.hex, owner_id=owner.hex,
                    display_name=title, data="{}", sharing_policy=policy,
                    whitelist="[]", pad_type="document",
                    tags='["cuisine"]' if pid == PAD_ALICE else "[]",
                    content_terms='["fromage"]' if pid == PAD_SHARED else None,
                    folder=None, workspace_id=ws.hex, deleted_at=deleted,
                    created_at=NOW, updated_at=NOW)
            await _insert(conn, "pad_members", id=uuid4().hex,
                          pad_id=PAD_SHARED.hex, user_id=ALICE.hex,
                          role="viewer", expires_at=None,
                          created_at=NOW, updated_at=NOW)

    asyncio.run(setup())
    current = {"user": ALICE}

    async def session_dep():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(pad_router, prefix="/api/pad")
    app.dependency_overrides[require_auth] = (
        lambda: SimpleNamespace(id=current["user"]))
    app.dependency_overrides[get_session] = session_dep
    client = TestClient(app, raise_server_exceptions=False)
    return client, current


def _put(client, pins, **params):
    return client.put("/api/pad/graph/pins", params=params, json={"pins": pins})


def test_pin_roundtrip_and_other_user_sees_nothing(env):
    client, current = env
    resp = _put(client, [{"pad_id": str(PAD_ALICE), "x": 123.5, "y": -45.25}])
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"stored": 1}
    # Same user, fresh request (another device): same place back.
    resp = client.get("/api/pad/graph/pins")
    assert resp.json() == {"pins": [
        {"pad_id": str(PAD_ALICE), "x": 123.5, "y": -45.25}]}
    # Moving the same pad updates in place, no duplicate row.
    _put(client, [{"pad_id": str(PAD_ALICE), "x": 10.0, "y": 20.0}])
    assert client.get("/api/pad/graph/pins").json()["pins"] == [
        {"pad_id": str(PAD_ALICE), "x": 10.0, "y": 20.0}]
    # Bob never sees Alice's pins.
    current["user"] = BOB
    assert client.get("/api/pad/graph/pins").json() == {"pins": []}


def test_unreadable_trashed_and_unknown_pads_dropped_silently(env):
    client, _ = env
    resp = _put(client, [
        {"pad_id": str(PAD_BOB_PRIVATE), "x": 1.0, "y": 2.0},
        {"pad_id": str(PAD_TRASHED), "x": 1.0, "y": 2.0},
        {"pad_id": str(uuid4()), "x": 1.0, "y": 2.0},
        {"pad_id": str(PAD_SHARED), "x": 3.0, "y": 4.0},
    ])
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"stored": 1}  # only the shared pad
    pins = client.get("/api/pad/graph/pins").json()["pins"]
    assert [p["pad_id"] for p in pins] == [str(PAD_SHARED)]


def test_workspace_scope_is_separate_and_membership_checked(env):
    client, _ = env
    # Pin inside workspace WS: visible there, not in the "all" graph.
    resp = _put(client, [{"pad_id": str(PAD_ALICE), "x": 7.0, "y": 8.0}],
                workspace_id=str(WS))
    assert resp.json() == {"stored": 1}
    assert client.get("/api/pad/graph/pins").json() == {"pins": []}
    scoped = client.get("/api/pad/graph/pins",
                        params={"workspace_id": str(WS)}).json()
    assert scoped["pins"][0]["x"] == 7.0
    # A pad living in another workspace cannot be pinned in this scope.
    resp = _put(client, [{"pad_id": str(PAD_ELSEWHERE), "x": 1.0, "y": 1.0}],
                workspace_id=str(WS))
    assert resp.json() == {"stored": 0}
    # Non-member scope: indistinguishable 404, like the graph itself.
    assert client.get("/api/pad/graph/pins",
                      params={"workspace_id": str(WS_OTHER)}
                      ).status_code == 404
    assert _put(client, [{"pad_id": str(PAD_ALICE), "x": 1.0, "y": 1.0}],
                workspace_id=str(WS_OTHER)).status_code == 404


def test_coordinate_and_batch_bounds(env):
    client, _ = env
    for bad in (float("inf"), float("-inf"), 1_000_001.0, -1_000_001.0):
        resp = client.put(
            "/api/pad/graph/pins",
            content='{"pins": [{"pad_id": "%s", "x": %s, "y": 0}]}'
                    % (PAD_ALICE, repr(bad).replace("inf", "Infinity")),
            headers={"content-type": "application/json"})
        assert resp.status_code == 422, (bad, resp.text)
    too_many = [{"pad_id": str(uuid4()), "x": 0.0, "y": 0.0}
                for _ in range(501)]
    assert _put(client, too_many).status_code == 422
    # Boundary values are accepted.
    resp = _put(client, [{"pad_id": str(PAD_ALICE),
                          "x": 1_000_000.0, "y": -1_000_000.0}])
    assert resp.json() == {"stored": 1}


def test_per_scope_cap(env, monkeypatch):
    client, _ = env
    import database.models.graph_pin_model as model

    monkeypatch.setattr(model, "GRAPH_PIN_MAX_PER_SCOPE", 1)
    # The router imports the constant at call time from the model module.
    assert _put(client, [{"pad_id": str(PAD_ALICE), "x": 1.0, "y": 1.0}]
                ).json() == {"stored": 1}
    resp = _put(client, [{"pad_id": str(PAD_SHARED), "x": 2.0, "y": 2.0}])
    assert resp.status_code == 413, resp.text
    # Updating the existing pin still works at the cap.
    assert _put(client, [{"pad_id": str(PAD_ALICE), "x": 9.0, "y": 9.0}]
                ).json() == {"stored": 1}


def test_unpin_and_reset_only_touch_own_pins(env):
    client, current = env
    _put(client, [{"pad_id": str(PAD_ALICE), "x": 1.0, "y": 1.0},
                  {"pad_id": str(PAD_SHARED), "x": 2.0, "y": 2.0}])
    current["user"] = BOB
    _put(client, [{"pad_id": str(PAD_SHARED), "x": 5.0, "y": 5.0}])
    # Bob unpinning/resetting never touches Alice's rows.
    assert client.delete(
        f"/api/pad/graph/pins/{PAD_SHARED}").json() == {"removed": 1}
    assert client.delete("/api/pad/graph/pins").json() == {"removed": 0}
    current["user"] = ALICE
    assert len(client.get("/api/pad/graph/pins").json()["pins"]) == 2
    assert client.delete(
        f"/api/pad/graph/pins/{PAD_ALICE}").json() == {"removed": 1}
    # Idempotent.
    assert client.delete(
        f"/api/pad/graph/pins/{PAD_ALICE}").json() == {"removed": 0}
    assert client.delete("/api/pad/graph/pins").json() == {"removed": 1}
    assert client.get("/api/pad/graph/pins").json() == {"pins": []}


def test_drill_pins_are_a_separate_map(env):
    """Positions chosen inside a theme view persist there only (#343)."""
    client, current = env
    drill = {"theme": "tag:cuisine"}
    resp = _put(client, [{"pad_id": str(PAD_ALICE), "x": 321.0, "y": -12.5}],
                **drill)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"stored": 1}
    # Same user, fresh request (another device): same place back.
    assert client.get("/api/pad/graph/pins", params=drill).json() == {
        "pins": [{"pad_id": str(PAD_ALICE), "x": 321.0, "y": -12.5}]}
    # The whole-library map and another theme stay untouched.
    assert client.get("/api/pad/graph/pins").json() == {"pins": []}
    assert client.get("/api/pad/graph/pins",
                      params={"theme": "term:cuisine"}).json() == {"pins": []}
    # Bob never sees Alice's drill pins.
    current["user"] = BOB
    assert client.get("/api/pad/graph/pins", params=drill).json() == {"pins": []}
    current["user"] = ALICE
    # Workspace scope + theme is yet another map.
    assert client.get("/api/pad/graph/pins",
                      params={**drill, "workspace_id": str(WS)}
                      ).json() == {"pins": []}
    # Term drill on a pad carrying the term (shared with Alice).
    resp = _put(client, [{"pad_id": str(PAD_SHARED), "x": 4.0, "y": 5.0}],
                theme="term:fromage")
    assert resp.json() == {"stored": 1}
    assert client.get("/api/pad/graph/pins",
                      params={"theme": "term:fromage"}).json()["pins"] == [
        {"pad_id": str(PAD_SHARED), "x": 4.0, "y": 5.0}]


def test_drill_pin_requires_readable_pad_carrying_the_theme(env):
    client, _ = env
    # Readable but does not carry the theme: dropped silently.
    resp = _put(client, [{"pad_id": str(PAD_SHARED), "x": 1.0, "y": 1.0}],
                theme="tag:cuisine")
    assert resp.json() == {"stored": 0}
    # Carries nothing readable / unknown theme / trashed: same silence,
    # existence and vocabulary never leak.
    resp = _put(client, [
        {"pad_id": str(PAD_BOB_PRIVATE), "x": 1.0, "y": 1.0},
        {"pad_id": str(PAD_TRASHED), "x": 1.0, "y": 1.0},
        {"pad_id": str(PAD_ALICE), "x": 2.0, "y": 2.0},
    ], theme="tag:inexistant")
    assert resp.json() == {"stored": 0}
    assert client.get("/api/pad/graph/pins",
                      params={"theme": "tag:inexistant"}
                      ).json() == {"pins": []}
    # Malformed theme is a plain 422, like the graph itself.
    for bad in ("cuisine", "tag:", "bogus:cuisine", "tag:" + "x" * 81):
        assert client.get("/api/pad/graph/pins",
                          params={"theme": bad}).status_code == 422
        assert _put(client, [{"pad_id": str(PAD_ALICE), "x": 0.0, "y": 0.0}],
                    theme=bad).status_code == 422


def test_drill_unpin_and_reset_only_touch_the_drill(env):
    client, _ = env
    drill = {"theme": "tag:cuisine"}
    _put(client, [{"pad_id": str(PAD_ALICE), "x": 1.0, "y": 1.0}])
    _put(client, [{"pad_id": str(PAD_ALICE), "x": 9.0, "y": 9.0}], **drill)
    # Unpin in the drill leaves the main pin alone, and vice versa.
    assert client.delete(f"/api/pad/graph/pins/{PAD_ALICE}",
                         params=drill).json() == {"removed": 1}
    assert len(client.get("/api/pad/graph/pins").json()["pins"]) == 1
    _put(client, [{"pad_id": str(PAD_ALICE), "x": 9.0, "y": 9.0}], **drill)
    assert client.delete("/api/pad/graph/pins",
                         params=drill).json() == {"removed": 1}
    assert client.get("/api/pad/graph/pins",
                      params=drill).json() == {"pins": []}
    assert len(client.get("/api/pad/graph/pins").json()["pins"]) == 1


def test_migration_f96c_widens_scope_key_and_rolls_back():
    """f96c widens graph_pins.scope_key; rollback drops drill rows only."""
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text as sa_text

    path = (Path(__file__).resolve().parents[1] / "migrations" / "versions"
            / "f96c0ffee019_graph_drill_pins.py")
    spec = importlib.util.spec_from_file_location("mig_f96c", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "f96c0ffee019"
    assert mig.down_revision == "f95c0ffee018"

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(sa_text(
            "CREATE TABLE pad_ws.graph_pins (user_id CHAR(32), "
            "scope_key VARCHAR(36), pad_id CHAR(32), x FLOAT, y FLOAT, "
            "created_at DATETIME, updated_at DATETIME, "
            "PRIMARY KEY (user_id, scope_key, pad_id))"))
        conn.execute(sa_text(
            "INSERT INTO pad_ws.graph_pins VALUES "
            "('u', 'all', 'p', 1.0, 2.0, NULL, NULL)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent replay
            cols = {c["name"]: c for c in
                    inspect(conn).get_columns("graph_pins", schema="pad_ws")}
            assert cols["scope_key"]["type"].length == 160
            conn.execute(sa_text(
                "INSERT INTO pad_ws.graph_pins VALUES "
                "('u', 'all|tag:cuisine', 'p', 3.0, 4.0, NULL, NULL)"))
            mig.downgrade()
            mig.downgrade()  # idempotent
            cols = {c["name"]: c for c in
                    inspect(conn).get_columns("graph_pins", schema="pad_ws")}
            assert cols["scope_key"]["type"].length == 36
            rows = conn.execute(sa_text(
                "SELECT scope_key FROM pad_ws.graph_pins")).all()
            assert rows == [("all",)]  # main pin survives rollback


def test_migration_upgrade_downgrade_roundtrip():
    """f93c creates graph_pins on a bare schema and drops it cleanly."""
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text as sa_text

    path = (Path(__file__).resolve().parents[1] / "migrations" / "versions"
            / "f93c0ffee016_graph_pins.py")
    spec = importlib.util.spec_from_file_location("mig_f93c", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "f93c0ffee016"
    assert mig.down_revision == "f92c0ffee015"

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa_text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(sa_text(
            "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
        conn.execute(sa_text(
            "CREATE TABLE pad_ws.pads (id CHAR(32) PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent replay (legacy bootstrap walk)
            tables = inspect(conn).get_table_names(schema="pad_ws")
            assert "graph_pins" in tables
            cols = {c["name"] for c in
                    inspect(conn).get_columns("graph_pins", schema="pad_ws")}
            assert cols == {"user_id", "scope_key", "pad_id", "x", "y",
                            "created_at", "updated_at"}
            mig.downgrade()
            assert "graph_pins" not in inspect(conn).get_table_names(
                schema="pad_ws")
            mig.downgrade()  # idempotent
