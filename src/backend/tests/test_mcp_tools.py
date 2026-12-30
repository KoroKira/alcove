"""MCP tool catalogue (unit) and tool behaviour against real PostgreSQL (integration)."""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest

import routers.mcp_router as mcp


def _v768(*head):
    """768-dim vector (the only shape embedding_vec stores, #26)."""
    return list(head) + [0.0] * (768 - len(head))


# ── catalogue / policy (no database) ────────────────────────────────────────

def test_no_tool_can_delete_and_history_tools_are_versioned():
    for tool in mcp._TOOLS:
        # delete_folder (#461) is a documented, narrow exception: it
        # never deletes a pad, only a folder *name* -- every pad in
        # it moves to the root, recoverable exactly as before.
        if tool["name"] != "delete_folder":
            assert not any(word in tool["name"] for word in ("delete", "remove", "destroy", "purge", "clear", "overwrite"))
        assert tool["annotations"]["destructiveHint"] is (tool["name"] in mcp._VERSIONED_EDIT_TOOLS)
    assert mcp._VERSIONED_EDIT_TOOLS == {"edit_pad", "replace_pad", "archive_pad", "restore_pad_version"}
    edit = next(tool for tool in mcp._TOOLS if tool["name"] == "edit_pad")
    assert {"confirm", "expected_updated_at"} <= set(edit["inputSchema"]["required"])
    assert edit["inputSchema"]["properties"]["confirm"]["const"] is True
    assert mcp._READ_TOOLS.isdisjoint({"create_pad_from_template", "write_note", "append_to_pad", "edit_pad", "organize_pad", "replace_pad", "archive_pad", "restore_archived_pad", "restore_pad_version"})
    assert "daily_digest" in mcp._READ_TOOLS  # morning nudge, never a write
    assert set(mcp._TOOL_HANDLERS) == {tool["name"] for tool in mcp._TOOLS}  # no hidden handler


@pytest.mark.parametrize("name,args,ok", [
    ("list_pads", {}, True),
    ("list_pads", {"folder": "Projets", "tag": "ia", "pad_type": "kanban", "limit": 10, "offset": 20}, True),
    ("list_pads", {"pad_type": "../etc"}, False),
    ("list_pads", {"limit": 0}, False),
    ("list_pads", {"limit": True}, False),
    ("list_pads", {"folder": ""}, False),
    ("list_pads", {"unknown": 1}, False),
    ("search_pads", {"query": "waam", "folder": "Projets", "tag": "ia", "exclude_folders": ["Vault"], "exclude_tags": ["x"]}, True),
    ("search_pads", {"query": "waam", "exclude_folders": "Vault"}, False),
    ("search_pads", {"query": "waam", "exclude_folders": [""]}, False),
    ("search_pads", {"query": "waam", "exclude_tags": ["t"] * 21}, False),
    ("search_pads", {"query": "waam", "folder": ""}, False),
    ("write_note", {"title": "T", "content": "x", "folder": "Projets"}, True),
    ("write_note", {"title": "T", "content": "x", "folder": ""}, False),
    ("organize_pad", {"pad_id": str(uuid4()), "expected_updated_at": "2026-01-01T00:00:00+00:00", "folder": "Projets"}, True),
    ("organize_pad", {"pad_id": str(uuid4()), "expected_updated_at": "2026-01-01T00:00:00+00:00", "add_tags": ["projet:luciole"]}, True),
    ("organize_pad", {"pad_id": str(uuid4()), "expected_updated_at": "2026-01-01T00:00:00+00:00"}, False),
    ("organize_pad", {"pad_id": str(uuid4()), "folder": "Projets"}, False),
    ("organize_pad", {"pad_id": str(uuid4()), "expected_updated_at": "2026-01-01T00:00:00+00:00", "add_tags": [""]}, False),
    ("organize_pad", {"pad_id": str(uuid4()), "expected_updated_at": "2026-01-01T00:00:00+00:00", "content": "x"}, False),
    ("workspace_overview", {}, True),
    ("workspace_overview", {"x": 1}, False),
    ("daily_digest", {}, True),
    ("daily_digest", {"card_limit": 5, "folder_limit": 3}, True),
    ("daily_digest", {"card_limit": 0}, False),
    ("daily_digest", {"folder_limit": 11}, False),
    ("daily_digest", {"card_limit": True}, False),
    ("daily_digest", {"streak": 1}, False),
    ("append_to_pad", {"pad_id": str(uuid4()), "content": "hi", "expected_updated_at": "2026-01-01T00:00:00+00:00"}, True),
    ("append_to_pad", {"pad_id": str(uuid4()), "content": "hi"}, False),
    ("append_to_pad", {"pad_id": str(uuid4()), "content": "   ", "expected_updated_at": "2026-01-01T00:00:00+00:00"}, False),
    ("append_to_pad", {"pad_id": str(uuid4()), "content": "x" * 300_000, "expected_updated_at": "2026-01-01T00:00:00+00:00"}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b"}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, True),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": ""}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, True),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b"}], "expected_updated_at": "2026-01-01T00:00:00+00:00"}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b"}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": False}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b"}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": "true"}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "", "new_text": "b"}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a"}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b", "x": 1}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "b"}] * 51, "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, False),
    ("edit_pad", {"pad_id": str(uuid4()), "edits": [{"old_text": "a", "new_text": "x" * 300_000}], "expected_updated_at": "2026-01-01T00:00:00+00:00", "confirm": True}, False),
])
def test_new_tool_argument_validation(name, args, ok):
    assert mcp._valid_tool_arguments(name, args) is ok


