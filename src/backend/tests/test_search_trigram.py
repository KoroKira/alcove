"""Search prefilter non-regression (2026-12-19 perf lot).

Unit layer: prefilter safety classification + accent LIKE variants.
Integration layer (real PostgreSQL): PadQueryService.search() must
return exactly what the legacy full scan returned — same pads, same
order, same excerpts — across the sparse trigram path, the dense
ordered path and the legacy fallback for unsafe queries. The expected
results are computed here by brute force with match_pad() over the
seeded pads, independently of the SQL under test.
"""

import pytest

from services.hybrid_search import accent_like_patterns
from services.pad_search import like_pattern, match_pad, prefilter_safe


# ---------------------------------------------------------------- unit

@pytest.mark.parametrize("query", [
    "kubernetes", "kube", "référentiel", "mot-clé", "l'ami", "a_b",
    "50%", "3.11", "«bonjour»", "phrase avec espaces", "c++",
])
def test_prefilter_safe_accepts_plain_queries(query):
    assert prefilter_safe(query)


@pytest.mark.parametrize("query", [
    "ab",               # too short for trigrams
    '"citation',        # JSON escapes the quote in data::text
    "c:\\chemin",       # JSON escapes the backslash
    "notes: valeur",    # synthetic "label: value" extraction join
    "100.0",            # Python float rendering vs JSONB number
    "ligne\nsuivante",  # control character, JSON-escaped
    "emoji \U0001f600", # outside the Latin-1 safe alphabet
])
def test_prefilter_safe_rejects_unsafe_queries(query):
    assert not prefilter_safe(query)


def test_like_pattern_escapes_wildcards():
    assert like_pattern("50%_x") == "%50\\%\\_x%"
    assert like_pattern("kubernetes") == "%kubernetes%"


def test_accent_like_patterns_are_a_superset():
    # Every accent spelling of the full term must contain one of the
    # window patterns (otherwise the SQL prefilter could lose a pad
    # the Python exact-word check would have accepted).
    spellings = ["référentiel", "referentiel", "réferentiel", "referéntiel"]
    patterns = accent_like_patterns("referentiel")
    assert patterns is not None and len(patterns) <= 256
    for spelling in spellings:
        assert any(p.strip("%") in spelling for p in patterns), spelling
    assert accent_like_patterns("kubernetes") is not None
    # Vowel soup: cheapest window still explodes -> regex fallback.
    assert accent_like_patterns("aeiou") is None


# ---------------------------------------------------------- integration

