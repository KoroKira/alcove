"""Unit tests for dashboard mini-previews (services.pad_preview)."""

from services.pad_preview import build_pad_summary


def test_kanban_summary_truncates_columns_and_cards():
    data = {"columns": [
        {"title": "À faire", "cards": [{"title": "A"}, {"title": "B"}, {"title": "C"}]},
        {"title": "En cours", "cards": [{"title": "D"}]},
        {"title": "Fait", "cards": []},
        {"title": "Archive", "cards": [{"title": "E"}]},
    ]}
    summary = build_pad_summary("kanban", data)
    assert summary["total"] == 5
    assert [c["title"] for c in summary["columns"]] == ["À faire", "En cours", "Fait"]
    assert summary["columns"][0] == {"title": "À faire", "count": 3, "cards": ["A", "B"]}


def test_kanban_without_cards_is_empty():
    assert build_pad_summary("kanban", {"columns": [{"title": "À faire", "cards": []}]}) is None
    assert build_pad_summary("kanban", {}) is None


def test_gantt_summary_keeps_first_tasks_with_dates():
    data = {"tasks": [
        {"name": "Design", "start": "2026-12-01T00:00:00", "end": "2026-12-05"},
        {"name": "", "start": "2026-12-06", "end": "2026-12-07"},
        {"name": "Build", "start": "2026-12-08", "end": "2026-12-12"},
    ]}
    summary = build_pad_summary("gantt", data)
    assert summary == {
        "kind": "gantt",
        "total": 2,
        "tasks": [
            {"name": "Design", "start": "2026-12-01", "end": "2026-12-05"},
            {"name": "Build", "start": "2026-12-08", "end": "2026-12-12"},
        ],
    }
    assert build_pad_summary("gantt", {"tasks": []}) is None


def test_canvas_summary_collects_text_labels():
    data = {"elements": [
        {"type": "rectangle", "label": {"text": "API"}},
        {"type": "text", "text": "Note libre"},
        {"type": "arrow"},
    ]}
    summary = build_pad_summary("canvas", data)
    assert summary == {"kind": "canvas", "total": 3, "labels": ["API", "Note libre"]}
    assert build_pad_summary("canvas", {"elements": []}) is None


def test_latex_summary_skips_preamble_and_blank_lines():
    data = {"source": "\\documentclass{article}\n\n\\section{Intro}\nTexte.\n"}
    summary = build_pad_summary("latex", data)
    assert summary == {"kind": "latex", "lines": ["\\section{Intro}", "Texte."]}
    assert build_pad_summary("latex", {"source": "  "}) is None


def test_database_summary_maps_cells_to_columns():
    data = {
        "columns": [{"id": "c1", "name": "Nom"}, {"id": "c2", "name": "Prix"}],
        "rows": [
            {"cells": {"c1": "Vis", "c2": 3}},
            {"cells": {"c1": "Écrou", "c2": 1}},
            {"cells": {"c1": "Rondelle", "c2": 0.5}},
        ],
    }
    summary = build_pad_summary("database", data)
    assert summary == {
        "kind": "database",
        "total": 3,
        "columns": ["Nom", "Prix"],
        "rows": [["Vis", "3"], ["Écrou", "1"]],
    }
    assert build_pad_summary("database", {"columns": [], "rows": []}) is None


def test_document_and_garbage_have_no_summary():
    assert build_pad_summary("document", {"content": "hello"}) is None
    assert build_pad_summary("kanban", None) is None
    assert build_pad_summary("kanban", {"columns": "nope"}) is None
    assert build_pad_summary("unknown", {"x": 1}) is None


def test_long_text_is_clipped():
    summary = build_pad_summary("canvas", {"elements": [{"text": "x" * 200}]})
    assert len(summary["labels"][0]) <= 80
    assert summary["labels"][0].endswith("…")


def test_canvas_summary_ignores_deleted_elements():
    # Erased elements stay in the scene for undo; they are not content.
    assert build_pad_summary("canvas", {"elements": [
        {"type": "text", "text": "Effacé", "isDeleted": True},
        {"type": "freedraw", "isDeleted": True},
    ]}) is None
    summary = build_pad_summary("canvas", {"elements": [
        {"type": "text", "text": "Effacé", "isDeleted": True},
        {"type": "text", "text": "Gardé", "isDeleted": False},
        {"type": "arrow"},
    ]})
    assert summary == {"kind": "canvas", "total": 2, "labels": ["Gardé"]}
