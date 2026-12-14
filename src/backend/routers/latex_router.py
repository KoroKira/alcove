import asyncio
import base64
import os
import tempfile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from dependencies import UserSession, require_auth

latex_router = APIRouter(prefix="/api/latex")

# Only the tail of pdflatex output is ever returned (<=4k chars); cap what we
# read back so a runaway log cannot balloon memory.
_LOG_TAIL_BYTES = 64 * 1024


def _read_tail(path: str, limit: int = _LOG_TAIL_BYTES) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            return f.read(limit).decode(errors="replace")
    except FileNotFoundError:
        return ""


async def _terminate(proc) -> None:
    """Kill pdflatex and reap it, even while our own task is being cancelled."""
    if proc.returncode is not None:
        return
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    # Awaiting wait() under cancellation raises immediately; keep reaping
    # until the child is actually gone so no zombie/orphan pdflatex remains.
    while proc.returncode is None:
        try:
            await proc.wait()
        except asyncio.CancelledError:
            continue


class LatexCompileRequest(BaseModel):
    source: str


@latex_router.post("/compile")
async def compile_latex(
    req: LatexCompileRequest,
    _: UserSession = Depends(require_auth),
):
    """Compile a LaTeX document with pdflatex and return a base64-encoded PDF."""
    if len(req.source) > 200_000:
        raise HTTPException(413, "Document LaTeX trop volumineux")
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "doc.tex")
            with open(src, "w", encoding="utf-8") as f:
                f.write(req.source)

            # Async subprocess: a synchronous subprocess.run here froze the
            # whole event loop (API + WebSockets) for the compile duration.
            # Redirect output to files instead of PIPE: communicate() would
            # buffer the whole log in memory, unbounded. We read back only a
            # capped tail (_read_tail).
            stdout_path = os.path.join(tmpdir, "pdflatex.stdout")
            stderr_path = os.path.join(tmpdir, "pdflatex.stderr")
            with open(stdout_path, "wb") as stdout_f, open(stderr_path, "wb") as stderr_f:
                proc = await asyncio.create_subprocess_exec(
                    "pdflatex",
                    "-no-shell-escape",
                    "-interaction=nonstopmode",
                    "-halt-on-error",
                    "-output-directory",
                    tmpdir,
                    src,
                    stdout=stdout_f,
                    stderr=stderr_f,
                    cwd=tmpdir,
                    # Paranoid file access: TeX may only read files under the
                    # working directory (default texmf.cnf allows any readable file,
                    # e.g. \input{/etc/passwd}) and write only below it.
                    env={**os.environ, "openin_any": "p", "openout_any": "p", "shell_escape": "f"},
                )
                try:
                    await asyncio.wait_for(proc.communicate(), timeout=30)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    # Timeout or client disconnect/cancellation: never leave
                    # pdflatex running behind us.
                    await _terminate(proc)
                    raise
            stdout = _read_tail(stdout_path)
            stderr = _read_tail(stderr_path)

            pdf_path = os.path.join(tmpdir, "doc.pdf")
            if os.path.exists(pdf_path):
                with open(pdf_path, "rb") as f:
                    pdf_b64 = base64.b64encode(f.read()).decode()
                return {"success": True, "pdf": pdf_b64, "log": stdout[-3000:]}
            else:
                log = (stdout + "\n" + stderr)[-4000:]
                return JSONResponse(
                    status_code=422,
                    content={"success": False, "pdf": None, "log": log},
                )

    except FileNotFoundError:
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "pdf": None,
                "log": (
                    "pdflatex introuvable.\n"
                    "Installez MacTeX : brew install --cask mactex\n"
                    "ou TeX Live : sudo apt-get install texlive-full"
                ),
            },
        )
    except asyncio.TimeoutError:
        return JSONResponse(
            status_code=408,
            content={"success": False, "pdf": None, "log": "Timeout de compilation (30 s)."},
        )
