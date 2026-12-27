"""Real ORM saves after a second session commits a purge or trash (#446)."""
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import ARRAY, JSON, delete, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database.models.pad_model import PadNoLongerActive, PadStore
from domain.pad import Pad
from routers.pad_save import save_active_pad


@pytest.mark.parametrize("origin", ["redis", "orm", "memory"])
@pytest.mark.parametrize("action", ["purge", "trash", "active"])
def test_save_race(tmp_path, origin, action):
    async def scenario():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path}/pads.db",
            execution_options={"schema_translate_map": {"pad_ws": None}},
        )
        # SQLite has no native arrays. Keep the adaptation local to this engine.
        dialect = engine.sync_engine.dialect
        dialect.colspecs = {**dialect.colspecs, ARRAY: JSON}
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        pid, workspace = uuid4(), uuid4()
        redis = MagicMock()
        redis.exists = AsyncMock(return_value=True)
        pipe = redis.pipeline.return_value.__aenter__.return_value
        try:
            async with engine.begin() as conn:
                cols = ", ".join(
                    f'"{c.name}"' + (" PRIMARY KEY" if c.primary_key else
                                     "" if c.nullable else " NOT NULL")
                    for c in PadStore.__table__.columns
                )
                await conn.execute(text(f"CREATE TABLE pads ({cols})"))
            async with sessions() as seed:
                seed.add(PadStore(id=pid, owner_id=uuid4(), workspace_id=workspace,
                                  display_name="old", data={"v": 1}, thumbnail_url="cover",
                                  content_terms=["term"], created_at=datetime(2020, 1, 1),
                                  updated_at=datetime(2020, 1, 1)))
                await seed.commit()
            async with sessions() as session:
                row = await PadStore.get_by_id(session, pid)
                pad = Pad.from_store(row, redis)
                if origin == "redis":
                    redis.hgetall = AsyncMock(return_value=pad.cache_mapping())
                    pad = await Pad.from_redis(redis, pid)
                    del row  # get_by_id releases the full ORM row on a cache hit
                elif origin == "memory":
                    pad = row  # AI memory writes PadStore directly
                pad.display_name = "new"
                pad.data = {"v": 2}
                async with sessions() as other:
                    if action == "purge":
                        stmt = delete(PadStore)
                    elif action == "trash":
                        stmt = update(PadStore).values(deleted_at=datetime(2026, 1, 1))
                    else:
                        stmt = update(PadStore).values(thumbnail_url="fresh")
                    await other.execute(stmt.where(PadStore.id == pid))
                    await other.commit()
                if action == "active":
                    pad = await pad.save(session)
                elif origin == "memory":
                    with pytest.raises(HTTPException) as error:
                        await save_active_pad(pad, session)
                    assert error.value.status_code == 404
                else:
                    with pytest.raises(PadNoLongerActive):
                        await pad.save(session)
                    redis.pipeline.assert_not_called()
            async with sessions() as check:
                saved = await check.get(PadStore, pid)
                if action == "purge":
                    assert saved is None
                elif action == "trash":
                    assert saved.deleted_at is not None
                    assert saved.data == {"v": 1}
                    assert await PadStore.get_by_id(check, pid) is None
                    assert await saved.restore_from_trash(check)
                    assert saved.deleted_at is None and saved.data == {"v": 1}
                else:
                    assert saved.display_name == "new" and saved.data == {"v": 2}
                    assert saved.updated_at == pad.updated_at > datetime(2020, 1, 1)
                    assert saved.thumbnail_url == "fresh"
                    assert saved.workspace_id == workspace and saved.content_terms == ["term"]
                    if origin != "memory":
                        pipe.hset.assert_awaited_once_with(f"pad:{pid}", mapping=pad.cache_mapping())
        finally:
            await engine.dispose()

    asyncio.run(scenario())
