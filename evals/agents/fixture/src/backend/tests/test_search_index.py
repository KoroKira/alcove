from app.search_index import build_index, tokenize


def test_tokenize_drops_short_words():
    assert tokenize("Le pad de Zoé, été 2026") == ["pad", "zoé", "été", "2026"]


def test_build_index_sorted_unique():
    idx = build_index([(3, "alpha beta"), (1, "alpha alpha"), (2, "beta")])
    assert idx == {"alpha": [1, 3], "beta": [2, 3]}
