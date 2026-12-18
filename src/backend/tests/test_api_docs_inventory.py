"""Anti-drift guard: docs/API.md must match the live /api/v1 router.

The public API reference (docs/API.md) carries a machine-checked
inventory table between `api-v1-inventory` markers. This test compares
it against the actual FastAPI routes — method, path, and the scope (or
browser-session requirement) each route enforces — so adding, removing,
or re-scoping a v1 endpoint without updating the documentation fails
CI instead of silently drifting.
"""

import re
from pathlib import Path

from api.v1.router import (
    require_v1_auth, require_v1_browser_session, v1_router)
from application.principal import ALL_EXTERNAL_SCOPES

REPO_ROOT = Path(__file__).resolve().parents[3]
API_DOC = REPO_ROOT / "docs" / "API.md"

# Routes intentionally exposed under /api/v1 but NOT documented in
# docs/API.md, as {(method, path): "reason"}. Keep this empty unless a
# route is genuinely not part of the public contract; every entry needs
# a reason a reviewer can challenge.
EXCLUDED_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/share-links/resolve"): (
        "guest share-link resolution (#63): authenticated by the link "
        "token itself, no scope or session; documented in the Guest "
        "share links section of docs/API.md"
    ),
    ("GET", "/api/v1/share-links/comments"): (
        "guest comment threads (#63): authenticated by the link token "
        "in the X-Share-Token header, no scope or session; documented "
        "in the Guest share links section of docs/API.md"
    ),
    ("POST", "/api/v1/share-links/comments"): (
        "guest comment creation (#63): authenticated by the link token "
        "in the X-Share-Token header, no scope or session; documented "
        "in the Guest share links section of docs/API.md"
    ),
}

_INVENTORY_RE = re.compile(
    r"<!-- api-v1-inventory:start -->(.*?)<!-- api-v1-inventory:end -->",
    re.DOTALL,
)
_ROW_RE = re.compile(
    r"^\|\s*(GET|POST|PUT|PATCH|DELETE)\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|$",
    re.MULTILINE,
)


def _route_requirement(route) -> str:
    """Scope name a route enforces, or "session" for session-only routes.

    Scopes are captured by the `require_v1_scope(...)` dependency
    factory, so they live in that dependency's closure; session-only
    routes depend on `require_v1_browser_session` directly.
    """
    pending = list(route.dependant.dependencies)
    while pending:
        dependency = pending.pop()
        pending.extend(dependency.dependencies)
        call = dependency.call
        if call is require_v1_browser_session:
            return "session"
        # #275: the delegate endpoint accepts the browser-session
        # owner or the parent token itself (enforced in the handler:
        # a token delegating from another token gets 403).
        if call is require_v1_auth and route.path.endswith("/delegate"):
            return "session-or-parent-token"
        for cell in getattr(call, "__closure__", None) or ():
            value = cell.cell_contents
            if isinstance(value, str) and value in ALL_EXTERNAL_SCOPES:
                return value
    raise AssertionError(
        f"{route.path} enforces neither a known scope nor a browser "
        "session; document its auth model in docs/API.md and teach "
        "_route_requirement about it"
    )


def _live_inventory() -> set[tuple[str, str, str]]:
    inventory = set()
    for route in v1_router.routes:
        for method in route.methods - {"HEAD", "OPTIONS"}:
            if (method, route.path) in EXCLUDED_ROUTES:
                continue
            inventory.add((method, route.path, _route_requirement(route)))
    return inventory


def _documented_inventory() -> set[tuple[str, str, str]]:
    text = API_DOC.read_text(encoding="utf-8")
    match = _INVENTORY_RE.search(text)
    assert match, "docs/API.md lost its api-v1-inventory markers"
    return {(method, path, scope) for method, path, scope in _ROW_RE.findall(match.group(1))}


def test_api_docs_inventory_matches_router():
    live = _live_inventory()
    documented = _documented_inventory()

    undocumented = sorted(live - documented)
    stale = sorted(documented - live)
    assert not undocumented, (
        "routes exposed by the v1 router but missing from the "
        f"docs/API.md inventory (add a row + section, or exclude with "
        f"a reason in EXCLUDED_ROUTES): {undocumented}"
    )
    assert not stale, (
        "docs/API.md inventory rows with no matching live route "
        f"(removed/renamed/re-scoped endpoint?): {stale}"
    )


def test_every_documented_route_has_a_section():
    text = API_DOC.read_text(encoding="utf-8")
    missing = [
        f"{method} {path}"
        for method, path, _scope in sorted(_documented_inventory())
        if f"### {method} {path}" not in text
    ]
    assert not missing, (
        f"inventory rows without a '### METHOD path' section in "
        f"docs/API.md: {missing}"
    )


def test_exclusions_are_real_routes_with_reasons():
    live_paths = {
        (method, route.path)
        for route in v1_router.routes
        for method in route.methods - {"HEAD", "OPTIONS"}
    }
    for key, reason in EXCLUDED_ROUTES.items():
        assert key in live_paths, f"excluded route {key} does not exist; drop the exclusion"
        assert reason.strip(), f"excluded route {key} needs a reason"