def test_embeddings_use_the_configured_ollama_url(monkeypatch):
    seen = {}

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json):
            seen["url"] = url
            return httpx.Response(200, json={"embedding": [0.1, 0.2]}, request=httpx.Request("POST", url))

    monkeypatch.setattr(mcp, "OLLAMA_URL", "http://ollama.internal:11434/")
    monkeypatch.setattr(mcp.httpx, "AsyncClient", FakeClient)
    assert asyncio.run(mcp._embed_query("hello")) == [0.1, 0.2]
    assert seen["url"] == "http://ollama.internal:11434/api/embeddings"


# ── behaviour against real PostgreSQL ───────────────────────────────────────



async def _user(session, label):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}", email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, pad_type, data, **kw):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name, data=data, pad_type=pad_type,
                   sharing_policy="private", whitelist=[], **kw)
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    return pad


@pytest.mark.integration
async def test_read_pad_returns_text_for_every_pad_type_and_resolves_wikilinks(integration_session):
    owner, stranger = await _user(integration_session, "o"), await _user(integration_session, "s")
    target = await _pad(integration_session, owner, "Cible", "document", {"content": "x"})
    doc = await _pad(integration_session, owner, "Source", "document",
                     {"content": "Voir [[Cible]] et [[cible#titre]] puis [[Inconnu|alias]]."})
    board = await _pad(integration_session, owner, "Board", "kanban", {"columns": [
        {"id": "c1", "title": "À faire", "cards": [{"id": "k1", "title": "Écrire le rapport", "desc": "avant vendredi"}]}]})
    tex = await _pad(integration_session, owner, "Papier", "latex", {"source": "\\section{Intro}"})

    read = lambda pad, user=owner: mcp._tool_read_pad({"pad_id": str(pad.id)}, user, integration_session)

    result = await read(doc)
    assert result["content_format"] == "markdown"
    assert {(l["target"], l["pad_id"]) for l in result["links"]} == {
        ("Cible", str(target.id)), ("Inconnu", None)}
    kanban = await read(board)
    assert "Écrire le rapport" in kanban["content"] and kanban["content_format"] == "text"
    assert (await read(tex))["content"] == "\\section{Intro}"
    with pytest.raises(ValueError, match="not found or access denied"):
        await read(doc, stranger)


def test_resolve_wikilinks_query_is_bounded_by_linked_names():
    """Regression guard: resolution must filter in SQL on the <=100
    linked titles and return one row per title, never scan/transfer
    a library-sized id/title list (legacy LIMIT 5000)."""
    from types import SimpleNamespace

    seen = {}

    class FakeResult:
        def all(self):
            return [SimpleNamespace(id=uuid4(), title_key="cible")]

    class FakeSession:
        async def execute(self, stmt, *a, **kw):
            seen["sql"] = str(stmt.compile(compile_kwargs={"literal_binds": False}))
            return FakeResult()

    links = asyncio.run(mcp._resolve_wikilinks(
        "Voir [[Cible]] et [[Absente]].", uuid4(), FakeSession()))
    assert [link["target"] for link in links] == ["Cible", "Absente"]
    assert links[0]["pad_id"] is not None and links[1]["pad_id"] is None
    sql = seen["sql"].lower()
    assert "row_number" in sql and " in (" in sql
    assert "limit" not in sql


