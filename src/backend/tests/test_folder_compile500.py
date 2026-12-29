"""Folder compiler (#500): hard rule is every affirmation is a verbatim
excerpt of its own source pad, or the section is an explicit hole.

Unit tests (no DB, no network, no model) pin ``services/folder_compile.py``,
the pure, deterministic composer: a dummy folder of plain Python dicts
stands in for pads, and a plan is just a list of section titles -- no
Ollama call anywhere, server or client side (see that module's
docstring for why: composition is extractive, not generative).

Integration tests (real PostgreSQL, skip without TEST_DATABASE_URL --
see AGENTS.md) prove the access boundary end to end through
``application.folder_compile``/``routers/folder_compile_router.py``:
owner, folder member (viewer), and a stranger with zero access.
"""
from __future__ import annotations

from services.folder_compile import (
    MAX_CITATIONS_PER_SECTION,
    MAX_PADS,
    MAX_SECTIONS,
    compile_sections,
)

BUDGET_LOW = {
    "id": "pad-budget-low",
    "title": "Cahier des charges",
    "content": "Le budget prevu pour le projet est de 5000 euros selon le cahier des charges initial.",
}
BUDGET_HIGH = {
    "id": "pad-budget-high",
    "title": "Compte-rendu de reunion",
    "content": "Lors de la reunion de cadrage, le budget annonce etait de 12000 euros pour ce meme projet.",
}
UNRELATED = {
    "id": "pad-unrelated",
    "title": "Notes diverses",
    "content": "Ceci est une note sans aucun rapport avec le sujet du dossier.",
}

DUMMY_FOLDER = [BUDGET_LOW, BUDGET_HIGH, UNRELATED]


# --- every affirmation is cited, or the section is a hole ----------------

def test_section_with_matching_pads_cites_verbatim_passages():
    result = compile_sections(DUMMY_FOLDER, ["Budget du projet"])
    section = result["sections"][0]
    assert section["status"] == "ok"
    assert len(section["bullets"]) >= 1
    for bullet in section["bullets"]:
        citation = bullet["citation"]
        pad = next(p for p in DUMMY_FOLDER if p["id"] == citation["pad_id"])
        # The hard rule: the quote is an exact substring of its own pad,
        # at the offsets it claims -- never a paraphrase, never invented.
        assert pad["content"][citation["start"]:citation["end"]] == citation["quote"]
        assert citation["quote"] in pad["content"]


def test_planted_hole_section_with_no_source_in_the_folder_is_flagged():
    """The mandatory proof (#500): a plan section about a topic that
    appears in none of the dummy folder's pads must surface in
    ``holes``, not be silently dropped or guessed at."""
    plan = ["Budget du projet", "Analyse de la concurrence internationale xyzzy"]
    result = compile_sections(DUMMY_FOLDER, plan)
    assert "Analyse de la concurrence internationale xyzzy" in result["holes"]
    hole_section = next(
        s for s in result["sections"]
        if s["title"] == "Analyse de la concurrence internationale xyzzy"
    )
    assert hole_section["status"] == "hole"
    assert hole_section["bullets"] == []


def test_section_with_no_keywords_at_all_is_a_hole_not_a_crash():
    # Title made only of stopwords: no term survives query_terms().
    result = compile_sections(DUMMY_FOLDER, ["de la et le"])
    assert result["holes"] == ["de la et le"]


def test_empty_folder_makes_every_section_a_hole():
    result = compile_sections([], ["Budget du projet", "Planning"])
    assert set(result["holes"]) == {"Budget du projet", "Planning"}
    assert result["pads_cited"] == 0


# --- contradictions: narrow, explicit numeric heuristic -------------------

def test_disagreeing_numbers_across_pads_flag_a_contradiction():
    result = compile_sections(DUMMY_FOLDER, ["Budget du projet"])
    assert len(result["contradictions"]) == 1
    contradiction = result["contradictions"][0]
    assert contradiction["section"] == "Budget du projet"
    pad_ids = {c["pad_id"] for c in contradiction["citations"]}
    assert pad_ids == {"pad-budget-low", "pad-budget-high"}


