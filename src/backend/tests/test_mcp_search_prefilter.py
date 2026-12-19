"""MCP search_pads chunk prefilter (2026-12-19 perf lot 3/4).

search_pads used to load every indexed chunk_text into Python
(33,969 chunks / 85 M chars on the real library) so score_lexical
could whole-word scan them. It now prefilters in SQL on the
materialized folded chunk text (lower(unaccent(chunk_text)),
trigram-indexed, migration f88c0ffee011) with one LIKE per term
form, folded by PostgreSQL itself, and keeps the unchanged Python
whole-word check authoritative on the returned subset.

These tests prove the equivalence against the legacy full load
(forced by nulling one folded row, which is exactly the reader's
fallback guard): same results, order, scores, matched terms, best
chunk, mode/notice and top_k truncation, plus the read boundary
(owner / trash / folder filters). Budgets and approvals live above
_tool_search_pads and are untouched.
"""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text as sa_text

import routers.mcp_router as mcp


async def _user(session):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"mcpsearch-{uid}",
                          email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, folder=None, tags=None, deleted=False):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name,
                   data={"content": "contenu sans rapport"},
                   pad_type="document", sharing_policy="private",
                   whitelist=[], folder=folder, tags=tags or [])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    if deleted:
        pad.deleted_at = datetime.now(timezone.utc)
    await session.commit()
    return pad


def _chunk(session, pad_id, index, text, embedding_vec=None):
    from database.models.embedding_model import PadEmbedding
    session.add(PadEmbedding(pad_id=pad_id, chunk_index=index,
                             chunk_text=text, embedding=[1.0, 0.0],
                             embedding_vec=embedding_vec))


async def _force_legacy(session, pad_id):
    """One unmaterialized row anywhere is the reader's fallback guard.

    Null a non-matching chunk: nulling a matching row would move its
    ctid and change the legacy heap order itself.
    """
    await session.execute(sa_text(
        "UPDATE pad_ws.pad_embeddings SET chunk_text_folded = NULL "
        "WHERE pad_id = :p"), {"p": pad_id})
    await session.commit()


async def _restore_folded(session):
    await session.execute(sa_text(
        "UPDATE pad_ws.pad_embeddings "
        "SET chunk_text_folded = pad_ws.fold_chunk_text(chunk_text) "
        "WHERE chunk_text_folded IS NULL"))
    await session.commit()


@pytest.mark.integration
async def test_prefiltered_search_matches_legacy(integration_session, monkeypatch):
    session = integration_session
    owner, stranger = await _user(session), await _user(session)

    zebra = await _pad(session, owner, "Animaux", folder="Projets", tags=["faune"])
    _chunk(session, zebra.id, 0, "Le ZÈBRE du référentiel mange")
    _chunk(session, zebra.id, 1, "zèbre référentiel second chunk, même nombre de termes")
    _chunk(session, zebra.id, 2, "rien a voir ici")
    kube = await _pad(session, owner, "Infra kubernetes", tags=["ops"])
    _chunk(session, kube.id, 0, "Kubernetes déploie le serveur de production")
    _chunk(session, kube.id, 1, "production production production")
    # Substring but not whole word: the prefilter returns it, the
    # Python recheck must reject it exactly like the legacy scan.
    ded = await _pad(session, owner, "Dédicace")
    _chunk(session, ded.id, 0, "Une dédicace au procédé WAAMDED")
    waam = await _pad(session, owner, "WAAM DED référentiel", folder="Vault")
    _chunk(session, waam.id, 0, "Wire arc additive manufacturing, dépôt direct")
    oeuvre = await _pad(session, owner, "Atelier")
    _chunk(session, oeuvre.id, 0, "L'œuvre en ßeta du cœur")
    ia = await _pad(session, owner, "Notes")
    _chunk(session, ia.id, 0, "ia locale et ia distante")
    trashed = await _pad(session, owner, "Corbeille", deleted=True)
    _chunk(session, trashed.id, 0, "zèbre référentiel kubernetes serveur ia")
    secret = await _pad(session, stranger, "Privé")
    _chunk(session, secret.id, 0, "zèbre référentiel kubernetes serveur ia")
    # Non-matching chunk whose folded row we null to force legacy.
    filler = await _pad(session, owner, "Remplissage")
    _chunk(session, filler.id, 0, "sans aucun rapport")
    await session.commit()

    async def no_embedding(*_a, **_k):
        return None
    monkeypatch.setattr(mcp, "_embed_query", no_embedding)

    searches = [
        {"query": "zebre referentiel"},        # accentless, accented chunk
        {"query": "zèbre référentiel"},        # accented query
        {"query": "kubernetes serveur production"},
        {"query": "xylophonezz"},              # absent term
        {"query": "ia"},                       # short term (< 3 chars)
        {"query": "œuvre"},                    # non-ASCII, unaccent expands
        {"query": "oeuvre coeur"},             # folded spellings, no legacy match
        {"query": "ded"},                      # substring-only pad must not match
        {"query": "WAAM DED référentiel"},
        {"query": "WAAM DED référentiel", "top_k": 1},
        {"query": "WAAM DED référentiel", "top_k": 20, "exclude_folders": ["Vault"]},
        {"query": "zebre", "folder": "Projets"},
        {"query": "zebre", "folder": "Vault"},
        {"query": "kubernetes", "tag": "ops"},
        {"query": "le la les"},                # stopwords only: no terms
    ]
    try:
        for args in searches:
            indexed = await mcp._tool_search_pads(args, owner, session)
            await _force_legacy(session, filler.id)
            try:
                legacy = await mcp._tool_search_pads(args, owner, session)
            finally:
                await _restore_folded(session)
            assert indexed == legacy, args
    finally:
        await _restore_folded(session)

    # Legacy content matching is form-exact (typed spelling or its
    # folded key), so the accented query is the one that hits the
    # accented chunk; the accentless query above already proved
    # indexed == legacy (both miss it, the WAAM title still hits).
    found = await mcp._tool_search_pads(
        {"query": "zèbre référentiel"}, owner, session)
    assert found["results"][0]["pad_id"] == str(zebra.id)
    assert {r["pad_id"] for r in found["results"]} == {str(zebra.id), str(waam.id)}
    # Best-chunk tie (both chunks match both terms): first in heap
    # order wins, as with the legacy scan.
    assert found["results"][0]["chunk_text"].startswith("Le ZÈBRE")
    assert found["results"][0]["matched_terms"] == ["zebre", "referentiel"]
    # Read boundary: trashed and stranger pads never surface.
    ids = {r["pad_id"] for r in found["results"]}
    assert str(trashed.id) not in ids and str(secret.id) not in ids
    other = await mcp._tool_search_pads(
        {"query": "zèbre référentiel"}, stranger, session)
    assert [r["pad_id"] for r in other["results"]] == [str(secret.id)]
    # Substring-only content does not become a match via the prefilter.
    ded_found = await mcp._tool_search_pads({"query": "ded"}, owner, session)
    assert str(ded.id) not in {r["pad_id"] for r in ded_found["results"]}


