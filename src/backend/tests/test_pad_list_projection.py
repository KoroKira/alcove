"""Regression tests for the 2026-12-18 reload slowness.

The pad list (/api/users/me) and dashboard previews used to select
every pad's full `data` JSON (575 MB stored / 1.39 GB as text on the
real 5,320-pad library) and discard almost all of it. These tests
pin the SQL shape: metadata listing must not select `pads.data`,
and previews must be a server-side projection (prefix + cover image
extraction), not a full-content transfer.
"""

import asyncio
import uuid

from sqlalchemy.dialects import postgresql

from application.pads import PadQueryService


class _Scalars:
    def all(self):
        return []


class _Mappings:
    def all(self):
        return []


class _Result:
    def scalars(self):
        return _Scalars()

    def mappings(self):
        return _Mappings()


class _CapturingSession:
    def __init__(self):
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        return _Result()


def _compiled(session) -> str:
    assert len(session.statements) == 1
    return str(session.statements[0].compile(dialect=postgresql.dialect()))


def test_list_pads_does_not_select_content_column():
    session = _CapturingSession()
    result = asyncio.run(PadQueryService(session).list_pads(uuid.uuid4()))
    assert result == []
    sql = _compiled(session)
    assert "pads.data" not in sql
    assert "pads.display_name" in sql


def test_list_accessible_stores_with_data_still_selects_content():
    session = _CapturingSession()
    asyncio.run(PadQueryService(session).list_accessible_stores(uuid.uuid4()))
    assert "pads.data" in _compiled(session)


def test_preview_rows_are_a_sql_projection():
    session = _CapturingSession()
    result = asyncio.run(
        PadQueryService(session).list_accessible_preview_rows(uuid.uuid4())
    )
    assert result == []
    sql = _compiled(session).lower()
    # Materialized preview columns are the primary source (2026-12-19:
    # the in-query detoast + regex over every pad cost ~12.5 s cold on
    # the real library); the legacy extraction stays only as the
    # fallback for rows never materialized.
    assert "pads.preview_prefix" in sql
    assert "pads.preview_image_md" in sql
    assert "pads.preview_image_html" in sql
    assert "pads.preview_computed" in sql
    assert "left(" in sql
    assert "substring(" in sql
    # Structured data only for non-document pads.
    assert "case when" in sql


def test_list_pads_does_not_select_preview_columns():
    session = _CapturingSession()
    asyncio.run(PadQueryService(session).list_pads(uuid.uuid4()))
    sql = _compiled(session)
    assert "pads.preview_prefix" not in sql
    assert "pads.preview_image_md" not in sql
