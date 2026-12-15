"""Phase D3 guard rails: bounded HTTP clients, no silent broad excepts.

The AST checks keep the convention from regressing: every
``httpx.AsyncClient`` must pass an explicit, non-None ``timeout``, and a
broad ``except Exception`` must never swallow the failure silently
(see error_logging.py) — narrow typed handlers (parse/validation/
CancelledError) remain fine.
"""
import ast
import logging
import pathlib
from types import SimpleNamespace

BACKEND = pathlib.Path(__file__).resolve().parents[1]


def _backend_sources():
    for py in BACKEND.rglob("*.py"):
        if "tests" in py.parts or "__pycache__" in py.parts:
            continue
        yield py


def test_every_async_client_has_explicit_timeout():
    offenders = []
    for py in _backend_sources():
        tree = ast.parse(py.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if ast.unparse(node.func) != "httpx.AsyncClient":
                continue
            timeout = next((k.value for k in node.keywords if k.arg == "timeout"), None)
            if timeout is None or (isinstance(timeout, ast.Constant) and timeout.value is None):
                offenders.append(f"{py.relative_to(BACKEND)}:{node.lineno}")
    assert offenders == []


def _is_broad(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = [ast.unparse(n) for n in ast.walk(handler.type) if isinstance(n, ast.Name)]
    return "Exception" in names or "BaseException" in names


def _is_silent(handler: ast.ExceptHandler) -> bool:
    if len(handler.body) != 1:
        return False
    stmt = handler.body[0]
    if isinstance(stmt, (ast.Pass, ast.Continue)):
        return True
    if isinstance(stmt, ast.Return):
        return stmt.value is None or isinstance(stmt.value, (ast.Constant, ast.List, ast.Dict))
    return False


def test_no_silent_broad_except():
    offenders = []
    for py in _backend_sources():
        tree = ast.parse(py.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and _is_broad(node) and _is_silent(node):
                offenders.append(f"{py.relative_to(BACKEND)}:{node.lineno}")
    assert offenders == []


async def test_ollama_probe_failure_is_logged(monkeypatch, caplog):
    from routers.ai import _shared

    class BoomClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            raise ConnectionError("ollama down")

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(_shared.httpx, "AsyncClient", BoomClient)
    with caplog.at_level(logging.DEBUG, logger="routers.ai._shared"):
        assert await _shared.server_is_running() is False
        assert await _shared.installed_models() == []
    messages = [r.getMessage() for r in caplog.records]
    assert any("Ollama probe failed" in m for m in messages)
    assert any("Could not list Ollama models" in m for m in messages)


async def test_fire_ollama_failure_is_logged(monkeypatch, caplog):
    from routers.ai import _shared

    async def not_running():
        return False

    def boom(*a, **k):
        raise OSError("cannot exec")

    monkeypatch.setattr(_shared, "server_is_running", not_running)
    monkeypatch.setattr(_shared.shutil, "which", lambda _: "/usr/bin/ollama")
    monkeypatch.setattr(_shared, "_ollama_proc", None)
    monkeypatch.setattr(_shared.subprocess, "Popen", boom)
    with caplog.at_level(logging.DEBUG, logger="routers.ai._shared"):
        assert await _shared.fire_ollama() is False
    assert any("Failed to launch ollama serve" in r.getMessage() for r in caplog.records)


def test_bad_pad_json_is_logged(caplog):
    from routers.ai.generation import _extract_doc_content

    with caplog.at_level(logging.DEBUG, logger="routers.ai.generation"):
        assert _extract_doc_content(SimpleNamespace(data="{not json")) == ""
    assert any("not valid JSON" in r.getMessage() for r in caplog.records)
