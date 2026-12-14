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
