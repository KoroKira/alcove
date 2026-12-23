"""Backlinks bornes par candidats (2026-12-23).

GET /{pad_id}/backlinks runs on every document open and used to ship
one graph row per readable pad (tags and content_terms included) for
a Python scan of every wikilink group in the library. Candidates are
now prefiltered in SQL on a safe fragment of the target name (see
application.pads.backlink_fragment); the exact legacy pattern stays
the authority. These tests pin the fragment derivation, the
superset property against the legacy matcher (including the exotic
re.IGNORECASE foldings U+017F/U+212A/U+0130/U+0131), the SQL shape,
and, on real PostgreSQL, end-to-end equivalence and isolation.
"""

import asyncio
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from application.pads import PadQueryService, backlink_fragment


# ---------------------------------------------------------------- unit

@pytest.mark.parametrize("name,expected", [
    ("projet luciole", "projet luc"),   # i breaks the run
    ("secret", "ecret"),                # leading s excluded
    ("kilo", "lo"),                     # k and i excluded
    ("café", "caf"),                    # non-ASCII breaks the run
    ("été", "t"),
    ("100%_x", "100%_x"),               # wildcards escaped downstream
    ("a", "a"),
    ("ski", None),                      # no safe character at all
    ("kiss", None),
    ("éé", None),
    ("", None),
])
def test_backlink_fragment(name, expected):
    assert backlink_fragment(name) == expected


def _pg_lower(text):
    """PostgreSQL lower() for the characters these cases exercise:
    ASCII folds, the exotic foldings stay themselves."""
    return "".join(
        chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text
    )


def _legacy_backlink(target_name, groups):
    pattern = re.compile(
        r"\[\[" + re.escape(target_name) + r"\]\]", re.IGNORECASE
    )
    return any(pattern.search(f"[[{group}]]") for group in groups)


def _is_candidate(target_name, groups):
    fragment = backlink_fragment(target_name)
    if fragment is None:
        return True  # wider projection scan, nothing dropped
    joined = _pg_lower("\x01".join(groups))
    return fragment in joined


@pytest.mark.parametrize("target,groups", [
    ("projet luciole", ["Projet Luciole"]),
    ("projet luciole", ["x[[PROJET LUCIOLE"]),
    ("projet luciole", ["[Projet Luciole"]),
    ("projet luciole", ["Projet Luciole annexe"]),
    ("projet luciole", ["Autre", "Voir Projet Luciole demain"]),
    ("projet luciole", ["Sujet sans rapport"]),
    ("projet luciole", []),
    ("secret", ["ſecret"]),          # U+017F matches s
    ("secret", ["SECRET"]),
    ("kilo", ["Kılo"]),              # U+212A matches k, U+0131 i
    ("kilo", ["KILO"]),
    ("café", ["CAFÉ"]),
    ("café", ["Café du matin"]),
    ("ski", ["ſKı"]),                # fragmentless: fallback
    ("ski", ["SKI"]),
    ("100%_x", ["100%_x"]),
    ("100%_x", ["1000x"]),           # LIKE wildcards must not match
])
def test_fragment_prefilter_is_a_superset_of_legacy(target, groups):
    if _legacy_backlink(target, groups):
        assert _is_candidate(target, groups)


class _Mappings:
    def all(self):
        return []


class _Result:
    def mappings(self):
        return _Mappings()

    def scalar_one_or_none(self):
        return None


class _CapturingSession:
    def __init__(self):
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        return _Result()


def _compiled(session):
    assert len(session.statements) == 1
    return str(session.statements[0].compile(dialect=postgresql.dialect()))


def test_candidate_query_is_narrow_and_prefiltered():
    session = _CapturingSession()
    rows = asyncio.run(PadQueryService(session).list_backlink_candidate_rows(
        uuid.uuid4(), uuid.uuid4(), "projet luciole",
    ))
    assert rows == []
    sql = _compiled(session).lower()
    assert "array_to_string" in sql
    assert "wikilinks_computed" in sql
    # The whole-library graph projection columns stay behind.
    assert "content_terms" not in sql
    assert "pads.tags" not in sql
    assert "pads.data" not in sql


def test_fragmentless_name_keeps_narrow_scan_without_prefilter():
    session = _CapturingSession()
    asyncio.run(PadQueryService(session).list_backlink_candidate_rows(
        uuid.uuid4(), uuid.uuid4(), "ski",
    ))
    sql = _compiled(session).lower()
    assert "array_to_string" not in sql
    assert "content_terms" not in sql


