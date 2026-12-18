#!/usr/bin/env python3
"""Guard the desktop shell least-privilege contract (issue #65).

The launcher uses no Tauri IPC and remote Alcove pages must never gain
native permissions. Its local page is also covered by a strict CSP, so
inline script/style must not creep back in.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
capability = json.loads(
    (ROOT / "desktop/src-tauri/capabilities/default.json").read_text()
)
assert capability["windows"] == ["main"]
assert capability["permissions"] == [], capability["permissions"]
assert "remote" not in capability, capability.get("remote")

config = json.loads((ROOT / "desktop/src-tauri/tauri.conf.json").read_text())
csp = config["app"]["security"]["csp"]
assert isinstance(csp, str) and csp
for directive in (
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "connect-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
):
    assert directive in csp, directive
for forbidden in ("unsafe-inline", "unsafe-eval", "http:", "https:", "*"):
    assert forbidden not in csp, forbidden

index = (ROOT / "desktop/src/index.html").read_text()
assert "<style" not in index
assert '<script src="./launcher.js" defer></script>' in index
assert '<link rel="stylesheet" href="./launcher.css">' in index
assert (ROOT / "desktop/src/launcher.js").is_file()
assert (ROOT / "desktop/src/launcher.css").is_file()
print("desktop shell: no IPC permission, no remote capability, strict local CSP")
