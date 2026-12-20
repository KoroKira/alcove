"""Boot paginé (2026-12-20): bounded library pages + summary.

The dashboard, sidebar and Cmd+K page through ``list_pads_page``
and read counters from ``library_summary`` instead of receiving
the whole library at boot. These tests pin:

* unit: cursor codec (every sort, legacy ``ts|id``, sort mismatch);
* integration (real PostgreSQL): keyset pages reassemble the
  full ordered list for every sort with no duplicate/hole, grant
  branches deduplicate (owner + public + member), filters
  (folder/root/type/tag/saved/empty/ready/title/ids), empty per
  pad type, summary counters + caps, workspace isolation.
"""

import pytest


# ---------------------------------------------------------------- unit

def test_cursor_codec_round_trip_every_sort():
    from datetime import datetime, timezone
    from uuid import uuid4

    from application.pads import PadQueryService

    ts = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    pid = uuid4()
    cases = {
        "updated": [ts, pid],
        "created": [ts, pid],
        "name": ["tartiflette", pid],
        "type": ["kanban", ts, pid],
        "sidebar": [1, ts, pid],
    }
    for sort, values in cases.items():
        encoded = PadQueryService._encode_cursor(sort, values)
        assert PadQueryService.decode_cursor(sort, encoded) == values


def test_cursor_legacy_format_and_sort_mismatch():
    from datetime import datetime, timezone
    from uuid import uuid4

    from application.pads import PadQueryService

    ts = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    pid = uuid4()
    legacy = f"{ts.isoformat()}|{pid}"
    assert PadQueryService.decode_cursor("updated", legacy) == [ts, pid]
    encoded = PadQueryService._encode_cursor("name", ["abc", pid])
    with pytest.raises(ValueError):
        PadQueryService.decode_cursor("updated", encoded)
    with pytest.raises(Exception):
        PadQueryService.decode_cursor("updated", "not-a-cursor!!")


# ---------------------------------------------------------- integration

async def _seed(session):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from database.models.pad_member_model import PadMemberStore
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner, other, ws, ws2 = uuid4(), uuid4(), uuid4(), uuid4()
    suffix = owner.hex[:8]
    session.add_all([
        UserStore(id=owner, username=f"boot-{suffix}",
                  email=f"boot-{suffix}@example.test"),
        UserStore(id=other, username=f"boot-o-{suffix}",
                  email=f"boot-o-{suffix}@example.test"),
    ])
    await session.flush()
    session.add_all([
        WorkspaceStore(id=ws, name=f"BOOT {suffix}", owner_id=owner,
                       is_default=False),
        WorkspaceStore(id=ws2, name=f"BOOT2 {suffix}", owner_id=owner,
                       is_default=False),
    ])
    await session.flush()
    session.add(WorkspaceMemberStore(
        id=uuid4(), workspace_id=ws, user_id=owner, role="owner"))
    await session.flush()

    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    pads = {}

    def add(key, name, pad_type="document", data=None, owner_id=None,
            minute=0, **extra):
        pad = PadStore(
            id=uuid4(), owner_id=owner_id or owner, display_name=name,
            data=data if data is not None else {"content": f"texte {name}",
                                               "format": "markdown"},
            sharing_policy=extra.pop("sharing_policy", "private"),
            whitelist=extra.pop("whitelist", []),
            pad_type=pad_type, tags=extra.pop("tags", []),
            workspace_id=extra.pop("workspace_id", ws),
            created_at=base + timedelta(minutes=minute),
            updated_at=base + timedelta(minutes=minute),
            **extra,
        )
        pads[key] = pad
        session.add(pad)
        return pad

    # 25 documents: folders, tags, saved, one scratch, one empty.
    for i in range(25):
        add(f"doc{i}", f"Note {i:02d}", minute=i,
            folder="Projets" if i % 3 == 0 else None,
            tags=(["cuisine"] if i % 5 == 0 else [])
            + (["read-later"] if i % 7 == 0 else []))
    add("scratch", "Scratch", minute=1, is_scratch=True)
    add("empty_doc", "Doc vide", minute=2,
        data={"content": "   ", "format": "markdown"})
    add("tartiflette", "Recette Tartiflette", minute=30,
        folder="Projets", tags=["cuisine", "read-later"])
    # One empty + one ready per structured type.
    add("empty_kanban", "Kanban vide", "kanban",
        {"columns": [{"title": "À faire", "cards": []}]}, minute=3)
    add("ready_kanban", "Kanban plein", "kanban",
        {"columns": [{"title": "À faire", "cards": [{"title": "X"}]}]},
        minute=4)
    add("empty_gantt", "Gantt vide", "gantt", {"tasks": []}, minute=5)
    add("ready_gantt", "Gantt plein", "gantt",
        {"tasks": [{"name": "Design"}]}, minute=6)
    add("empty_latex", "Latex vide", "latex",
        {"source": "\\documentclass{article}\n"}, minute=7)
    add("ready_latex", "Latex plein", "latex",
        {"source": "\\documentclass{article}\nBonjour"}, minute=8)
    add("empty_db", "Base vide", "database", {"rows": []}, minute=9)
    add("ready_db", "Base pleine", "database",
        {"rows": [{"cells": {}}]}, minute=10)
    add("empty_canvas", "Canvas vide", "canvas", {"elements": []},
        minute=11)
    add("ready_canvas", "Canvas plein", "canvas",
        {"elements": [{"type": "rectangle"}]}, minute=12)
    # Grant branches: public pad of another owner (also member ->
    # duplicate across branches), member-only pad, invisible pad,
    # pad in another workspace.
    add("public_other", "Public autre", owner_id=other, minute=40,
        sharing_policy="public")
    add("member_other", "Membre autre", owner_id=other, minute=41)
    add("invisible", "Invisible", owner_id=other, minute=42)
    add("other_ws", "Autre espace", minute=43, workspace_id=ws2)
    await session.flush()
    session.add_all([
        PadMemberStore(id=uuid4(), pad_id=pads["public_other"].id,
                       user_id=owner, role="viewer"),
        PadMemberStore(id=uuid4(), pad_id=pads["member_other"].id,
                       user_id=owner, role="viewer"),
    ])
    await session.commit()
    return owner, other, ws, ws2, pads


