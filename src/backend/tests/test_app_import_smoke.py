"""Boot smoke test: the full FastAPI app must import cleanly.

Regression guard for the 2026-12-15 deploy failure: the production image
runs Python 3.11 (Dockerfile) while CI runs 3.12, and pydantic rejects
``typing.TypedDict`` on Python < 3.12 ("Please use
typing_extensions.TypedDict instead of typing.TypedDict on Python < 3.12").
The app crashed at import time (pad_router -> PadDict) although CI was
green, because no test imported the whole application and 3.12 accepts
``typing.TypedDict``.

Guards, so this is caught before deploy:
1. a fresh-interpreter import of ``main`` (every router included) that also
   boots the ASGI app through ``TestClient`` and serves ``/openapi.json``
   (lifespan is not entered, so no database/Redis is needed), and
2. a source scan forbidding ``TypedDict`` / ``NotRequired`` / ``Required``
   imports from ``typing`` anywhere in the backend — they must come from
   ``typing_extensions``.

CI pins Python 3.11 (the production image) so guard 1 exercises the exact
interpreter that crashed; see .github/workflows/ci.yml.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

# Names pydantic only accepts from typing_extensions on Python < 3.12.
FORBIDDEN_TYPING_NAMES = {"TypedDict", "NotRequired", "Required"}


def test_no_typing_typeddict_imports_in_backend():
    offenders = []
    for path in sorted(BACKEND.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "typing":
                for alias in node.names:
                    if alias.name in FORBIDDEN_TYPING_NAMES:
                        offenders.append(
                            f"{path.relative_to(BACKEND)}:{node.lineno} "
                            f"imports {alias.name} from typing"
                        )
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "typing"
                and node.attr in FORBIDDEN_TYPING_NAMES
            ):
                offenders.append(
                    f"{path.relative_to(BACKEND)}:{node.lineno} "
                    f"uses typing.{node.attr}"
                )
    assert not offenders, (
        "Use typing_extensions instead of typing for TypedDict/NotRequired/"
        "Required (pydantic rejects typing.TypedDict on Python < 3.12, and "
        "the production image runs 3.11):\n" + "\n".join(offenders)
    )


def test_full_app_imports_in_fresh_interpreter(tmp_path):
    """Import main (all routers) in a clean process, like container boot.

    No database or Redis is contacted at import time; static dirs point at
    empty tmp dirs so the production mount path is exercised without a
    frontend build.
    """
    static_dir = tmp_path / "static"
    assets_dir = tmp_path / "assets"
    static_dir.mkdir()
    assets_dir.mkdir()
    env = {
        **os.environ,
        "STATIC_DIR": str(static_dir),
        "ASSETS_DIR": str(assets_dir),
        "PYTHONPATH": str(BACKEND),
    }
    env.pop("PAD_DEV_MODE", None)
    env.pop("ALCOVE_DEMO_MODE", None)
    # Docs are disabled by default outside dev (issue #105); this smoke test
    # exercises schema generation, so opt back in explicitly. The default
    # 404 behaviour is covered by tests/test_http_security.py.
    env["ALCOVE_ENABLE_API_DOCS"] = "true"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import main; "
            # openapi() forces full route + pydantic schema generation,
            # which is where typing.TypedDict blew up on Python 3.11.
            "paths = set(main.app.openapi()['paths']); "
            "assert any(p.startswith('/api/pad') for p in paths), paths; "
            # Boot the ASGI stack (middleware + routing + schema serving)
            # without entering lifespan, so no DB/Redis is contacted.
            "from fastapi.testclient import TestClient; "
            "resp = TestClient(main.app).get('/openapi.json'); "
            "assert resp.status_code == 200, resp.status_code; "
            "print(f'app import OK: {len(paths)} paths')",
        ],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, (
        f"importing the full app failed:\n{result.stdout}\n{result.stderr}"
    )
    assert "app import OK" in result.stdout