def test_agreeing_numbers_do_not_flag_a_contradiction():
    same_number_twice = [
        {"id": "a", "title": "A", "content": "Le budget du projet est de 5000 euros."},
        {"id": "b", "title": "B", "content": "On confirme un budget de 5000 euros pour le projet."},
    ]
    result = compile_sections(same_number_twice, ["Budget du projet"])
    assert result["contradictions"] == []


def test_single_source_section_cannot_be_a_contradiction():
    result = compile_sections([BUDGET_LOW], ["Budget du projet"])
    assert result["contradictions"] == []


# --- bounds: never proportional to an unbounded input ----------------------

def test_plan_is_capped_at_max_sections_and_flagged_truncated():
    plan = [f"Section {i} budget" for i in range(MAX_SECTIONS + 5)]
    result = compile_sections(DUMMY_FOLDER, plan)
    assert len(result["plan"]) == MAX_SECTIONS
    assert result["sections_truncated"] is True


def test_pads_are_capped_at_max_pads_and_flagged_truncated():
    many_pads = [
        {"id": f"pad-{i}", "title": f"Pad {i}", "content": f"Le budget du projet numero {i} est de 1 euro."}
        for i in range(MAX_PADS + 10)
    ]
    result = compile_sections(many_pads, ["Budget du projet"])
    assert result["pads_considered"] == MAX_PADS
    assert result["pads_truncated"] is True


def test_citations_per_section_are_capped():
    many_pads = [
        {"id": f"pad-{i}", "title": f"Pad {i:03d}", "content": f"Le budget du projet est de {i} euros selon ce document."}
        for i in range(MAX_CITATIONS_PER_SECTION + 10)
    ]
    result = compile_sections(many_pads, ["Budget du projet"])
    assert len(result["sections"][0]["bullets"]) == MAX_CITATIONS_PER_SECTION


def test_blank_plan_entries_are_dropped_not_counted_as_holes():
    result = compile_sections(DUMMY_FOLDER, ["", "   ", "Budget du projet"])
    assert result["plan"] == ["Budget du projet"]


# --- determinism: same input, same output ----------------------------------

def test_compilation_is_deterministic_across_runs():
    first = compile_sections(DUMMY_FOLDER, ["Budget du projet", "Planning"])
    second = compile_sections(DUMMY_FOLDER, ["Budget du projet", "Planning"])
    assert first == second


def test_no_network_or_model_dependency(monkeypatch):
    """Guard against a future regression that wires in an LLM: the
    compiler must work with network access poisoned."""
    import socket

    def _boom(*_args, **_kwargs):
        raise AssertionError("compile_sections must never touch the network")

    monkeypatch.setattr(socket, "socket", _boom)
    result = compile_sections(DUMMY_FOLDER, ["Budget du projet"])
    assert result["sections"][0]["status"] == "ok"


# --- request payload caps (routers/folder_compile_router.py) --------------

def test_compile_request_rejects_too_many_plan_sections():
    import pytest
    from pydantic import ValidationError as PydanticValidationError

    from routers.folder_compile_router import CompileRequest

    with pytest.raises(PydanticValidationError):
        CompileRequest(plan=["Section"] * (MAX_SECTIONS + 1))
    ok = CompileRequest(plan=["Section"] * MAX_SECTIONS)
    assert len(ok.plan) == MAX_SECTIONS


def test_compile_request_rejects_overlong_section_title():
    import pytest
    from pydantic import ValidationError as PydanticValidationError

    from routers.folder_compile_router import CompileRequest
    from services.folder_compile import MAX_SECTION_TITLE_CHARS

    with pytest.raises(PydanticValidationError):
        CompileRequest(plan=["x" * (MAX_SECTION_TITLE_CHARS + 1)])
    ok = CompileRequest(plan=["x" * MAX_SECTION_TITLE_CHARS])
    assert len(ok.plan[0]) == MAX_SECTION_TITLE_CHARS


def test_compile_request_requires_at_least_one_section():
    import pytest
    from pydantic import ValidationError as PydanticValidationError

    from routers.folder_compile_router import CompileRequest

    with pytest.raises(PydanticValidationError):
        CompileRequest(plan=[])
