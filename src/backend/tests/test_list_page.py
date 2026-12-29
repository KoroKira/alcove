from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from application.pads import PadQueryService
from dependencies import require_auth, get_session
from routers import pad_router as pads, users_router as users


@pytest.mark.parametrize("route", [pads.list_trashed_pads, pads.get_backlinks, users.list_folders])
def test_limits(route):
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: None
    app.dependency_overrides[get_session] = lambda: None
    app.get("/")(route)
    with TestClient(app) as client:
        for limit in (0, 201):
            response = client.get("/", params={"limit": limit, "pad_id": str(uuid4())})
            assert response.status_code == 422
            assert response.json()["detail"][0]["loc"] == ["query", "limit"]


async def test_folders_and_slim(monkeypatch):
    user = MagicMock(id=uuid4())
    store = SimpleNamespace(folders=[" A ", "a", *range(101)])
    obj = SimpleNamespace(_store=store, last_selected_pad=None)
    monkeypatch.setattr(users.User, "get_by_id", AsyncMock(return_value=obj))
    monkeypatch.setattr(users.User, "get_open_pads", AsyncMock(return_value=[]))
    monkeypatch.setattr(users.UserStore, "get_by_id", AsyncMock(return_value=store))
    session = SimpleNamespace(execute=AsyncMock(return_value=MagicMock()))
    args = (SimpleNamespace(cookies={}), None, user, session)
    first = await users.get_user_info(*args, slim=True)
    full = await users.get_user_info(*args)
    assert first["folders_has_more"] and len(first["folders"]) == 100
    assert not full["folders_has_more"] and full["folders_next_cursor"] is None
    last = await users.list_folders(user, session, 100, first["folders_next_cursor"])
    assert first["folders"] + last["folders"] == full["folders"]
    assert last["total"] == first["folders_total"] == full["folders_total"] == 102
    assert not last["has_more"]
    with pytest.raises(HTTPException) as exc:
        await users.list_folders(user, session, 1, "bad")
    assert exc.value.status_code == 422


async def test_trash_ties_and_scope(monkeypatch):
    user = SimpleNamespace(id=uuid4())
    workspace = uuid4()
    monkeypatch.setattr(pads, "_workspace_scope", AsyncMock(return_value=workspace))
    with create_engine("sqlite://").begin() as conn:
        conn.execution_options(schema_translate_map={pads.PadStore.__table__.schema: None})
        conn.exec_driver_sql("CREATE TABLE pads (id TEXT, owner_id TEXT, workspace_id TEXT, display_name TEXT, pad_type TEXT, deleted_at DATETIME)")
        for i in range(5):
            conn.exec_driver_sql("INSERT INTO pads VALUES (?, ?, ?, 'X', 'document', '2026-01-01 00:00:00.000000')",
                                 (UUID(int=i).hex, user.id.hex if i != 4 else uuid4().hex,
                                  workspace.hex if i != 3 else uuid4().hex))
        session = SimpleNamespace(execute=AsyncMock(side_effect=conn.execute))
        args = (user, session, workspace)
        full = await pads.list_trashed_pads(*args)
        first = await pads.list_trashed_pads(*args, 2)
        last = await pads.list_trashed_pads(*args, 2, first["next_cursor"])
        assert [UUID(row["id"]).int for row in full["pads"]] == [2, 1, 0]
        assert first["pads"] + last["pads"] == full["pads"]
        assert first["total"] == last["total"] == 3 and not last["has_more"]
        with pytest.raises(HTTPException) as exc:
            await pads.list_trashed_pads(*args, 1, "bad")
        assert exc.value.status_code == 422


@pytest.mark.parametrize("title", ["ski", "abc"])
async def test_verified_matches_across_batches(monkeypatch, title):
    stamp = datetime.now(timezone.utc)
    groups = ["ſKİ", "ſKı", "SKI"] if title == "ski" else ["ABC"] * 3
    rows = [dict(id=UUID(int=i+1), created_at=stamp, pad_type="document",
                 display_name=str(i), wikilinks=[group])
            for i, group in enumerate([groups[0], *(["other"] * 260), *groups[1:]])]

    async def candidates(self, *args, after, batch_size):
        start = after[1].int if after else 0
        return rows[start:start + batch_size] if batch_size else rows

    monkeypatch.setattr(PadQueryService, "get_readable_display_name", AsyncMock(return_value=title))
    monkeypatch.setattr(PadQueryService, "list_backlink_candidate_rows", candidates)
    args = (uuid4(), SimpleNamespace(id=uuid4()), None)
    full = await pads.get_backlinks(*args)
    first = await pads.get_backlinks(*args, 2)
    assert first["total"] is None and first["has_more"]
    last = await pads.get_backlinks(*args, 2, first["next_cursor"])
    assert first["backlinks"] + last["backlinks"] == full["backlinks"]
    assert last["total"] == full["total"] == 3 and not last["has_more"]
    with pytest.raises(HTTPException) as exc:
        await pads.get_backlinks(*args, 2, "bad")
    assert exc.value.status_code == 422
