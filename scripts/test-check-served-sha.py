#!/usr/bin/env python3
"""Tests fixture de scripts/check-served-sha.py (SHA réellement servi)."""
import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "check_served_sha", HERE / "check-served-sha.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILURES = 0
SHA = "0123456789abcdef0123456789abcdef01234567"


def expect(name, cond):
    global FAILURES
    print(("ok - " if cond else "FAIL - ") + name)
    if not cond:
        FAILURES += 1


ok, _ = mod.check({"status": "ok", "version": "1.2.3", "sha": SHA}, SHA)
expect("SHA exact confirmé", ok)
ok, _ = mod.check({"sha": SHA}, SHA[:7])
expect("préfixe attendu confirmé", ok)
ok, msg = mod.check({"sha": SHA}, "f" * 40)
expect("mismatch échoue bruyamment", not ok and "ÉCHEC BRUYANT" in msg)
ok, _ = mod.check({"version": SHA}, SHA)  # anciennes versions
expect("repli version=SHA des anciennes versions", ok)
ok, _ = mod.check({"version": "1.2.3", "sha": "unknown"}, SHA)
expect("sha unknown échoue", not ok)
ok, _ = mod.check({"version": "local"}, SHA)
expect("build local échoue", not ok)
ok, _ = mod.check({"sha": SHA}, "pas-un-sha")
expect("SHA attendu invalide échoue", not ok)

# Bout en bout : vrai HTTP local, code de sortie du script.
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok", "version": "1.2.3", "sha": SHA}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/api/ops/health"
good = subprocess.run(
    [sys.executable, str(HERE / "check-served-sha.py"),
     "--expected", SHA, "--url", url],
    capture_output=True, text=True,
)
expect("script exit 0 sur SHA servi égal", good.returncode == 0)
bad = subprocess.run(
    [sys.executable, str(HERE / "check-served-sha.py"),
     "--expected", "f" * 40, "--url", url],
    capture_output=True, text=True,
)
expect("script exit 1 sur mismatch", bad.returncode == 1 and "ÉCHEC BRUYANT" in bad.stderr)
server.shutdown()

if FAILURES:
    raise SystemExit(f"{FAILURES} échec(s)")
print("SHA servi : tous les tests passent")