@pytest.mark.integration
async def test_search_matches_legacy_full_scan(integration_session):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from application.pads import PadQueryService
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceStore

    owner, other = uuid4(), uuid4()
    ws = uuid4()
    suffix = owner.hex[:8]
    integration_session.add_all([
        UserStore(id=owner, username=f"fts-{suffix}",
                  email=f"fts-{suffix}@example.test"),
        UserStore(id=other, username=f"fts-other-{suffix}",
                  email=f"fts-other-{suffix}@example.test"),
    ])
    await integration_session.flush()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"FTS {suffix}", owner_id=owner, is_default=False))
    await integration_session.flush()

    base = datetime(2026, 12, 19, tzinfo=timezone.utc)
    seeded = []  # (pad_type, data, display_name) in created_at order

    def add(pad_type, data, name, owner_id=None, deleted=False):
        seeded.append((pad_type, data, name, owner_id or owner, deleted))

    add("document", {"content": "Un paragraphe kubernetes en prod.",
                     "format": "markdown"}, "Notes infra")
    add("document", {"content": "Le Référentiel partagé, version 3.11.",
                     "format": "markdown"}, "Doc référentiel")
    add("document", {"content": 'Il a dit "kubernetes" hier.',
                     "format": "markdown"}, "Citation")
    add("canvas", {"elements": [{"id": "e1", "text": "noeud kubernetes"}]},
        "Archi")
    add("kanban", {"columns": [{"title": "À faire", "cards": [
        {"title": "Migrate Kubernetes", "desc": "Move cluster"}]}]}, "Infra")
    add("database", {
        "columns": [{"id": "c1", "name": "Notes"}],
        "rows": [{"cells": {"c1": "kubernetes migration"}}],
    }, "Systems")
    add("document", {"content": "rien ici", "format": "markdown"},
        "Kubernetes titre seul")
    # Query hits only JSON metadata: LIKE candidate, match_pad rejects.
    add("document", {"content": "rien non plus", "format": "markdown",
                     "kubernetes_meta": 1}, "Faux positif")
    # Private pad of another owner and a trashed pad: never returned.
    add("document", {"content": "kubernetes secret", "format": "markdown"},
        "Privé autre", owner_id=other)
    add("document", {"content": "kubernetes corbeille", "format": "markdown"},
        "Corbeille", deleted=True)
    # Dense term: > probe limit (200) LIKE matches, interleaved with
    # metadata-only false positives the verifier must skip.
    for i in range(215):
        if i % 10 == 0:
            add("document", {"content": "sans le mot", "format": "markdown",
                             "denseword_meta": i}, f"Dense faux {i}")
        else:
            add("document",
                {"content": f"denseword numéro {i}", "format": "markdown"},
                f"Dense {i}")

    pads = []
    for idx, (pad_type, data, name, owner_id, deleted) in enumerate(seeded):
        pad = PadStore(
            id=uuid4(), owner_id=owner_id, display_name=name, data=data,
            sharing_policy="private", whitelist=[], pad_type=pad_type,
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=idx),
            updated_at=base + timedelta(minutes=idx),
            deleted_at=base if deleted else None,
        )
        pads.append(pad)
        integration_session.add(pad)
    await integration_session.commit()

    def brute_force(query, limit=50):
        query = query.strip().lower()
        expected = []
        for (pad_type, data, name, owner_id, deleted), pad in zip(seeded, pads):
            if owner_id != owner or deleted:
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
        ("kubernetes", 50),        # sparse trigram path, all pad types
        ("kube", 50),              # partial word (substring semantics)
        ("référentiel", 50),       # accented query
        ("notes: kubernetes", 50), # unsafe -> legacy scan (label join)
        ('"kubernetes"', 50),      # unsafe -> legacy scan (JSON escape)
        ("ku", 50),                # too short -> legacy scan
        ("denseword", 50),         # dense ordered path, limit cut
        ("denseword", 500),        # dense path, exhaust the batches
        ("motabsentpartout", 50),  # no match at all
    ]:
        got = await service.search(owner, query, limit=limit)
        assert got == brute_force(query, limit), query



