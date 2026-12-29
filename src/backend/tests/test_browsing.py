"""Run the actual export SQL against a minimal, synthetic SQLite schema."""
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from api.v1.router import get_pad_query_service, require_v1_auth, v1_router
from application.principal import Principal
from application.browsing import MAX_TERMS, MAX_OWNED, MAX_GRANTS


def test_browsing_isolation_and_caps():
    db = create_engine("sqlite://", poolclass=StaticPool,
                       connect_args={"check_same_thread": False}).connect()
    sql = db.exec_driver_sql
    sql("ATTACH ':memory:' AS pad_ws")
    sql("CREATE TABLE pad_ws.pads (id TEXT, owner_id TEXT, display_name TEXT, "
        "preview_prefix TEXT, preview_computed INT, updated_at INT, deleted_at TEXT, is_scratch INT, "
        "workspace_id TEXT, sharing_policy TEXT)")
    sql("CREATE TABLE pad_ws.pad_members (pad_id TEXT, user_id TEXT, role TEXT, expires_at TEXT)")
    owner, viewer, stranger = uuid4(), uuid4(), uuid4()

    def pad(title, policy="private", deleted=None, updated=0):
        pid = uuid4()
        sql("INSERT INTO pad_ws.pads VALUES (?,?,?,?,1,?,?,0,NULL,?)",
            (pid.hex, owner.hex, title, "Fictionnel", updated, deleted, policy))
        return pid

    shared = pad("Banquise")
    pad("Interdit", "public")
    pad("Corbeille", deleted="2020")
    for pid, expiry in [(shared, None), (pad("Expire"), "2000-01-01")]:
        sql("INSERT INTO pad_ws.pad_members VALUES (?,?,'viewer',?)",
            (pid.hex, viewer.hex, expiry))

    async def execute(query):
        return db.execute(query).all()

    app = FastAPI()
    app.include_router(v1_router)
    app.dependency_overrides[get_pad_query_service] = lambda: SimpleNamespace(
        session=SimpleNamespace(execute=execute))
    client = TestClient(app)

    def get(uid, scope="pads:read"):
        app.dependency_overrides[require_v1_auth] = lambda: Principal(
            id=uid, auth_type="api_token", scopes=frozenset([scope]))
        return client.get("/api/v1/browsing-index")

    assert get(owner, "capture:write").status_code == 403
    assert get(stranger).json() == []
    result = get(viewer)
    assert result.headers["cache-control"] == "private, no-store"
    assert {row["id"] for row in result.json()} == {str(shared)}
    assert {row["term"] for row in get(owner).json()} == {
        "Banquise", "Interdit", "Expire", "Fictionnel"}
    for i in range(MAX_OWNED + MAX_GRANTS):
        pad(" ".join("dummy" + chr(97+i//26) + chr(97+i%26) + chr(97+j)
                     for j in range(9)), updated=i+1)
    rows = get(owner).json()
    assert len(rows) == MAX_TERMS
    assert all(row["term"].startswith("dummy") or row["term"] == "Fictionnel" for row in rows)
    db.close()
