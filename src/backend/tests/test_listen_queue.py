"""Exercise the actual ownership predicate on a tiny in-memory library."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from routers.pad_router import ListenRequest, listen_sources


def test_limits():
    with pytest.raises(ValidationError):
        ListenRequest(ids=[uuid4()] * 52)
    with pytest.raises(ValidationError):
        ListenRequest(ids=[uuid4()] * 2, source="document")


@pytest.mark.asyncio
async def test_owner_only_and_indistinguishable_missing_deleted_stranger():
    owner, stranger = (SimpleNamespace(id=uuid4()) for _ in range(2))
    pad, absent = uuid4(), uuid4()
    with create_engine("sqlite://").connect() as db:
        sql = db.exec_driver_sql
        sql("ATTACH ':memory:' AS pad_ws")
        sql("CREATE TABLE pad_ws.pads (id, owner_id, deleted_at, pad_type, display_name, data)")
        sql("CREATE TABLE pad_ws.pad_cited_summaries (pad_id, version, short)")
        sql("INSERT INTO pad_ws.pads VALUES (?, ?, NULL, 'document', 'Secret', ?)",
            (pad.hex, owner.id.hex, json.dumps({"content": "x" * 50_002})))
        sql("INSERT INTO pad_ws.pad_cited_summaries VALUES (?, 1, ?)",
            (pad.hex, json.dumps([{"text": "Brief"}])))
        db.connection.create_function("jsonb_array_length", 1, lambda value: len(json.loads(value)))

        async def execute(query):
            return db.execute(query)

        async def read(user, key, source):
            return await listen_sources(ListenRequest(ids=[key], source=source),
                                        user, SimpleNamespace(execute=execute))

        for source in (None, "document", "summary"):
            assert await read(stranger, pad, source) == await read(stranger, absent, source) == {}
        assert (await read(owner, pad, None))[str(pad)] == {"title": "Secret", "summary": True}
        assert (await read(owner, pad, "summary"))[str(pad)]["text"] == "Brief"
        assert (await read(owner, pad, "document"))[str(pad)] == {"text": "x" * 50_000, "truncated": True}
        sql("UPDATE pad_ws.pads SET deleted_at = 1")
        assert await read(owner, pad, "document") == {}
