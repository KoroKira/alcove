"""Bounded dashboard previews (2026-12-19 previews-page lot).

The dashboard renders 150 cards at a time but GET /api/pad/previews
shipped every excerpt in the library (~6 Mio for 5,320 pads) on each
open. The bounded form (?ids=, at most 200) must return byte-identical
previews/images/summaries for the requested cards, keep the exact
readable boundary (owner/member/whitelist/public, trash excluded,
workspace scope 404 for non-members), and still provide the global
empty list (?include_empty=1 -> empty_all, bare ids) that the
empty/ready filter and the resume row need. Without ?ids= the legacy
whole-library response is capped at PREVIEWS_LEGACY_MAX_ROWS oldest
readable pads with an honest ``truncated`` flag (2026-12-24); at or
below the cap it is unchanged.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException


def test_parse_preview_ids_bounds():
    from routers.pad_router import PREVIEWS_MAX_IDS, _parse_preview_ids

    assert _parse_preview_ids(None) is None  # legacy, capped in router
    assert _parse_preview_ids("") == []  # bounded, nothing requested
    one, two = uuid4(), uuid4()
    assert _parse_preview_ids(f"{one},{two},{one}") == [one, two]  # dedupe
    assert _parse_preview_ids(f" {one} , {two} ") == [one, two]
    with pytest.raises(HTTPException) as invalid:
        _parse_preview_ids("not-a-uuid")
    assert invalid.value.status_code == 422
    too_many = ",".join(str(uuid4()) for _ in range(PREVIEWS_MAX_IDS + 1))
    with pytest.raises(HTTPException) as oversized:
        _parse_preview_ids(too_many)
    assert oversized.value.status_code == 422
    exactly = ",".join(str(uuid4()) for _ in range(PREVIEWS_MAX_IDS))
    assert len(_parse_preview_ids(exactly)) == PREVIEWS_MAX_IDS


@pytest.mark.integration
async def test_bounded_previews_match_legacy_and_isolate(integration_session):
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
    from routers.pad_router import get_document_previews

    suffix = uuid4().hex[:8]
    owner, other, ws = uuid4(), uuid4(), uuid4()
    for uid, name in [(owner, "owner"), (other, "other")]:
        integration_session.add(UserStore(
            id=uid, username=f"bp-{name}-{suffix}",
            email=f"bp-{name}-{suffix}@example.test",
        ))
    integration_session.add(WorkspaceStore(
        id=ws, name=f"BP {suffix}", owner_id=owner, is_default=False,
    ))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        workspace_id=ws, user_id=owner, role="owner",
    ))
    await integration_session.flush()

    def pad(name, pad_type, data, **kwargs):
        pid = uuid4()
        integration_session.add(PadStore(
            id=pid, owner_id=kwargs.pop("owner_id", owner),
            display_name=f"bp {name} {suffix}", data=data,
            sharing_policy=kwargs.pop("sharing_policy", "private"),
            whitelist=[], pad_type=pad_type, tags=[], workspace_id=ws,
            **kwargs,
        ))
        return pid

    doc = pad("doc", "document", {
        "content": "hello ![a](https://example.test/a.png) tail",
        "format": "markdown",
    })
    doc_empty = pad("doc-empty", "document", {"content": "  \n\t ", "format": "markdown"})
    # Unicode whitespace only: Python strip() calls it empty, the SQL
    # empty_all projection must agree.
    doc_ws = pad("doc-ws", "document", {"content": "\u00a0\u2003\u202f", "format": "markdown"})
    kanban = pad("kanban", "kanban", {
        "columns": [{"id": "c1", "title": "Todo",
                     "cards": [{"id": "k1", "title": "Card one"}]}],
    })
    kanban_empty = pad("kanban-empty", "kanban", {
        "columns": [{"id": "c1", "title": "Todo", "cards": []}],
    })
    private_other = pad("private-other", "document", {
        "content": "secret excerpt", "format": "markdown",
    }, owner_id=other)
    public_other = pad("public-other", "document", {
        "content": "public excerpt", "format": "markdown",
    }, owner_id=other, sharing_policy="public")
    trashed = pad("trashed", "document", {
        "content": "trashed excerpt", "format": "markdown",
    }, deleted_at=datetime.now(timezone.utc))
    await integration_session.commit()

    user = SimpleNamespace(id=owner)
    legacy = await get_document_previews(
        user=user, session=integration_session, workspace_id=ws,
    )
    mine = {str(p) for p in (doc, doc_empty, doc_ws, kanban, kanban_empty, public_other)}
    assert mine <= set(legacy["previews"]) | set(legacy["summaries"]) | set(legacy["empty"])
    assert str(private_other) not in legacy["previews"]
    assert str(trashed) not in legacy["previews"]
    legacy_empty = {str(doc_empty), str(doc_ws), str(kanban_empty)}
    assert legacy_empty <= set(legacy["empty"])
    assert "empty_all" not in legacy
    assert legacy["truncated"] is False  # under the legacy cap

    # Bounded: exactly the requested readable cards, identical values,
    # unreadable/trashed ids silently absent, empty subset only.
    requested = [doc, kanban, doc_empty, private_other, trashed]
    bounded = await get_document_previews(
        user=user, session=integration_session, workspace_id=ws,
        ids=",".join(str(p) for p in requested), include_empty=True,
    )
    assert set(bounded["previews"]) == {str(doc), str(doc_empty)}
    assert bounded["previews"][str(doc)] == legacy["previews"][str(doc)]
    assert bounded["images"] == {str(doc): "https://example.test/a.png"}
    assert bounded["summaries"] == {str(kanban): legacy["summaries"][str(kanban)]}
    assert bounded["empty"] == [str(doc_empty)]
    assert bounded["truncated"] is False  # bounded form never truncates
    # Global empty list: same set the legacy response reported,
    # restricted to this fixture's pads, no excerpt attached.
    assert legacy_empty <= set(bounded["empty_all"])
    assert str(private_other) not in bounded["empty_all"]
    assert str(trashed) not in bounded["empty_all"]

    # Bounded with no ids + include_empty: the dashboard's
    # filter-only refresh, still no excerpt shipped.
    only_empty = await get_document_previews(
        user=user, session=integration_session, workspace_id=ws,
        ids="", include_empty=True,
    )
    assert only_empty["previews"] == {}
    assert only_empty["summaries"] == {}
    assert legacy_empty <= set(only_empty["empty_all"])

    # Legacy + include_empty stays compatible and consistent.
    legacy_empty_all = await get_document_previews(
        user=user, session=integration_session, workspace_id=ws,
        include_empty=True,
    )
    assert set(legacy_empty_all["empty_all"]) == set(legacy_empty_all["empty"])

    # Non-member workspace scope: 404, bounded or not, nothing leaks.
    with pytest.raises(HTTPException) as denied:
        await get_document_previews(
            user=SimpleNamespace(id=other), session=integration_session,
            workspace_id=ws, ids=str(doc), include_empty=True,
        )
    assert denied.value.status_code == 404


async def test_legacy_previews_capped_with_truncated_flag(monkeypatch):
    """Legacy no-ids form: at most PREVIEWS_LEGACY_MAX_ROWS oldest pads.

    The router must ask SQL for cap+1 rows (never the whole library),
    return exactly the cap, and say ``truncated`` honestly; under the
    cap the response is the legacy one with ``truncated`` False.
    """
    import application.pads as pads_module
    from routers.pad_router import (
        PREVIEWS_LEGACY_MAX_ROWS,
        get_document_previews,
    )

    seen_limits = []

    def fake_rows(count):
        return [
            {
                "id": uuid4(), "pad_type": "document",
                "content_prefix": f"excerpt {i}", "markdown_image": None,
                "html_image": None, "structured_data": None,
                "source_url": None,
            }
            for i in range(count)
        ]

    class FakeService:
        def __init__(self, session):
            pass

        async def list_accessible_preview_rows(
            self, user_id, *, workspace_id=None, pad_ids=None, limit=None,
        ):
            seen_limits.append(limit)
            assert pad_ids is None  # legacy form under test
            rows = fake_rows(PREVIEWS_LEGACY_MAX_ROWS + 500)
            return rows if limit is None else rows[:limit]

    monkeypatch.setattr(pads_module, "PadQueryService", FakeService)
    user = SimpleNamespace(id=uuid4())

    over = await get_document_previews(user=user, session=object())
    assert seen_limits == [PREVIEWS_LEGACY_MAX_ROWS + 1]
    assert len(over["previews"]) == PREVIEWS_LEGACY_MAX_ROWS
    assert over["truncated"] is True

    class SmallService(FakeService):
        async def list_accessible_preview_rows(self, *a, **kw):
            seen_limits.append(kw.get("limit"))
            return fake_rows(3)

    monkeypatch.setattr(pads_module, "PadQueryService", SmallService)
    under = await get_document_previews(user=user, session=object())
    assert len(under["previews"]) == 3
    assert under["truncated"] is False


async def test_empty_all_capped_with_empty_truncated_flag(monkeypatch):
    """?include_empty=1: empty_all capped, empty_truncated honest.

    The router must pass the cap to the service (never ask for the
    whole library's empties) and surface the flag both ways.
    """
    import application.pads as pads_module
    from routers.pad_router import PREVIEWS_EMPTY_MAX_ROWS, get_document_previews

    seen = []

    class FakeService:
        def __init__(self, session):
            pass

        async def list_accessible_preview_rows(self, *a, **kw):
            return []

        async def list_accessible_empty_pad_ids(
            self, user_id, *, workspace_id=None, limit=None,
        ):
            seen.append(limit)
            ids = [uuid4() for _ in range(limit + 500)]
            return ids[:limit], True

    monkeypatch.setattr(pads_module, "PadQueryService", FakeService)
    user = SimpleNamespace(id=uuid4())
    over = await get_document_previews(
        user=user, session=object(), ids="", include_empty=True,
    )
    assert seen == [PREVIEWS_EMPTY_MAX_ROWS]
    assert len(over["empty_all"]) == PREVIEWS_EMPTY_MAX_ROWS
    assert over["empty_truncated"] is True

    class SmallService(FakeService):
        async def list_accessible_empty_pad_ids(self, *a, **kw):
            return [uuid4(), uuid4()], False

    monkeypatch.setattr(pads_module, "PadQueryService", SmallService)
    under = await get_document_previews(
        user=user, session=object(), ids="", include_empty=True,
    )
    assert len(under["empty_all"]) == 2
    assert under["empty_truncated"] is False
