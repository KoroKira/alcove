from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from routers import consolidation as c
from test_pad_history_archive import _pad, _user


def test_window_scope_and_threshold():
    owner = uuid4()
    sql = str(c.recent(owner).compile(dialect=postgresql.dialect(),
                                       compile_kwargs={"literal_binds": True}))
    assert "LIMIT 24" in sql and str(owner) in sql and "pads.data" not in sql.split("FROM", 1)[0]
    a, b = [SimpleNamespace(id=uuid4(), display_name=name, workspace_id=None)
            for name in ("alpha", "beta")]
    assert not list(c.rank([a, b], {a.id: [1, 0], b.id: [.91, .42]}))
    assert list(c.rank([a, b], {a.id: [1, 0], b.id: [.93, .36]}))
    b.workspace_id = uuid4()
    assert not list(c.rank([a, b], {a.id: [1], b.id: [1]}))
    assert c.pair_key(owner, a.id, b.id) == c.pair_key(owner, b.id, a.id)
    assert c.conflict("Prix: 5", "Prix: 6")
    assert not c.conflict("Prix: 5", "Prix: 5.0")
    assert not c.conflict("Prix: 5", "Taxe: 6")
    with pytest.raises(ValidationError):
        c.Review(a=a.id, b=b.id, action="merge", confirm="true")


async def test_stranger_no_preview_or_write():
    session = AsyncMock()
    session.scalars.return_value = Mock(all=lambda: [])
    user = SimpleNamespace(id=uuid4())
    with pytest.raises(HTTPException) as exc:
        await c.review(c.Review(a=uuid4(), b=uuid4(), action="merge"), user, session)
    assert exc.value.status_code == 404
    assert user.id in session.scalars.call_args.args[0].compile().params.values()
    session.commit.assert_not_called()


@pytest.mark.integration
async def test_merge_and_reopen(integration_session, monkeypatch):
    s = integration_session
    monkeypatch.setattr(c.PadWriteService, "_reindex", staticmethod(lambda _: None))
    monkeypatch.setattr(c.PadWriteService, "_invalidate_cache", AsyncMock())
    user = SimpleNamespace(id=await _user(s, "owner"))
    stranger = SimpleNamespace(id=await _user(s, "other"))
    a, b = [await _pad(s, user.id, "Dummy", value) for value in ("x: 1", "x: 2")]
    req = c.Review(a=a.id, b=b.id, action="merge")
    assert not (await c.queue(0, 0, stranger, s))["items"]
    with pytest.raises(HTTPException) as exc:
        await c.review(req, stranger, s)
    assert exc.value.status_code == 404
    preview = await c.review(req, user, s)
    assert preview["conflict"] and not b.deleted_at
    req.confirm = True
    with pytest.raises(HTTPException) as exc:
        await c.review(req, user, s)
    assert exc.value.status_code == 409
    req.revision = preview["revision"]
    await c.review(req, user, s)
    assert b.deleted_at and a.data["content"] == "x: 1\n\nx: 2"
    assert not (await c.queue(0, 0, stranger, s))["journal"]
    event = (await c.queue(0, 0, user, s))["journal"][0]
    s.expire_all()
    undo = c.Review(a=req.a, b=req.b, event=event["id"], action="reopen")
    undo.revision = (await c.review(undo, user, s))["revision"]
    undo.confirm = True
    await c.review(undo, user, s)
    assert not b.deleted_at and a.data["content"] == "x: 1"
    assert (await c.queue(0, 0, user, s))["items"]


@pytest.mark.parametrize("action", ["merge", "archive", "keep", "ignore"])
async def test_dummy_decision_and_undo(action, monkeypatch):
    user = SimpleNamespace(id=uuid4())

    def note(value):
        return SimpleNamespace(id=uuid4(), updated_at=c.datetime.now(c.timezone.utc),
                               deleted_at=None, workspace_id=None, display_name="Test",
                               sharing_policy="private", is_scratch=False, pad_type="document",
                               data={"content": value})

    a, b = note("x: 1"), note("x: 2")
    session = AsyncMock()
    session.scalars.return_value = Mock(all=lambda: [b, a])
    session.scalar.return_value = None
    snapshots = {}
    log = []

    async def snapshot(self, principal, pad, reason):
        version = SimpleNamespace(id=uuid4(), data=pad.data)
        snapshots[version.id] = version
        return version

    async def audit(session, principal, **kw):
        event = SimpleNamespace(id=uuid4(), action=kw["action"], event_metadata=kw["metadata"])
        log.append(event)
        return event

    monkeypatch.setattr(c.PadWriteService, "_snapshot_previous", snapshot)
    monkeypatch.setattr(c.PadWriteService, "_invalidate_cache", AsyncMock())
    monkeypatch.setattr(c.PadWriteService, "_reindex", staticmethod(lambda _: None))
    monkeypatch.setattr(c, "record_audit", audit)
    req = c.Review(a=a.id, b=b.id, action=action)
    req.revision = (await c.review(req, user, session))["revision"]
    assert not snapshots and not log
    req.confirm = True
    b.data["content"] = "changed"
    with pytest.raises(HTTPException) as exc:
        await c.review(req, user, session)
    assert exc.value.status_code == 409 and not snapshots
    b.data["content"] = "x: 2"
    await c.review(req, user, session)
    assert len(snapshots) == {"merge": 2, "archive": 1}.get(action, 0)
    assert bool(b.deleted_at) == (action in ("archive", "merge"))
    assert a.data["content"] == ("x: 1\n\nx: 2" if action == "merge" else "x: 1")
    event = log[0]
    undo = c.Review(a=a.id, b=b.id, action="reopen", event=event.id)
    reads = [event]
    if action == "merge":
        reads.append(snapshots[c.UUID(event.event_metadata["snapshot"])])
    session.scalar.side_effect = reads * 2
    undo.revision = (await c.review(undo, user, session))["revision"]
    undo.confirm = True
    await c.review(undo, user, session)
    assert a.data["content"] == "x: 1" and b.deleted_at is None
    assert [e.action for e in log] == [action, "reopen"]
