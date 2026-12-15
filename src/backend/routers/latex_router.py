"""LaTeX compilation endpoint (issue #109).

Decision (2026-12-15): pdflatex does NOT ship in the pad image. Compiling
user-supplied LaTeX is running untrusted input through a large native
toolchain; it belongs in the isolated sidecar under ``deploy/latex/``
(no secrets, no egress, read-only rootfs, cpu/mem/pids limits, its own
concurrency cap). The pad only forwards the source over the internal
network when ``LATEX_COMPILE_URL`` is set.

Modes, in order:
1. ``LATEX_ENABLED=false``: compilation is off, clean 503 (this env used
   to exist in the prod compose but was never read by the code, so the
   endpoint always attempted a compile and 503'd on the missing binary).
2. ``LATEX_COMPILE_URL`` set: delegate to the sidecar (prod + demo).
3. Otherwise, if a local ``pdflatex`` is on PATH (self-host / dev where
   the operator installed TeX Live), compile locally with the same
   sandbox flags, a minimal environment (never the pad's secrets), a
   concurrency cap and rlimits.
4. No sidecar and no binary: clean 503, no install instructions leaked
   to end users.
"""

import asyncio
import base64
import os
import shutil
import tempfile

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from dependencies import UserSession, require_auth

latex_router = APIRouter(prefix="/api/latex")

_MAX_SOURCE_CHARS = 200_000
_MAX_PDF_BYTES = 20 * 1024 * 1024
_LOG_TAIL_BYTES = 64 * 1024
_DISABLED_LOG = "La compilation LaTeX n'est pas activée sur cette instance.\n"
_BUSY_LOG = "Trop de compilations LaTeX en cours, réessayez dans quelques secondes.\n"


def _timeout_seconds() -> float:
    try:
        return max(1.0, float(os.environ.get("LATEX_TIMEOUT_SECONDS", "30")))
    except ValueError:
        return 30.0


def _max_concurrent() -> int:
    try:
        return max(1, int(os.environ.get("LATEX_MAX_CONCURRENT", "2")))
    except ValueError:
        return 2


_semaphore: asyncio.Semaphore | None = None
_semaphore_loop: asyncio.AbstractEventLoop | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore, _semaphore_loop
    loop = asyncio.get_running_loop()
    if _semaphore is None or _semaphore_loop is not loop:
        _semaphore = asyncio.Semaphore(_max_concurrent())
        _semaphore_loop = loop
    return _semaphore


def _latex_enabled() -> bool | None:
    raw = os.environ.get("LATEX_ENABLED", "").strip().lower()
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off"):
        return False
    return None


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
    while proc.returncode is None:
        try:
            await proc.wait()
        except asyncio.CancelledError:
            continue


def _rlimits():
    try:
        import resource

        cpu = int(_timeout_seconds()) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    except (ImportError, OSError, ValueError):
        return


def _minimal_env(tmpdir: str) -> dict:
    # Never inherit the pad environment: it holds database/OIDC secrets and
    # pdflatex processes untrusted input. Only what TeX needs to run.
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": tmpdir,
        "TMPDIR": tmpdir,
        "LANG": "C.UTF-8",
        "openin_any": "p",
        "openout_any": "p",
        "shell_escape": "f",
    }


class LatexCompileRequest(BaseModel):
    source: str


def _result(success: bool, pdf_b64: str | None, log: str, status: int = 200):
    body = {"success": success, "pdf": pdf_b64, "log": log[-4000:]}
    if status == 200:
        return body
    return JSONResponse(status_code=status, content=body)


async def _compile_via_sidecar(url: str, source: str):
    endpoint = url.rstrip("/") + "/compile"
    try:
        async with httpx.AsyncClient(timeout=_timeout_seconds() + 10) as client:
            resp = await client.post(endpoint, json={"source": source})
    except httpx.HTTPError:
        return _result(False, None, _DISABLED_LOG, status=503)
    if resp.status_code == 429:
        return _result(False, None, _BUSY_LOG, status=429)
    try:
        data = resp.json()
    except ValueError:
        return _result(False, None, _DISABLED_LOG, status=503)
    pdf_b64 = data.get("pdf")
    if pdf_b64 and len(pdf_b64) > (_MAX_PDF_BYTES * 4 // 3 + 1024):
        return _result(False, None, "PDF compilé trop volumineux.\n", status=413)
    log = str(data.get("log") or "")
    if data.get("success") and pdf_b64:
        return _result(True, pdf_b64, log)
    return _result(False, None, log, status=422)


async def _compile_locally(source: str):
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "doc.tex")
            with open(src, "w", encoding="utf-8") as f:
                f.write(source)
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
                    env=_minimal_env(tmpdir),
                    preexec_fn=_rlimits,
                )
                try:
                    await asyncio.wait_for(proc.communicate(), timeout=_timeout_seconds())
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    await _terminate(proc)
                    raise
            stdout = _read_tail(stdout_path)
            stderr = _read_tail(stderr_path)
            pdf_path = os.path.join(tmpdir, "doc.pdf")
            if os.path.exists(pdf_path):
                if os.path.getsize(pdf_path) > _MAX_PDF_BYTES:
                    return _result(False, None, "PDF compilé trop volumineux.\n", status=413)
                with open(pdf_path, "rb") as f:
                    pdf_b64 = base64.b64encode(f.read()).decode()
                return _result(True, pdf_b64, stdout[-3000:])
            return _result(False, None, (stdout + "\n" + stderr)[-4000:], status=422)
    except FileNotFoundError:
        return _result(False, None, _DISABLED_LOG, status=503)
    except asyncio.TimeoutError:
        return _result(
            False, None, f"Timeout de compilation ({int(_timeout_seconds())} s).\n", status=408
        )


@latex_router.post("/compile")
async def compile_latex(
    req: LatexCompileRequest,
    _: UserSession = Depends(require_auth),
):
    """Compile a LaTeX document and return a base64-encoded PDF."""
    if len(req.source) > _MAX_SOURCE_CHARS:
        raise HTTPException(413, "Document LaTeX trop volumineux")
    enabled = _latex_enabled()
    sidecar_url = os.environ.get("LATEX_COMPILE_URL", "").strip()
    if enabled is False:
        return _result(False, None, _DISABLED_LOG, status=503)
    if not sidecar_url and enabled is not True and shutil.which("pdflatex") is None:
        return _result(False, None, _DISABLED_LOG, status=503)
    semaphore = _get_semaphore()
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=5)
    except asyncio.TimeoutError:
        return _result(False, None, _BUSY_LOG, status=429)
    try:
        if sidecar_url:
            return await _compile_via_sidecar(sidecar_url, req.source)
        return await _compile_locally(req.source)
    finally:
        semaphore.release()
