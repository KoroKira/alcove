"""Metadata listings must not detoast pad content (audit 2026-12-22).

Same rule as test_pad_list_projection.py (575 MB `data` column on
the real library), applied to the two remaining offenders:

- GET /trash selected the full PadStore of every trashed pad and
  returned four metadata fields.
- POST /api/review/cards ran one full-PadStore query per bulk item
  (N+1, up to 200) to read only id + display_name.

These tests pin the SQL shape and the query count.
"""

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

from routers.pad_router import list_trashed_pads
from routers.review_router import _owned_pads


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _CapturingSession:
    def __init__(self, rows=()):
        self.statements = []
        self._rows = list(rows)

    async def execute(self, stmt):
        self.statements.append(stmt)
        return _Result(self._rows)


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect())).lower()


def test_trash_list_does_not_select_content_column():
    pad_id = uuid.uuid4()
    row = SimpleNamespace(
        id=pad_id,
        display_name="Ancien pad",
        pad_type="document",
        deleted_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    session = _CapturingSession(rows=[row])
    result = asyncio.run(
        list_trashed_pads(SimpleNamespace(id=uuid.uuid4()), session)
    )
    assert result == {
        "total": 1, "has_more": False, "next_cursor": None,
        "pads": [
            {
                "id": str(pad_id),
                "display_name": "Ancien pad",
                "pad_type": "document",
                "deleted_at": "2026-12-01T00:00:00+00:00",
            }
        ]
    }
    assert len(session.statements) == 1
    sql = _sql(session.statements[0])
    assert "pads.data" not in sql
    assert "pads.display_name" in sql
    assert "pads.deleted_at" in sql


def test_owned_pads_one_projection_query_for_whole_bulk():
    ids = [uuid.uuid4() for _ in range(50)]
    rows = [
        SimpleNamespace(id=pad_id, display_name=f"Pad {i}")
        for i, pad_id in enumerate(ids[:3])
    ]
    session = _CapturingSession(rows=rows)
    # Duplicates and None in the bulk must not add queries.
    owned = asyncio.run(
        _owned_pads(session, uuid.uuid4(), ids + ids[:5] + [None])
    )
    assert len(session.statements) == 1
    sql = _sql(session.statements[0])
    assert "pads.data" not in sql
    assert "pads.display_name" in sql
    # Only pads the query returned (owned, not trashed) are mapped;
    # foreign/trashed ids stay absent -> title-snapshot fallback.
    assert set(owned) == set(ids[:3])
    assert owned[ids[0]].display_name == "Pad 0"


def test_owned_pads_no_ids_no_query():
    session = _CapturingSession()
    assert asyncio.run(_owned_pads(session, uuid.uuid4(), [None, None])) == {}
    assert session.statements == []
