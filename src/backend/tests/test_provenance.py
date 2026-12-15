"""Provenance helpers + ingest dedupe canonicalisation (#121)."""

from services.provenance import canonical_url, infer_source_type


def test_canonical_url_strips_tracking_and_www():
    assert canonical_url(
        "https://www.example.com/article/?utm_source=newsletter&id=3#top"
    ) == "https://example.com/article?id=3"


def test_canonical_url_youtube_forms_match():
    assert canonical_url("https://youtu.be/abc123?si=xyz") == canonical_url(
        "https://www.youtube.com/watch?v=abc123&feature=share"
    )


def test_canonical_url_keeps_meaningful_query():
    assert canonical_url("https://example.com/watch?v=1") != canonical_url(
        "https://example.com/watch?v=2"
    )


def test_infer_source_type():
    assert infer_source_type("https://www.youtube.com/watch?v=x") == "youtube"
    assert infer_source_type("https://old.reddit.com/r/python/comments/1") == "reddit"
    assert infer_source_type("https://example.com/paper.pdf") == "pdf"
    assert infer_source_type("https://example.com/article") == "web"
    assert infer_source_type(None) is None
    assert infer_source_type("") is None