@pytest.mark.integration
async def test_resolve_wikilinks_duplicates_case_spaces_and_isolation(integration_session):
    owner, stranger = await _user(integration_session, "o"), await _user(integration_session, "s")
    older = await _pad(integration_session, owner, "Rapport", "document", {"content": "v1"})
    newer = await _pad(integration_session, owner, " rapport ", "document", {"content": "v2"})
    # Most recently updated readable pad wins, as the legacy scan did.
    newer.updated_at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    older.updated_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    secret = await _pad(integration_session, stranger, "Secret partagé", "document", {"content": "x"})
    secret.updated_at = datetime(2027, 6, 1, tzinfo=timezone.utc)
    await integration_session.commit()

    links = await mcp._resolve_wikilinks(
        "[[RAPPORT]] [[Secret partagé]] [[Rapport]]", owner, integration_session)
    assert links == [
        {"target": "RAPPORT", "pad_id": str(newer.id)},
        {"target": "Secret partagé", "pad_id": None},
    ]


@pytest.mark.integration
async def test_listing_overview_and_filters_respect_isolation(integration_session):
    owner, other = await _user(integration_session, "o"), await _user(integration_session, "x")
    # The shared test database may hold public pads from other tests, which any
    # user may read: measure the overview as a delta from this baseline.
    baseline = await mcp._tool_workspace_overview({}, owner, integration_session)
    await _pad(integration_session, owner, "A", "document", {"content": ""}, folder="Projets", tags=["ia", "rag"])
    await _pad(integration_session, owner, "B", "kanban", {"columns": []}, folder="Projets", tags=["ia"])
    await _pad(integration_session, owner, "C", "document", {"content": ""}, tags=["perso"])
    await _pad(integration_session, other, "Secret", "document", {"content": ""}, folder="Projets", tags=["ia"])

    listing = await mcp._tool_list_pads({"folder": "Projets", "tag": "ia", "limit": 1}, owner, integration_session)
    assert listing["total"] == 2 and listing["has_more"] and len(listing["pads"]) == 1  # the other user's pad is invisible
    page2 = await mcp._tool_list_pads({"folder": "Projets", "tag": "ia", "limit": 1, "offset": 1}, owner, integration_session)
    assert not page2["has_more"] and page2["pads"][0]["pad_id"] != listing["pads"][0]["pad_id"]
    assert "B" in {p["title"] for p in (await mcp._tool_list_pads({"pad_type": "kanban"}, owner, integration_session))["pads"]}
    assert "Secret" not in {p["title"] for p in (await mcp._tool_list_pads({"limit": 100}, owner, integration_session))["pads"]}

    overview = await mcp._tool_workspace_overview({}, owner, integration_session)
    assert overview["total_pads"] - baseline["total_pads"] == 3
    count = lambda o, kind, key: {i["name"]: i["pads"] for i in o[kind]}.get(key, 0)
    assert count(overview, "folders", "Projets") - count(baseline, "folders", "Projets") == 2
    for tag, expected in {"ia": 2, "rag": 1, "perso": 1}.items():
        assert count(overview, "tags", tag) - count(baseline, "tags", tag) == expected


def test_workspace_overview_queries_are_bounded_aggregates():
    """Regression guard: overview aggregates in SQL (GROUP BY) and
    transfers at most #types + 101 folder + 51 tag rows, never a
    library-sized row list (legacy LIMIT 20000 counted in Python)."""
    from types import SimpleNamespace

    seen = []

    class FakeResult:
        def all(self):
            return [SimpleNamespace(pad_type="document", folder="F", tag="t", pads=1)]

    class FakeSession:
        async def execute(self, stmt, *a, **kw):
            seen.append(str(stmt.compile(compile_kwargs={"literal_binds": True})).lower())
            return FakeResult()

    result = asyncio.run(mcp._tool_workspace_overview({}, uuid4(), FakeSession()))
    assert result["total_pads"] == 1
    assert len(seen) == 3
    assert all("group by" in sql for sql in seen)
    assert not any("20000" in sql for sql in seen)
    assert "limit 101" in seen[1] and "limit 51" in seen[2]
    assert "unnest" in seen[2]


