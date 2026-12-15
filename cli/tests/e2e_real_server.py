#!/usr/bin/env python3
"""End-to-end proof of the Alcove CLI against a *real* server (issue #61).

Unlike ``test_cli.py`` (HTTP faked), this script talks to a running
Alcove instance: it opens a dev-mode session, creates a scoped API
token through ``POST /api/v1/tokens`` (the same endpoint the Settings
UI uses), then drives the actual CLI as a subprocess through
whoami / capture / list / search / export plus the error paths
(bad token, missing scope, unknown pad, no token, unreachable host,
revoked token). The raw token is never printed and every CLI output
is asserted not to contain it.

Safety: ``capture`` writes pads, so by default this refuses any
non-loopback base URL. Point it at an isolated dev instance, never at
production data. ``docker-compose.e2e.yml`` next to this file boots
exactly such an instance (fresh Postgres/Redis, ``PAD_DEV_MODE``,
loopback-only port):

    POSTGRES_PASSWORD=choose-a-throwaway \\
      docker compose -f cli/tests/docker-compose.e2e.yml \\
        -p alcove-cli-e2e up -d --build
    ALCOVE_E2E_BASE_URL=http://127.0.0.1:18123 \\
      python3 cli/tests/e2e_real_server.py
    docker compose -f cli/tests/docker-compose.e2e.yml \\
      -p alcove-cli-e2e down -v

The dev auto-login (``GET /api/auth/login``) only exists in
``PAD_DEV_MODE``; against an authenticated instance the token must be
created from the Settings UI instead and this script does not apply.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parents[1]
BASE = os.environ.get("ALCOVE_E2E_BASE_URL", "http://127.0.0.1:18123").rstrip("/")


def guard_base_url() -> None:
    host = urllib.parse.urlparse(BASE).hostname or ""
    if host not in {"127.0.0.1", "localhost", "::1"} and (
        os.environ.get("ALCOVE_E2E_ALLOW_REMOTE") != "1"
    ):
        sys.exit(
            f"Refusing non-loopback base URL {BASE!r}: this script writes "
            "pads. Use an isolated dev instance, or set "
            "ALCOVE_E2E_ALLOW_REMOTE=1 if you really mean it."
        )


class Session:
    """Browser-session calls (dev auto-login) for token management."""

    def __init__(self) -> None:
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar)
        )
        with self.opener.open(BASE + "/api/auth/login", timeout=15) as response:
            assert response.status == 200, f"dev login: HTTP {response.status}"

    def request(self, method: str, path: str, payload: dict | None = None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            BASE + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Origin": BASE},
        )
        try:
            with self.opener.open(request, timeout=15) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raise AssertionError(
                f"{method} {path} -> HTTP {error.code}: "
                f"{error.read()[:300].decode(errors='replace')}"
            ) from error

    def create_token(self, name: str, scopes: list[str]) -> dict:
        status, created = self.request(
            "POST",
            "/api/v1/tokens",
            {"name": name, "scopes": scopes, "expires_in_days": 1},
        )
        assert status == 201, f"token create: HTTP {status}"
        return created


def main() -> int:
    guard_base_url()
    session = Session()
    created = session.create_token(
        "cli-e2e", ["me:read", "pads:read", "pads:write", "search:read"]
    )
    limited = session.create_token("cli-e2e-limited", ["me:read"])
    token, limited_token = created["token"], limited["token"]
    print(f"tokens created via POST /api/v1/tokens (prefix {created['token_prefix']})")

    marker = uuid.uuid4().hex[:8]
    checks = 0

    def cli(args, *, tok=token, base=BASE, stdin=None, expect=0):
        nonlocal checks
        checks += 1
        env = dict(os.environ)
        env["PYTHONPATH"] = str(CLI_DIR)
        env["ALCOVE_BASE_URL"] = base
        env["XDG_CONFIG_HOME"] = "/nonexistent-alcove-e2e"
        if tok is None:
            env.pop("ALCOVE_API_TOKEN", None)
        else:
            env["ALCOVE_API_TOKEN"] = tok
        proc = subprocess.run(
            [sys.executable, "-m", "alcove_cli", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        output = (proc.stdout + proc.stderr).strip()
        assert token not in output and limited_token not in output, "token leaked"
        print(f"$ alcove {' '.join(args)} -> exit {proc.returncode}")
        if output:
            print("  " + output.splitlines()[0][:120])
        assert proc.returncode == expect, (
            f"alcove {args}: expected exit {expect}, got {proc.returncode}\n{output}"
        )
        return proc

    cli(["--help"])
    cli(["whoami"])
    me = json.loads(cli(["whoami", "--json"]).stdout)
    assert me["email"], "whoami --json has no email"
    cli(["list"])
    pad = json.loads(
        cli(["capture", f"CLI e2e {marker}: note capturée depuis le terminal", "--json"]).stdout
    )
    pad_id = pad["id"]
    cli(["capture", "--title", f"Journal e2e {marker}"], stdin=f"# Journal\nstdin {marker}\n")
    cli(["list"])
    cli(["ls", "--json"])
    found = json.loads(cli(["search", marker, "--json"]).stdout)
    assert any(r["pad_id"] == pad_id for r in found), "search missed captured pad"
    cli(["search", f"absent-{marker}"])
    exported = cli(["export", pad_id]).stdout
    assert marker in exported and "\n\n" in exported
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "pad.json"
        cli(["export", pad_id, "--format", "json", "-o", str(target)])
        assert json.loads(target.read_text(encoding="utf-8"))["pad"]["id"] == pad_id
        index = Path(tmp) / "index.md"
        cli(["export", "--format", "markdown", "-o", str(index)])
        assert pad_id in index.read_text(encoding="utf-8")
    workspace = json.loads(cli(["export"]).stdout)
    assert workspace["format"] == "alcove.cli-export/v1"
    # Error paths: actionable messages, documented exit codes.
    cli(["whoami"], tok="alcove_invalid_token_value", expect=3)
    cli(["search", marker], tok=limited_token, expect=3)  # missing search:read
    cli(["export", "00000000-0000-0000-0000-000000000099"], expect=4)
    cli(["export", "not-a-uuid"], expect=2)
    cli(["whoami"], tok=None, expect=2)
    cli(["whoami"], base="http://127.0.0.1:9", expect=5)
    cli(["capture"], stdin="   \n", expect=2)
    # Revocation takes effect immediately.
    status, _ = session.request("DELETE", f"/api/v1/tokens/{created['id']}")
    assert status == 204, f"revoke: HTTP {status}"
    cli(["whoami"], expect=3)
    print(f"OK: {checks} CLI invocations against {BASE}, token never printed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