@pytest.mark.integration
async def test_search_materialized_paths_match_legacy(
    integration_session, monkeypatch
):
    """Common-word lot: probe / dense parallel scan /
    unmaterialized legacy paths all return the brute-force results.

    The dense path is forced deterministically (probe stubbed to
    time out) because the seeded library is far too small to time
    out on its own.
    """
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from sqlalchemy import select, text

    import application.pads as pads_module
    from application.pads import PadQueryService
    from database.models.pad_model import PadStore
    from database.models.user_model import UserStore
    from database.models.workspace_model import WorkspaceStore

    # Any row left unmaterialized by another test would force the
    # legacy path for every search; materialize them correctly.
    await integration_session.execute(text(
        "UPDATE pad_ws.pads SET search_text = CASE "
        "WHEN pad_type = 'document' "
        "THEN lower(coalesce(data ->> 'content', '')) "
        "ELSE lower(data::text) END WHERE search_text IS NULL"
    ))

    owner, other = uuid4(), uuid4()
    ws = uuid4()
    suffix = owner.hex[:8]
    integration_session.add_all([
        UserStore(id=owner, username=f"mat-{suffix}",
                  email=f"mat-{suffix}@example.test"),
        UserStore(id=other, username=f"mat-other-{suffix}",
                  email=f"mat-other-{suffix}@example.test"),
    ])
    await integration_session.flush()
    integration_session.add(WorkspaceStore(
        id=ws, name=f"MAT {suffix}", owner_id=owner, is_default=False))
    await integration_session.flush()

    base = datetime(2026, 12, 19, tzinfo=timezone.utc)
    seeded = []

    def add(pad_type, data, name, owner_id=None, deleted=False):
        seeded.append((pad_type, data, name, owner_id or owner, deleted))

    # Common term in most pads, interleaved with metadata-only
    # false positives, title-only matches and non-document types.
    for i in range(30):
        if i % 7 == 3:
            add("document", {"content": "sans le mot",
                             "format": "markdown",
                             "commonword_meta": i}, f"Faux {i}")
        elif i % 7 == 5:
            add("document", {"content": "rien", "format": "markdown"},
                f"Commonword titre {i}")
        else:
            add("document",
                {"content": f"commonword numéro {i} et rareword{i % 3}",
                 "format": "markdown"},
                f"Pad {i}")
    # Malformed document content: extraction yields "", title only.
    add("document", {"content": 12345, "format": "markdown"},
        "Commonword malformé")
    add("canvas", {"elements": [{"id": "e1", "text": "noeud commonword"}]},
        "Archi")
    add("kanban", {"columns": [{"title": "À faire", "cards": [
        {"title": "Commonword card", "desc": "x"}]}]}, "Infra")
    add("document", {"content": "commonword secret",
                     "format": "markdown"}, "Privé", owner_id=other)
    add("document", {"content": "commonword corbeille",
                     "format": "markdown"}, "Corbeille", deleted=True)

    pads = []
    for idx, (pad_type, data, name, owner_id, deleted) in enumerate(seeded):
        pad = PadStore(
            id=uuid4(), owner_id=owner_id, display_name=name, data=data,
            sharing_policy="private", whitelist=[], pad_type=pad_type,
            tags=[], workspace_id=ws,
            created_at=base + timedelta(minutes=idx),
            updated_at=base + timedelta(minutes=idx),
            deleted_at=base if deleted else None,
        )
        pads.append(pad)
        integration_session.add(pad)
    await integration_session.commit()

    def brute_force(query, limit=50):
        query = query.strip().lower()
        expected = []
        for (pad_type, data, name, owner_id, deleted), pad in zip(seeded, pads):
            if owner_id != owner or deleted:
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
    queries = [("commonword", 10), ("commonword", 50),
               ("rareword1", 50), ("motabsentpartout", 50)]

    # Trigger maintained the column; entity selects stay deferred.
    stored = (await integration_session.execute(
        select(PadStore.search_text).where(PadStore.id == pads[0].id)
    )).scalar_one()
    assert stored is not None and "commonword" in stored
    entity = (await integration_session.execute(
        select(PadStore).where(PadStore.id == pads[0].id)
    )).scalars().one()
    assert "search_text" not in entity.__dict__

    # a) Materialized probe path (default constants).
    for query, limit in queries:
        got = await service.search(owner, query, limit=limit)
        assert got == brute_force(query, limit), ("probe", query)

    # b) Dense path: probe forced to time out, so the parallel
    # strpos scan over search_text enumerates the candidates.
    async def probe_timeout(session, stmt, timeout_ms):
        return None

    monkeypatch.setattr(
        pads_module, "execute_rows_with_timeout", probe_timeout)
    for query, limit in queries:
        got = await service.search(owner, query, limit=limit)
        assert got == brute_force(query, limit), ("dense", query)
    monkeypatch.undo()

    # c) One unmaterialized row anywhere forces the legacy
    # expression path, with identical results.
    await integration_session.execute(
        text("UPDATE pad_ws.pads SET search_text = NULL WHERE id = :id"),
        {"id": pads[0].id},
    )
    await integration_session.commit()
    for query, limit in queries:
        got = await service.search(owner, query, limit=limit)
        assert got == brute_force(query, limit), ("legacy", query)

    # d) A data update re-materializes through the trigger.
    entity.data = {"content": "nouveauterme unique", "format": "markdown"}
    await integration_session.commit()
    got = await service.search(owner, "nouveauterme", limit=50)
    assert [r["pad_id"] for r in got] == [str(pads[0].id)]
    got = await service.search(owner, "commonword", limit=50)
    assert str(pads[0].id) not in [r["pad_id"] for r in got]
