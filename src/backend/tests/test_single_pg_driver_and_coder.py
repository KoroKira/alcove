"""Phase D: single async PG driver, bounded Coder HTTP, error convention."""
import logging
import pathlib

import pytest
import requests

BACKEND = pathlib.Path(__file__).resolve().parents[1]


def test_no_psycopg2_anywhere():
    req = (BACKEND / "requirements.txt").read_text()
    assert "psycopg2" not in req
    assert "asyncpg" in req
    for py in BACKEND.rglob("*.py"):
        if "tests" in py.parts:
            continue
        assert "psycopg2" not in py.read_text(), py


def test_coder_requests_have_timeout(monkeypatch):
    monkeypatch.setenv("CODER_API_KEY", "test")
    monkeypatch.setenv("CODER_URL", "http://coder.invalid")
    import coder as coder_mod

    api = coder_mod.CoderAPI.__new__(coder_mod.CoderAPI)
    api.headers = {}
    api.coder_url = "http://coder.invalid"
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"users": []}

    def fake_request(method, endpoint, **kwargs):
        seen.update(method=method, endpoint=endpoint, **kwargs)
        return Resp()

    monkeypatch.setattr(coder_mod.requests, "request", fake_request)
    assert api.get_users() == []
    assert seen["timeout"] == coder_mod.CODER_TIMEOUT
    assert seen["timeout"][0] <= 5 and seen["timeout"][1] <= 30


def test_coder_timeout_propagates(monkeypatch):
    import coder as coder_mod

    api = coder_mod.CoderAPI.__new__(coder_mod.CoderAPI)
    api.headers = {}

    def boom(*a, **k):
        raise requests.Timeout("slow coder")

    monkeypatch.setattr(coder_mod.requests, "request", boom)
    with pytest.raises(requests.Timeout):
        api._request("get", "http://coder.invalid/api/v2/users")


def test_best_effort_failure_logs_structured(caplog):
    from error_logging import log_best_effort_failure

    logger = logging.getLogger("test.best_effort")
    with caplog.at_level(logging.ERROR, logger="test.best_effort"):
        try:
            raise RuntimeError("redis down")
        except Exception:
            log_best_effort_failure(logger, "cache_invalidate", pad_id="abc")
    assert "best_effort_failure operation=cache_invalidate pad_id=abc" in caplog.text
    assert "redis down" in caplog.text
