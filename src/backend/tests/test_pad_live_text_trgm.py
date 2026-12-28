"""Live (un-chunked) pad text prefilter perf lot (#467, 2026-12-28).

``_lexical_matches``'s "fresh note" half (a pad edited since its last
embedding run) re-derived the CASE + jsonb ->> 'content' + lower()
expression once per accent-variant LIKE for every readable pad
instead of reading the materialized, trigram-indexed
``PadStore.search_text`` column already used by the common-word
search lot (2026-12-19). Measured on a synthetic 6,000-pad library:
the live expression turned this prefilter into a ~4.9 s sequential
scan that blew the caller's 1,500 ms statement timeout on every
single Cmd+K sourced-answer call. These tests prove the materialized
path returns exactly the legacy results (forced by nulling one pad's
search_text, the reader's own fallback guard), plus the read
boundary.
"""
from uuid import uuid4

import pytest
from sqlalchemy import text as sa_text


async def _user(session):
    from database.models import UserStore
    uid = uuid4()
    session.add(UserStore(id=uid, username=f"livetext-{uid}",
                          email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, content, deleted=False):
    from application.membership import MembershipService
    from database.models import PadStore
    pad = PadStore(id=uuid4(), owner_id=owner, display_name=name,
                   data={"content": content}, pad_type="document",
                   sharing_policy="private", whitelist=[])
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    if deleted:
        from datetime import datetime, timezone
        pad.deleted_at = datetime.now(timezone.utc)
    await session.commit()
    return pad


async def _lexical(session, user_id, query):
    from routers.ai.rag import _lexical_matches
    return await _lexical_matches(session, user_id, None, query)


@pytest.mark.integration
async def test_materialized_search_text_equivalence_and_read_boundary(
        integration_session):
    session = integration_session
    owner, stranger = await _user(session), await _user(session)
    zebra = await _pad(session, owner, "Animaux", "Le ZÈBRE du référentiel mange")
    kube = await _pad(session, owner, "Infra", "Kubernetes déploie le serveur")
    trashed = await _pad(session, owner, "Corbeille",
                          "zèbre référentiel kubernetes serveur", deleted=True)
    secret = await _pad(session, stranger, "Secret",
                        "zèbre référentiel kubernetes serveur")

    # Trigger materializes search_text on insert (common-word lot).
    materialized = (await session.execute(sa_text(
        "SELECT search_text FROM pad_ws.pads WHERE id = :p"), {"p": zebra.id}
    )).scalar_one()
    assert materialized == "le zèbre du référentiel mange"

    for query in (
        "zebre referentiel",          # accentless query, accented live text
        "zèbre référentiel",          # accented query
        "kubernetes serveur",
        "xylophonezz",                # absent term
        "ia zebre",                   # short term: legacy regex window
    ):
        indexed = await _lexical(session, owner, query)
        # Force the legacy expression path: one NULL search_text
        # anywhere is the reader's own fallback guard.
        await session.execute(sa_text(
            "UPDATE pad_ws.pads SET search_text = NULL WHERE id = :p"),
            {"p": kube.id})
        await session.commit()
        legacy = await _lexical(session, owner, query)
        assert indexed == legacy, query
        # Restore materialization for the next query.
        await session.execute(sa_text(
            "UPDATE pad_ws.pads SET search_text = "
            "CASE WHEN pad_type = 'document' "
            "THEN lower(coalesce(data ->> 'content', '')) "
            "ELSE lower(data::text) END "
            "WHERE search_text IS NULL"))
        await session.commit()

    hits = await _lexical(session, owner, "zebre referentiel")
    assert [h["pad_id"] for h in hits] == [str(zebra.id)]
    assert hits[0]["score"] == 1.0
    # Read boundary: trashed and stranger pads never surface, and a
    # stranger sees only their own pad.
    other = await _lexical(session, stranger, "zebre referentiel")
    assert [h["pad_id"] for h in other] == [str(secret.id)]
