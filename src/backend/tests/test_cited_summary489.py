"""Cited summary (#489): hard rule is server-side verbatim citation.

Unit tests (no DB) pin the only place that decides whether a bullet
ever reaches storage: services/cited_summary.py. A draft comes from an
untrusted browser-side Ollama call (see that module's docstring for
why Ollama itself is never mocked here -- it never runs server-side).
These tests stand in for it with plain Python draft objects carrying
whatever quotes a model might have claimed, including invented ones.

Integration tests (real PostgreSQL, skip without TEST_DATABASE_URL --
see AGENTS.md) would prove owner/editor/viewer/stranger behaviour and
version history end to end through routers/ai/cited_summary.py; out of
scope for this targeted lot (see REPORT.md).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from services.cited_summary import (
    build_citation,
    compose_cited_summary,
    locate_quote,
    validate_bullets,
)

SOURCE = (
    "Alcove est un espace de travail personnel. "
    "Les notes se capturent en un clic depuis le navigateur. "
    "Chaque résumé cite un passage exact de la source."
)


def _draft(text: str, quotes: list[str]) -> SimpleNamespace:
    return SimpleNamespace(text=text, quotes=quotes)


# --- locate_quote / build_citation (no DB) -------------------------------

def test_locate_quote_finds_verbatim_passage():
    span = locate_quote(SOURCE, "Les notes se capturent en un clic")
    assert span is not None
    start, end = span
    assert SOURCE[start:end] == "Les notes se capturent en un clic"


def test_locate_quote_rejects_invented_text():
    assert locate_quote(SOURCE, "Les notes se tweetent automatiquement") is None


def test_locate_quote_rejects_paraphrase_even_if_close():
    # Close in meaning, not verbatim -- the hard rule is exact text.
    assert locate_quote(SOURCE, "les notes se capturent en un clic") is None  # case differs


def test_locate_quote_enforces_length_bounds():
    assert locate_quote(SOURCE, "court") is None  # below MIN_QUOTE_CHARS
    assert locate_quote(SOURCE, "x" * 500) is None  # above MAX_QUOTE_CHARS


def test_build_citation_carries_context_for_drift_tolerant_lookup():
    start, end = locate_quote(SOURCE, "un espace de travail personnel")
    citation = build_citation(SOURCE, start, end)
    assert citation["quote"] == "un espace de travail personnel"
    assert citation["prefix"] == SOURCE[max(0, start - 80):start]
    assert citation["suffix"] == SOURCE[end:end + 80]
    assert citation["start"] == start and citation["end"] == end


# --- validate_bullets: the hard rule in practice -------------------------

def test_validate_bullets_keeps_only_verified_citations():
    drafts = [
        _draft("Capture en un clic", ["Les notes se capturent en un clic"]),
        _draft("Fait des sandwiches", ["Alcove fait aussi des sandwiches"]),  # invented
    ]
    validated, rejected = validate_bullets(SOURCE, drafts)
    assert len(validated) == 1
    assert rejected == 1
    assert validated[0]["text"] == "Capture en un clic"
    assert validated[0]["citations"][0]["quote"] == "Les notes se capturent en un clic"


def test_validate_bullets_bullet_survives_if_any_quote_verifies():
    drafts = [_draft("Mixte", ["extrait invente completement faux", "espace de travail personnel"])]
    validated, rejected = validate_bullets(SOURCE, drafts)
    assert len(validated) == 1
    assert rejected == 0
    assert len(validated[0]["citations"]) == 1


def test_validate_bullets_drops_bullet_with_zero_valid_quotes():
    drafts = [_draft("Rien de verifiable", ["ceci n'existe nulle part dans la source"])]
    validated, rejected = validate_bullets(SOURCE, drafts)
    assert validated == []
    assert rejected == 1


def test_validate_bullets_dedupes_repeated_span():
    drafts = [_draft("Doublon", ["espace de travail personnel", "espace de travail personnel"])]
    validated, _ = validate_bullets(SOURCE, drafts)
    assert len(validated[0]["citations"]) == 1


# --- compose_cited_summary: the shape that gets persisted -----------------

def test_compose_ok_when_at_least_one_bullet_verifies():
    drafts = [
        _draft("Vrai", ["un espace de travail personnel"]),
        _draft("Invente", ["ceci n'apparait jamais dans la source"]),
    ]
    result = compose_cited_summary(SOURCE, "llama3.2", drafts)
    assert result["status"] == "ok"
    assert result["coverage"] == {"cited": 1, "total": 2}
    assert result["rejected"] == 1
    assert len(result["detailed"]) == 1
    assert result["short"] == result["detailed"][:3]


def test_compose_insufficient_when_every_quote_is_invented():
    drafts = [_draft("Tout invente", ["jamais present dans la source d'origine"])]
    result = compose_cited_summary(SOURCE, "llama3.2", drafts)
    assert result["status"] == "insufficient"
    assert result["short"] == [] and result["detailed"] == []
    assert result["coverage"] == {"cited": 0, "total": 1}
    assert result["rejected"] == 1


def test_compose_never_ships_a_bullet_without_a_citation():
    drafts = [_draft("Vrai", ["un espace de travail personnel"])]
    result = compose_cited_summary(SOURCE, "llama3.2", drafts)
    for bullet in result["detailed"]:
        assert len(bullet["citations"]) >= 1
        for citation in bullet["citations"]:
            assert citation["quote"] in SOURCE


def test_compose_handles_empty_source_without_crashing():
    result = compose_cited_summary("", "llama3.2", [_draft("x", ["anything at all here"])])
    assert result["status"] == "insufficient"


# --- request payload caps (routers/ai/cited_summary.py) -------------------

def test_cited_bullet_draft_rejects_quote_outside_length_bounds():
    from routers.ai.cited_summary import CitedBulletDraft

    with pytest.raises(ValidationError):
        CitedBulletDraft(text="x", quotes=["court"])  # below MIN_QUOTE_CHARS
    with pytest.raises(ValidationError):
        CitedBulletDraft(text="x", quotes=["y" * 500])  # above MAX_QUOTE_CHARS
    ok = CitedBulletDraft(text="x", quotes=["un extrait de longueur suffisante"])
    assert ok.quotes == ["un extrait de longueur suffisante"]


def test_cited_summary_draft_caps_bullet_count():
    from routers.ai.cited_summary import CitedBulletDraft, CitedSummaryDraft

    bullet = CitedBulletDraft(text="x", quotes=["un extrait de longueur suffisante"])
    with pytest.raises(ValidationError):
        CitedSummaryDraft(model="llama3.2", bullets=[bullet] * 11)  # above MAX_BULLETS
    ok = CitedSummaryDraft(model="llama3.2", bullets=[bullet] * 10)
    assert len(ok.bullets) == 10


def test_cited_summary_draft_requires_at_least_one_bullet():
    from routers.ai.cited_summary import CitedSummaryDraft

    with pytest.raises(ValidationError):
        CitedSummaryDraft(model="llama3.2", bullets=[])
