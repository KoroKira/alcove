"""Web-sourced chat (#508): explicit URLs, extractive citations, SSRF.

No real network anywhere here: ``fetch_web_source``/``fetch_web_sources``
are monkeypatched at the module boundary for the answer-composition
tests, and the SSRF tests exercise the real validation path of
services/public_http.py, which rejects a loopback/private target
before any socket is opened (same guarantee proven in
test_public_http.py).
"""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from services.web_sourced_answer import (
    WebSourcedQuestion,
    compose_web_answer,
    web_sourced_answer,
)
from services.web_source_fetch import (
    WEB_SOURCE_MAX_URLS,
    fetch_web_source,
    fetch_web_sources,
)


def _source(url="https://example.test/a", title="Example", text="hello",
            accessed_at="2026-12-29T00:00:00+00:00", status="ok"):
    return {
        "url": url, "final_url": url, "title": title, "text": text,
        "content_type": "text/html", "status": status, "detail": None,
        "accessed_at": accessed_at,
    }


# ── WebSourcedQuestion validation ───────────────────────────────────────────

def test_rejects_too_many_urls():
    with pytest.raises(ValidationError):
        WebSourcedQuestion(
            question="x",
            urls=[f"https://example.test/{i}" for i in range(WEB_SOURCE_MAX_URLS + 1)],
        )


def test_rejects_no_urls():
    with pytest.raises(ValidationError):
        WebSourcedQuestion(question="x", urls=[])


@pytest.mark.parametrize("url", [
    "ftp://example.test/a", "javascript:alert(1)", "example.test/a", "",
])
def test_rejects_non_http_url(url):
    with pytest.raises(ValidationError):
        WebSourcedQuestion(question="x", urls=[url])


def test_rejects_long_question():
    with pytest.raises(ValidationError):
        WebSourcedQuestion(question="x" * 501, urls=["https://example.test/a"])


# ── Extractive composition (no LLM, deterministic, mocked fetch) ───────────

@pytest.mark.asyncio
async def test_sourced_question_returns_verbatim_citation(monkeypatch):
    page_text = (
        "# Portail\n\n"
        "Le code du portail audit zèbre est XYZZY-1234, à usage unique.\n\n"
        "Section sans rapport avec la question posée ici."
    )

    async def fake_fetch(urls):
        assert urls == ["https://example.test/portail"]
        return [_source(url=urls[0], title="Portail", text=page_text)]

    monkeypatch.setattr(
        "services.web_sourced_answer.fetch_web_sources", fake_fetch
    )
    result = await web_sourced_answer(
        ["https://example.test/portail"], "code du portail audit zèbre"
    )
    assert result["status"] == "ok"
    assert len(result["citations"]) == 1
    citation = result["citations"][0]
    assert citation["url"] == "https://example.test/portail"
    assert citation["title"] == "Portail"
    assert citation["accessed_at"] == "2026-12-29T00:00:00+00:00"
    # The cited excerpt must exist verbatim in the fetched text.
    assert citation["excerpt"] in page_text
    assert "XYZZY-1234" in citation["excerpt"]


@pytest.mark.asyncio
async def test_no_relevant_passage_is_an_explicit_refusal(monkeypatch):
    async def fake_fetch(urls):
        return [_source(text="Un paragraphe totalement sans rapport avec la question.")]

    monkeypatch.setattr(
        "services.web_sourced_answer.fetch_web_sources", fake_fetch
    )
    result = await web_sourced_answer(
        ["https://example.test/a"], "code du portail audit zèbre"
    )
    assert result["status"] == "insufficient"
    assert result["citations"] == []


@pytest.mark.asyncio
async def test_fetch_error_source_contributes_no_citation(monkeypatch):
    async def fake_fetch(urls):
        return [_source(text="", status="error")]

    monkeypatch.setattr(
        "services.web_sourced_answer.fetch_web_sources", fake_fetch
    )
    result = await web_sourced_answer(["https://example.test/a"], "portail audit")
    assert result["status"] == "insufficient"


@pytest.mark.asyncio
async def test_full_provenance_kept_even_for_a_blocked_source(monkeypatch):
    async def fake_fetch(urls):
        return [
            _source(url="https://good.test/a", text="portail audit zèbre code"),
            _source(url="https://bad.test/b", text="", status="error"),
        ]

    monkeypatch.setattr(
        "services.web_sourced_answer.fetch_web_sources", fake_fetch
    )
    result = await web_sourced_answer(
        ["https://good.test/a", "https://bad.test/b"], "portail audit zèbre code"
    )
    assert {s["url"]: s["status"] for s in result["sources"]} == {
        "https://good.test/a": "ok", "https://bad.test/b": "error",
    }
    assert all("accessed_at" in s for s in result["sources"])


