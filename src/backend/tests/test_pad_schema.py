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
    "sync_block": {
        "content": "Texte partagé [[lien]]", "format": "markdown",
        "sync_block": {"version": 1},
    },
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


# ── Hardened write validation (#27) ──────────────────────────────────────
#
# Write path is strict (new deviations reject), read path and legacy
# round-trips stay tolerant. Fixtures below are malformed variants of
# EXAMPLES, one or more per pad type.

import copy

import pytest

from domain.pad_schema import (
    PadDataValidationError,
    collect_pad_data_issues,
    enforce_pad_data,
    note_legacy_deviation,
)

MALFORMED = {
    # (pad_type, payload, expected issue path fragment)
    "document_content_not_str": (
        "document", {"content": 42, "format": "markdown"}, "content"),
    "document_bad_format": (
        "document", {"content": "x", "format": "docx"}, "format"),
    "kanban_columns_not_list": (
        "kanban", {"columns": {"col-1": {}}}, "columns"),
    "kanban_card_missing_title": (
        "kanban",
        {"columns": [{"id": "c1", "title": "A", "cards": [{"id": "k1"}]}]},
        "columns.0.cards.0.title"),
    "kanban_card_bad_priority": (
        "kanban",
        {"columns": [{"id": "c1", "title": "A", "cards": [
            {"id": "k1", "title": "T", "priority": "whenever"}]}]},
        "priority"),
    "kanban_card_labels_not_list": (
        "kanban",
        {"columns": [{"id": "c1", "title": "A", "cards": [
            {"id": "k1", "title": "T", "labels": "urgent"}]}]},
        "labels"),
    "kanban_card_bad_due_date": (
        "kanban",
        {"columns": [{"id": "c1", "title": "A", "cards": [
            {"id": "k1", "title": "T", "dueDate": "next friday"}]}]},
        "dueDate"),
    "kanban_duplicate_card_id": (
        "kanban",
        {"columns": [
            {"id": "c1", "title": "A", "cards": [{"id": "k1", "title": "T"}]},
            {"id": "c2", "title": "B", "cards": [{"id": "k1", "title": "U"}]},
        ]},
        "duplicate"),
    "kanban_empty_column_id": (
        "kanban", {"columns": [{"id": "", "title": "A", "cards": []}]},
        "columns.0.id"),
    "kanban_bad_field_type": (
        "kanban",
        {"columns": [], "fieldSchema": [
            {"id": "f1", "name": "N", "type": "richtext"}]},
        "fieldSchema.0.type"),
    "gantt_task_missing_dates": (
        "gantt", {"tasks": [{"id": "g1", "name": "Phase"}]}, "tasks.0"),
    "gantt_progress_over_100": (
        "gantt",
        {"tasks": [{"id": "g1", "name": "P", "start": "2026-12-14",
                    "end": "2026-12-15", "progress": 250}]},
        "progress"),
    "gantt_bad_date": (
        "gantt",
        {"tasks": [{"id": "g1", "name": "P", "start": "14/12/2026",
                    "end": "2026-12-15", "progress": 0}]},
        "tasks.0.start"),
    "gantt_end_before_start": (
        "gantt",
        {"tasks": [{"id": "g1", "name": "P", "start": "2026-12-15",
                    "end": "2026-12-14", "progress": 0}]},
        "before start"),
    "gantt_duplicate_task_id": (
        "gantt",
        {"tasks": [
            {"id": "g1", "name": "P", "start": "2026-12-14",
             "end": "2026-12-15", "progress": 0},
            {"id": "g1", "name": "Q", "start": "2026-12-16",
             "end": "2026-12-17", "progress": 0},
        ]},
        "duplicate"),
    "database_rows_not_list": (
        "database", {"columns": [], "rows": {"r1": {}}}, "rows"),
    "database_row_cells_not_object": (
        "database",
        {"columns": [], "rows": [{"id": "r1", "cells": ["x"]}]},
        "rows.0.cells"),
    "database_duplicate_column_id": (
        "database",
        {"columns": [{"id": "c1", "name": "A"}, {"id": "c1", "name": "B"}],
         "rows": []},
        "duplicate"),
    "canvas_elements_not_list": (
        "canvas", {"elements": {"el-1": {}}, "files": {}, "appState": {}},
        "elements"),
    "canvas_appstate_not_object": (
        "canvas", {"elements": [], "files": {}, "appState": []},
        "appState"),
    "latex_source_not_str": (
        "latex", {"source": ["\\\\section{x}"]}, "source"),
    "dashboard_widget_missing_type": (
        "dashboard", {"widgets": [{"id": "w1"}]}, "widgets.0.type"),
    "bad_schema_version": (
        "document",
        {"content": "x", "format": "markdown", "schema_version": "one"},
        "schema_version"),
    "bool_schema_version": (
        "document",
        {"content": "x", "format": "markdown", "schema_version": True},
        "schema_version"),
    "unknown_pad_type": ("terminal", {"whatever": 1}, "unknown pad_type"),
    "data_not_object": ("document", "raw string", "must be an object"),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_malformed_payloads_rejected_on_write(case):
    pad_type, payload, fragment = MALFORMED[case]
    with pytest.raises(PadDataValidationError) as excinfo:
        enforce_pad_data(pad_type, payload)
    assert fragment in str(excinfo.value)
    assert excinfo.value.issues  # machine-readable path/code/message
    for issue in excinfo.value.issues:
        assert set(issue.as_dict()) == {"path", "code", "message"}


def test_valid_examples_enforce_clean_and_round_trip_unchanged():
    for pad_type, data in EXAMPLES.items():
        payload = copy.deepcopy(data)
        payload["futureField"] = {"nested": [1, "deux", None]}
        before = copy.deepcopy(payload)
        assert enforce_pad_data(pad_type, payload) == [], pad_type
        assert payload == before, pad_type  # never mutated/normalised


def test_legacy_deviation_tolerated_on_write_back(caplog):
    legacy = {"columns": [{"id": "col-1", "cards": "not-a-list"}]}
    edited = copy.deepcopy(legacy)
    edited["columns"][0]["title"] = "Renommée"  # user edit, same deviation
    with caplog.at_level(logging.WARNING, logger="domain.pad_schema"):
        warnings = enforce_pad_data(
            "kanban", edited, pad_id="pad-legacy", existing=legacy)
    assert warnings
    assert "pad_schema_legacy_deviation" in caplog.text
    assert "issue_count=" in caplog.text
    assert "pad_schema_rejected" not in caplog.text


def test_new_deviation_on_legacy_pad_still_rejected():
    legacy = {"columns": [{"id": "col-1", "cards": "not-a-list"}]}
    worse = {"columns": [{"id": "col-1", "title": 42, "cards": "nope"}]}
    with pytest.raises(PadDataValidationError):
        enforce_pad_data("kanban", worse, existing=legacy)


def test_second_deviation_of_same_kind_rejected():
    # Multiset matching: one legacy bad title tolerates one, not two.
    legacy = {"columns": [{"id": "c1", "title": "A", "cards": [
        {"id": "k1", "title": 1}]}]}
    worse = {"columns": [{"id": "c1", "title": "A", "cards": [
        {"id": "k1", "title": 1}, {"id": "k2", "title": 2}]}]}
    with pytest.raises(PadDataValidationError):
        enforce_pad_data("kanban", worse, existing=legacy)
    # Same single deviation at a shifted index stays tolerated.
    shifted = {"columns": [{"id": "c1", "title": "A", "cards": [
        {"id": "k0", "title": "ok"}, {"id": "k1", "title": 1}]}]}
    assert enforce_pad_data("kanban", shifted, existing=legacy)


def test_fixing_legacy_deviation_is_clean():
    legacy = {"content": 42, "format": "markdown"}
    fixed = {"content": "42", "format": "markdown"}
    assert enforce_pad_data("document", fixed, existing=legacy) == []


def test_non_object_never_tolerated_even_for_legacy():
    with pytest.raises(PadDataValidationError):
        enforce_pad_data("document", "raw", existing={"content": 42})


def test_read_path_never_raises_and_logs_once(caplog):
    legacy = {"columns": [{"id": "col-1", "cards": "not-a-list"}]}
    with caplog.at_level(logging.WARNING, logger="domain.pad_schema"):
        first = note_legacy_deviation("kanban", legacy, pad_id="pad-read-1")
        second = note_legacy_deviation("kanban", legacy, pad_id="pad-read-1")
    assert first == second and first
    assert caplog.text.count("pad_schema_legacy_deviation") == 1
    assert "source=read" in caplog.text
    # Tolerant validator keeps its contract too.
    assert validate_pad_data("kanban", legacy)


def test_collect_issues_is_pure_and_value_free():
    payload = {"content": "secret-text", "format": "docx"}
    issues = collect_pad_data_issues("document", payload)
    assert issues and all("secret-text" not in str(i) for i in issues)
    assert collect_pad_data_issues("document", EXAMPLES["document"]) == []


def test_rejection_log_is_structured_and_value_free(caplog):
    with caplog.at_level(logging.WARNING, logger="domain.pad_schema"):
        with pytest.raises(PadDataValidationError):
            enforce_pad_data(
                "document", {"content": "secret-text", "format": "docx"},
                pad_id="pad-x", source="update_data")
    assert "pad_schema_rejected" in caplog.text
    assert "issue_count=1" in caplog.text
    assert "secret-text" not in caplog.text


def test_write_service_maps_rejection_to_422():
    from application.errors import ValidationError as AppValidationError
    from application.pad_writes import _enforce_schema

    with pytest.raises(AppValidationError) as excinfo:
        _enforce_schema("kanban", {"columns": "nope"}, source="update_data")
    assert excinfo.value.status_code == 422
    assert excinfo.value.details["issues"][0]["path"] == "columns"


async def test_legacy_save_maps_rejection_to_422():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from routers.pad_router import _cas_save_pad_data

    pad = SimpleNamespace(
        id="pad-1", pad_type="kanban",
        data={"columns": [{"id": "c1", "title": "A", "cards": []}]},
    )
    with pytest.raises(HTTPException) as excinfo:
        await _cas_save_pad_data(None, pad, {"columns": "nope"}, None)
    assert excinfo.value.status_code == 422
    assert "columns" in str(excinfo.value.detail)



async def test_canvas_worker_drops_malformed_scene_update(monkeypatch):
    """Fire-and-forget path: no 422 possible, malformed update is
    dropped and stored data left untouched."""
    from types import SimpleNamespace
    from uuid import uuid4

    from workers import canvas_worker

    stored = {"elements": [{"id": "el-1", "type": "rectangle"}],
              "files": {}, "appState": {}}
    cached = []

    async def fake_cache():
        cached.append(True)

    pad = SimpleNamespace(data=copy.deepcopy(stored), cache=fake_cache)

    async def fake_get_by_id(session, pad_id):
        return pad

    class FakeSession:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(canvas_worker.Pad, "get_by_id", fake_get_by_id)
    monkeypatch.setattr(canvas_worker, "async_session", lambda: FakeSession())

    worker = canvas_worker.CanvasWorker.__new__(canvas_worker.CanvasWorker)
    await worker.handle_scene_update(
        uuid4(), {"elements": "not-a-list", "files": {}})
    assert pad.data == stored
    assert cached == []

    await worker.handle_scene_update(
        uuid4(),
        {"elements": [{"id": "el-1", "type": "rectangle", "version": 2,
                       "versionNonce": 1, "index": "a1"}],
         "files": {}},
    )
    assert pad.data["elements"][0]["version"] == 2
    assert cached == [True]
