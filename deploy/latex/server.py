#!/usr/bin/env python3
"""Isolated LaTeX compile sidecar (issue #109).

Stdlib only, no secrets in the environment, no egress: the container sits
on the internal backend/demo network and only the pad can reach it. It
compiles untrusted LaTeX with pdflatex under the same sandbox flags the
pad used to use locally (-no-shell-escape, openin_any/openout_any=p,
shell_escape=f), plus a minimal environment, rlimits, a hard timeout, a
concurrency cap and source/PDF size caps.

POST /compile {"source": "..."} -> {"success", "pdf" (base64), "log"}
GET  /healthz -> 200
"""

import base64
import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_SOURCE_CHARS = 200_000
MAX_BODY_BYTES = 1024 * 1024
MAX_PDF_BYTES = 20 * 1024 * 1024
LOG_TAIL_BYTES = 64 * 1024
TIMEOUT_SECONDS = float(os.environ.get("LATEX_TIMEOUT_SECONDS", "30"))
_semaphore = threading.BoundedSemaphore(
    max(1, int(os.environ.get("LATEX_MAX_CONCURRENT", "2")))
)


def _rlimits():
    try:
        import resource

        cpu = int(TIMEOUT_SECONDS) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    except Exception:
        pass


def _read_tail(path):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL_BYTES))
            return f.read(LOG_TAIL_BYTES).decode(errors="replace")
    except FileNotFoundError:
        return ""


def compile_source(source):
    """Return (http_status, payload dict). Pure enough to unit-test with a
    fake pdflatex on PATH."""
    if len(source) > MAX_SOURCE_CHARS:
        return 413, {"success": False, "pdf": None, "log": "Document trop volumineux.\n"}
    if not _semaphore.acquire(timeout=5):
        return 429, {
            "success": False,
            "pdf": None,
            "log": "Trop de compilations en cours, réessayez.\n",
        }
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            src = os.path.join(tmpdir, "doc.tex")
            with open(src, "w", encoding="utf-8") as f:
                f.write(source)
            stdout_path = os.path.join(tmpdir, "pdflatex.stdout")
            stderr_path = os.path.join(tmpdir, "pdflatex.stderr")
            env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": tmpdir,
                "TMPDIR": tmpdir,
                "LANG": "C.UTF-8",
                "openin_any": "p",
                "openout_any": "p",
                "shell_escape": "f",
            }
            try:
                with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
                    subprocess.run(
                        [
                            "pdflatex",
                            "-no-shell-escape",
                            "-interaction=nonstopmode",
                            "-halt-on-error",
                            "-output-directory",
                            tmpdir,
                            src,
                        ],
                        stdout=out,
                        stderr=err,
                        cwd=tmpdir,
                        env=env,
                        timeout=TIMEOUT_SECONDS,
                        preexec_fn=_rlimits,
                        check=False,
                    )
            except FileNotFoundError:
                return 503, {
                    "success": False,
                    "pdf": None,
                    "log": "pdflatex absent de l'image sidecar.\n",
                }
            except subprocess.TimeoutExpired:
                return 408, {
                    "success": False,
                    "pdf": None,
                    "log": f"Timeout de compilation ({int(TIMEOUT_SECONDS)} s).\n",
                }
            stdout = _read_tail(stdout_path)
            stderr = _read_tail(stderr_path)
            pdf_path = os.path.join(tmpdir, "doc.pdf")
            if os.path.exists(pdf_path):
                if os.path.getsize(pdf_path) > MAX_PDF_BYTES:
                    return 413, {
                        "success": False,
                        "pdf": None,
                        "log": "PDF compilé trop volumineux.\n",
                    }
                with open(pdf_path, "rb") as f:
                    pdf_b64 = base64.b64encode(f.read()).decode()
                return 200, {"success": True, "pdf": pdf_b64, "log": stdout[-3000:]}
            return 422, {
                "success": False,
                "pdf": None,
                "log": (stdout + "\n" + stderr)[-4000:],
            }
    finally:
        _semaphore.release()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"success": False, "pdf": None, "log": "not found"})

    def do_POST(self):
        if self.path != "/compile":
            self._send(404, {"success": False, "pdf": None, "log": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send(413, {"success": False, "pdf": None, "log": "Body trop volumineux.\n"})
            return
        try:
            data = json.loads(self.rfile.read(length))
            source = data["source"]
            assert isinstance(source, str)
        except Exception:
            self._send(400, {"success": False, "pdf": None, "log": "JSON invalide.\n"})
            return
        status, payload = compile_source(source)
        self._send(status, payload)

    def log_message(self, *args):  # never log sources
        pass


if __name__ == "__main__":
    port = int(os.environ.get("LATEX_PORT", "8077"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
