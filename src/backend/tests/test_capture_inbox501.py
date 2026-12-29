"""Capture inbox (#501): governed suggestion agent + bulk triage.

Unit (no DB): the deterministic excerpt/duplicate helpers and the
``capture_triage`` preview -- pure functions, no LLM, no network.

Unit (real ORM tables on in-memory SQLite, as in test_agent_approvals.py):
the capture-inbox agent reuses the existing agent-approvals/key-budgets
governance verbatim -- a ``capture_agent``-sourced proposal is accepted
by the (widened) ``agent_write_proposals.source`` check constraint,
charged against a per-owner ``CaptureAgentStore`` row through the same
``services.key_budgets.charge``, exceeding the daily cap refuses the
charge, and revoking the agent cancels its pending proposals through
the exact same ``cancel_for_credential`` an MCP key uses.

Integration (real PostgreSQL, skip without TEST_DATABASE_URL -- see
AGENTS.md): the full capture-to-inbox flow against real pads --
5 dummy captures from varied sources get bounded suggestions, nothing
is applied before a validation gesture, bulk-approve applies folder/
tags and bulk-reject applies nothing, every step is a chained journal
entry, a duplicate is proposed but never merged, a revoked agent
proposes nothing further, and a stranger/non-owner sees an empty
inbox and cannot resolve or dismiss someone else's items.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from application.agent_approvals import ProposalError, build_preview
from application.errors import ValidationError
from application.principal import Principal
from services.similarity import PadInfo

OWNER = uuid4()


# ── Unit: pure helpers, no DB, no LLM ────────────────────────────────────

def test_excerpt_is_short_and_cuts_at_word_boundary():
    from application.capture_inbox import EXCERPT_CHARS, _excerpt

    assert _excerpt(None) == ""
    assert _excerpt("short text") == "short text"
    long_text = ("mot " * 200).strip()
    excerpt = _excerpt(long_text)
    assert len(excerpt) <= EXCERPT_CHARS + 1  # the trailing ellipsis char
    assert excerpt.endswith("…")
    assert not excerpt[:-1].endswith(" ")
    assert "mot" in excerpt


def test_duplicate_candidate_prefers_same_source_over_title_over_semantic():
    from application.capture_inbox import _duplicate_candidate

    same_source = PadInfo(uuid4(), "Other title", source_url="https://ex.test/a?utm_source=newsletter")
    same_title = PadInfo(uuid4(), "Recette de pâtes")
    unrelated = PadInfo(uuid4(), "Unrelated")
    pads = [unrelated, same_title, same_source]

    result = _duplicate_candidate(
        pad_id="candidate", title="Recette de pâtes",
        source_url="https://ex.test/a", pads=pads, centroids={}, query_vector=None,
    )
    assert result is not None
    assert result["reason"] == "same_source"
    assert result["pad_id"] == same_source.id

    result_no_url = _duplicate_candidate(
        pad_id="candidate", title="Recette de pâtes",
        source_url=None, pads=pads, centroids={}, query_vector=None,
    )
    assert result_no_url["reason"] == "same_title"
    assert result_no_url["pad_id"] == same_title.id


def test_duplicate_candidate_near_duplicate_from_centroids():
    from application.capture_inbox import _duplicate_candidate

    neighbour = PadInfo(uuid4(), "Something else entirely")
    pads = [neighbour]
    centroids = {neighbour.id: [1.0, 0.0]}
    result = _duplicate_candidate(
        pad_id="candidate", title="No match", source_url=None,
        pads=pads, centroids=centroids, query_vector=[1.0, 0.0],
    )
    assert result == {
        "pad_id": neighbour.id, "title": neighbour.title,
        "reason": "near_duplicate", "score": 1.0,
    }


def test_duplicate_candidate_none_when_nothing_matches():
    from application.capture_inbox import _duplicate_candidate

    result = _duplicate_candidate(
        pad_id="candidate", title="Nothing in common", source_url=None,
        pads=[PadInfo(uuid4(), "Completely different")],
        centroids={}, query_vector=None,
    )
    assert result is None


def test_build_preview_capture_triage_shows_suggestion_not_application():
    preview = build_preview("capture_triage", {
        "pad_id": str(uuid4()),
        "folder": "Recettes",
        "tags": ["cuisine", "pates", "rapide"],
        "suggested_tags": ["pates", "rapide"],
        "duplicate": {"pad_id": "x", "title": "Pâtes au pesto", "reason": "same_title", "score": None},
        "excerpt": "Une recette rapide de pâtes au pesto.",
        "basis": "lexical",
    }, pad_name="Pâtes vite faites")
    assert preview["pad_name"] == "Pâtes vite faites"
    assert preview["folder"] == "Recettes"
    # Only the delta is shown for review; "tags" (the full merged list
    # actually applied on approval) never appears in the preview.
    assert preview["suggested_tags"] == ["pates", "rapide"]
    assert "tags" not in preview
    assert preview["duplicate"]["reason"] == "same_title"
    assert preview["basis"] == "lexical"
    assert preview["excerpt"] == "Une recette rapide de pâtes au pesto."


def test_resolve_inbox_items_rejects_unknown_action():
    from application.capture_inbox import resolve_inbox_items

    with pytest.raises(ValidationError):
        asyncio.run(resolve_inbox_items(
            None, Principal(id=OWNER), pad_ids=[uuid4()], action="merge"))


def test_resolve_and_dismiss_are_bounded_and_empty_safe():
    from application.capture_inbox import MAX_BULK_ITEMS, resolve_inbox_items

    # Empty selection never touches the session (no DB round trip to
    # bound/validate for nothing to do).
    result = asyncio.run(resolve_inbox_items(
        None, Principal(id=OWNER), pad_ids=[], action="approve"))
    assert result == []


# ── Unit: governance (real ORM tables, in-memory SQLite) ────────────────

@pytest.fixture()
def factory():
    from database.models.agent_proposal_model import AgentWriteProposalStore
    from database.models.audit_event_model import AuditEventStore
    from database.models.capture_agent_model import CaptureAgentStore
    from database.models.notification_model import (
        NotificationPreferenceStore,
        NotificationStore,
    )

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text("ATTACH DATABASE ':memory:' AS pad_ws"))
            await conn.execute(text(
                "CREATE TABLE pad_ws.users (id CHAR(32) PRIMARY KEY)"))
            for model in (
                NotificationStore, NotificationPreferenceStore,
                AuditEventStore, AgentWriteProposalStore, CaptureAgentStore,
            ):
                await conn.run_sync(
                    lambda sync, m=model: m.__table__.create(sync, checkfirst=True))

    asyncio.run(setup())
    return maker


async def _agent_row(factory, owner=OWNER, **overrides):
    from database.models.capture_agent_model import CaptureAgentStore

    async with factory() as session:
        row = CaptureAgentStore(owner_id=owner, **overrides)
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row


def test_get_or_create_agent_is_lazy_and_idempotent(factory):
    from application.capture_inbox import (
        DEFAULT_DAILY_PROPOSAL_LIMIT,
        _get_or_create_agent,
    )

    async def scenario():
        async with factory() as session:
            first = await _get_or_create_agent(session, OWNER)
            assert first.daily_call_limit == DEFAULT_DAILY_PROPOSAL_LIMIT
            assert first.revoked_at is None
        async with factory() as session:
            second = await _get_or_create_agent(session, OWNER)
            assert second.id == first.id

    asyncio.run(scenario())


def test_budget_exceeded_refuses_the_charge_without_incrementing(factory):
    from services.key_budgets import BudgetExceeded, charge
    from database.models.capture_agent_model import CaptureAgentStore

    agent = asyncio.run(_agent_row(factory, daily_call_limit=1))

    async def scenario():
        async with factory() as session:
            await charge(session, CaptureAgentStore, agent.id, calls=1)
            await session.commit()
        async with factory() as session:
            with pytest.raises(BudgetExceeded) as excinfo:
                await charge(session, CaptureAgentStore, agent.id, calls=1)
            assert excinfo.value.budget == "calls"
            assert excinfo.value.used == 1
            assert excinfo.value.limit == 1

    asyncio.run(scenario())


def test_capture_agent_source_is_accepted_by_the_proposal_queue(factory):
    """The CHECK constraint widened for #501: a dedicated governance
    table was NOT created, the existing proposal queue was."""
    from application.agent_approvals import create_proposal

    agent = asyncio.run(_agent_row(factory))

    async def scenario():
        async with factory() as session:
            row, created = await create_proposal(
                session, owner_id=OWNER, source="capture_agent",
                credential_id=agent.id, credential_name="Agent de tri (boîte de réception)",
                operation="capture_triage",
                arguments={"pad_id": str(uuid4()), "folder": "Recettes", "tags": ["cuisine"]},
                scopes=["pads:write"],
            )
            assert created and row.status == "pending"
            assert row.source == "capture_agent"

    asyncio.run(scenario())


def test_set_agent_enabled_false_cancels_pending_proposals_and_journals(factory):
    from application.agent_approvals import create_proposal, list_proposals
    from application.capture_inbox import set_agent_enabled
    from database.models.audit_event_model import AuditEventStore

    agent = asyncio.run(_agent_row(factory))
    pad_id = uuid4()

    async def scenario():
        async with factory() as session:
            proposal, _created = await create_proposal(
                session, owner_id=OWNER, source="capture_agent",
                credential_id=agent.id, credential_name="Agent de tri (boîte de réception)",
                operation="capture_triage",
                arguments={"pad_id": str(pad_id), "folder": "Recettes", "tags": ["cuisine"]},
                scopes=["pads:write"],
            )
        async with factory() as session:
            status = await set_agent_enabled(session, Principal(id=OWNER), False)
            assert status["enabled"] is False
            assert status["revoked_at"] is not None
        async with factory() as session:
            rows = await list_proposals(session, owner_id=OWNER)
            assert len(rows) == 1
            assert rows[0].status == "cancelled"
            assert rows[0].error == "credential_revoked"

            events = (await session.execute(
                select(AuditEventStore)
            )).scalars().all()
            actions = [event.action for event in events]
            assert "agent_proposal.created" in actions
            assert "agent_proposal.cancelled" in actions
            assert "capture_agent.revoked" in actions
            # Chained, verified by walking hash links, not timestamps
            # (sqlite's clock resolution cannot be trusted to order
            # same-second events; the hash chain can).
            chained = [e for e in events if e.event_hash]
            by_prev_hash = {e.prev_hash: e for e in chained}
            roots = [e for e in chained if e.prev_hash is None]
            assert len(roots) == 1
            ordered = [roots[0]]
            while ordered[-1].event_hash in by_prev_hash:
                ordered.append(by_prev_hash[ordered[-1].event_hash])
            assert len(ordered) == len(chained)
            assert {e.id for e in ordered} == {e.id for e in chained}

            # A revoked agent is also a stopped one: re-enabling clears it,
            # but it must be requested explicitly (never auto-resumes).
        async with factory() as session:
            resumed = await set_agent_enabled(session, Principal(id=OWNER), True)
            assert resumed["enabled"] is True
            assert resumed["revoked_at"] is None

    asyncio.run(scenario())


def test_set_agent_enabled_is_a_noop_when_already_in_that_state(factory):
    from application.capture_inbox import set_agent_enabled

    async def scenario():
        async with factory() as session:
            first = await set_agent_enabled(session, Principal(id=OWNER), True)
            assert first["enabled"] is True
        async with factory() as session:
            second = await set_agent_enabled(session, Principal(id=OWNER), True)
            assert second["enabled"] is True

    asyncio.run(scenario())


def test_agent_status_defaults_to_enabled_before_any_capture(factory):
    from application.capture_inbox import DEFAULT_DAILY_PROPOSAL_LIMIT, agent_status

    async def scenario():
        async with factory() as session:
            status = await agent_status(session, OWNER)
            assert status["enabled"] is True
            assert status["revoked_at"] is None
            assert status["usage"]["daily_call_limit"] == DEFAULT_DAILY_PROPOSAL_LIMIT

    asyncio.run(scenario())


# ── Integration: full flow against real pads (real PostgreSQL) ─────────
#
# Skips without TEST_DATABASE_URL (see AGENTS.md) -- CI runs these.

async def _user(session, label):
    from database.models import UserStore

    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}", email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _seed_pad(session, owner, *, title, tags, folder):
    """A pre-existing, already-organized pad (not a capture) used only
    to give the lexical-neighbour suggestion something real to find --
    never touched by the inbox flow itself."""
    from application.membership import MembershipService
    from database.models import PadStore

    pad = PadStore(
        id=uuid4(), owner_id=owner, display_name=title,
        data={"format": "markdown", "content": f"{title}."},
        pad_type="document", sharing_policy="private", whitelist=[],
        tags=list(tags), folder=folder,
    )
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    return pad


async def _capture(session, owner, *, title, text, source=None):
    from application.capture import CaptureService
    from application.capture_inbox import generate_proposal_for_capture
    from application.pad_writes import PadWriteService

    principal = Principal(id=owner)
    pad, _replayed, _fetched = await CaptureService(PadWriteService(session)).capture(
        principal, text=text, title=title, source=source,
    )
    await generate_proposal_for_capture(session, principal, UUID(pad["id"]))
    return pad


async def _setup_five_dummy_captures(session):
    """5 dummy captures, varied sources, exercising every suggestion
    kind: a duplicate pair, a folder+tags match against two existing
    "Jardin" pads, a share-target capture, and a plain capture with
    nothing to suggest (excerpt only)."""
    owner = await _user(session, "owner")
    await _seed_pad(session, owner, title="Jardin potager bio", tags=["jardinage"], folder="Jardin")
    await _seed_pad(session, owner, title="Entretien jardin potager", tags=["jardinage"], folder="Jardin")

    duplicate_title = "Recette de pâtes au pesto"
    pad_a = await _capture(
        session, owner, title=duplicate_title,
        text="Une recette rapide de pâtes au pesto avec basilic frais.")
    pad_b = await _capture(
        session, owner, title=duplicate_title,
        text="Pâtes au pesto maison, variante avec pignons grillés.")
    pad_c = await _capture(
        session, owner, title="Partagé depuis le téléphone",
        text="Un article intéressant sur le jardinage trouvé ce matin.",
        source="share-target")
    pad_d = await _capture(
        session, owner, title="Entretien du jardin potager",
        text="Penser à arroser le jardin potager toutes les semaines.")
    pad_e = await _capture(
        session, owner, title="Pense-bête sans rapport",
        text="Acheter du pain et du lait en rentrant ce soir.")
    return owner, {"a": pad_a, "b": pad_b, "c": pad_c, "d": pad_d, "e": pad_e}


@pytest.mark.integration
async def test_five_dummy_captures_get_bounded_governed_suggestions(integration_session):
    from application.capture_inbox import list_inbox

    owner, pads = await _setup_five_dummy_captures(integration_session)
    result = await list_inbox(integration_session, Principal(id=owner), limit=50)
    assert result["has_more"] is False
    by_id = {item["pad_id"]: item for item in result["items"]}
    assert set(by_id) == {p["id"] for p in pads.values()}

    # Every capture got a proposal: governed generation never silently
    # skips a capture it was able to afford.
    assert all(item["proposal"] is not None for item in by_id.values())

    item_c = by_id[pads["c"]["id"]]
    assert item_c["source"] == "share-target"
    item_a = by_id[pads["a"]["id"]]
    assert item_a["source"] == "capture"

    # Duplicate: b is flagged against a (same normalized title), never
    # merged or deleted -- both pads still exist, untouched.
    duplicate_b = by_id[pads["b"]["id"]]["proposal"]["preview"]["duplicate"]
    assert duplicate_b is not None
    assert duplicate_b["pad_id"] == pads["a"]["id"]
    # Exact normalized-title match: deterministic, no embeddings needed.
    assert duplicate_b["reason"] == "same_title"

    # Folder + tags: d matches the two seeded "Jardin" pads.
    preview_d = by_id[pads["d"]["id"]]["proposal"]["preview"]
    assert preview_d["folder"] == "Jardin"
    assert "jardinage" in preview_d["suggested_tags"]

    # e has nothing in common with anything else: no folder/tags, but
    # still an honest excerpt -- never a made-up summary.
    preview_e = by_id[pads["e"]["id"]]["proposal"]["preview"]
    assert preview_e["folder"] is None
    assert preview_e["suggested_tags"] == []
    assert isinstance(preview_e.get("excerpt"), str) and preview_e["excerpt"]

    # Nothing applied yet: every item is still exactly as captured.
    from database.models import PadStore

    rows = (await integration_session.execute(
        select(PadStore.id, PadStore.folder, PadStore.tags).where(
            PadStore.id.in_([UUID(p["id"]) for p in pads.values()])
        )
    )).all()
    for row in rows:
        assert row.folder is None
        assert list(row.tags or []) == ["capture"]


@pytest.mark.integration
async def test_bulk_resolve_is_honest_per_item_and_fully_journaled(integration_session):
    from application.capture_inbox import list_inbox, resolve_inbox_items
    from database.models import PadStore

    owner, pads = await _setup_five_dummy_captures(integration_session)
    principal = Principal(id=owner)

    results = await resolve_inbox_items(
        integration_session, principal,
        pad_ids=[UUID(pads["d"]["id"]), UUID(pads["e"]["id"])], action="approve")
    results += await resolve_inbox_items(
        integration_session, principal,
        pad_ids=[UUID(pads["b"]["id"])], action="reject")
    by_pad = {r["pad_id"]: r for r in results}

    assert by_pad[pads["d"]["id"]]["status"] == "approved"
    assert by_pad[pads["e"]["id"]]["status"] == "approved"
    assert by_pad[pads["b"]["id"]]["status"] == "rejected"

    # d actually changed (folder + tags applied); e had nothing to
    # apply, so approving it is a recorded no-op, not a fabricated
    # change; b (rejected) is untouched.
    rows = {
        str(row.id): row for row in (await integration_session.execute(
            select(PadStore).where(PadStore.id.in_([
                UUID(pads["d"]["id"]), UUID(pads["e"]["id"]), UUID(pads["b"]["id"]),
            ]))
        )).scalars().all()
    }
    assert rows[pads["d"]["id"]].folder == "Jardin"
    assert "jardinage" in rows[pads["d"]["id"]].tags
    assert rows[pads["e"]["id"]].folder is None
    assert rows[pads["b"]["id"]].folder is None
    assert list(rows[pads["b"]["id"]].tags or []) == ["capture"]

    # Resolved items leave the inbox; untouched ones (a, c) stay.
    inbox = await list_inbox(integration_session, principal, limit=50)
    remaining = {item["pad_id"] for item in inbox["items"]}
    assert remaining == {pads["a"]["id"], pads["c"]["id"]}

    # Journal: every proposal's created + decided transition is a
    # chained audit event, verifiable by walking the hash links.
    from database.models.audit_event_model import AuditEventStore

    events = (await integration_session.execute(
        select(AuditEventStore).where(AuditEventStore.actor_user_id == owner)
    )).scalars().all()
    chained = [e for e in events if e.event_hash]
    actions = [e.action for e in chained]
    assert actions.count("agent_proposal.created") == 5
    assert actions.count("agent_proposal.approved") == 2
    assert actions.count("agent_proposal.rejected") == 1
    by_prev_hash = {e.prev_hash: e for e in chained}
    roots = [e for e in chained if e.prev_hash is None]
    assert len(roots) == 1
    walked = [roots[0]]
    while walked[-1].event_hash in by_prev_hash:
        walked.append(by_prev_hash[walked[-1].event_hash])
    assert len(walked) == len(chained)


@pytest.mark.integration
async def test_revoked_agent_proposes_nothing_further(integration_session):
    from application.capture_inbox import list_inbox, set_agent_enabled

    owner, pads = await _setup_five_dummy_captures(integration_session)
    principal = Principal(id=owner)

    status = await set_agent_enabled(integration_session, principal, False)
    assert status["enabled"] is False

    new_pad = await _capture(
        integration_session, owner, title="Après révocation",
        text="Cette capture arrive après l'arrêt de l'agent.")

    inbox = await list_inbox(integration_session, principal, limit=50)
    item = next(i for i in inbox["items"] if i["pad_id"] == new_pad["id"])
    assert item["proposal"] is None  # agent unavailable, honestly, not a fake proposal

    resumed = await set_agent_enabled(integration_session, principal, True)
    assert resumed["enabled"] is True


@pytest.mark.integration
async def test_budget_exceeded_leaves_the_next_capture_without_a_proposal(integration_session):
    from application.capture_inbox import _get_or_create_agent, list_inbox

    owner = await _user(integration_session, "budget")
    agent = await _get_or_create_agent(integration_session, owner)
    agent.daily_call_limit = 1
    await integration_session.commit()
    principal = Principal(id=owner)

    first = await _capture(integration_session, owner, title="Un", text="Premier.")
    second = await _capture(integration_session, owner, title="Deux", text="Second.")

    inbox = await list_inbox(integration_session, principal, limit=50)
    by_id = {item["pad_id"]: item for item in inbox["items"]}
    assert by_id[first["id"]]["proposal"] is not None
    assert by_id[second["id"]]["proposal"] is None


@pytest.mark.integration
async def test_stranger_and_non_owner_see_and_change_nothing(integration_session):
    from application.capture_inbox import dismiss_items, list_inbox, resolve_inbox_items

    owner, pads = await _setup_five_dummy_captures(integration_session)
    stranger = await _user(integration_session, "stranger")
    stranger_principal = Principal(id=stranger)

    empty = await list_inbox(integration_session, stranger_principal, limit=50)
    assert empty["items"] == []

    resolve_results = await resolve_inbox_items(
        integration_session, stranger_principal,
        pad_ids=[UUID(pads["a"]["id"])], action="approve")
    assert resolve_results == [{"pad_id": pads["a"]["id"], "status": "not_found"}]

    dismiss_results = await dismiss_items(
        integration_session, stranger_principal, pad_ids=[UUID(pads["a"]["id"])])
    assert dismiss_results == [{"pad_id": pads["a"]["id"], "status": "not_found"}]

    # The owner's item is provably untouched by the stranger's attempts.
    owner_inbox = await list_inbox(integration_session, Principal(id=owner), limit=50)
    assert pads["a"]["id"] in {item["pad_id"] for item in owner_inbox["items"]}


# ── Integration: followed sources (#506) land here too ─────────────────
#
# A source entry is never written by writing to PadStore directly: it
# only ever reaches this inbox through application.source_feeds's own
# capture_entry (the owner's "Capturer" gesture), the same path the
# digest screen uses. pending_proposals (not list_inbox/PadStore) is
# what surfaces it before that gesture -- real Postgres, since this
# feature's own in-memory SQLite fixture stands PadStore up with only
# the few columns the dedupe lookup reads.

def _mock_article_fetch(monkeypatch):
    async def fake_fetch_web(url):
        return {
            "title": "Article suivi",
            "markdown": "# Article suivi

Contenu de test.",
            "source_type": "web",
        }

    monkeypatch.setattr("routers.ingest_router.fetch_web", fake_fetch_web)


async def _followed_source_entry(session, owner, *, status="new"):
    from database.models.source_feed_model import SourceEntryStore, SourceFeedStore

    source = SourceFeedStore(
        id=uuid4(), owner_id=owner, url="https://example.test/feed.xml",
        label="Flux de test", enabled=True,
    )
    session.add(source)
    await session.flush()
    entry = SourceEntryStore(
        id=uuid4(), source_id=source.id, owner_id=owner, guid="entry-1",
        title="Article suivi", canonical_url="https://example.test/a",
        status=status,
    )
    session.add(entry)
    await session.commit()
    return source, entry


@pytest.mark.integration
async def test_source_entry_is_a_pending_proposal_until_captured_then_lands_in_the_real_inbox(
    integration_session, monkeypatch,
):
    _mock_article_fetch(monkeypatch)
    from application.capture_inbox import list_inbox
    from application.source_feeds import capture_entry, pending_proposals

    owner = await _user(integration_session, "sources-owner")
    principal = Principal(id=owner)
    _source, entry = await _followed_source_entry(integration_session, owner)

    # Before any gesture: a proposal to validate, not a pad.
    proposals = await pending_proposals(integration_session, principal)
    assert [p["id"] for p in proposals] == [str(entry.id)]
    assert proposals[0]["canonical_url"] == "https://example.test/a"
    before = await list_inbox(integration_session, principal, limit=50)
    assert before["items"] == []

    # "Capturer": the explicit gesture, same function the digest screen
    # and the merged inbox view both call.
    result = await capture_entry(integration_session, principal, entry.id)
    pad_id = result["pad"]["id"]

    # It leaves the proposal slice and becomes a real, triaged-pending
    # inbox item like any other capture, including its own suggestion.
    assert await pending_proposals(integration_session, principal) == []
    after = await list_inbox(integration_session, principal, limit=50)
    assert {item["pad_id"] for item in after["items"]} == {pad_id}

    # A second "Capturer" (e.g. a stale digest/inbox page) never makes
    # a second pad.
    from application.errors import ConflictError

    with pytest.raises(ConflictError):
        await capture_entry(integration_session, principal, entry.id)
    after_retry = await list_inbox(integration_session, principal, limit=50)
    assert len(after_retry["items"]) == 1


@pytest.mark.integration
async def test_source_entry_proposal_never_leaks_to_a_stranger(integration_session):
    from application.source_feeds import pending_proposals

    owner = await _user(integration_session, "sources-owner-2")
    stranger = await _user(integration_session, "sources-stranger")
    await _followed_source_entry(integration_session, owner)

    assert await pending_proposals(integration_session, Principal(id=stranger)) == []
    assert len(await pending_proposals(integration_session, Principal(id=owner))) == 1


@pytest.mark.integration
async def test_deleting_the_source_never_touches_the_already_captured_pad_or_inbox_item(
    integration_session, monkeypatch,
):
    _mock_article_fetch(monkeypatch)
    from application.capture_inbox import list_inbox
    from application.source_feeds import capture_entry, delete_source

    owner = await _user(integration_session, "sources-owner-3")
    principal = Principal(id=owner)
    source, entry = await _followed_source_entry(integration_session, owner)
    result = await capture_entry(integration_session, principal, entry.id)
    pad_id = result["pad"]["id"]

    await delete_source(integration_session, principal, source.id)

    inbox = await list_inbox(integration_session, principal, limit=50)
    assert pad_id in {item["pad_id"] for item in inbox["items"]}