@pytest.mark.asyncio
async def test_question_words_alone_never_reach_a_fetch(monkeypatch):
    called = False

    async def fake_fetch(urls):
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(
        "services.web_sourced_answer.fetch_web_sources", fake_fetch
    )
    result = await web_sourced_answer(["https://example.test/a"], "quel comment pourquoi")
    assert result["status"] == "insufficient"
    assert called is False


def test_compose_never_invents_a_citation_below_coverage():
    hits = [{"url": "https://x.test", "title": "t", "accessed_at": "now",
             "passage": "mot isolé", "coverage": 0.2}]
    result = compose_web_answer("mot autre absent ici totalement", {"mot": (), "autre": (), "absent": (), "ici": ()}, hits)
    assert result["status"] == "insufficient" and result["citations"] == []


# ── SSRF (real public_http validation, no network) ─────────────────────────

@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin",
    "http://[::1]/",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/internal",
])
@pytest.mark.asyncio
async def test_ssrf_targets_never_fetched(url):
    out = await fetch_web_source(url)
    assert out["status"] == "error"
    assert out["text"] == ""


@pytest.mark.asyncio
async def test_ssrf_one_bad_url_does_not_poison_the_others(monkeypatch):
    async def fake_single(url):
        if url == "https://good.test/a":
            return _source(url=url, text="bonne page")
        return await fetch_web_source(url)

    monkeypatch.setattr("services.web_source_fetch.fetch_web_source", fake_single)
    results = await fetch_web_sources(["http://127.0.0.1/admin", "https://good.test/a"])
    statuses = {r["url"]: r["status"] for r in results}
    assert statuses["http://127.0.0.1/admin"] == "error"
    assert statuses["https://good.test/a"] == "ok"


@pytest.mark.asyncio
async def test_too_many_urls_rejected_at_fetch_layer():
    from fastapi import HTTPException

    urls = [f"https://example.test/{i}" for i in range(WEB_SOURCE_MAX_URLS + 1)]
    with pytest.raises(HTTPException):
        await fetch_web_sources(urls)


@pytest.mark.asyncio
async def test_unsupported_content_type_rejected(monkeypatch):
    import httpx

    async def fake_get_public_url(url, **kwargs):
        return httpx.Response(
            200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.4",
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr("services.web_source_fetch.get_public_url", fake_get_public_url)
    out = await fetch_web_source("https://example.test/file.pdf")
    assert out["status"] == "error"
    assert out["text"] == ""


# ── Endpoint wiring (no DB, no session: this answer touches no pad) ────────

def test_endpoint_requires_auth_and_touches_no_pad_data():
    """Stranger/non-owner zero leak: the route is gated by the same
    AuthDependency as every other pad_router endpoint (no cookie =
    401, proven in test_http_security.py's own auth tests), and the
    handler takes no session/DB dependency at all -- it structurally
    cannot read another user's pads."""
    import inspect

    from dependencies import AuthDependency
    from routers.pad_router import filtered_web_answer, pad_router

    route = next(r for r in pad_router.routes if getattr(r, "path", "") == "/search/web-answer")
    assert any(isinstance(d.call, AuthDependency) for d in route.dependant.dependencies)
    assert "session" not in inspect.signature(filtered_web_answer).parameters


@pytest.mark.asyncio
async def test_endpoint_charges_user_and_delegates(monkeypatch):
    from routers.pad_router import filtered_web_answer

    charged = []

    async def fake_charge(user_id):
        charged.append(user_id)

    async def fake_answer(urls, question):
        return {"status": "ok", "query": question, "terms": [], "citations": []}

    monkeypatch.setattr("services.ai_admission.charge_user", fake_charge)
    monkeypatch.setattr("services.web_sourced_answer.web_sourced_answer", fake_answer)

    user_id = uuid4()
    body = WebSourcedQuestion(question="une question", urls=["https://example.test/a"])
    result = await filtered_web_answer(body, SimpleNamespace(id=user_id))
    assert charged == [user_id]
    assert result["status"] == "ok"
