"""LaTeX compilation must not block the event loop."""

import asyncio
import os
import stat

import pytest

from routers.latex_router import LatexCompileRequest, compile_latex


@pytest.fixture(autouse=True)
def _clean_latex_env(monkeypatch):
    monkeypatch.delenv("LATEX_COMPILE_URL", raising=False)
    monkeypatch.delenv("LATEX_ENABLED", raising=False)


@pytest.mark.asyncio
async def test_compile_does_not_block_event_loop(tmp_path, monkeypatch):
    fake = tmp_path / "pdflatex"
    fake.write_text(
        "#!/bin/sh\n"
        "sleep 1\n"
        "out=''\n"
        "prev=''\n"
        "for a in \"$@\"; do if [ \"$prev\" = '-output-directory' ]; then out=\"$a\"; fi; prev=\"$a\"; done\n"
        "printf '%%PDF-fake' > \"$out/doc.pdf\"\n"
        "echo compiled\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.delenv("LATEX_COMPILE_URL", raising=False)
    monkeypatch.delenv("LATEX_ENABLED", raising=False)

    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.05)

    task = asyncio.create_task(ticker())
    try:
        result = await compile_latex(LatexCompileRequest(source="\\documentclass{article}"), _=None)
    finally:
        task.cancel()

    assert result["success"] is True
    assert result["pdf"]
    # With the old synchronous subprocess.run, the ticker could not advance
    # during the 1s compile. Async compilation lets it tick many times.
    assert ticks >= 5


@pytest.mark.asyncio
async def test_compile_cancellation_kills_pdflatex(monkeypatch):
    from routers import latex_router

    class FakeProc:
        returncode = None

        def __init__(self):
            self.killed = False
            self.waited = False

        async def communicate(self):
            raise asyncio.CancelledError

        def kill(self):
            self.killed = True

        async def wait(self):
            self.waited = True
            self.returncode = -9
            return self.returncode

    proc = FakeProc()

    async def fake_exec(*cmd, **kwargs):
        return proc

    monkeypatch.setenv("LATEX_ENABLED", "true")
    monkeypatch.delenv("LATEX_COMPILE_URL", raising=False)
    monkeypatch.setattr(latex_router.asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(asyncio.CancelledError):
        await compile_latex(LatexCompileRequest(source="x"), _=None)
    assert proc.killed and proc.waited


@pytest.mark.asyncio
async def test_compile_output_is_bounded(tmp_path, monkeypatch):
    fake = tmp_path / "pdflatex"
    fake.write_text(
        "#!/bin/sh\n"
        "out=''\n"
        "prev=''\n"
        "for a in \"$@\"; do if [ \"$prev\" = '-output-directory' ]; then out=\"$a\"; fi; prev=\"$a\"; done\n"
        "python3 -c 'import sys; sys.stdout.write(\"x\" * 2_000_000)'\n"
        "printf '%%PDF-fake' > \"$out/doc.pdf\"\n"
        "echo TAIL-MARKER\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")

    result = await compile_latex(LatexCompileRequest(source="x"), _=None)
    assert result["success"] is True
    assert len(result["log"]) <= 3000
    assert "TAIL-MARKER" in result["log"]


def _fake_pdflatex(tmp_path, body="printf '%%PDF-fake' > \"$out/doc.pdf\"\n"):
    fake = tmp_path / "pdflatex"
    fake.write_text(
        "#!/bin/sh\n"
        "out=''\nprev=''\n"
        "for a in \"$@\"; do if [ \"$prev\" = '-output-directory' ]; then out=\"$a\"; fi; prev=\"$a\"; done\n"
        + body
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return fake


@pytest.mark.asyncio
async def test_compile_disabled_is_clean_503(tmp_path, monkeypatch):
    _fake_pdflatex(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("LATEX_ENABLED", "false")
    monkeypatch.delenv("LATEX_COMPILE_URL", raising=False)
    result = await compile_latex(LatexCompileRequest(source="x"), _=None)
    assert result.status_code == 503
    assert b"apt-get" not in result.body and b"brew" not in result.body


@pytest.mark.asyncio
async def test_compile_no_binary_no_sidecar_is_clean_503(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("LATEX_ENABLED", raising=False)
    monkeypatch.delenv("LATEX_COMPILE_URL", raising=False)
    result = await compile_latex(LatexCompileRequest(source="x"), _=None)
    assert result.status_code == 503


@pytest.mark.asyncio
async def test_local_compile_does_not_inherit_pad_secrets(tmp_path, monkeypatch):
    _fake_pdflatex(
        tmp_path,
        "echo \"secret=[$ALCOVE_TEST_SECRET] openin=[$openin_any] shell=[$shell_escape]\"\n"
        "printf '%%PDF-fake' > \"$out/doc.pdf\"\n",
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("ALCOVE_TEST_SECRET", "should-not-leak")
    monkeypatch.delenv("LATEX_ENABLED", raising=False)
    monkeypatch.delenv("LATEX_COMPILE_URL", raising=False)
    result = await compile_latex(LatexCompileRequest(source="x"), _=None)
    assert result["success"] is True
    assert "should-not-leak" not in result["log"]
    assert "secret=[]" in result["log"]
    assert "openin=[p]" in result["log"] and "shell=[f]" in result["log"]


@pytest.mark.asyncio
async def test_compile_delegates_to_sidecar(tmp_path, monkeypatch):
    """Real sidecar server (deploy/latex/server.py) + fake pdflatex."""
    import importlib.util
    import threading
    from http.server import ThreadingHTTPServer
    from pathlib import Path

    _fake_pdflatex(tmp_path, "echo sidecar-ran\nprintf '%%PDF-sidecar' > \"$out/doc.pdf\"\n")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    server_py = Path(__file__).resolve().parents[3] / "deploy" / "latex" / "server.py"
    spec = importlib.util.spec_from_file_location("latex_sidecar", server_py)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("LATEX_COMPILE_URL", f"http://127.0.0.1:{httpd.server_port}")
        monkeypatch.delenv("LATEX_ENABLED", raising=False)
        result = await compile_latex(LatexCompileRequest(source="x"), _=None)
    finally:
        httpd.shutdown()
    assert result["success"] is True
    assert "sidecar-ran" in result["log"]


@pytest.mark.asyncio
async def test_compile_sidecar_unreachable_is_503(monkeypatch):
    monkeypatch.setenv("LATEX_COMPILE_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("LATEX_ENABLED", raising=False)
    result = await compile_latex(LatexCompileRequest(source="x"), _=None)
    assert result.status_code == 503
