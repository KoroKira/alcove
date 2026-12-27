"""Lexical RAG chunk prefilter (2026-12-19 perf lot).

/rag/knn's exact-word half regex-scanned every indexed chunk per
question (33,969 chunks / 85 M chars on the real library, ~0.35 s
one term, ~0.55-0.7 s multi-term). It now prefilters on the
materialized folded chunk text (lower(unaccent(chunk_text)),
trigram-indexed), keeps the accent regex as the exact recheck and
orders by ctid (the legacy seq-scan heap order), so results, order
and the LIMIT 500 truncation are unchanged. These tests prove the
equivalence against the legacy scan (forced by nulling one folded
row, which is exactly the reader's fallback guard), plus the
trigger maintenance and the read boundary.
"""
from uuid import uuid4

import pytest
from sqlalchemy import text as sa_text


async def _user(session):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"chunkrag-{uid}",
                          email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, deleted=False):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name,
                   data={"content": "contenu sans rapport"},
                   pad_type="document", sharing_policy="private",
                   whitelist=[])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    if deleted:
        from datetime import datetime, timezone
        pad.deleted_at = datetime.now(timezone.utc)
    await session.commit()
    return pad


def _chunk(session, pad_id, index, text):
    from database.models.embedding_model import PadEmbedding
    session.add(PadEmbedding(pad_id=pad_id, chunk_index=index,
                             chunk_text=text,
                             embedding_vec=[1.0, 0.0] + [0.0] * 766))


async def _lexical(session, user_id, query):
    from routers.ai.rag import _lexical_matches
    return await _lexical_matches(session, user_id, None, query)


@pytest.mark.integration
async def test_folded_trigger_and_indexed_lexical_equivalence(integration_session):
    session = integration_session
    owner, stranger = await _user(session), await _user(session)
    zebra = await _pad(session, owner, "Animaux")
    kube = await _pad(session, owner, "Infra")
    trashed = await _pad(session, owner, "Corbeille", deleted=True)
    secret = await _pad(session, stranger, "Secret")
    _chunk(session, zebra.id, 0, "Le ZÈBRE du référentiel mange")
    _chunk(session, zebra.id, 1, "rien a voir ici")
    _chunk(session, kube.id, 0, "Kubernetes déploie le serveur")
    _chunk(session, trashed.id, 0, "zèbre référentiel kubernetes serveur")
    _chunk(session, secret.id, 0, "zèbre référentiel kubernetes serveur")
    await session.commit()

    # Trigger materializes the folded text on insert.
    folded = (await session.execute(sa_text(
        "SELECT chunk_text_folded FROM pad_ws.pad_embeddings "
        "WHERE pad_id = :p ORDER BY chunk_index"), {"p": zebra.id})).scalars().all()
    assert folded[0] == "le zebre du referentiel mange"

    for query in (
        "zebre referentiel",          # accentless query, accented chunk
        "zèbre référentiel",          # accented query
        "kubernetes serveur",
        "xylophonezz",                # absent term
        "ia zebre",                   # short term: legacy path
    ):
        indexed = await _lexical(session, owner, query)
        # Force the legacy scan: one unmaterialized row anywhere is
        # the reader's fallback guard.
        await session.execute(sa_text(
            "UPDATE pad_ws.pad_embeddings SET chunk_text_folded = NULL "
            "WHERE pad_id = :p AND chunk_index = 1"), {"p": zebra.id})
        await session.commit()
        legacy = await _lexical(session, owner, query)
        assert indexed == legacy, query
        # Restore materialization for the next query.
        await session.execute(sa_text(
            "UPDATE pad_ws.pad_embeddings "
            "SET chunk_text_folded = pad_ws.fold_chunk_text(chunk_text) "
            "WHERE chunk_text_folded IS NULL"))
        await session.commit()

    hits = await _lexical(session, owner, "zebre referentiel")
    assert [h["pad_id"] for h in hits] == [str(zebra.id)]
    assert hits[0]["score"] == 1.0
    # Read boundary: trashed and stranger pads never surface, and a
    # stranger sees only their own chunk.
    other = await _lexical(session, stranger, "zebre referentiel")
    assert [h["pad_id"] for h in other] == [str(secret.id)]


@pytest.mark.integration
async def test_indexed_lexical_limit_500_truncation_matches_legacy(integration_session):
    session = integration_session
    owner = await _user(session)
    # 600 matching chunks over 600 pads: the LIMIT 500 truncation
    # must keep the same rows (ctid order = legacy heap order).
    pads = []
    for i in range(600):
        pad = await _pad(session, owner, f"Pad {i}")
        pads.append(pad)
        _chunk(session, pad.id, 0, f"motcleunique numero {i}")
    # A non-matching chunk to null later: nulling a matching row
    # would move its ctid and change the legacy heap order itself.
    other = await _pad(session, owner, "Autre")
    _chunk(session, other.id, 0, "sans rapport")
    await session.commit()

    indexed = await _lexical(session, owner, "motcleunique")
    await session.execute(sa_text(
        "UPDATE pad_ws.pad_embeddings SET chunk_text_folded = NULL "
        "WHERE pad_id = :p"), {"p": other.id})
    await session.commit()
    legacy = await _lexical(session, owner, "motcleunique")
    assert indexed == legacy
    assert len(indexed) == 500
