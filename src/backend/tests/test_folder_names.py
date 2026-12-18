"""Legacy folder shapes must never reach the frontend raw.

2026-12-18 incident: the real library stores folders as pad.ws
objects {"id", "name", "parent_id", "sort_order"}; /api/users/me
returned them verbatim where list[str] was declared and the sidebar
crashed on localeCompare.
"""
from domain.folder_names import normalize_folder_names


def test_legacy_folder_objects_become_names():
    stored = [
        {"id": "f1", "name": "Perso", "parent_id": None, "sort_order": 0},
        {"id": "f2", "name": "Atelier", "parent_id": None, "sort_order": 1},
    ]
    assert normalize_folder_names(stored) == ["Perso", "Atelier"]


def test_mixed_junk_is_dropped_or_coerced():
    stored = [None, True, 2026, {"id": "x"}, {"display_name": "Travail"}, "  Perso ", "perso", ""]
    assert normalize_folder_names(stored) == ["2026", "Travail", "Perso"]


def test_non_list_shapes():
    assert normalize_folder_names(None) == []
    assert normalize_folder_names("Perso") == []
    assert normalize_folder_names({"name": "Perso"}) == []