@pytest.mark.integration
async def test_workspace_overview_exact_counts_caps_and_isolation(integration_session):
    """105 pads in one workspace: exact total, top-100 folders /
    top-50 tags with truncated flags, empty folder/tag excluded,
    '' pad_type counted as canvas, stranger's pad never counted."""
    from sqlalchemy import insert

    from database.models import PadStore
    from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore

    owner, stranger = await _user(integration_session, "o"), await _user(integration_session, "x")
    ws = uuid4()
    integration_session.add(WorkspaceStore(id=ws, name="Overview", owner_id=owner))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(workspace_id=ws, user_id=owner, role="owner"))
    rows = [
        {
            "id": uuid4(), "owner_id": owner, "workspace_id": ws,
            "display_name": f"Ov {i}", "data": {"content": ""},
            "sharing_policy": "private", "whitelist": [],
            "pad_type": "" if i == 0 else "document",
            "folder": "" if i == 0 else f"dossier-{i:03d}",
            "tags": ["", "commun", f"tag-{i:03d}"],
        }
        for i in range(105)
    ]
    rows.append({
        "id": uuid4(), "owner_id": stranger, "workspace_id": ws,
        "display_name": "Secret", "data": {"content": ""},
        "sharing_policy": "private", "whitelist": [],
        "pad_type": "kanban", "folder": "dossier-secret",
        "tags": ["commun", "tag-secret"],
    })
    await integration_session.execute(insert(PadStore), rows)
    await integration_session.commit()

    overview = await mcp._tool_workspace_overview(
        {"workspace_id": str(ws)}, owner, integration_session)
    assert overview["total_pads"] == 105
    assert overview["pad_types"] == {"document": 104, "canvas": 1}
    assert len(overview["folders"]) == 100 and overview["folders_truncated"] is True
    assert all(f["name"] and f["name"] != "dossier-secret" for f in overview["folders"])
    assert len(overview["tags"]) == 50 and overview["tags_truncated"] is True
    assert overview["tags"][0] == {"name": "commun", "pads": 105}
    assert all(t["name"] and t["name"] != "tag-secret" for t in overview["tags"])



def test_review_queue_queries_are_bounded_aggregates():
    """Regression guard: review_queue aggregates exact counts in SQL
    and transfers at most 1 stats row + limit due cards, never the
    whole deck counted in Python (legacy unbounded .all())."""
    from types import SimpleNamespace

    seen = []
    results = [
        SimpleNamespace(total=50000, due_today=25000, next_due_day=20000),
        [SimpleNamespace(question="Q?", pad_title="Note", due_day=20000,
                         state="review")],
    ]

    class FakeResult:
        def __init__(self, payload):
            self._payload = payload

        def one(self):
            return self._payload

        def all(self):
            return self._payload

    class FakeSession:
        async def execute(self, stmt, *a, **kw):
            seen.append(str(stmt.compile(
                compile_kwargs={"literal_binds": True})).lower())
            return FakeResult(results[len(seen) - 1])

    result = asyncio.run(mcp._tool_review_queue({"limit": 10}, uuid4(), FakeSession()))
    assert result["total"] == 50000 and result["due_today"] == 25000
    assert result["next_due_day"] == 20000
    assert result["due_cards_truncated"] is True
    assert len(result["due_cards"]) == 1
    assert len(seen) == 2
    assert "count(" in seen[0] and "filter" in seen[0] and "min(" in seen[0]
    assert "limit 10" in seen[1]


@pytest.mark.integration
async def test_review_queue_exact_counts_caps_scope_and_isolation(integration_session):
    """60 due + 5 future cards: exact total/due, page capped at the
    limit (and at 50 even if asked more), truncated flag honest,
    stranger never counted, bound workspace only counts its pads'
    cards, empty deck stays total=0/next=None."""
    from sqlalchemy import insert

    from database.models import PadStore
    from database.models.flashcard_model import FlashcardStore
    from database.models.workspace_model import WorkspaceStore
    from services.fsrs import today

    owner, stranger = await _user(integration_session, "o"), await _user(integration_session, "x")
    day = today()
    ws = uuid4()
    integration_session.add(WorkspaceStore(id=ws, name="RQ", owner_id=owner))
    await integration_session.flush()
    ws_pad = uuid4()
    await integration_session.execute(insert(PadStore), [{
        "id": ws_pad, "owner_id": owner, "workspace_id": ws,
        "display_name": "Source WS", "data": {"content": ""},
        "sharing_policy": "private", "whitelist": [], "pad_type": "document",
    }])

    def card(owner_id, i, due_offset, pad_id=None):
        return {
            "id": uuid4(), "owner_id": owner_id, "pad_id": pad_id,
            "pad_title": "Source", "question": f"Q{i}?", "answer": "A",
            "dedupe_key": f"rq-{owner_id}-{i}", "due_day": day + due_offset,
            "state": "review",
        }

    rows = [card(owner, i, -1) for i in range(60)]
    rows += [card(owner, 100 + i, 3) for i in range(5)]
    rows += [card(owner, 200 + i, -2, pad_id=ws_pad) for i in range(4)]
    rows += [card(stranger, i, -5) for i in range(7)]
    await integration_session.execute(insert(FlashcardStore), rows)
    await integration_session.commit()

    queue = await mcp._tool_review_queue({"limit": 10}, owner, integration_session)
    assert queue["total"] == 69 and queue["due_today"] == 64
    assert queue["next_due_day"] == day - 2
    assert len(queue["due_cards"]) == 10 and queue["due_cards_truncated"] is True
    assert all(c["due_day"] <= day for c in queue["due_cards"])
    assert queue["due_cards"][0]["due_day"] == day - 2  # oldest first

    capped = await mcp._tool_review_queue({"limit": 500}, owner, integration_session)
    assert len(capped["due_cards"]) == 50 and capped["due_cards_truncated"] is True

    scoped = await mcp._tool_review_queue(
        {"limit": 10}, owner, integration_session, bound_workspace_id=ws)
    assert scoped["total"] == 4 and scoped["due_today"] == 4
    assert len(scoped["due_cards"]) == 4 and scoped["due_cards_truncated"] is False

    empty = await mcp._tool_review_queue({}, await _user(integration_session, "e"),
                                         integration_session)
    assert empty == {"total": 0, "due_today": 0, "next_due_day": None,
                     "due_cards": [], "due_cards_truncated": False}


