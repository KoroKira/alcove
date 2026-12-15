"""Ingest suggestions (lot B): folder/cluster + tags, never applied.

Pure logic over synthetic pads/centroids, mirroring test_similarity.py.
"""

from services.ingest_suggestions import build_suggestions
from services.similarity import PadInfo, centroid


def _pad(pid, title, folder=None, tags=None):
    return PadInfo(pid, title, folder, tags)


def test_semantic_cluster_suggests_majority_folder():
    pads = [
        _pad("1", "Caloducs capillaires", folder="Spatial", tags=["thermique"]),
        _pad("2", "Mèches poreuses", folder="Spatial", tags=["thermique", "cnes"]),
        _pad("3", "Recettes", folder="Perso", tags=["cuisine"]),
    ]
    centroids = {
        "1": centroid([[1.0, 0.0]]),
        "2": centroid([[0.99, 0.1]]),
        "3": centroid([[0.0, 1.0]]),
    }
    out = build_suggestions(
        pads, centroids, "Imbibition capillaire",
        "La thermique des caloducs en microgravité.",
        query_vector=[1.0, 0.02],
    )
    assert out["basis"] == "semantic"
    assert out["folder"] == {"folder": "Spatial", "is_new": False, "support": 2}
    assert {n["pad_id"] for n in out["neighbours"]} == {"1", "2"}
    tags = {t["tag"]: t["reason"] for t in out["tags"]}
    assert tags["thermique"] == "mentioned"
    assert tags["cnes"] == "neighbour"
    assert "cuisine" not in tags


def test_single_neighbour_never_suggests_a_folder():
    pads = [_pad("1", "Caloducs", folder="Spatial", tags=["thermique"])]
    centroids = {"1": centroid([[1.0, 0.0]])}
    out = build_suggestions(pads, centroids, "Caloducs bis", "", query_vector=[1.0, 0.0])
    assert len(out["neighbours"]) == 1
    assert out["folder"] is None


def test_ungrouped_cluster_proposes_new_folder_from_shared_tag():
    pads = [
        _pad("1", "Thermo un", tags=["thermo"]),
        _pad("2", "Thermo deux", tags=["thermo"]),
        _pad("3", "Thermo trois", tags=["thermo", "cours"]),
    ]
    centroids = {pid: centroid([[1.0, 0.0]]) for pid in ("1", "2", "3")}
    out = build_suggestions(pads, centroids, "Entropie", "", query_vector=[1.0, 0.0])
    assert out["folder"]["folder"] == "thermo"
    assert out["folder"]["is_new"] is True


def test_lexical_fallback_is_labelled_and_conservative():
    pads = [
        _pad("1", "Caloducs capillaires spatiaux", folder="Spatial", tags=["thermique"]),
        _pad("2", "Caloducs et mèches capillaires", folder="Spatial", tags=["cnes"]),
        _pad("3", "Jardinage printemps", folder="Perso", tags=["jardin"]),
    ]
    out = build_suggestions(
        pads, {}, "Caloducs capillaires",
        "Les caloducs capillaires spatiaux et leurs mèches. #spatial",
        query_vector=None,
    )
    assert out["basis"] == "lexical"
    assert out["folder"]["folder"] == "Spatial"
    assert {n["pad_id"] for n in out["neighbours"]} == {"1", "2"}
    assert {t["tag"] for t in out["tags"]} >= {"thermique", "spatial"}


def test_no_neighbours_no_folder_and_no_invented_tags():
    pads = [_pad("1", "Jardinage", folder="Perso", tags=["jardin"])]
    out = build_suggestions(pads, {}, "Astrophysique", "Les étoiles lointaines.")
    assert out["neighbours"] == []
    assert out["folder"] is None
    assert out["tags"] == []
    assert out["basis"] is None
