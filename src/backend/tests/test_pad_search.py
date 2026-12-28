"""Tests that workspace full-text search covers each supported pad schema."""
from services.pad_search import match_pad as _match_pad


def test_document_body_is_searchable():
    data = {"content": "# Titre\n\nUn paragraphe qui parle de kubernetes en prod."}
    result = _match_pad("document", data, "Notes infra", "kubernetes")
    assert result is not None
    name_match, matches = result
    assert name_match is False
    assert len(matches) == 1
    assert "kubernetes" in matches[0]["excerpt"].lower()


def test_document_title_match_without_body_hit():
    data = {"content": "rien de pertinent ici"}
    result = _match_pad("document", data, "Recette kubernetes", "kubernetes")
    assert result is not None
    name_match, matches = result
    assert name_match is True
    assert matches == []


def test_canvas_element_text_is_searchable():
    data = {"elements": [
        {"id": "e1", "text": "Diagramme réseau"},
        {"id": "e2", "text": "noeud kubernetes"},
    ]}
    result = _match_pad("canvas", data, "Archi", "kubernetes")
    assert result is not None
    _, matches = result
    assert matches[0]["element_id"] == "e2"


def test_canvas_label_text_is_searchable():
    data = {"elements": [{"id": "arrow1", "label": {"text": "vers kubernetes"}}]}
    result = _match_pad("canvas", data, "Flux", "kubernetes")
    assert result is not None


def test_latex_source_is_searchable():
    result = _match_pad("latex", {"source": r"\section{Kubernetes planning}"}, "Runbook", "kubernetes")
    assert result is not None
    assert "Kubernetes" in result[1][0]["excerpt"]


def test_kanban_card_content_is_searchable():
    result = _match_pad("kanban", {
        "columns": [{"title": "À faire", "cards": [{"title": "Migrate Kubernetes", "desc": "Move cluster"}]}],
    }, "Infra", "kubernetes")
    assert result is not None
    assert result[1][0]["text"].startswith("Kubernetes")


def test_gantt_task_content_is_searchable():
    result = _match_pad("gantt", {"tasks": [{"name": "Deploy Kubernetes", "desc": "Production cluster"}]}, "Roadmap", "kubernetes")
    assert result is not None
    assert "Kubernetes" in result[1][0]["excerpt"]


def test_database_cell_content_is_searchable():
    result = _match_pad("database", {
        "columns": [{"id": "c-notes", "name": "Notes"}],
        "rows": [{"cells": {"c-notes": "Kubernetes migration"}}],
    }, "Systems", "kubernetes")
    assert result is not None
    assert "Kubernetes" in result[1][0]["excerpt"]


def test_element_with_null_label_does_not_crash():
    data = {"elements": [{"id": "x", "label": None, "text": ""}]}
    assert _match_pad("canvas", data, "Vide", "kubernetes") is None


def test_no_match_returns_none():
    data = {"content": "quelque chose"}
    assert _match_pad("document", data, "Sans rapport", "kubernetes") is None


def test_non_dict_data_is_safe():
    assert _match_pad("document", None, "Titre", "kubernetes") is None
    assert _match_pad("canvas", "corrupt", "Titre", "kubernetes") is None


def test_matches_are_capped_at_five():
    data = {"elements": [{"id": str(i), "text": "kubernetes"} for i in range(12)]}
    result = _match_pad("canvas", data, "Big", "kubernetes")
    assert result is not None
    _, matches = result
    assert len(matches) == 5


def test_excerpt_snaps_to_word_boundaries():
    filler = " ".join(["remplissage"] * 12)
    data = {"content": f"{filler} Passer chez le primeur, il reste du zanzibar frais pour dimanche soir."}
    result = _match_pad("document", data, "Courses", "zanzibar")
    assert result is not None
    excerpt = result[1][0]["excerpt"]
    assert excerpt.startswith("…")
    # The first shown word is a whole word from the note, never a
    # mid-word fragment left by the raw character window.
    first_word = excerpt[1:].split(" ")[0].strip(",.")
    assert first_word in data["content"].replace(",", " ").split()
    assert "zanzibar" in excerpt


def test_reunion_accents_in_title_and_body():
    for text, query in [('Reunión', 'reunion'), ('Reunion', 'réunion')]:
        result = _match_pad('document', {'content': text}, text, query)
        assert result and result[0] and result[1][0]['excerpt'] == text


def test_reunion_sql_title_and_content_candidates():
    from application.pads import PadQueryService
    from database.models.pad_model import PadStore

    # _page_filters also carries the sync-block library exclusion
    # (#464); the title candidate filter is the fold_chunk_text one.
    title = next(
        f for f in PadQueryService._page_filters(None, title_query='réunion')
        if 'fold_chunk_text' in str(f)
    )
    assert 'fold_chunk_text' in str(title)
    condition = PadQueryService._search_like('reunion', PadStore.search_text, PadStore.display_name)
    patterns = list(condition.compile().params.values())
    assert any('é' in pattern for pattern in patterns)
    assert any('ó' in pattern for pattern in patterns)


def test_recall_search_excerpt_starts_at_body_before_flattening():
    for meta in ('---\ntitle: "<img>"\ntags: [x]\n---', 'title: X\ntags: [x]\ncreatedAt: Thu Jul 10 2025'):
        result = _match_pad('document', {'content': meta + '\nCorps utile'}, 'X', 'utile')
        assert result[1][0]['excerpt'] == 'Corps utile'