def test_target_lookup_is_a_single_readable_row():
    session = _CapturingSession()
    name = asyncio.run(PadQueryService(session).get_readable_display_name(
        uuid.uuid4(), uuid.uuid4(),
    ))
    assert name is None
    sql = _compiled(session).lower()
    assert "display_name" in sql
    assert "content_terms" not in sql
    assert "pads.data" not in sql


# ---------------------------------------------------------- integration

@pytest.mark.integration
async def test_backlinks_candidates_match_legacy(integration_session):
    from fastapi import HTTPException
    from sqlalchemy import text

    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceMemberStore, WorkspaceStore
    from routers.pad_router import get_backlinks

    suffix = uuid4().hex[:8]
    owner, other, ws = uuid4(), uuid4(), uuid4()
    for uid, name in ((owner, "bl"), (other, "bl-other")):
        integration_session.add(UserStore(
            id=uid, username=f"{name}-{suffix}",
            email=f"{name}-{suffix}@example.test",
        ))
    integration_session.add(WorkspaceStore(
        id=ws, name=f"BL {suffix}", owner_id=owner, is_default=False,
    ))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        workspace_id=ws, user_id=owner, role="owner",
    ))
    await integration_session.flush()

    target = f"Projet Luciole {suffix}"
    base = datetime(2026, 12, 23, tzinfo=timezone.utc)
    # (key, display_name, pad_type, content, owner, sharing, deleted)
    fixtures = [
        ("target", target, "document", "cible", owner, "private", False),
        ("plain", f"Lieur {suffix}", "document",
         f"Voir [[{target}]]", owner, "private", False),
        ("case", f"Lieur casse {suffix}", "document",
         f"Voir [[{target.upper()}]]", owner, "private", False),
        ("nested", f"Lieur imbrique {suffix}", "document",
         f"Voir [[x[[{target}]]", owner, "private", False),
        ("false", f"Faux candidat {suffix}", "document",
         f"Voir [[{target} annexe]] et {target}", owner, "private", False),
        ("uncomputed", f"Non materialise {suffix}", "document",
         f"Voir [[{target}]]", owner, "private", False),
        ("kanban", f"Kanban {suffix}", "kanban",
         f"[[{target}]]", owner, "private", False),
        ("trashed", f"Corbeille {suffix}", "document",
         f"[[{target}]]", owner, "private", True),
        ("secret", f"Secret {suffix}", "document",
         f"[[{target}]]", other, "private", False),
        ("public", f"Public {suffix}", "document",
         f"[[{target}]]", other, "public", False),
        # Fragmentless target: wider scan, exotic foldings included.
        ("ski", f"Ski {suffix}", "document", "cible", owner, "private", False),
        ("ski-link", f"Lieur ski {suffix}", "document",
         f"[[ſki {suffix}]]", owner, "private", False),
    ]
    ids = {}
    for i, (key, name, pad_type, content, pad_owner, sharing, deleted) in enumerate(fixtures):
        pid = uuid4()
        ids[key] = pid
        integration_session.add(PadStore(
            id=pid, owner_id=pad_owner, display_name=name,
            data={"content": content, "format": "markdown"},
            sharing_policy=sharing, whitelist=[], pad_type=pad_type,
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=i),
            deleted_at=base if deleted else None,
        ))
    await integration_session.commit()

    # Forced uncomputed row with a stale column: extracted from data.
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET wikilinks_computed = false,"
        " wikilinks = ARRAY['STALE'] WHERE id = :id"
    ), {"id": ids["uncomputed"]})
    await integration_session.commit()

    user = SimpleNamespace(id=owner)
    result = await get_backlinks(
        pad_id=ids["target"], user=user, session=integration_session
    )
    assert [b["id"] for b in result["backlinks"]] == [
        str(ids[key])
        for key in ("plain", "case", "nested", "uncomputed", "public")
    ]

    # "Ski <suffix>" has a safe fragment in the suffix; the exotic
    # group still has to survive the prefilter and match exactly.
    result = await get_backlinks(
        pad_id=ids["ski"], user=user, session=integration_session
    )
    assert [b["id"] for b in result["backlinks"]] == [str(ids["ski-link"])]

    # Unreadable and nonexistent targets are the same 404.
    for pad_id in (ids["secret"], uuid4()):
        with pytest.raises(HTTPException) as excinfo:
            await get_backlinks(
                pad_id=pad_id, user=user, session=integration_session
            )
        assert excinfo.value.status_code == 404