async def _collect(service, owner, **kwargs):
    """Page through list_pads_page until has_more is false."""
    from application.pads import PadQueryService

    sort = kwargs.get("sort", "updated")
    items, cursor, pages = [], None, 0
    while True:
        page = await service.list_pads_page(
            owner, cursor=cursor, limit=7, **kwargs)
        items.extend(page["items"])
        pages += 1
        if not page["has_more"]:
            assert page["next_cursor"] is None
            return items, page
        assert page["next_cursor"]
        cursor = PadQueryService.decode_cursor(sort, page["next_cursor"])
        assert pages < 50


@pytest.mark.integration
async def test_pages_reassemble_every_sort(integration_session):
    from application.pads import PadQueryService

    owner, _other, ws, _ws2, pads = await _seed(integration_session)
    service = PadQueryService(integration_session)
    visible = {
        str(p.id) for key, p in pads.items()
        if key not in ("invisible", "other_ws")
    }
    for sort in ("updated", "created", "name", "type", "sidebar"):
        items, _last = await _collect(
            service, owner, workspace_id=ws, sort=sort,
            with_total=True)
        ids = [item["id"] for item in items]
        assert len(ids) == len(set(ids)), f"{sort}: duplicate in pages"
        assert set(ids) == visible, f"{sort}: hole or leak in pages"
        if sort == "name":
            names = [item["display_name"].lower() for item in items]
            assert names == sorted(names)
        if sort == "sidebar":
            assert items[0]["display_name"] == "Scratch"
        if sort == "type":
            types = [item["pad_type"] or "canvas" for item in items]
            assert types == sorted(types)


@pytest.mark.integration
async def test_page_filters_and_total(integration_session):
    from application.pads import PadQueryService

    owner, _other, ws, _ws2, pads = await _seed(integration_session)
    service = PadQueryService(integration_session)

    async def names(**kwargs):
        items, last = await _collect(
            service, owner, workspace_id=ws, with_total=True, **kwargs)
        assert last["total"] == len(items)
        return {item["display_name"] for item in items}

    projets = await names(folder="Projets")
    assert "Recette Tartiflette" in projets
    assert all(not n.startswith("Kanban") for n in projets)
    root = await names(folder="__none")
    assert "Recette Tartiflette" not in root and "Scratch" in root
    assert await names(pad_type="kanban") == {"Kanban vide", "Kanban plein"}
    cuisine = await names(tag="cuisine")
    assert "Recette Tartiflette" in cuisine and "Note 01" not in cuisine
    saved = await names(status="saved")
    assert "Recette Tartiflette" in saved and "Note 01" not in saved
    assert await names(title_query="tartiflette") == {"Recette Tartiflette"}
    assert await names(title_exact="  recette tartiflette ") == {
        "Recette Tartiflette"}
    assert await names(title_exact="Tartiflette") == set()
    by_ids = await names(pad_ids=[pads["scratch"].id, pads["invisible"].id])
    assert by_ids == {"Scratch"}


