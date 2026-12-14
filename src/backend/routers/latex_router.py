import asyncio
import base64
import os
import tempfile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from dependencies import UserSession, require_auth

latex_router = APIRouter(prefix="/api/latex")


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
            proc = await asyncio.create_subprocess_exec(
                "pdflatex",
                "-no-shell-escape",
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-output-directory",
                tmpdir,
                src,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=tmpdir,
                # Paranoid file access: TeX may only read files under the
                # working directory (default texmf.cnf allows any readable file,
                # e.g. \input{/etc/passwd}) and write only below it.
                env={**os.environ, "openin_any": "p", "openout_any": "p", "shell_escape": "f"},
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=30)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise
            stdout = stdout_b.decode(errors="replace")
            stderr = stderr_b.decode(errors="replace")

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
