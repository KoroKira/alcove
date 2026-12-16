"""Public read-only demo mode (issue #31).

The demo reuses the unauthenticated PAD_DEV_MODE auto-login (single local
user, no Keycloak) and adds three guarantees on top:

1. **Read-only at the server boundary.** Every mutating HTTP method is
   rejected with 403 except a short allowlist of POST endpoints that only
   read (logout/refresh, RAG k-NN, related pads). MCP, ingest, AI writes,
   pad writes, token/key creation and workspace control are all blocked,
   whatever the frontend shows. WebSocket scene/appstate mutations are
   rejected in ``routers/ws_router.py``; pointer updates stay allowed.
2. **Seeded fictional content.** ``seed_demo_workspace`` (re)creates a
   small, deterministic workspace covering every pad type. IDs are
   ``uuid5``-derived so reseeding is idempotent and links stay stable.
3. **Periodic reset.** ``main.py`` seeds at startup and re-runs the reset
   every ``ALCOVE_DEMO_RESET_INTERVAL_HOURS`` (default 6), wiping anything
   a visitor managed to change through a read path that writes session
   state (open tabs, last selected pad, ...).

This module deliberately does not import ``config`` so the allowlist and
the seed payload can be unit-tested without a database or env setup.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID, uuid5

logger = logging.getLogger(__name__)

# Same fixed user as the PAD_DEV_MODE auto-login (routers/auth_router.py).
DEMO_USER_ID = UUID("00000000-0000-0000-0000-000000000001")
DEMO_USER = {
    "username": "local",
    "email": "local@localhost",
    "name": "Alcove Demo",
}

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# POST endpoints that only read. Everything else that mutates is blocked,
# including /mcp, /api/ingest/*, /api/ai/chat*, /api/pad/* writes,
# /api/v1/tokens and /api/workspace/*.
_DEMO_ALLOWED_POSTS = frozenset({
    "/api/auth/logout",
    "/api/auth/refresh",
    "/api/ai/rag/knn",
    "/api/ai/related-pads",
    "/api/ingest/suggestions",
})


def demo_write_blocked(method: str, path: str) -> bool:
    """True when a request must be rejected in demo mode."""
    method = method.upper()
    if method not in _MUTATING_METHODS:
        return False
    if method == "POST" and path.rstrip("/") in _DEMO_ALLOWED_POSTS:
        return False
    return True


def _pad_id(slug: str) -> UUID:
    return uuid5(UUID("a1c0de00-0000-4000-8000-000000000031"), f"alcove-demo:{slug}")


def _canvas_element(element_id: str, x: int, y: int, text: str) -> dict[str, Any]:
    return {
        "id": element_id,
        "type": "text",
        "x": x,
        "y": y,
        "width": 420,
        "height": 25,
        "angle": 0,
        "strokeColor": "#1e1e1e",
        "backgroundColor": "transparent",
        "fillStyle": "solid",
        "strokeWidth": 2,
        "strokeStyle": "solid",
        "roughness": 1,
        "opacity": 100,
        "groupIds": [],
        "frameId": None,
        "index": "a0",
        "roundness": None,
        "seed": 31,
        "version": 1,
        "versionNonce": 31,
        "isDeleted": False,
        "boundElements": None,
        "updated": 1,
        "link": None,
        "locked": False,
        "text": text,
        "fontSize": 28,
        "fontFamily": 5,
        "textAlign": "left",
        "verticalAlign": "top",
        "containerId": None,
        "originalText": text,
        "autoResize": True,
        "lineHeight": 1.25,
    }


# Fictional seed content only — never copy real user data in here.
DEMO_PADS: list[dict[str, Any]] = [
    {
        "slug": "welcome",
        "display_name": "Welcome to Alcove",
        "pad_type": "document",
        "folder": "Demo",
        "tags": ["demo", "guide"],
        "data": {
            "content": (
                "# Welcome to Alcove\n\n"
                "This is a **public, read-only demo** seeded with fictional "
                "content. It resets periodically.\n\n"
                "- Open the canvas, kanban, Gantt, LaTeX and database pads\n"
                "- Press **Ctrl/Cmd + K** to search everything\n"
                "- Alcove is self-hosted and its MCP server lets AI agents "
                "read and organise a workspace — writes are disabled here\n\n"
                "Like what you see? Self-host it from the GitHub README."
            ),
            "format": "markdown",
        },
    },
    {
        "slug": "canvas",
        "display_name": "Visual workspace",
        "pad_type": "canvas",
        "folder": "Demo",
        "tags": ["demo", "canvas"],
        "data": {
            "elements": [
                _canvas_element("demo-title", 120, 120, "Alcove — visual workspace"),
                _canvas_element("demo-sub", 120, 180, "Canvas · docs · kanban · Gantt · LaTeX"),
                _canvas_element("demo-agents", 120, 240, "Agents work here via MCP (read-only in this demo)"),
            ],
            "files": {},
            "appState": {"viewBackgroundColor": "#fafafa"},
        },
    },
    {
        "slug": "kanban",
        "display_name": "Launch board",
        "pad_type": "kanban",
        "folder": "Demo",
        "tags": ["demo"],
        "data": {
            "columns": [
                {"id": "todo", "title": "To do", "cards": [
                    {"id": "c1", "title": "Try the command palette", "desc": "Ctrl/Cmd + K", "priority": "high", "labels": ["demo"]},
                ]},
                {"id": "doing", "title": "Doing", "cards": [
                    {"id": "c2", "title": "Explore every pad type", "priority": "medium", "labels": []},
                ]},
                {"id": "done", "title": "Done", "cards": [
                    {"id": "c3", "title": "Open the public demo", "priority": "low", "labels": []},
                ]},
            ],
            "fieldSchema": [],
            "cardTemplates": [],
        },
    },
    {
        "slug": "gantt",
        "display_name": "Roadmap",
        "pad_type": "gantt",
        "folder": "Demo",
        "tags": ["demo"],
        "data": {
            "tasks": [
                {"id": "g1", "name": "Design system", "start": "2026-12-01", "end": "2026-12-10", "progress": 100, "priority": "high", "dependencies": [], "milestone": False},
                {"id": "g2", "name": "Public demo", "start": "2026-12-11", "end": "2026-12-20", "progress": 60, "priority": "medium", "dependencies": ["g1"], "milestone": False},
                {"id": "g3", "name": "Launch", "start": "2026-12-21", "end": "2026-12-21", "progress": 0, "priority": "high", "dependencies": ["g2"], "milestone": True},
            ],
            "fieldSchema": [],
            "taskTemplates": [],
        },
    },
    {
        "slug": "latex",
        "display_name": "Paper notes",
        "pad_type": "latex",
        "folder": "Demo",
        "tags": ["demo"],
        "data": {
            "source": (
                "\\documentclass{article}\n"
                "\\begin{document}\n"
                "\\section{Alcove}\n"
                "A visual workspace your AI agents can actually work in.\n"
                "\\end{document}\n"
            ),
        },
    },
    {
        "slug": "database",
        "display_name": "Reading list",
        "pad_type": "database",
        "folder": "Demo",
        "tags": ["demo"],
        "data": {
            "columns": [
                {"id": "title", "name": "Title"},
                {"id": "status", "name": "Status"},
            ],
            "rows": [
                {"id": "r1", "cells": {"title": "Alcove README", "status": "Read"}},
                {"id": "r2", "cells": {"title": "MCP examples", "status": "Reading"}},
            ],
            "groupBy": None,
        },
    },
]


async def seed_demo_workspace(session) -> int:
    """Reset the demo user's workspace to the fictional seed. Idempotent.

    Deletes every pad owned by the demo user (versions, members,
    embeddings and conversations cascade in the database), then recreates
    the seed pads with stable IDs and points the user's open tabs at them.
    Returns the number of pads seeded.
    """
    from sqlalchemy import delete, select

    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore

    user = await session.get(UserStore, DEMO_USER_ID)
    if user is None:
        user = UserStore(
            id=DEMO_USER_ID,
            username=DEMO_USER["username"],
            email=DEMO_USER["email"],
            email_verified=True,
            name=DEMO_USER["name"],
            roles=[],
            folders=["Demo"],
            open_pads=[],
        )
        session.add(user)
        await session.flush()

    await session.execute(delete(PadStore).where(PadStore.owner_id == DEMO_USER_ID))

    # #62 strict: demo pads live in the demo user's default workspace.
    from application.workspaces import ensure_default_workspace

    demo_workspace_id = (await ensure_default_workspace(session, user)).id

    pad_ids = []
    for spec in DEMO_PADS:
        pad_id = _pad_id(spec["slug"])
        pad_ids.append(pad_id)
        session.add(PadStore(
            id=pad_id,
            owner_id=DEMO_USER_ID,
            display_name=spec["display_name"],
            data=spec["data"],
            sharing_policy="private",
            whitelist=[],
            is_scratch=False,
            pad_type=spec["pad_type"],
            tags=spec["tags"],
            folder=spec["folder"],
            workspace_id=demo_workspace_id,
        ))

    user.folders = ["Demo"]
    user.open_pads = pad_ids
    user.last_selected_pad = pad_ids[0] if pad_ids else None
    await session.commit()
    logger.info("Demo workspace reset: %d pads seeded", len(pad_ids))
    return len(pad_ids)
