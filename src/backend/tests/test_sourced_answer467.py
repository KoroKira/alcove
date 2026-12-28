"""Sourced Cmd+K answers (#467): extractive composition, citations,
explicit refusal on weak/absent sources, hard bounds.

Retrieval rights are inherited from the two authorized halves
(lexical RAG readable_filter, #466 attachment parent-pad boundary),
each covered by its own suite; here the composition contract and
the endpoint glue (with retrieval stubbed) are pinned.
"""

import asyncio
from uuid import uuid4

from services.sourced_answer import (
    MAX_CITATIONS,
    MAX_EXCERPT_CHARS,
    compose_answer,
    sourced_answer,
)

TERMS = {"portail": ("portail",), "code": ("code",)}


def pad_hit(coverage=1.0, text="Le code du portail est 4213.", pad_id=None):
    return {"pad_id": pad_id or str(uuid4()), "pad_name": "Maison",
            "chunk_text": text, "score": coverage}


def att_hit(coverage=1.0, page=2):
    pid = str(uuid4())
    return {"pad_id": pid, "source_pad_id": pid, "pad_name": "Cours",
            "attachment_name": "referentiel.pdf", "mime": "application/pdf",
            "page": page, "section": None,
            "excerpt": "Le code du portail figure au referentiel.",
            "coverage": coverage}


def test_answer_cites_only_strong_passages_numbered():
    out = compose_answer("code portail ?", TERMS,
                         [pad_hit(1.0), pad_hit(0.5, "portail seul")],
                         [att_hit(1.0)])
    assert out["status"] == "ok"
    assert [c["n"] for c in out["citations"]] == [1, 2, 3]
    kinds = {c["kind"] for c in out["citations"]}
    assert kinds == {"pad", "attachment"}
    att = next(c for c in out["citations"] if c["kind"] == "attachment")
    assert att["page"] == 2 and att["attachment_name"] == "referentiel.pdf"


def test_weak_or_absent_sources_refuse_explicitly():
    assert compose_answer("x", TERMS, [], [])["status"] == "insufficient"
    weak = compose_answer("x", TERMS, [pad_hit(0.49)], [att_hit(0.25)])
    assert weak["status"] == "insufficient" and weak["citations"] == []


def test_bounds_and_dedupe_and_excerpt_cap():
    hits = [pad_hit(1.0, "mot " * 400, pad_id=str(uuid4()))
            for _ in range(50)]
    hits.append(hits[0])  # exact duplicate
    out = compose_answer("x", TERMS, hits, [])
    assert len(out["citations"]) == MAX_CITATIONS
    assert all(len(c["excerpt"]) <= MAX_EXCERPT_CHARS + 1
               for c in out["citations"])


def test_data_uri_never_shipped_in_excerpt():
    hit = pad_hit(1.0, "avant data:application/pdf;base64," + "A" * 500 + " apres")
    out = compose_answer("x", TERMS, [hit], [])
    assert "base64" not in out["citations"][0]["excerpt"]


def test_endpoint_glue_merges_attachment_term_coverage(monkeypatch):
    import routers.ai.rag as rag
    import services.attachment_search as att

    async def fake_lexical(session, user_id, scope, query):
        return [pad_hit(1.0)]

    chunk = att_hit(0)  # coverage recomputed by the glue
    calls = []

    async def fake_search(session, user_id, term, limit=8, workspace_id=None):
        calls.append(term)
        return [{k: v for k, v in chunk.items() if k != "coverage"}]

    monkeypatch.setattr(rag, "_lexical_matches", fake_lexical)
    monkeypatch.setattr(att, "search_attachments", fake_search)
    out = asyncio.run(sourced_answer(None, uuid4(), "code du portail ?"))
    assert out["status"] == "ok"
    assert sorted(calls) == ["code", "portail"]
    att_c = next(c for c in out["citations"] if c["kind"] == "attachment")
    assert att_c["coverage"] == 1.0


def test_no_content_terms_refuses_without_retrieval():
    out = asyncio.run(sourced_answer(None, uuid4(), "le la les ?"))
    assert out["status"] == "insufficient" and out["citations"] == []


def test_anchor_term_must_be_in_citation():
    terms = {"code": ("code",), "portail": ("portail",),
             "zanzibarmy7": ("zanzibarmy7",)}
    generic = pad_hit(0.66, "Le code du portail est ailleurs.")
    anchored = pad_hit(0.66, "Le code du portail zanzibarmy7 est 4213.")
    out = compose_answer("code portail zanzibarmy7 ?", terms,
                         [generic, anchored], [])
    assert [c["excerpt"] for c in out["citations"]] == [anchored["chunk_text"]]
    only_generic = compose_answer("x", terms, [generic], [])
    assert only_generic["status"] == "insufficient"
