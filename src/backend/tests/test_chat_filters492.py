from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.orm.evaluator import _EvaluatorCompiler

from database.models import PadStore
from services.chat_filters import ChatFilters, FilteredQuestion


def test_owner_tag_folder_type_and_inclusive_creation_days():
    owner = uuid4()
    pad = PadStore(owner_id=owner, tags=["secret"], folder="Lab", pad_type="document",
                   created_at=datetime(2026, 12, 1, 23, 59, tzinfo=timezone.utc))
    scope = dict(tag="secret", folder="Lab", kind="document",
                 since="2026-12-01", until="2026-12-01")

    def matches(user, **changes):
        predicate = ChatFilters(**{**scope, **changes}).predicate(user)
        return _EvaluatorCompiler(PadStore).process(predicate)(pad)

    assert matches(owner)
    assert not matches(uuid4())
    assert not matches(owner, tag="other")
    assert not matches(owner, folder="Elsewhere")
    assert not matches(owner, kind="canvas")
    assert not matches(owner, since="2026-12-02", until=None)
    assert not matches(owner, until="2026-11-30", since=None)


@pytest.mark.parametrize("filters", [
    {"tag": "x" * 51}, {"folder": "x" * 81}, {"kind": "unknown"},
    {"owner_id": str(uuid4())}, {"since": "2026-12-02", "until": "2026-12-01"},
])
def test_bad_filters_rejected(filters):
    with pytest.raises(ValidationError):
        FilteredQuestion(question="question", filters=filters)


def test_long_question_rejected():
    with pytest.raises(ValidationError):
        FilteredQuestion(question="x" * 501, filters={})


@pytest.mark.asyncio
async def test_all_three_queries_are_scoped_before_limit_without_scan_retry(monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.dialects import postgresql
    from services.sourced_answer import sourced_answer

    owner = uuid4()
    statements = []
    dialect = postgresql.dialect()
    session = SimpleNamespace(get_bind=lambda: SimpleNamespace(dialect=dialect))

    async def timeout(session, stmt, timeout_ms):
        compiled = stmt.compile(dialect=dialect)
        sql = str(compiled)
        assert "pads.tags @>" in sql and "pads.folder =" in sql
        assert "pads.created_at >=" in sql and "pads.created_at <=" in sql
        assert "pads.owner_id =" in sql and owner in compiled.params.values()
        assert "LIMIT" in sql and timeout_ms <= 1500
        statements.append(sql)
        return None

    monkeypatch.setattr("application.pads.execute_rows_with_timeout", timeout)
    filters = ChatFilters(tag="secret", folder="Lab", since="2026-01-01", until="2026-12-31")
    result = await sourced_answer(session, owner, "portail", filters=filters)
    assert result["status"] == "insufficient" and not result["citations"]
    assert len(statements) == 3
    assert "chunk_text_folded" in statements[0]
    assert "search_text" in statements[1]
    assert "pad_attachment_chunks" in statements[2]
