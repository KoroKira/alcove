"""Fresh-note retrieval (launch audit 2026-12-17).

A document typed in the UI ~20 min before asking the chat was not found:
browser indexing is manual only, UI saves never scheduled server indexing,
exact-word search only looked at indexed chunks, and the 0.3 semantic floor
sat below the nomic noise band (unrelated French text ~0.46-0.55), so an
unrelated kanban was returned instead of the exact fresh note / no source.
"""
import math
from types import SimpleNamespace
from uuid import uuid4

import pytest

from services.hybrid_search import (
    PadCandidate, excerpt_around, fuse, matched_terms, query_terms,
    score_lexical, score_semantic,
)

QUESTION = "Quel est le mot de passe du zèbre audit ?"
FRESH_TEXT = "Le mot de passe du zèbre audit est XYZZY-1234."


# ── unit: ranking ────────────────────────────────────────────────────────────

def test_semantic_only_noise_is_excluded_but_exact_words_are_kept():
    # Cosine 0.51 = measured nomic score of kanban boilerplate vs the audit
    # question; the fresh note has no embedding yet, only exact words.
    kanban = PadCandidate("kanban", "New kanban",
                          chunks=[("Todo Doing Done Nouvelle carte", [0.51, math.sqrt(1 - 0.51 ** 2)])])
    fresh = PadCandidate("fresh", "New document", exact_text=FRESH_TEXT)
    pads = [kanban, fresh]
    score_semantic([1.0, 0.0], pads)
    score_lexical(query_terms(QUESTION), pads)
    top = fuse(pads, 5)
    assert [c.pad_id for c in top] == ["fresh"]
    assert "XYZZY-1234" in top[0].best_chunk


def test_accentless_query_matches_accented_live_text():
    terms = query_terms("mot de passe zebre audit")
    assert matched_terms(FRESH_TEXT, terms) == ["mot", "passe", "zebre", "audit"]
    assert "XYZZY-1234" in excerpt_around("x " * 800 + FRESH_TEXT, terms)


def test_strong_semantic_paraphrase_still_ranks_without_exact_words():
    pad = PadCandidate("p", "Note", chunks=[("identifiants secrets du test", [0.72, math.sqrt(1 - 0.72 ** 2)])])
    score_semantic([1.0, 0.0], [pad])
    score_lexical(query_terms(QUESTION), [pad])
    assert [c.pad_id for c in fuse([pad], 5)] == ["p"]


# ── integration: real PostgreSQL ─────────────────────────────────────────────

async def _user(session):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"fresh-{uid}", email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, pad_type, data):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name, data=data,
                   pad_type=pad_type, sharing_policy="private", whitelist=[])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    return pad


async def _audit_workspace(session, owner):
    """Indexed unrelated kanban (weak cosine) + fresh unindexed document."""
    from database.models.embedding_model import PadEmbedding
    kanban = await _pad(session, owner, "New kanban", "kanban", {"columns": [
        {"id": "c", "title": "Todo", "cards": [{"id": "1", "title": "Nouvelle carte"}]}]})
    session.add(PadEmbedding(
        pad_id=kanban.id, chunk_index=0, chunk_text="Todo Nouvelle carte",
        embedding_vec=[0.51, math.sqrt(1 - 0.51 ** 2)] + [0.0] * 766))
    fresh = await _pad(session, owner, "New document", "document", {"content": FRESH_TEXT})
    await session.commit()
    return kanban, fresh


@pytest.mark.integration
async def test_mcp_search_finds_fresh_unindexed_note_and_excludes_kanban(
        integration_session, monkeypatch):
    import routers.mcp_router as mcp
    owner = await _user(integration_session)
    kanban, fresh = await _audit_workspace(integration_session, owner)

    async def embedding(*_a, **_k):
        return [1.0, 0.0] + [0.0] * 766
    monkeypatch.setattr(mcp, "_embed_query", embedding)

    found = await mcp._tool_search_pads({"query": QUESTION}, owner, integration_session)
    assert [r["pad_id"] for r in found["results"]] == [str(fresh.id)]
    assert "XYZZY-1234" in found["results"][0]["chunk_text"]
    assert str(kanban.id) not in {r["pad_id"] for r in found["results"]}


@pytest.mark.integration
async def test_chat_knn_finds_fresh_unindexed_note_and_excludes_kanban(integration_session):
    from routers.ai.rag import KnnRequest, knn
    owner, stranger = await _user(integration_session), await _user(integration_session)
    kanban, fresh = await _audit_workspace(integration_session, owner)

    found = await knn(
        KnnRequest(query_embedding=[1.0, 0.0] + [0.0] * 766, query=QUESTION),
        SimpleNamespace(id=owner), integration_session)
    assert [r["pad_id"] for r in found["results"]] == [str(fresh.id)]
    assert "XYZZY-1234" in found["results"][0]["chunk_text"]

    # Read boundary: another user gets neither the fresh note nor the kanban.
    other = await knn(
        KnnRequest(query_embedding=[1.0, 0.0] + [0.0] * 766, query=QUESTION),
        SimpleNamespace(id=stranger), integration_session)
    assert other["results"] == []


@pytest.mark.integration
async def test_ui_document_save_schedules_server_indexing(integration_session, monkeypatch):
    import services.pad_indexing as pad_indexing
    from domain.pad import Pad
    from routers.pad_router import DocSaveRequest, save_doc_content

    owner = await _user(integration_session)
    store = await _pad(integration_session, owner, "Note", "document", {"content": "avant"})
    scheduled = []
    monkeypatch.setattr(pad_indexing, "schedule_pad_indexing", scheduled.append)
    # The webhook fan-out is not under test; its background task would bind
    # the global engine pool to this test's event loop and break later
    # integration tests running on their own loops.
    import routers.pad_router as pad_router
    monkeypatch.setattr(pad_router, "schedule_pad_event", lambda *a, **k: None)

    pad = await Pad.get_by_id(integration_session, store.id)
    await save_doc_content(
        DocSaveRequest(content=FRESH_TEXT),
        (pad, SimpleNamespace(id=owner)),
        integration_session,
    )
    assert scheduled == [store.id]


@pytest.mark.integration
async def test_filtered_chat_excludes_other_pads_and_strangers(integration_session):
    from datetime import datetime, timezone
    from services.chat_filters import ChatFilters
    from services.sourced_answer import sourced_answer

    session = integration_session
    owner, stranger = await _user(session), await _user(session)
    for tag, folder, day in [
        ("secret", "Lab", 1), ("other", "Lab", 1), ("secret", "Other", 1), ("secret", "Lab", 2),
    ]:
        pad = await _pad(session, owner, "Portail", "document", {"content": "portail code"})
        pad.tags, pad.folder = [tag], folder
        pad.created_at = datetime(2026, 12, day, 19, tzinfo=timezone.utc)
        if (tag, folder, day) == ("secret", "Lab", 1):
            expected = str(pad.id)
    await session.commit()
    filters = ChatFilters(tag="secret", folder="Lab", since="2026-12-01", until="2026-12-01")
    result = await sourced_answer(session, owner, "portail", filters=filters)
    assert [c["pad_id"] for c in result["citations"]] == [expected]
    denied = await sourced_answer(session, stranger, "portail", filters=filters)
    assert denied["status"] == "insufficient" and denied["citations"] == []