@pytest.mark.integration
async def test_prefiltered_search_pgvector_semantic_unchanged(
        integration_session, monkeypatch):
    """Semantic half from pgvector + lexical prefilter = legacy result.

    The legacy comparison is forced through the unmaterialized-row
    guard, which only changes how chunk texts are loaded; the
    pgvector top-chunks and the fusion are the same code both times.
    """
    session = integration_session
    owner = await _user(session)
    vec = [1.0] + [0.0] * 767
    near = await _pad(session, owner, "Proche")
    _chunk(session, near.id, 0, "sémantique pure sans le mot", embedding_vec=vec)
    lexical = await _pad(session, owner, "Lexical")
    _chunk(session, lexical.id, 0, "le motcleunique est ici",
           embedding_vec=[0.0, 1.0] + [0.0] * 766)
    filler = await _pad(session, owner, "Remplissage")
    _chunk(session, filler.id, 0, "sans aucun rapport")
    await session.commit()

    async def embedding(*_a, **_k):
        return vec
    monkeypatch.setattr(mcp, "_embed_query", embedding)
    monkeypatch.setattr("config.RAG_PGVECTOR", True)

    args = {"query": "motcleunique", "top_k": 20}
    try:
        indexed = await mcp._tool_search_pads(args, owner, session)
        await _force_legacy(session, filler.id)
        try:
            legacy = await mcp._tool_search_pads(args, owner, session)
        finally:
            await _restore_folded(session)
    finally:
        await _restore_folded(session)
    assert indexed == legacy
    assert indexed["mode"] == "hybrid" and indexed["degraded"] is False
    by_id = {r["pad_id"]: r for r in indexed["results"]}
    assert by_id[str(near.id)]["chunk_text"] == "sémantique pure sans le mot"
    assert by_id[str(lexical.id)]["matched_terms"] == ["motcleunique"]


@pytest.mark.integration
async def test_prefiltered_search_top_k_truncation_matches_legacy(
        integration_session, monkeypatch):
    session = integration_session
    owner = await _user(session)
    for i in range(30):
        pad = await _pad(session, owner, f"Pad {i}")
        _chunk(session, pad.id, 0, f"motcleunique numero {i}")
    filler = await _pad(session, owner, "Remplissage")
    _chunk(session, filler.id, 0, "sans aucun rapport")
    await session.commit()

    async def no_embedding(*_a, **_k):
        return None
    monkeypatch.setattr(mcp, "_embed_query", no_embedding)

    args = {"query": "motcleunique", "top_k": 20}
    try:
        indexed = await mcp._tool_search_pads(args, owner, session)
        await _force_legacy(session, filler.id)
        try:
            legacy = await mcp._tool_search_pads(args, owner, session)
        finally:
            await _restore_folded(session)
    finally:
        await _restore_folded(session)
    assert indexed == legacy
    assert len(indexed["results"]) == 20