@pytest.mark.integration
async def test_search_reports_degraded_keyword_mode_and_never_leaks(integration_session, monkeypatch):
    owner, other = await _user(integration_session, "o"), await _user(integration_session, "x")
    await _pad(integration_session, owner, "Roadmap", "kanban", {"columns": [
        {"id": "c", "title": "Todo", "cards": [{"id": "1", "title": "Migrer vers PostgreSQL 17"}]}]})
    await _pad(integration_session, other, "Privé", "document", {"content": "PostgreSQL 17 secret"})

    async def no_embedding(*_a, **_k):
        return None
    monkeypatch.setattr(mcp, "_embed_query", no_embedding)

    found = await mcp._tool_search_pads({"query": "postgresql 17"}, owner, integration_session)
    assert found["mode"] == "text" and found["degraded"] is True and "unavailable" in found["notice"]
    assert [r["pad_name"] for r in found["results"]] == ["Roadmap"]
    # Exact words now reach the unindexed kanban's live text directly,
    # instead of only via the phrase fallback when nothing else matched.
    assert "PostgreSQL 17" in found["results"][0]["chunk_text"]


@pytest.mark.integration
async def test_semantic_search_is_used_when_an_index_exists(integration_session, monkeypatch):
    from database.models.embedding_model import PadEmbedding
    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "Note IA", "document", {"content": "RAG local"})
    integration_session.add(PadEmbedding(pad_id=pad.id, chunk_index=0, chunk_text="RAG local", embedding_vec=_v768(1.0, 0.0)))
    await integration_session.commit()

    async def embedding(*_a, **_k):
        return _v768(1.0, 0.0)
    monkeypatch.setattr(mcp, "_embed_query", embedding)
    found = await mcp._tool_search_pads({"query": "recherche"}, owner, integration_session)
    assert found["mode"] == "hybrid" and found["degraded"] is False
    assert found["results"][0]["pad_id"] == str(pad.id) and found["results"][0]["url"].endswith(f"/pad/{pad.id}")


@pytest.mark.integration
async def test_hybrid_search_surfaces_titled_notes_over_bulk_import_and_filters(integration_session, monkeypatch):
    from database.models.embedding_model import PadEmbedding
    owner, other = await _user(integration_session, "o"), await _user(integration_session, "x")
    for i in range(30):
        manual = await _pad(integration_session, owner, f"FM {i} — Field Manual", "document",
                            {"content": "generic procedures"}, folder="Vault", tags=["field-manual-vault"])
        integration_session.add(PadEmbedding(pad_id=manual.id, chunk_index=0,
                                             chunk_text="generic maintenance procedures", embedding_vec=_v768(1.0, 0.0)))
    ref = await _pad(integration_session, owner, "Référentiel DED/WAAM v2", "document",
                     {"content": "dépôt direct"}, tags=["waam", "ded"])
    integration_session.add(PadEmbedding(pad_id=ref.id, chunk_index=0,
                                         chunk_text="Wire arc additive manufacturing", embedding_vec=_v768(0.6, 0.8)))
    unindexed = await _pad(integration_session, owner, "WAAM — idées", "document", {"content": "x"})
    secret = await _pad(integration_session, other, "Référentiel WAAM secret", "document", {"content": "x"})
    integration_session.add(PadEmbedding(pad_id=secret.id, chunk_index=0, chunk_text="WAAM DED", embedding_vec=_v768(1.0, 0.0)))
    await integration_session.commit()

    async def embedding(*_a, **_k):
        return _v768(1.0, 0.0)
    monkeypatch.setattr(mcp, "_embed_query", embedding)
    search = lambda **kw: mcp._tool_search_pads({"query": "WAAM DED référentiel", **kw}, owner, integration_session)

    found = await search(top_k=5)
    ids = [r["pad_id"] for r in found["results"]]
    assert found["mode"] == "hybrid" and ids[0] == str(ref.id)
    assert str(secret.id) not in ids            # read boundary still applies
    assert len(ids) == len(set(ids))            # one entry per pad
    assert set(found["results"][0]["matched_terms"]) == {"waam", "ded", "referentiel"}

    kept = await search(top_k=20, exclude_folders=["Vault"])
    assert all(r["folder"] != "Vault" for r in kept["results"])
    assert [r["pad_id"] for r in kept["results"]][:2] == [str(ref.id), str(unindexed.id)]  # title match reaches unindexed pads
    only_vault = await search(top_k=20, folder="Vault")
    assert only_vault["results"] and all(r["folder"] == "Vault" for r in only_vault["results"])
    tagged = await search(tag="waam")
    assert [r["pad_id"] for r in tagged["results"]] == [str(ref.id)]
    no_manuals = await search(top_k=20, exclude_tags=["field-manual-vault"])
    assert all("field-manual-vault" not in r["tags"] for r in no_manuals["results"])


