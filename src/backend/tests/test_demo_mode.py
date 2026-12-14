"""Public read-only demo mode tests (issue #31)."""

from domain.pad_schema import validate_pad_data
from services.demo_mode import DEMO_PADS, _pad_id, demo_write_blocked


def test_reads_are_allowed():
    for method in ("GET", "HEAD", "OPTIONS"):
        assert not demo_write_blocked(method, "/api/pad/123")
        assert not demo_write_blocked(method, "/mcp")


def test_mutations_are_blocked():
    blocked = [
        ("POST", "/api/pad/new"),
        ("PUT", "/api/pad/123/doc"),
        ("PUT", "/api/pad/123/data"),
        ("DELETE", "/api/pad/123"),
        ("PATCH", "/api/v1/pads/123"),
        ("POST", "/api/v1/tokens"),
        ("POST", "/mcp"),
        ("POST", "/mcp/"),
        ("POST", "/api/ingest/web"),
        ("POST", "/api/ai/chat/conversations"),
        ("POST", "/api/ai/memory/write"),
        ("POST", "/api/workspace/start"),
        ("POST", "/api/latex/compile"),
        ("DELETE", "/api/users/close/123"),
    ]
    for method, path in blocked:
        assert demo_write_blocked(method, path), (method, path)


def test_read_only_posts_are_allowed():
    for path in (
        "/api/auth/logout",
        "/api/auth/refresh",
        "/api/ai/rag/knn",
        "/api/ai/related-pads",
    ):
        assert not demo_write_blocked("POST", path), path


def test_seed_covers_every_pad_type_and_validates():
    types = {spec["pad_type"] for spec in DEMO_PADS}
    assert types == {"document", "canvas", "kanban", "gantt", "latex", "database"}
    for spec in DEMO_PADS:
        assert validate_pad_data(spec["pad_type"], spec["data"]) == [], spec["slug"]
        assert spec["folder"] == "Demo"
        assert "demo" in spec["tags"]


def test_seed_ids_are_stable_and_unique():
    ids = [_pad_id(spec["slug"]) for spec in DEMO_PADS]
    assert len(set(ids)) == len(ids)
    assert _pad_id("welcome") == _pad_id("welcome")
