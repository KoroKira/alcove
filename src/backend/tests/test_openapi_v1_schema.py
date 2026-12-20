"""Anti-drift guard: docs/openapi.v1.json must match the live /api/v1 router."""

import json
from pathlib import Path

from fastapi import FastAPI

from api.v1.router import v1_router

REPO_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_DOC = REPO_ROOT / "docs" / "openapi.v1.json"


def _build_v1_openapi() -> dict:
    app = FastAPI(title="Alcove Public API v1", version="1.0.0")
    app.include_router(v1_router)
    return app.openapi()


def test_openapi_v1_schema_matches_live_router() -> None:
    assert OPENAPI_DOC.exists(), "docs/openapi.v1.json is missing"
    committed = json.loads(OPENAPI_DOC.read_text(encoding="utf-8"))
    generated = _build_v1_openapi()
    assert committed == generated, (
        "docs/openapi.v1.json is out of date with api.v1.router; regenerate it from FastAPI"
    )
