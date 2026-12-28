"""Bounded library scans (2026-12-19 robustness lot B).

Six paths used to load a whole library's ``data`` into RAM (real
library: 5,320 pads, 1.39 GB of text): unsafe search queries,
/by-source, bracket-name backlinks, /rag/indexable-list, the
Obsidian manifest and guest folder links. Each is now bounded
(search_text prefilter + batched verification, metadata
projections, cursor pagination, streamed manifest). These tests
pin equivalence with the legacy behaviour:

* unit: prefilter fragment derivation, indexable cursor codec,
  manifest entries from a one-shot iterable;
* integration (real PostgreSQL): unsafe search results identical
  to the brute-force match_pad scan, by-source, bracket
  backlinks, indexable-list pages reassembling the legacy list,
  guest folder summaries without data.
"""

import pytest

from services.pad_search import unsafe_prefilter_fragments


# ---------------------------------------------------------------- unit

@pytest.mark.parametrize("query,expected", [
    ("ku", ["ku"]),                       # 2 chars: fragment, no trigram
    ("notes: valeur", ["notes", "valeur"]),  # synthetic label join
    ('"kubernetes"', ["kubernetes"]),     # JSON-escaped quote
    ("c:\\chemin", ["c", "chemin"]),      # JSON-escaped backslash
    ("100.0", ["100", "0"]),              # Python float rendering
    ("ligne\nsuivante", ["ligne", "suivante"]),  # extraction join
    ("emoji \U0001f600 test", ["emoji", "test"]),
    (": ", []),                           # only separators: stream
    ('""', []),
    ("1e+16", []),                        # scientific float: stream
])
def test_unsafe_prefilter_fragments(query, expected):
    assert unsafe_prefilter_fragments(query) == expected


def test_indexable_cursor_round_trip_and_rejects_garbage():
    from datetime import datetime, timezone
    from uuid import uuid4

    from fastapi import HTTPException

    from routers.ai.rag import (
        _decode_indexable_cursor,
        _encode_indexable_cursor,
    )

    created = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    pad_id = uuid4()
    assert _decode_indexable_cursor(
        _encode_indexable_cursor(created, pad_id)
    ) == (created, pad_id)
    with pytest.raises(HTTPException) as exc:
        _decode_indexable_cursor("not-a-cursor!!")
    assert exc.value.status_code == 400


