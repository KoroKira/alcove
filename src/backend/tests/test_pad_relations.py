import asyncio
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from database.database import get_session
from database.models import PadRelation
from routers.pad_relations import MAX_LINKS
from test_graph_pins import BOB, PAD_ALICE, PAD_BOB_PRIVATE, PAD_ELSEWHERE, PAD_SHARED, env

URL = f"/api/pad/{PAD_ALICE}/relations"


@pytest.fixture
def board(env):
    client, current = env
    client.raise_server_exceptions = True

    async def setup():
        async for db in client.app.dependency_overrides[get_session]():
            conn = await db.connection()
            await conn.run_sync(PadRelation.__table__.create)
            cards = [{"id": str(i), "title": f"Task {i}"} for i in range(20)]
            await db.execute(text(
                "UPDATE pad_ws.pads SET data=:data, pad_type='kanban', whitelist=NULL WHERE id=:id"
            ), dict(id=PAD_ALICE.hex, data=json.dumps({"columns": [{"cards": cards}]})))
            await db.execute(text("UPDATE pad_ws.pads SET whitelist=NULL"))
            await db.execute(text("UPDATE pad_ws.pad_members SET role='editor'"))
            await db.commit()
    asyncio.run(setup())
    return client, current


def link(client, a, b, kind="blocked_by", target=PAD_ALICE):
    return client.post(URL, json=dict(source_card=a, target=str(target), target_card=b, kind=kind))


def test_roundtrip(board):
    client, _ = board
    created = link(client, "1", "2")
    assert created.status_code == 201, created.text
    rows = client.get(URL).json()
    assert [(r["kind"], r["title"]) for r in rows] == [("blocked_by", "Task 2"), ("blocks", "Task 1")]
    assert link(client, "1", "2").status_code == 409
    assert link(client, "2", "3").status_code == 201
    assert link(client, "3", "1").status_code == 409
    assert link(client, "1", "1").status_code == 409
    assert link(client, "3", "1", "related").status_code == 201
    assert link(client, "1", "3", "related").status_code == 409
    assert client.delete(URL + "/" + created.json()["id"]).status_code == 204
    assert all(r["id"] != created.json()["id"] for r in client.get(URL).json())


def test_rights(board):
    client, current = board
    for target in [PAD_BOB_PRIVATE, PAD_ELSEWHERE, uuid4()]:
        assert link(client, "1", "", target=target).status_code == 404
    assert link(client, "1", "unknown").status_code == 404
    created = link(client, "1", "", target=PAD_SHARED)
    assert created.status_code == 201, created.text
    current["user"] = BOB
    assert client.get(URL).status_code == 404
    shared = f"/api/pad/{PAD_SHARED}/relations"
    assert client.get(shared).json() == []
    assert client.delete(shared + "/" + created.json()["id"]).status_code == 404
    assert link(client, "1", "2").status_code == 404


def test_cap_includes_incoming(board):
    client, _ = board
    for i in range(MAX_LINKS):
        assert link(client, str(i), "19").status_code == 201
    assert link(client, "19", "18", "related").status_code == 409
