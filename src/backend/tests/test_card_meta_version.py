"""Card presentation metadata must not advance the content version.

`updated_at` is the optimistic-concurrency token structured editors hold
as `expected_updated_at`, and BaseModel gives it `onupdate=now()`. The
kanban/gantt/database thumbnail snapshot PUTs /card-meta right after a
save, so an unpinned update bumped the token mid-session and the user's
next save 409'd against themselves ("modifié sur un autre appareil",
launch audit 2026-12-17). Both endpoints pin updated_at to itself.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from routers.pad_router import (
    CardMetaPayload,
    ThumbnailPayload,
    save_card_meta,
    save_thumbnail,
)


class _FakePad:
    def __init__(self):
        self.id = uuid4()
        self.thumbnail_url = None
        self.source_url = None
        self.source_type = None
        self.source_author = None
        self.source_transform = None
        self.ingested_at = None

    async def invalidate_cache(self):
        return None


class _FakeSession:
    def __init__(self):
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        return SimpleNamespace(rowcount=1)

    async def commit(self):
        return None


def _compiled(stmt) -> str:
    return str(stmt.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    )).replace(" ", "")


@pytest.mark.asyncio
async def test_card_meta_thumbnail_does_not_bump_updated_at():
    pad, session = _FakePad(), _FakeSession()
    await save_card_meta(
        CardMetaPayload(thumbnail_url="data:image/jpeg;base64,abc"),
        pad_access=(pad, SimpleNamespace()),
        session=session,
    )
    sql = _compiled(session.statements[0])
    assert "updated_at=pad_ws.pads.updated_at" in sql
    assert "now()" not in sql


@pytest.mark.asyncio
async def test_thumbnail_does_not_bump_updated_at():
    pad, session = _FakePad(), _FakeSession()
    await save_thumbnail(
        ThumbnailPayload(url="data:image/jpeg;base64,abc"),
        pad_access=(pad, SimpleNamespace()),
        session=session,
    )
    sql = _compiled(session.statements[0])
    assert "updated_at=pad_ws.pads.updated_at" in sql
    assert "now()" not in sql