@pytest.mark.integration
async def test_test_and_diagnostic_pads_are_left_out_unless_targeted(integration_session, monkeypatch):
    owner = await _user(integration_session, "o")
    probe = await _pad(integration_session, owner, "probe WAAM", "document", {"content": "x"}, folder="Tests & Diagnostics")
    real = await _pad(integration_session, owner, "Notes WAAM", "document", {"content": "x"})

    async def no_embedding(*_a, **_k):
        return None
    monkeypatch.setattr(mcp, "_embed_query", no_embedding)
    search = lambda **kw: mcp._tool_search_pads({"query": "WAAM", "top_k": 20, **kw}, owner, integration_session)
    ids = lambda found: {r["pad_id"] for r in found["results"]}

    assert str(real.id) in ids(await search()) and str(probe.id) not in ids(await search())
    assert str(probe.id) not in ids(await search(exclude_folders=["Autre"]))
    assert ids(await search(folder="Tests & Diagnostics")) == {str(probe.id)}
    monkeypatch.setenv("MCP_SEARCH_EXCLUDED_FOLDERS", "")
    assert str(probe.id) in ids(await search())


@pytest.mark.integration
async def test_append_to_pad_is_optimistic_permissioned_and_non_destructive(integration_session):
    from application.membership import MembershipService
    from application.principal import Principal
    from database.models import PadMemberStore
    owner, viewer = await _user(integration_session, "o"), await _user(integration_session, "v")
    pad = await _pad(integration_session, owner, "Journal", "document", {"content": "Ligne 1"})
    integration_session.add(PadMemberStore(pad_id=pad.id, user_id=viewer, role="viewer"))
    await integration_session.commit()

    first = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner, integration_session)
    done = await mcp._tool_append_to_pad(
        {"pad_id": str(pad.id), "content": "Ligne 2", "expected_updated_at": first["updated_at"]}, owner, integration_session)
    after = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner, integration_session)
    assert after["content"] == "Ligne 1\n\nLigne 2\n" and after["updated_at"] == done["updated_at"] != first["updated_at"]

    # stale updated_at -> conflict, nothing written
    with pytest.raises(ValueError, match="conflict"):
        await mcp._tool_append_to_pad(
            {"pad_id": str(pad.id), "content": "perdu", "expected_updated_at": first["updated_at"]}, owner, integration_session)
    assert (await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner, integration_session))["content"] == after["content"]

    # read-only member can read but not append
    with pytest.raises(ValueError, match="Not authorized"):
        await mcp._tool_append_to_pad(
            {"pad_id": str(pad.id), "content": "x", "expected_updated_at": after["updated_at"]}, viewer, integration_session)

    # only documents; naive timestamps rejected
    board = await _pad(integration_session, owner, "Board", "kanban", {"columns": []})
    with pytest.raises(ValueError, match="only supports document"):
        await mcp._tool_append_to_pad(
            {"pad_id": str(board.id), "content": "x", "expected_updated_at": datetime.now(timezone.utc).isoformat()}, owner, integration_session)
    with pytest.raises(ValueError, match="timezone"):
        await mcp._tool_append_to_pad(
            {"pad_id": str(pad.id), "content": "x", "expected_updated_at": "2026-01-01T00:00:00"}, owner, integration_session)