def test_build_manifest_consumes_one_shot_iterable():
    """Entries only are retained: a generator (no len, no re-read)
    builds the same manifest as a list, collisions included."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from application.obsidian_sync import build_manifest

    updated = datetime(2026, 12, 19, tzinfo=timezone.utc)

    def pad(name, content):
        return SimpleNamespace(
            id=uuid4(), display_name=name, folder=None, tags=[],
            pad_type="document", updated_at=updated,
            data={"content": content, "format": "markdown"},
        )

    pads = [pad("Alpha", "one"), pad("Alpha", "two"), pad("Beta", "three")]
    from_list = build_manifest(list(pads))
    from_gen = build_manifest(iter(pads))
    assert from_gen == from_list
    paths = [e["path"] for e in from_gen]
    assert paths[0] == "Alpha.md" and paths[2] == "Beta.md"
    assert paths[1].startswith("Alpha (") and paths[1].endswith(").md")


# ---------------------------------------------------------- integration

async def _seed_library(session):
    """Owner + workspace + pads covering every bounded path."""
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner, other, ws = uuid4(), uuid4(), uuid4()
    suffix = owner.hex[:8]
    session.add_all([
        UserStore(id=owner, username=f"lotb-{suffix}",
                  email=f"lotb-{suffix}@example.test"),
        UserStore(id=other, username=f"lotb-o-{suffix}",
                  email=f"lotb-o-{suffix}@example.test"),
    ])
    await session.flush()
    session.add(WorkspaceStore(
        id=ws, name=f"LOTB {suffix}", owner_id=owner, is_default=False))
    await session.flush()
    # Workspace-scoped reads isolate these tests from public pads
    # other integration tests may have left in the shared database.
    session.add(WorkspaceMemberStore(
        id=uuid4(), workspace_id=ws, user_id=owner, role="owner"))
    await session.flush()

    base = datetime(2026, 12, 19, tzinfo=timezone.utc)
    seeded = []  # (pad_type, data, name, owner_id, extra kwargs)

    def add(pad_type, data, name, owner_id=None, **extra):
        seeded.append((pad_type, data, name, owner_id or owner, extra))

    add("document", {"content": "Un paragraphe kubernetes en prod.",
                     "format": "markdown"}, "Notes infra")
    add("document", {"content": 'Il a dit "kubernetes" hier.',
                     "format": "markdown"}, "Citation")
    add("document", {"content": "chemin c:\\kubernetes\\prod",
                     "format": "markdown"}, "Chemin")
    add("database", {
        "columns": [{"id": "c1", "name": "Notes"},
                    {"id": "c2", "name": "Score"}],
        "rows": [{"cells": {"c1": "kubernetes migration", "c2": 100.0}}],
    }, "Systems")
    add("document", {"content": "rien ici", "format": "markdown"},
        "Ku titre seul")
    add("document", {"content": "lien [[a]b]] et [[normal]]",
                     "format": "markdown"}, "Lieur")
    add("document", {"content": "cible", "format": "markdown"}, "a]b")
    add("document", {"content": "autre [[A]B]] casse", "format": "markdown"},
        "Lieur casse")
    add("document", {"content": "source video", "format": "markdown"},
        "Video source",
        source_url="https://www.youtube.com/watch?v=abc123&utm_source=x",
        source_type="youtube")
    add("document", {"content": "dossier un", "format": "markdown"},
        "Guest un", folder="GuestFolder")
    add("document", {"content": "dossier deux", "format": "markdown"},
        "Guest deux", folder="GuestFolder")
    add("document", {"content": "kubernetes secret", "format": "markdown"},
        "Privé autre", owner_id=other)

    pads = []
    for idx, (pad_type, data, name, owner_id, extra) in enumerate(seeded):
        pad = PadStore(
            id=uuid4(), owner_id=owner_id, display_name=name, data=data,
            sharing_policy="private", whitelist=[], pad_type=pad_type,
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=idx),
            updated_at=base + timedelta(minutes=idx),
            **extra,
        )
        pads.append(pad)
        session.add(pad)
    await session.commit()
    return owner, other, ws, seeded, pads


@pytest.mark.integration
async def test_unsafe_search_matches_brute_force(integration_session):
    from application.pads import PadQueryService
    from services.pad_search import match_pad

    owner, _other, ws, seeded, pads = await _seed_library(
        integration_session)

    def brute_force(query, limit=50):
        query = query.strip().lower()
        if len(query) < 2:
            return []
        expected = []
        for (pad_type, data, name, owner_id, _extra), pad in zip(
                seeded, pads):
            if owner_id != owner:
                continue
            matched = match_pad(pad_type, data, name, query)
            if matched is None:
                continue
            name_match, matches = matched
            expected.append({
                "pad_id": str(pad.id), "pad_name": name,
                "name_match": name_match, "verification_status": "unverified", "matches": matches,
            })
            if len(expected) >= limit:
                break
        return expected

    service = PadQueryService(integration_session)
    for query, limit in [
        ("ku", 50),                    # 2 chars, bounded
        ("ku", 2),                     # limit cut inside batches
        ("notes: kubernetes", 50),     # synthetic label join
        ('"kubernetes"', 50),          # JSON-escaped quote
        ("c:\\kubernetes", 50),        # JSON-escaped backslash
        ("score: 100.0", 50),          # label join + float rendering
        ("100.0", 50),
        (": ", 50),                    # stripped to 1 char: no results
        ("s: ", 50),                   # fragment "s" only
        ('""', 50),
        ("zz", 50),                    # absent 2-char query
    ]:
        got = await service.search(
            owner, query, limit=limit, workspace_id=ws)
        assert got == brute_force(query, limit), query


@pytest.mark.integration
async def test_unsafe_search_streams_candidates_and_stops_early(
        integration_session):
    """Candidates >> limit: transferred rows stay batch-bounded.

    1,000 pads all match the 2-char query "ku" (fragment branch) and
    the fragment-less query '""' (stream branch). Before the keyset
    streaming fix the fragment branch transferred every candidate id
    (1,000+) before verifying the first batch; now one candidate
    batch plus the verification batches up to the limit cross, and
    results keep the legacy order.
    """
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from application.pads import (
        SEARCH_UNSAFE_BATCH_SIZE,
        SEARCH_UNSAFE_CANDIDATE_BATCH_SIZE,
        PadQueryService,
    )
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner, ws = uuid4(), uuid4()
    suffix = owner.hex[:8]
    integration_session.add(UserStore(
        id=owner, username=f"lotb-stream-{suffix}",
        email=f"lotb-stream-{suffix}@example.test"))
    await integration_session.flush()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"LOTB stream {suffix}", owner_id=owner,
        is_default=False))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        id=uuid4(), workspace_id=ws, user_id=owner, role="owner"))
    await integration_session.flush()
    base = datetime(2026, 12, 24, tzinfo=timezone.utc)
    integration_session.add_all([
        PadStore(
            id=uuid4(), owner_id=owner,
            display_name=f"Stream {idx:04d}",
            data={"content": f'kubernetes "" numero {idx}',
                  "format": "markdown"},
            sharing_policy="private", whitelist=[], pad_type="document",
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=idx),
            updated_at=base + timedelta(minutes=idx),
        )
        for idx in range(1000)
    ])
    await integration_session.commit()

    class CountingResult:
        def __init__(self, result, counter):
            self._result, self._counter = result, counter

        def all(self):
            rows = self._result.all()
            self._counter.append(len(rows))
            return rows

        def first(self):
            row = self._result.first()
            self._counter.append(1 if row is not None else 0)
            return row

        def __getattr__(self, name):
            return getattr(self._result, name)

    class CountingSession:
        def __init__(self, session, counter):
            self._session, self._counter = session, counter

        async def execute(self, stmt, *args, **kwargs):
            return CountingResult(
                await self._session.execute(stmt, *args, **kwargs),
                self._counter)

        def __getattr__(self, name):
            return getattr(self._session, name)

    # One candidate batch + verification batches covering the limit
    # (+1 for the materialized-search_text probe on the fragment path).
    bound = (SEARCH_UNSAFE_CANDIDATE_BATCH_SIZE
             + 3 * SEARCH_UNSAFE_BATCH_SIZE + 1)
    for query in ("ku", '""'):
        counter = []
        service = PadQueryService(
            CountingSession(integration_session, counter))
        got = await service.search(owner, query, limit=50, workspace_id=ws)
        assert [r["pad_name"] for r in got] == [
            f"Stream {idx:04d}" for idx in range(50)], query
        assert sum(counter) <= bound, (query, sum(counter))


@pytest.mark.integration
async def test_safe_unmaterialized_search_streams_and_stops_early(
        integration_session):
    """Safe query + search_text NULL: transferred rows stay bounded.

    1,000 pads all match the safe query "kubernetes" and every
    search_text is NULL, forcing the legacy expression path. Before
    the keyset streaming fix that path transferred every candidate
    id, then re-queried the same ids ordered through an IN list
    (2,000+ rows here, and a hard asyncpg failure past 32,767
    candidates); now one candidate batch plus the verification
    batches up to the limit cross, results keep the legacy order,
    and a limit spanning several candidate batches still walks
    them in order.
    """
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from sqlalchemy import text

    from application.pads import (
        SEARCH_LEGACY_CANDIDATE_BATCH_SIZE,
        PadQueryService,
    )
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import (
        WorkspaceMemberStore,
        WorkspaceStore,
    )

    owner, ws = uuid4(), uuid4()
    suffix = owner.hex[:8]
    integration_session.add(UserStore(
        id=owner, username=f"lotb-legacy-{suffix}",
        email=f"lotb-legacy-{suffix}@example.test"))
    await integration_session.flush()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"LOTB legacy {suffix}", owner_id=owner,
        is_default=False))
    await integration_session.flush()
    integration_session.add(WorkspaceMemberStore(
        id=uuid4(), workspace_id=ws, user_id=owner, role="owner"))
    await integration_session.flush()
    base = datetime(2026, 12, 24, tzinfo=timezone.utc)
    integration_session.add_all([
        PadStore(
            id=uuid4(), owner_id=owner,
            display_name=f"Legacy {idx:04d}",
            data={"content": f"kubernetes numero {idx}",
                  "format": "markdown"},
            sharing_policy="private", whitelist=[], pad_type="document",
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=idx),
            updated_at=base + timedelta(minutes=idx),
        )
        for idx in range(1000)
    ])
    await integration_session.commit()
    # One NULL anywhere forces the legacy expression path; NULL on
    # every seeded pad is the extreme case. Direct search_text
    # updates do not fire the refresh trigger (data/pad_type only).
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET search_text = NULL "
        "WHERE workspace_id = CAST(:ws AS uuid)"), {"ws": str(ws)})
    await integration_session.commit()

    class CountingResult:
        def __init__(self, result, counter):
            self._result, self._counter = result, counter

        def all(self):
            rows = self._result.all()
            self._counter.append(len(rows))
            return rows

        def scalars(self):
            scalars = self._result.scalars()
            counter = self._counter

            class CountingScalars:
                def all(self):
                    rows = scalars.all()
                    counter.append(len(rows))
                    return rows

                def __getattr__(self, name):
                    return getattr(scalars, name)

            return CountingScalars()

        def first(self):
            row = self._result.first()
            self._counter.append(1 if row is not None else 0)
            return row

        def __getattr__(self, name):
            return getattr(self._result, name)

    class CountingSession:
        def __init__(self, session, counter):
            self._session, self._counter = session, counter

        async def execute(self, stmt, *args, **kwargs):
            return CountingResult(
                await self._session.execute(stmt, *args, **kwargs),
                self._counter)

        def __getattr__(self, name):
            return getattr(self._session, name)

    try:
        # Limit inside the first candidate batch: one candidate
        # batch + one verification batch of 50 (+1 materialized
        # probe row).
        counter = []
        service = PadQueryService(
            CountingSession(integration_session, counter))
        got = await service.search(
            owner, "kubernetes", limit=50, workspace_id=ws)
        assert [r["pad_name"] for r in got] == [
            f"Legacy {idx:04d}" for idx in range(50)]
        bound = SEARCH_LEGACY_CANDIDATE_BATCH_SIZE + 50 + 1
        assert sum(counter) <= bound, sum(counter)

        # Limit spanning candidate batches: 200 + 200 candidates,
        # 200 + 50 verification rows (+1 probe), order intact.
        counter = []
        service = PadQueryService(
            CountingSession(integration_session, counter))
        got = await service.search(
            owner, "kubernetes", limit=250, workspace_id=ws)
        assert [r["pad_name"] for r in got] == [
            f"Legacy {idx:04d}" for idx in range(250)]
        bound = 2 * SEARCH_LEGACY_CANDIDATE_BATCH_SIZE + 250 + 1
        assert sum(counter) <= bound, sum(counter)
    finally:
        # Leave no NULL behind: other integration tests share the DB.
        await integration_session.execute(text(
            "UPDATE pad_ws.pads SET search_text = "
            "lower(coalesce(data ->> 'content', '')) "
            "WHERE workspace_id = CAST(:ws AS uuid) "
            "AND search_text IS NULL"), {"ws": str(ws)})
        await integration_session.commit()


@pytest.mark.integration
async def test_by_source_and_bracket_backlinks(integration_session):
    from types import SimpleNamespace

    from routers.pad_router import get_backlinks, pad_by_source

    owner, _other, _ws, _seeded, pads = await _seed_library(
        integration_session)
    user = SimpleNamespace(id=owner)

    # Canonical comparison still finds the youtu.be form.
    found = await pad_by_source(
        "https://youtu.be/abc123", user=user, session=integration_session)
    assert found["exists"] is True
    assert found["display_name"] == "Video source"
    missing = await pad_by_source(
        "https://example.test/nope", user=user,
        session=integration_session)
    assert missing == {"exists": False}

    # Bracket-name target: literal [[a]b]] matches, case-insensitive,
    # prefiltered on search_text instead of scanning every data.
    target = next(p for p in pads if p.display_name == "a]b")
    result = await get_backlinks(
        target.id, user=user, session=integration_session)
    assert [b["display_name"] for b in result["backlinks"]] == [
        "Lieur", "Lieur casse",
    ]


@pytest.mark.integration
async def test_indexable_list_pages_reassemble_legacy(
        integration_session, monkeypatch):
    from types import SimpleNamespace

    import routers.ai.rag as rag_module
    from routers.ai.rag import indexable_list
    from services.rag_indexer import extract_text_from_pad

    owner, _other, ws, seeded, pads = await _seed_library(
        integration_session)
    user = SimpleNamespace(id=owner)
    legacy = [
        {
            "pad_id": str(pad.id),
            "display_name": name,
            "text": extract_text_from_pad(pad),
        }
        for (_t, _d, name, owner_id, _e), pad in zip(seeded, pads)
        if owner_id == owner
    ]

    # Count-bounded pages.
    collected, cursor, pages = [], None, 0
    while True:
        page = await indexable_list(
            user=user, session=integration_session, workspace_id=ws,
            cursor=cursor, limit=3)
        assert page["total"] == len(legacy)
        assert len(page["pads"]) <= 3
        collected.extend(page["pads"])
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
        assert pages < 20
    assert collected == legacy
    assert pages > 1

    # Byte-bounded pages: a tiny budget still yields every pad,
    # at least one per page, in order.
    monkeypatch.setattr(
        rag_module, "INDEXABLE_PAGE_MAX_TEXT_BYTES", 10)
    collected, cursor = [], None
    while True:
        page = await indexable_list(
            user=user, session=integration_session, workspace_id=ws,
            cursor=cursor, limit=50)
        assert page["pads"], "a page always holds at least one pad"
        collected.extend(page["pads"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert collected == legacy


@pytest.mark.integration
async def test_guest_folder_listing_is_summary_only(integration_session):
    from sqlalchemy import inspect as sa_inspect

    from application.membership import MembershipService
    from application.pads import pad_summary
    from application.principal import Principal

    owner, _other, _ws, _seeded, pads = await _seed_library(
        integration_session)
    service = MembershipService(integration_session)
    _link, token = await service.create_share_link(
        Principal(id=owner), folder="GuestFolder", role="viewer")

    # Fresh identity map, as in production: seeded pads would
    # otherwise already carry their data in this session.
    integration_session.expunge_all()
    resolved = await service.resolve_share_link(token)
    assert [p.display_name for p in resolved["pads"]] == [
        "Guest deux", "Guest un",
    ]
    # Summaries render without touching data, and data was never
    # loaded for the listing.
    for pad in resolved["pads"]:
        assert pad_summary(pad)["display_name"] == pad.display_name
        assert "data" in sa_inspect(pad).unloaded

    # One pad of the folder: loaded whole (content for guest page).
    guest_un = next(p for p in pads if p.display_name == "Guest un")
    single = await service.resolve_share_link(token, guest_un.id)
    assert [p.id for p in single["pads"]] == [guest_un.id]
    assert single["pads"][0].data["content"] == "dossier un"


@pytest.mark.integration
async def test_manifest_streams_batches(integration_session):
    """25 document pads cross the manifest batch boundary (20):
    entries identical to build_manifest over the same pads."""
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from application.obsidian_sync import ObsidianSyncService, build_manifest
    from application.principal import Principal
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceStore

    owner, ws = uuid4(), uuid4()
    suffix = owner.hex[:8]
    integration_session.add(UserStore(
        id=owner, username=f"lotb-m-{suffix}",
        email=f"lotb-m-{suffix}@example.test"))
    await integration_session.flush()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"LOTB M {suffix}", owner_id=owner, is_default=False))
    await integration_session.flush()
    base = datetime(2026, 12, 19, tzinfo=timezone.utc)
    pads = []
    for i in range(25):
        pad = PadStore(
            id=uuid4(), owner_id=owner, display_name=f"Doc {i:02d}",
            data={"content": f"# Doc {i}\n" + "texte " * 50,
                  "format": "markdown"},
            sharing_policy="private", whitelist=[], pad_type="document",
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=i),
            updated_at=base + timedelta(minutes=i),
        )
        pads.append(pad)
        integration_session.add(pad)
    await integration_session.commit()
    expected = build_manifest(pads)
    integration_session.expunge_all()

    manifest = await ObsidianSyncService(integration_session).manifest(
        Principal(id=owner))
    assert manifest["count"] == 25
    assert manifest["pads"] == expected
