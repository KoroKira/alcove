"""Tag control (#491): tags-with-counts, favorites, merge/undo, rules.

Unit (no DB): tag cleaning/validation, the merge's new-tags
computation, the any/all page filter's SQL condition building, and
request-schema validation (closed enums).

Integration (real PostgreSQL, skip without TEST_DATABASE_URL --
see AGENTS.md): owner/stranger isolation on the tags list, favorites
pin/unpin + cap, merge preview performs no writes, apply moves tags
and snapshots a bounded report, apply is idempotent on replay, a
readable-but-not-writable pad is reported refused rather than
breaking the whole apply, undo restores an undiverged pad and
reports a diverged one as a conflict instead of overwriting it, and
creation-time rules add a tag only at creation -- never replayed
over an existing pad's later edit.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError as PydanticValidationError

from application.errors import ResourceNotFoundError, ValidationError
from application.principal import Principal

# ── Unit: tag cleaning / validation ─────────────────────────────────────

def test_clean_tag_strips_hash_and_truncates():
    from application.tag_control import _clean_tag

    assert _clean_tag("  #Notion  ") == "Notion"
    assert _clean_tag("#" + "x" * 80) == ("x" * 50)
    assert _clean_tag("") is None
    assert _clean_tag("   ") is None
    assert _clean_tag(None) is None
    assert _clean_tag(123) is None


def test_validate_tag_name_rejects_empty_and_reserved():
    from application.tag_control import _validate_tag_name

    assert _validate_tag_name("#work", field="tag") == "work"
    with pytest.raises(ValidationError):
        _validate_tag_name("", field="tag")
    with pytest.raises(ValidationError):
        _validate_tag_name("   ", field="tag")
    with pytest.raises(ValidationError):
        _validate_tag_name("read-later", field="source_tag")


def test_dedupe_tags_caps_at_20_and_keeps_first_occurrence():
    from application.tag_control import MAX_TAGS_PER_PAD, _dedupe_tags

    tags = [f"t{i}" for i in range(25)] + ["t0"]
    deduped = _dedupe_tags(tags)
    assert len(deduped) == MAX_TAGS_PER_PAD
    assert deduped[0] == "t0"
    assert deduped == [f"t{i}" for i in range(MAX_TAGS_PER_PAD)]


def test_new_tags_after_merge_removes_source_adds_target_once():
    from application.tag_control import _new_tags_after_merge

    assert _new_tags_after_merge(["a", "source", "b"], "source", "target") == [
        "a", "b", "target",
    ]
    # Overlap: target already present, source just drops.
    assert _new_tags_after_merge(["source", "target"], "source", "target") == ["target"]


# ── Unit: any/all page filter builds a condition without touching the DB ──

def test_page_filters_tags_any_all_and_invalid_match():
    from application.pads import PadQueryService

    service = PadQueryService(None)
    any_conditions = service._page_filters(tags=["a", "b"], tags_match="any")
    all_conditions = service._page_filters(tags=["a", "b"], tags_match="all")
    assert len(any_conditions) == len(all_conditions)
    with pytest.raises(ValueError):
        service._page_filters(tags=["a"], tags_match="bogus")
    # Absent/empty tags never add a condition.
    assert len(service._page_filters()) == len(service._page_filters(tags=None))
    assert len(service._page_filters()) < len(any_conditions)


# ── Unit: request schema validation (closed enums) ──────────────────────

def test_rule_request_schemas_reject_unknown_match_type():
    from routers.tag_control_router import RuleCreateRequest, RuleUpdateRequest

    ok = RuleCreateRequest(match_type="tag", match_value="inbox", add_tag="todo")
    assert ok.match_type == "tag"
    with pytest.raises(PydanticValidationError):
        RuleCreateRequest(match_type="bogus", match_value="inbox", add_tag="todo")
    # Update: every field optional, still a closed enum when provided.
    assert RuleUpdateRequest().model_dump(exclude_unset=True) == {}
    with pytest.raises(PydanticValidationError):
        RuleUpdateRequest(match_type="bogus")


# ── Integration (real PostgreSQL) ────────────────────────────────────────

async def _user(session, label):
    from database.models import UserStore

    uid = uuid4()
    session.add(UserStore(id=uid, username=f"{label}-{uid}", email=f"{uid}@example.test"))
    await session.flush()
    return uid


async def _pad(session, owner, name, *, tags=None, folder=None):
    from application.membership import MembershipService
    from database.models import PadStore

    pad = PadStore(
        id=uuid4(), owner_id=owner, display_name=name,
        data={"content": "x", "format": "markdown"}, pad_type="document",
        sharing_policy="private", whitelist=[], tags=list(tags or []), folder=folder,
    )
    session.add(pad)
    await session.flush()
    await MembershipService(session).ensure_owner(pad.id, owner)
    await session.commit()
    await session.refresh(pad)
    return pad


@pytest.mark.integration
async def test_list_tags_scoped_to_owner_never_leaks_to_stranger(integration_session):
    from application.tag_control import list_tags

    owner = await _user(integration_session, "o")
    stranger = await _user(integration_session, "s")
    await _pad(integration_session, owner, "A", tags=["work", "urgent"])
    await _pad(integration_session, owner, "B", tags=["work"])

    owner_result = await list_tags(integration_session, Principal(id=owner))
    by_tag = {row["tag"]: row["count"] for row in owner_result["tags"]}
    assert by_tag == {"work": 2, "urgent": 1}

    stranger_result = await list_tags(integration_session, Principal(id=stranger))
    assert stranger_result["tags"] == []
    assert stranger_result["total"] == 0


@pytest.mark.integration
async def test_favorites_pin_sorts_first_and_enforces_cap(integration_session):
    from application.tag_control import (
        MAX_FAVORITES_PER_USER,
        list_tags,
        set_tag_favorite,
    )

    owner = await _user(integration_session, "o")
    await _pad(integration_session, owner, "A", tags=["alpha"])
    await _pad(integration_session, owner, "B", tags=["beta", "beta2", "beta3"])
    principal = Principal(id=owner)

    await set_tag_favorite(integration_session, principal, "alpha", True)
    result = await list_tags(integration_session, principal, limit=10)
    assert result["tags"][0]["tag"] == "alpha"
    assert result["tags"][0]["pinned"] is True

    await set_tag_favorite(integration_session, principal, "alpha", False)
    result = await list_tags(integration_session, principal, limit=10)
    assert all(not row["pinned"] for row in result["tags"])

    for i in range(MAX_FAVORITES_PER_USER):
        await set_tag_favorite(integration_session, principal, f"fav{i}", True)
    with pytest.raises(ValidationError):
        await set_tag_favorite(integration_session, principal, "one-too-many", True)


@pytest.mark.integration
async def test_preview_merge_never_writes(integration_session):
    from application.tag_control import preview_merge
    from database.models import PadStore
    from sqlalchemy import select

    owner = await _user(integration_session, "o")
    pad = await _pad(integration_session, owner, "A", tags=["old", "keep"])
    await _pad(integration_session, owner, "B", tags=["new"])
    principal = Principal(id=owner)

    result = await preview_merge(
        integration_session, principal, source_tag="old", target_tag="new"
    )
    assert result["source_count"] == 1
    assert result["target_count"] == 1
    assert result["overlap_count"] == 0
    assert result["resulting_count"] == 2
    assert {item["id"] for item in result["sample"]} == {str(pad.id)}

    current = (await integration_session.execute(
        select(PadStore.tags).where(PadStore.id == pad.id)
    )).scalar_one()
    assert set(current) == {"old", "keep"}


@pytest.mark.integration
async def test_apply_merge_moves_tags_snapshots_report_and_is_idempotent(integration_session):
    from application.tag_control import apply_merge
    from database.models import PadStore
    from sqlalchemy import select

    owner = await _user(integration_session, "o")
    moved = await _pad(integration_session, owner, "Moved", tags=["old", "keep"])
    overlap = await _pad(integration_session, owner, "Overlap", tags=["old", "new"])
    untouched = await _pad(integration_session, owner, "Untouched", tags=["other"])
    principal = Principal(id=owner)

    report = await apply_merge(
        integration_session, principal, source_tag="old", target_tag="new",
        reason="cleanup", idempotency_key="merge-1",
    )
    assert report["applied_count"] == 2
    assert report["total_matched"] == 2
    assert report["capped"] is False
    by_pad = {item["pad_id"]: item for item in report["items"]}
    assert set(by_pad[str(moved.id)]["previous_tags"]) == {"old", "keep"}
    assert set(by_pad[str(moved.id)]["new_tags"]) == {"keep", "new"}
    assert set(by_pad[str(overlap.id)]["new_tags"]) == {"new"}

    tags_by_pad = {}
    for p in (moved, overlap, untouched):
        tags_by_pad[p.id] = (await integration_session.execute(
            select(PadStore.tags).where(PadStore.id == p.id)
        )).scalar_one()
    assert set(tags_by_pad[moved.id]) == {"keep", "new"}
    assert set(tags_by_pad[overlap.id]) == {"new"}
    assert set(tags_by_pad[untouched.id]) == {"other"}

    replay = await apply_merge(
        integration_session, principal, source_tag="old", target_tag="new",
        reason="cleanup", idempotency_key="merge-1",
    )
    assert replay["id"] == report["id"]
    assert replay == report


@pytest.mark.integration
async def test_apply_merge_reports_refused_for_readable_not_writable_pad(integration_session):
    from application.tag_control import apply_merge
    from database.models import PadMemberStore

    owner = await _user(integration_session, "o")
    viewer = await _user(integration_session, "v")
    pad = await _pad(integration_session, owner, "Shared", tags=["old"])
    integration_session.add(
        PadMemberStore(pad_id=pad.id, user_id=viewer, role="viewer")
    )
    await integration_session.commit()

    report = await apply_merge(
        integration_session, Principal(id=viewer),
        source_tag="old", target_tag="new",
    )
    assert report["applied_count"] == 0
    assert report["total_matched"] == 1
    assert report["items"][0]["status"] == "refused"


@pytest.mark.integration
async def test_undo_restores_undiverged_and_conflicts_when_diverged(integration_session):
    from application.tag_control import apply_merge, undo_merge
    from application.pad_writes import PadWriteService
    from database.models import PadStore
    from sqlalchemy import select

    owner = await _user(integration_session, "o")
    restorable = await _pad(integration_session, owner, "Restorable", tags=["old"])
    diverged = await _pad(integration_session, owner, "Diverged", tags=["old"])
    principal = Principal(id=owner)

    report = await apply_merge(
        integration_session, principal, source_tag="old", target_tag="new"
    )
    assert report["applied_count"] == 2

    # Someone edits the diverged pad's tags again after the merge.
    diverged_row = (await integration_session.execute(
        select(PadStore).where(PadStore.id == diverged.id)
    )).scalar_one()
    await PadWriteService(integration_session).update_metadata(
        principal, diverged.id, {"tags": ["new", "extra"]}, diverged_row.updated_at,
    )

    undo_report = await undo_merge(
        integration_session, principal, UUID(report["id"])
    )
    by_pad = {item["pad_id"]: item for item in undo_report["items"]}
    assert by_pad[str(restorable.id)]["undo_status"] == "restored"
    assert by_pad[str(diverged.id)]["undo_status"] == "conflict"

    tags_by_pad = {}
    for p in (restorable, diverged):
        tags_by_pad[p.id] = (await integration_session.execute(
            select(PadStore.tags).where(PadStore.id == p.id)
        )).scalar_one()
    assert set(tags_by_pad[restorable.id]) == {"old"}
    assert set(tags_by_pad[diverged.id]) == {"new", "extra"}


@pytest.mark.integration
async def test_undo_and_operation_lookup_are_owner_scoped(integration_session):
    from application.tag_control import apply_merge, get_operation, undo_merge

    owner = await _user(integration_session, "o")
    stranger = await _user(integration_session, "s")
    await _pad(integration_session, owner, "A", tags=["old"])

    report = await apply_merge(
        integration_session, Principal(id=owner), source_tag="old", target_tag="new"
    )
    operation_id = UUID(report["id"])
    with pytest.raises(ResourceNotFoundError):
        await get_operation(integration_session, Principal(id=stranger), operation_id)
    with pytest.raises(ResourceNotFoundError):
        await undo_merge(integration_session, Principal(id=stranger), operation_id)


@pytest.mark.integration
async def test_rules_apply_only_at_creation_never_on_later_edit(integration_session):
    from application.tag_control import create_rule
    from application.pad_writes import PadWriteService
    from database.models import PadStore
    from sqlalchemy import select

    owner = await _user(integration_session, "o")
    principal = Principal(id=owner)
    await create_rule(
        integration_session, principal,
        match_type="tag", match_value="clip", add_tag="auto-sorted",
    )
    await create_rule(
        integration_session, principal,
        match_type="folder", match_value="Research", add_tag="research-auto",
    )

    created, _ = await PadWriteService(integration_session).create_pad(
        principal, display_name="New clip", pad_type="document",
        content="x", tags=["clip"], folder="Research",
    )
    row = (await integration_session.execute(
        select(PadStore.tags).where(PadStore.id == created["id"])
    )).scalar_one()
    assert set(row) == {"clip", "auto-sorted", "research-auto"}

    # Editing an *existing* pad to add the matching tag/folder later must
    # never silently add the rule's tag: rules are creation-only.
    other = await _pad(integration_session, owner, "Existing", tags=[])
    other_row = (await integration_session.execute(
        select(PadStore).where(PadStore.id == other.id)
    )).scalar_one()
    await PadWriteService(integration_session).update_metadata(
        principal, other.id, {"tags": ["clip"], "folder": "Research"},
        other_row.updated_at,
    )
    final_tags = (await integration_session.execute(
        select(PadStore.tags).where(PadStore.id == other.id)
    )).scalar_one()
    assert set(final_tags) == {"clip"}


@pytest.mark.integration
async def test_tags_any_all_filter_on_list_pads_page(integration_session):
    from application.pads import PadQueryService

    owner = await _user(integration_session, "o")
    await _pad(integration_session, owner, "Both", tags=["a", "b"])
    await _pad(integration_session, owner, "OnlyA", tags=["a"])
    await _pad(integration_session, owner, "OnlyB", tags=["b"])
    await _pad(integration_session, owner, "Neither", tags=["c"])

    any_page = await PadQueryService(integration_session).list_pads_page(
        owner, tags=["a", "b"], tags_match="any", limit=50,
    )
    all_page = await PadQueryService(integration_session).list_pads_page(
        owner, tags=["a", "b"], tags_match="all", limit=50,
    )
    assert {p["display_name"] for p in any_page["items"]} == {"Both", "OnlyA", "OnlyB"}
    assert {p["display_name"] for p in all_page["items"]} == {"Both"}


@pytest.mark.integration
async def test_rule_crud_is_owner_scoped(integration_session):
    from application.tag_control import create_rule, delete_rule, list_rules, update_rule

    owner = await _user(integration_session, "o")
    stranger = await _user(integration_session, "s")
    rule = await create_rule(
        integration_session, Principal(id=owner),
        match_type="tag", match_value="inbox", add_tag="todo",
    )
    assert (await list_rules(integration_session, Principal(id=owner)))[0]["id"] == rule["id"]
    assert await list_rules(integration_session, Principal(id=stranger)) == []

    with pytest.raises(ResourceNotFoundError):
        await update_rule(
            integration_session, Principal(id=stranger), UUID(rule["id"]),
            {"enabled": False},
        )
    with pytest.raises(ResourceNotFoundError):
        await delete_rule(integration_session, Principal(id=stranger), UUID(rule["id"]))

    updated = await update_rule(
        integration_session, Principal(id=owner), UUID(rule["id"]), {"enabled": False}
    )
    assert updated["enabled"] is False
    await delete_rule(integration_session, Principal(id=owner), UUID(rule["id"]))
    assert await list_rules(integration_session, Principal(id=owner)) == []