@pytest.mark.integration
async def test_empty_and_ready_per_type(integration_session):
    from application.pads import PadQueryService

    owner, _other, ws, _ws2, _pads = await _seed(integration_session)
    service = PadQueryService(integration_session)
    empty_items, _ = await _collect(
        service, owner, workspace_id=ws, status="empty")
    empty = {item["display_name"] for item in empty_items}
    assert {
        "Doc vide", "Kanban vide", "Gantt vide", "Latex vide",
        "Base vide", "Canvas vide",
    } <= empty
    ready_items, _ = await _collect(
        service, owner, workspace_id=ws, status="ready")
    ready = {item["display_name"] for item in ready_items}
    assert {
        "Kanban plein", "Gantt plein", "Latex plein", "Base pleine",
        "Canvas plein", "Recette Tartiflette",
    } <= ready
    assert not (empty & ready)


@pytest.mark.integration
async def test_library_summary_counters_and_caps(integration_session):
    from application.pads import PadQueryService

    owner, _other, ws, _ws2, pads = await _seed(integration_session)
    service = PadQueryService(integration_session)
    summary = await service.library_summary(owner, workspace_id=ws)
    visible = [k for k in pads if k not in ("invisible", "other_ws")]
    assert summary["total"] == len(visible)
    folders = {entry["folder"]: entry["count"]
               for entry in summary["folders"]}
    assert folders["Projets"] == 10  # 9 notes + tartiflette
    assert folders[None] == summary["total"] - 10
    tags = {entry["tag"]: entry["count"] for entry in summary["tags"]}
    assert tags["cuisine"] == 6  # 5 notes + tartiflette
    assert summary["saved_count"] == tags["read-later"] == 5
    assert summary["folders_truncated"] is False
    assert summary["tags_truncated"] is False

    capped = await service.library_summary(owner, workspace_id=ws, cap=1)
    assert len(capped["folders"]) == 1
    assert capped["folders_truncated"] is True
    assert len(capped["tags"]) == 1
    assert capped["tags_truncated"] is True
    # Totals stay exact even when the lists are capped.
    assert capped["total"] == summary["total"]


@pytest.mark.integration
async def test_workspace_isolation(integration_session):
    from application.pads import PadQueryService

    owner, other, ws, ws2, _pads = await _seed(integration_session)
    service = PadQueryService(integration_session)
    items, _ = await _collect(service, owner, workspace_id=ws2)
    assert [item["display_name"] for item in items] == ["Autre espace"]
    # The other user sees only their own + public pads of ws.
    items, _ = await _collect(service, other, workspace_id=ws)
    assert {item["display_name"] for item in items} == {
        "Public autre", "Membre autre", "Invisible"}


@pytest.mark.integration
async def test_users_me_slim_is_bounded(integration_session):
    from types import SimpleNamespace

    from database.models.user_model import UserStore
    from routers.users_router import get_user_info

    owner, _other, _ws, _ws2, pads = await _seed(integration_session)
    store = await integration_session.get(UserStore, owner)
    store.last_selected_pad = pads["tartiflette"].id
    store.folders = ["Projets"]
    await integration_session.commit()

    user = SimpleNamespace(
        id=owner, username="boot", email="boot@example.test",
        email_verified=True, name="Boot", given_name="Boot",
        family_name="", roles=[])
    request = SimpleNamespace(cookies={})
    response = SimpleNamespace(delete_cookie=lambda **_kw: None)
    data = await get_user_info(
        request=request, response=response, user=user,
        session=integration_session, slim=True)
    # Only scratch + last selected, never the whole library.
    assert {pad["display_name"] for pad in data["pads"]} == {
        "Scratch", "Recette Tartiflette"}
    assert data["folders"] == ["Projets"]
    assert data["last_selected_pad"] == str(pads["tartiflette"].id)
