"""SHA réellement servi (closed-loop QA, lot dédié règles 2026-12-30).

GET /api/ops/health doit annoncer le SHA du build servi, séparé de la
version : ALCOVE_VERSION (SemVer) ne doit jamais masquer le SHA, sinon
la vérification post-déploiement compare une version, pas un commit.
Public et sans secret : un SHA de commit public n'est pas un secret.
"""

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from routers import ops_router as ops  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"


def _client():
    app = FastAPI()
    app.include_router(ops.ops_router)
    return TestClient(app, raise_server_exceptions=False)


def test_health_reports_served_sha_separate_from_version(monkeypatch):
    monkeypatch.setenv("ALCOVE_BUILD_ID", SHA)
    monkeypatch.setenv("ALCOVE_VERSION", "1.2.3")
    body = _client().get("/api/ops/health").json()
    assert body["status"] == "ok"
    assert body["version"] == "1.2.3"
    assert body["sha"] == SHA


def test_health_sha_unknown_without_build_id(monkeypatch):
    monkeypatch.delenv("ALCOVE_BUILD_ID", raising=False)
    monkeypatch.delenv("ALCOVE_VERSION", raising=False)
    monkeypatch.delenv("ALCOVE_BUILD_DATE", raising=False)
    body = _client().get("/api/ops/health").json()
    assert body["sha"] == "unknown"
    assert body["build_date"] is None


def test_health_reports_build_date_when_known(monkeypatch):
    monkeypatch.setenv("ALCOVE_BUILD_ID", SHA)
    monkeypatch.setenv("ALCOVE_BUILD_DATE", "2026-12-30T22:35:00+01:00")
    body = _client().get("/api/ops/health").json()
    assert body["build_date"] == "2026-12-30T22:35:00+01:00"
