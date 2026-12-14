"""LaTeX compilation must not block the event loop."""

import asyncio
import os
import stat

import pytest

from routers.latex_router import LatexCompileRequest, compile_latex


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