@pytest.mark.integration
async def test_edit_pad_is_confirmed_versioned_and_never_empties_or_deletes(integration_session):
    from sqlalchemy import select
    from database.models import PadMemberStore
    from database.models.version_model import PadVersion
    owner, viewer = await _user(integration_session, "o"), await _user(integration_session, "v")
    pad = await _pad(integration_session, owner, "Plan", "document",
                     {"content": "Titre\n\nÉtape A puis étape B.\n", "format": "markdown"})
    integration_session.add(PadMemberStore(pad_id=pad.id, user_id=viewer, role="viewer"))
    await integration_session.commit()

    def edit(args, user=owner):
        return mcp._tool_edit_pad({"pad_id": str(pad.id), "confirm": True, **args}, user, integration_session)

    async def versions():
        rows = (await integration_session.execute(
            select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars().all()
        return [(row.snapshot_reason, (row.data or {}).get("content")) for row in rows]

    first = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner, integration_session)
    done = await edit({"edits": [{"old_text": "Étape A", "new_text": "Étape A1"}],
                       "expected_updated_at": first["updated_at"]})
    after = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner, integration_session)
    assert after["content"] == "Titre\n\nÉtape A1 puis étape B.\n"
    assert after["updated_at"] == done["updated_at"] != first["updated_at"]
    assert await versions() == [("mcp_edit_pad", "Titre\n\nÉtape A puis étape B.\n")]

    # stale updated_at -> conflict, nothing written, no new snapshot
    with pytest.raises(ValueError, match="conflict"):
        await edit({"edits": [{"old_text": "Titre", "new_text": "X"}], "expected_updated_at": first["updated_at"]})
    # text must exist and be unique
    with pytest.raises(ValueError, match="not found"):
        await edit({"edits": [{"old_text": "absent", "new_text": "x"}], "expected_updated_at": after["updated_at"]})
    with pytest.raises(ValueError, match="occurs 2 times"):
        await edit({"edits": [{"old_text": "tape", "new_text": "x"}], "expected_updated_at": after["updated_at"]})
    # a pad can never be emptied
    with pytest.raises(ValueError, match="empty"):
        await edit({"edits": [{"old_text": after["content"], "new_text": "  "}], "expected_updated_at": after["updated_at"]})
    # confirm is enforced by the handler itself, not only by argument validation
    with pytest.raises(ValueError, match="confirm"):
        await mcp._tool_edit_pad({"pad_id": str(pad.id), "edits": [{"old_text": "Titre", "new_text": "T"}],
                                  "expected_updated_at": after["updated_at"], "confirm": False}, owner, integration_session)
    # a read-only member cannot edit and leaves no trace
    with pytest.raises(ValueError, match="Not authorized"):
        await edit({"edits": [{"old_text": "Titre", "new_text": "T"}], "expected_updated_at": after["updated_at"]}, viewer)
    # only documents
    board = await _pad(integration_session, owner, "Board", "kanban", {"columns": []})
    with pytest.raises(ValueError, match="only supports document"):
        await mcp._tool_edit_pad({"pad_id": str(board.id), "edits": [{"old_text": "a", "new_text": "b"}], "confirm": True,
                                  "expected_updated_at": datetime.now(timezone.utc).isoformat()}, owner, integration_session)

    assert len(await versions()) == 1
    final = await mcp._tool_read_pad({"pad_id": str(pad.id)}, owner, integration_session)
    assert final["content"] == after["content"] and final["updated_at"] == after["updated_at"]


@pytest.mark.integration
async def test_versions_saved_before_mcp_edits_are_never_pruned(integration_session):
    from sqlalchemy import select
    from database.models.version_model import PadVersion
    owner = await _user(integration_session, "o")

    async def history(protected):
        pad = await _pad(integration_session, owner, "Historique", "document", {"content": "x"})
        if protected:
            await PadVersion.create(integration_session, pad.id, {"content": "avant édition"},
                                    pad_type="document", reason="mcp_edit_pad")
        await PadVersion.create(integration_session, pad.id, {"content": "piège LIKE"},
                                pad_type="document", reason="mcpXauto")
        for index in range(55):
            await PadVersion.create(integration_session, pad.id, {"content": str(index)}, pad_type="document", reason="auto")
        return [row.snapshot_reason for row in (await integration_session.execute(
            select(PadVersion).where(PadVersion.pad_id == pad.id))).scalars().all()]

    with_edit, control = await history(protected=True), await history(protected=False)
    assert with_edit.count("mcp_edit_pad") == 1        # the protected snapshot survives 56 later versions
    assert "mcpXauto" not in with_edit                 # `_` is not a LIKE wildcard: ordinary reasons stay prunable
    assert with_edit.count("auto") == control.count("auto")  # ordinary retention is unchanged


