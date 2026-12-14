"""Tolerant pad-content schema tests (phase D).

Fixtures are anonymized copies of the real shapes produced by the
frontend pad components and by ``_initial_data`` in pad_writes.
"""

import logging

from domain.pad_schema import (
    PAD_DATA_MODELS,
    PAD_SCHEMA_VERSION,
    stamp_schema_version,
    validate_pad_data,
)

EXAMPLES = {
    "canvas": {
        "elements": [
            {"id": "el-1", "type": "rectangle", "x": 10, "y": 20,
             "strokeColor": "#1e1e1e", "customData": {"anything": True}},
            {"id": "el-2", "type": "text", "text": "bonjour"},
        ],
        "files": {},
        "appState": {"user-uuid": {"viewBackgroundColor": "#fafafa"}},
    },
    "document": {"content": "# Titre\n\nTexte [[lien]]", "format": "markdown"},
    "kanban": {
        "columns": [
            {"id": "col-1", "title": "À faire", "cards": [
                {"id": "c-1", "title": "Carte", "desc": "détail",
                 "priority": "high", "dueDate": "2026-12-20",
                 "labels": ["urgent"], "color": "#f38ba8",
                 "fields": [{"fieldId": "f-1", "value": 3}],
                 "attachments": [{"id": "a-1", "name": "doc.pdf", "url": "/files/doc.pdf"}]},
            ]},
            {"id": "col-2", "title": "En cours", "cards": []},
        ],
        "fieldSchema": [{"id": "f-1", "name": "Points", "type": "number"}],
        "cardTemplates": [{"id": "t-1", "name": "Bug", "card": {"title": "Bug: "}}],
    },
    "gantt": {
        "tasks": [
            {"id": "g-1", "name": "Phase A", "start": "2026-12-14",
             "end": "2026-12-15", "progress": 80, "priority": "medium",
             "dependencies": [], "milestone": False},
            {"id": "g-2", "name": "Livraison", "start": "2026-12-16",
             "end": "2026-12-16", "progress": 0, "milestone": True,
             "dependencies": ["g-1"]},
        ],
        "fieldSchema": [{"id": "f-1", "name": "Équipe", "type": "select",
                         "options": ["A", "B"]}],
    },
    "latex": {"source": "\\documentclass{article}\n\\begin{document}Salut\\end{document}"},
    "database": {
        "columns": [{"id": "col-a", "name": "Nom"}, {"id": "col-b", "name": "Note"}],
        "rows": [{"id": "r-1", "cells": {"col-a": "Exemple", "col-b": "18"}}],
        "groupBy": None,
    },
    "dashboard": {"widgets": [{"id": "w-1", "type": "heatmap"}], "layout": None},
}


def test_all_types_have_models():
    assert set(PAD_DATA_MODELS) == set(EXAMPLES)


def test_realistic_examples_validate_clean():
    for pad_type, data in EXAMPLES.items():
        assert validate_pad_data(pad_type, data) == [], pad_type


def test_initial_data_shapes_validate_clean():
    # Exactly what _initial_data produces at creation time.
    assert validate_pad_data("document", {"content": "", "format": "markdown"}) == []
    assert validate_pad_data("kanban", {"columns": [
        {"id": "col-1", "title": "À faire", "cards": []}]}) == []
    assert validate_pad_data("gantt", {"tasks": []}) == []
    assert validate_pad_data("latex", {"source": ""}) == []
    assert validate_pad_data("database", {"columns": [], "rows": [], "groupBy": None}) == []
    assert validate_pad_data("canvas", {"files": {}, "elements": [], "appState": {}}) == []


def test_unknown_keys_are_accepted_silently():
    data = {"content": "x", "format": "markdown", "futureField": {"nested": [1, 2]}}
    assert validate_pad_data("document", data) == []


def test_mismatch_warns_but_never_raises(caplog):
    bad = {"columns": [{"id": "col-1", "cards": "not-a-list"}]}  # title missing too
    with caplog.at_level(logging.WARNING, logger="domain.pad_schema"):
        warnings = validate_pad_data("kanban", bad, pad_id="pad-123")
    assert warnings
    assert any("cards" in w for w in warnings)
    assert "accepted" in caplog.text


def test_non_dict_and_unknown_type_warn():
    assert validate_pad_data("document", "raw string")
    assert validate_pad_data("terminal", {"whatever": 1})
    assert validate_pad_data(None, EXAMPLES["canvas"]) == []  # defaults to canvas


def test_bad_schema_version_warns():
    assert validate_pad_data("latex", {"source": "", "schema_version": "one"})
    assert validate_pad_data("latex", {"source": "", "schema_version": 1}) == []


def test_stamp_schema_version():
    assert stamp_schema_version({"source": ""})["schema_version"] == PAD_SCHEMA_VERSION
    # Future versions are preserved, payload otherwise untouched.
    future = {"source": "", "schema_version": PAD_SCHEMA_VERSION + 5}
    assert stamp_schema_version(future) is future
    original = {"source": ""}
    stamp_schema_version(original)
    assert "schema_version" not in original  # no mutation of caller's dict
