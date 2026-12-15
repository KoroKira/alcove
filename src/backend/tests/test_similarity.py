"""Duplicates + cluster suggestions (#122), synthetic centroids."""

from services.similarity import (
    PadInfo, centroid, find_duplicates, suggest_clusters,
)


def _pad(pid, title, folder=None, tags=None, source_url=None):
    return PadInfo(pid, title, folder, tags, source_url)


def test_centroid_is_unit_norm():
    c = centroid([[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    assert c is not None
    assert abs(sum(x * x for x in c) - 1.0) < 1e-9
    assert centroid([]) is None
    assert centroid([[0.0, 0.0]]) is None


def test_duplicates_same_source_and_near_copy():
    pads = [
        _pad("1", "Vidéo thermo", source_url="https://youtu.be/abc?si=x"),
        _pad("2", "Thermo (copie)", source_url="https://www.youtube.com/watch?v=abc"),
        _pad("3", "Autre sujet"),
        _pad("4", "Presque identique"),
        _pad("5", "Presque identique bis"),
    ]
    centroids = {
        "3": centroid([[0.0, 1.0]]),
        "4": centroid([[1.0, 0.05]]),
        "5": centroid([[1.0, 0.06]]),
    }
    dups = find_duplicates(pads, centroids)
    reasons = {(d["a"]["pad_id"], d["b"]["pad_id"]): d["reason"] for d in dups}
    assert reasons[("1", "2")] == "same_source"
    assert reasons[("4", "5")] == "near_duplicate"
    assert all("3" not in pair for pair in reasons)


def test_duplicates_same_normalized_title():
    pads = [_pad("1", "Cours d'entropie !"), _pad("2", "cours d entropie")]
    dups = find_duplicates(pads, {})
    assert len(dups) == 1
    assert dups[0]["reason"] == "same_title"


def test_clusters_ungrouped_only_with_shared_tag_name():
    pads = [
        _pad("1", "Thermo 1", tags=["thermo"]),
        _pad("2", "Thermo 2", tags=["thermo"]),
        _pad("3", "Thermo 3", tags=["thermo", "cours"]),
        _pad("4", "Déjà rangé", folder="Cours", tags=["thermo"]),
        _pad("5", "Sujet lointain"),
    ]
    centroids = {
        "1": centroid([[1.0, 0.0]]),
        "2": centroid([[0.99, 0.1]]),
        "3": centroid([[0.98, 0.15]]),
        "4": centroid([[1.0, 0.0]]),
        "5": centroid([[0.0, 1.0]]),
    }
    clusters = suggest_clusters(pads, centroids)
    assert len(clusters) == 1
    assert clusters[0]["suggested_folder"] == "thermo"
    assert {p["pad_id"] for p in clusters[0]["pads"]} == {"1", "2", "3"}