@pytest.mark.integration
async def test_write_note_files_in_a_folder_and_organize_pad_never_touches_content(integration_session, monkeypatch):
    import services.pad_indexing as pad_indexing
    owner, stranger = await _user(integration_session, "o"), await _user(integration_session, "x")

    class _Worker:
        async def stop_processing_pad(self, *_a, **_k):
            return None

    async def _instance():
        return _Worker()

    import workers.canvas_worker as cw
    monkeypatch.setattr(cw.CanvasWorker, "get_instance", staticmethod(_instance))
    monkeypatch.setattr(pad_indexing, "ENABLED", False)

    created = await mcp._tool_write_note({"title": "Fiche Luciole", "content": "# Luciole\nJeu Godot.",
                                          "tags": ["projet:luciole"], "folder": "Projets"}, owner, integration_session)
    assert created["folder"] == "Projets"
    listing = await mcp._tool_list_pads({"folder": "Projets", "tag": "projet:luciole"}, owner, integration_session)
    assert [p["pad_id"] for p in listing["pads"]] == [created["pad_id"]]
    pad = listing["pads"][0]

    doc = await mcp._tool_read_pad({"pad_id": created["pad_id"]}, owner, integration_session)
    moved = await mcp._tool_organize_pad({"pad_id": created["pad_id"], "expected_updated_at": pad["updated_at"],
                                          "folder": "Projets/Jeux", "add_tags": ["jeu", "projet:luciole"]},
                                         owner, integration_session)
    assert moved["folder"] == "Projets/Jeux" and moved["tags"] == ["projet:luciole", "jeu"]  # no duplicate, none removed
    after = await mcp._tool_read_pad({"pad_id": created["pad_id"]}, owner, integration_session)
    assert after["content"] == doc["content"]                                               # content untouched

    with pytest.raises(ValueError, match="conflict"):                                      # stale updated_at refused
        await mcp._tool_organize_pad({"pad_id": created["pad_id"], "expected_updated_at": pad["updated_at"],
                                      "folder": "Ailleurs"}, owner, integration_session)
    with pytest.raises(ValueError, match="not found or access denied"):                    # read boundary
        await mcp._tool_organize_pad({"pad_id": created["pad_id"], "expected_updated_at": moved["updated_at"],
                                      "folder": "Ailleurs"}, stranger, integration_session)


@pytest.mark.parametrize("args,expected", [
    ({}, 20),
    ({"limit": 7}, 7),
    ({"limit": 100}, 100),
    ({"limit": 500}, 100),  # defensive cap even outside RPC validation
])
async def test_list_recent_limits_sql_and_returns_newest_first(args, expected):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    class LocalSession(Session):
        async def execute(self, statement):
            # A Python slice after fetching the whole library would also
            # produce the right response, so check the SQL boundary too.
            sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
            assert sql.strip().endswith(f"LIMIT {expected}")
            return super().execute(statement)

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
        conn.execute(text(
            "CREATE TABLE pad_ws.pads (id, display_name, pad_type, tags, "
            "updated_at, source_url, folder, workspace_id, sharing_policy, "
            "verified_by_name, verified_at, verification_expires_at, "
            "verified_version_id, verification_stale_at)"
        ))
        conn.execute(text(
            "INSERT INTO pad_ws.pads (id, display_name, updated_at, sharing_policy) "
            "VALUES (:id, :title, datetime('2026-01-01', :delta), 'public')"
        ), [
            {"id": uuid4().hex, "title": str(i), "delta": f"+{i} seconds"}
            for i in range(125)
        ])
        # Public-only predicate avoids PostgreSQL-specific membership SQL.
        with LocalSession(conn) as session:
            result = await mcp._tool_list_recent(args, None, session)
    assert [pad["title"] for pad in result["pads"]] == [
        str(i) for i in range(124, 124 - expected, -1)
    ]


@pytest.mark.integration
async def test_page_blocks_are_private_and_paginated(integration_session):
    from types import SimpleNamespace
    from fastapi import Response
    from routers.templates_router import template_pages

    session = integration_session
    owner, stranger = await _user(session, "owner"), await _user(session, "stranger")
    host = await _pad(session, owner, "Source", "document", {})
    await _pad(session, stranger, "Secret", "document", {}, tags=["dummy"])
    for i in range(11):
        await _pad(session, owner, f"Page {i}", "document", {}, tags=["dummy"])
    for tag in (None, "dummy"):
        hidden = await template_pages(host.id, Response(), tag, 0, SimpleNamespace(id=stranger), session)
        assert hidden == {"pages": [], "has_more": False}
        first = await template_pages(host.id, Response(), tag, 0, SimpleNamespace(id=owner), session)
        last = await template_pages(host.id, Response(), tag, 1, SimpleNamespace(id=owner), session)
        assert first["has_more"] and not last["has_more"]
        assert {p["title"] for p in first["pages"] + last["pages"]} == {
            f"Page {i}" for i in range(11)
        }
